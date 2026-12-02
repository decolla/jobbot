"""Fatos que você confirmou depois de escrever o perfil, em config/facts.yaml (fora do git).

Um fato registrado aqui vale como verdade nos textos gerados, do mesmo jeito que os `facts` do
profile.yaml: entra no que o Claude recebe e na conferência de evidência. Por isso cada fato guarda a
evidência (link ou arquivo) e a data, e o comando pede que você confira antes de contar com ele.
O profile.yaml não é reescrito: os comentários dele ficam intactos.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import yaml
from pydantic import Field

from jobbot.models import match_key
from jobbot.profile import ConfigError, _read_yaml, _Strict, _validate

MAX_FACT_CHARS = 500
HEADER = (
    "# Fatos confirmados por você (jobbot fact add). Valem como verdade nos textos gerados.\n"
    "# Local, fora do git. Para apagar um: jobbot fact remove <número>.\n"
)


class ConfirmedFact(_Strict):
    text: str
    evidence: str = ""  # link ou arquivo que comprova
    added: str = ""  # AAAA-MM-DD


class FactsFile(_Strict):
    facts: list[ConfirmedFact] = Field(default_factory=list)


def facts_path(root: Path) -> Path:
    return root / "config" / "facts.yaml"


def load_facts(root: Path) -> list[ConfirmedFact]:
    path = facts_path(root)
    if not path.exists():
        return []
    return _validate(_read_yaml(path), FactsFile, path.name).facts


def _save(root: Path, facts: list[ConfirmedFact]) -> None:
    path = facts_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"facts": [fact.model_dump(exclude_defaults=True) for fact in facts]}
    path.write_text(HEADER + yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def _check_evidence(root: Path, evidence: str) -> str:
    evidence = evidence.strip()
    if not evidence or evidence.startswith(("http://", "https://")):
        return evidence
    path = Path(evidence)
    if not (path if path.is_absolute() else root / path).exists():
        raise ConfigError(f"evidência não encontrada: {evidence} (use um link http(s) ou um arquivo que exista)")
    return evidence


def add_fact(root: Path, text: str, evidence: str = "", today: date | None = None) -> tuple[ConfirmedFact, bool]:
    """Registra o fato. Retorna (fato, criado); o mesmo fato, em outra caixa ou sem acento, não entra de novo."""
    text = " ".join(text.split())
    if not text:
        raise ConfigError("o fato está vazio")
    if len(text) > MAX_FACT_CHARS:
        raise ConfigError(f"o fato tem mais de {MAX_FACT_CHARS} caracteres; divida em fatos menores")
    evidence = _check_evidence(root, evidence)
    facts = load_facts(root)
    for fact in facts:
        if match_key(fact.text) == match_key(text):
            return fact, False
    fact = ConfirmedFact(text=text, evidence=evidence, added=(today or date.today()).isoformat())
    _save(root, [*facts, fact])
    return fact, True


def remove_fact(root: Path, number: int) -> ConfirmedFact:
    """Apaga o fato pelo número de `jobbot fact list` (começa em 1)."""
    facts = load_facts(root)
    if not 1 <= number <= len(facts):
        raise ConfigError(f"não existe o fato {number} (há {len(facts)})")
    removed = facts.pop(number - 1)
    _save(root, facts)
    return removed


def merged_facts(profile_facts: list[str], root: Path) -> list[str]:
    """Os fatos do profile.yaml seguidos dos confirmados, sem repetir."""
    seen = {match_key(fact) for fact in profile_facts}
    extra = []
    for fact in load_facts(root):
        if match_key(fact.text) not in seen:
            seen.add(match_key(fact.text))
            extra.append(fact.text)
    return [*profile_facts, *extra]
