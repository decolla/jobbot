"""Empresas-alvo: jobbot company add|list|remove|sync e as fontes lendo a tabela companies."""

import json
from pathlib import Path

import httpx
import pytest
import yaml

from jobbot import db, pipeline
from jobbot.cli import main
from jobbot.profile import SourceSettings
from jobbot.sources import build_sources
from jobbot.sources.base import PoliteClient

FIX = Path(__file__).parent / "fixtures"
IFOOD_PAGE = (FIX / "careers" / "ifood.html").read_text(encoding="utf-8")
BOARD = json.loads((FIX / "sources" / "greenhouse_board.json").read_text(encoding="utf-8"))


def _client(pages):
    calls = []

    def route(request):
        calls.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        for prefix, response in pages.items():
            if str(request.url).startswith(prefix):
                return response() if callable(response) else response
        return httpx.Response(404)

    return PoliteClient(0, 0, transport=httpx.MockTransport(route), sleep=lambda _: None), calls


@pytest.fixture
def web(monkeypatch):
    """Internet falsa para a CLI: página de carreiras do iFood e o board dele no Greenhouse."""
    client, calls = _client({
        "https://carreiras.ifood.com.br/": httpx.Response(200, text=IFOOD_PAGE),
        "https://boards-api.greenhouse.io/v1/boards/ifoodcarreiras/": httpx.Response(200, json=BOARD),
        "https://nu.com/": httpx.Response(200, text=(FIX / "careers" / "nubank.html").read_text(encoding="utf-8")),
    })
    monkeypatch.setattr(pipeline, "build_http", lambda settings: client)
    return calls


def _companies(project):
    conn = db.connect(project / "data" / "jobbot.db")
    try:
        return [dict(row) for row in db.list_companies(conn)]
    finally:
        conn.close()


def test_build_sources_adds_table_boards_to_enabled_source():
    settings = {"greenhouse": SourceSettings(enabled=True, boards=["stone"])}
    source = build_sources(settings, None, extra={"greenhouse": ["ifoodcarreiras", "stone"]})[0]
    assert source.config.boards == ["stone", "ifoodcarreiras"]


def test_build_sources_monitors_table_company_even_if_source_is_off_in_settings():
    settings = {"workable": SourceSettings(enabled=False, accounts=["outra"])}
    sources = build_sources(settings, None, extra={"workable": ["huggingface"]})
    assert [(s.name, s.config.accounts) for s in sources] == [("workable", ["huggingface"])]


def test_build_sources_without_settings_entry_uses_only_the_table():
    sources = build_sources({}, None, extra={"recruitee": ["channable"]})
    assert [(s.name, s.config.companies) for s in sources] == [("recruitee", ["channable"])]


def test_company_add_detects_greenhouse_and_counts_open_jobs(project, web, capsys):
    assert main(["company", "add", "https://carreiras.ifood.com.br/", "--name", "iFood"]) == 0
    out = capsys.readouterr().out
    assert "greenhouse" in out and "ifoodcarreiras" in out and "2 vaga(s) abertas agora" in out
    [company] = _companies(project)
    assert (company["name"], company["ats"], company["slug"], company["monitored"]) == ("iFood", "greenhouse", "ifoodcarreiras", 1)


def test_company_add_records_unsupported_ats_with_the_manual_path(project, web, capsys):
    assert main(["company", "add", "https://nu.com/pt/carreiras", "--name", "Nubank"]) == 0
    out = capsys.readouterr().out
    assert "ashby" in out and "não é monitorada" in out and "jobbot add" in out
    [company] = _companies(project)
    assert (company["ats"], company["monitored"]) == ("ashby", 0)


def test_company_add_without_name_uses_the_slug(project, web):
    assert main(["company", "add", "https://carreiras.ifood.com.br/"]) == 0
    assert _companies(project)[0]["name"] == "ifoodcarreiras"


def test_company_add_twice_says_it_is_already_there(project, web, capsys):
    main(["company", "add", "https://carreiras.ifood.com.br/", "--name", "iFood"])
    capsys.readouterr()
    assert main(["company", "add", "https://carreiras.ifood.com.br/", "--name", "iFood"]) == 0
    assert "já está na lista" in capsys.readouterr().out
    assert len(_companies(project)) == 1


def test_company_add_with_broken_board_saves_nothing(project, monkeypatch, capsys):
    client, _ = _client({"https://boards-api.greenhouse.io/": httpx.Response(404)})
    monkeypatch.setattr(pipeline, "build_http", lambda settings: client)
    assert main(["company", "add", "https://boards.greenhouse.io/naoexiste"]) == 1
    assert "naoexiste" in capsys.readouterr().err
    assert _companies(project) == []


def test_company_add_is_recorded_in_events(project, web):
    main(["company", "add", "https://carreiras.ifood.com.br/", "--name", "iFood"])
    conn = db.connect(project / "data" / "jobbot.db")
    try:
        [event] = db.get_events(conn, "company_added")
    finally:
        conn.close()
    assert event["payload"] == {"name": "iFood", "ats": "greenhouse", "slug": "ifoodcarreiras", "monitored": True}


def test_company_list_and_remove(project, web, capsys):
    main(["company", "add", "https://carreiras.ifood.com.br/", "--name", "iFood"])
    main(["company", "add", "https://nu.com/pt/carreiras", "--name", "Nubank"])
    capsys.readouterr()
    assert main(["company", "list"]) == 0
    out = capsys.readouterr().out
    assert "iFood" in out and "greenhouse/ifoodcarreiras" in out and "monitorada" in out
    assert "Nubank" in out and "manual" in out
    company_id = next(c["id"] for c in _companies(project) if c["name"] == "iFood")
    assert main(["company", "remove", str(company_id)]) == 0
    assert [c["name"] for c in _companies(project)] == ["Nubank"]


def test_company_remove_unknown_id_fails(project, capsys):
    assert main(["company", "remove", "99"]) == 1


def test_company_sync_adds_profile_companies_with_careers_url(project, web, capsys):
    path = project / "config" / "profile.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["target_companies"] = [{"name": "iFood", "careers_url": "https://carreiras.ifood.com.br/"},
                                {"name": "Google"}]
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    assert main(["company", "sync"]) == 0
    out = capsys.readouterr().out
    assert "Google: sem careers_url" in out
    assert [c["name"] for c in _companies(project)] == ["iFood"]


def test_search_reads_boards_from_the_companies_table(project, monkeypatch, capsys):
    conn = db.connect(project / "data" / "jobbot.db")
    db.add_company(conn, "iFood", "", "greenhouse", "ifoodcarreiras", True)
    conn.close()
    seen = []

    def fake_search(conn, sources):
        seen.extend((s.name, list(getattr(s.config, "boards", []))) for s in sources)
        return pipeline.SearchSummary()

    monkeypatch.setattr(pipeline, "run_search", fake_search)
    assert main(["search"]) == 0
    assert any(name == "greenhouse" and "ifoodcarreiras" in boards for name, boards in seen)
