"""Fatos confirmados pelo usuário em config/facts.yaml: jobbot fact add|list|remove."""

from datetime import date
from pathlib import Path

import pytest
import yaml

from jobbot import db
from jobbot.apply.text_tailor import build_facts
from jobbot.cli import main
from jobbot.facts import add_fact, facts_path, load_facts, remove_fact
from jobbot.profile import ConfigError, load_profile

REPO = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 2)


def test_add_fact_creates_the_file(tmp_path):
    entry, created = add_fact(tmp_path, "  Sistema usado por 1200 pessoas  ", "https://github.com/a/b", today=TODAY)
    assert created and entry.text == "Sistema usado por 1200 pessoas"
    [saved] = load_facts(tmp_path)
    assert (saved.text, saved.evidence, saved.added) == ("Sistema usado por 1200 pessoas", "https://github.com/a/b",
                                                         "2026-12-02")
    assert facts_path(tmp_path) == tmp_path / "config" / "facts.yaml"


def test_same_fact_is_not_added_twice(tmp_path):
    add_fact(tmp_path, "Monitor de Algoritmos em 2025", today=TODAY)
    _, created = add_fact(tmp_path, "monitor de algoritmos em 2025", today=TODAY)
    assert created is False and len(load_facts(tmp_path)) == 1


def test_fact_text_is_one_line(tmp_path):
    entry, _ = add_fact(tmp_path, "Primeira parte\nsegunda parte", today=TODAY)
    assert entry.text == "Primeira parte segunda parte"


@pytest.mark.parametrize("text", ["", "   ", "x" * 501])
def test_empty_or_huge_fact_is_refused(tmp_path, text):
    with pytest.raises(ConfigError):
        add_fact(tmp_path, text, today=TODAY)


def test_evidence_file_must_exist(tmp_path):
    with pytest.raises(ConfigError, match="certificado.pdf"):
        add_fact(tmp_path, "Certificação X", "documents/certificado.pdf", today=TODAY)
    (tmp_path / "documents").mkdir()
    (tmp_path / "documents" / "certificado.pdf").write_bytes(b"%PDF")
    entry, _ = add_fact(tmp_path, "Certificação X", "documents/certificado.pdf", today=TODAY)
    assert entry.evidence == "documents/certificado.pdf"


def test_remove_fact_by_number(tmp_path):
    add_fact(tmp_path, "Fato um", today=TODAY)
    add_fact(tmp_path, "Fato dois", today=TODAY)
    assert remove_fact(tmp_path, 1).text == "Fato um"
    assert [f.text for f in load_facts(tmp_path)] == ["Fato dois"]
    with pytest.raises(ConfigError, match="5"):
        remove_fact(tmp_path, 5)


def test_invalid_facts_file_names_the_file(tmp_path):
    facts_path(tmp_path).parent.mkdir(parents=True)
    facts_path(tmp_path).write_text("- texto: sem o campo certo\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="facts.yaml"):
        load_facts(tmp_path)


def test_profile_includes_confirmed_facts_once(project):
    path = project / "config" / "profile.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["facts"] = ["Monitor de Algoritmos em 2025"]
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    existing = load_profile(project).facts
    add_fact(project, "Sistema usado por 1200 pessoas", today=TODAY)
    add_fact(project, existing[0].upper(), today=TODAY)  # repetido do profile.yaml, em outra caixa
    assert load_profile(project).facts == [*existing, "Sistema usado por 1200 pessoas"]


def test_confirmed_fact_is_evidence_for_generated_texts(project):
    add_fact(project, "Sistema usado por 1200 pessoas", today=TODAY)
    assert "1200 pessoas" in build_facts(load_profile(project), "currículo", [])


def test_facts_file_stays_out_of_git():
    assert "config/facts.yaml" in (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()


def _events(project, kind):
    conn = db.connect(project / "data" / "jobbot.db")
    try:
        return db.get_events(conn, kind)
    finally:
        conn.close()


def test_fact_commands(project, capsys):
    assert main(["fact", "add", "Sistema usado por 1200 pessoas", "--evidence", "https://github.com/a/b"]) == 0
    out = capsys.readouterr().out
    assert "Sistema usado por 1200 pessoas" in out and "verdade" in out
    assert _events(project, "fact_added")[0]["payload"] == {"text": "Sistema usado por 1200 pessoas",
                                                            "evidence": "https://github.com/a/b"}
    assert main(["fact", "list"]) == 0
    assert "1. Sistema usado por 1200 pessoas" in capsys.readouterr().out
    assert main(["fact", "remove", "1"]) == 0
    assert load_facts(project) == []
    assert _events(project, "fact_removed")[0]["payload"] == {"text": "Sistema usado por 1200 pessoas"}


def test_fact_without_evidence_warns(project, capsys):
    assert main(["fact", "add", "Monitor de Algoritmos"]) == 0
    assert "--evidence" in capsys.readouterr().out


def test_fact_add_duplicate_says_so(project, capsys):
    main(["fact", "add", "Monitor de Algoritmos"])
    capsys.readouterr()
    assert main(["fact", "add", "Monitor de Algoritmos"]) == 0
    assert "já está registrado" in capsys.readouterr().out
    assert len(_events(project, "fact_added")) == 1


def test_fact_add_with_missing_evidence_fails(project, capsys):
    assert main(["fact", "add", "Certificação X", "--evidence", "documents/nao-existe.pdf"]) == 1
    assert "nao-existe.pdf" in capsys.readouterr().err
