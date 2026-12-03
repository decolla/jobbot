"""Registro das fontes de vagas."""

from __future__ import annotations

from jobbot.profile import ConfigError, SourceSettings
from jobbot.sources.ats import SUPPORTED
from jobbot.sources.base import PoliteClient, Source
from jobbot.sources.email_alerts import EmailAlertsSource
from jobbot.sources.greenhouse import GreenhouseSource
from jobbot.sources.gupy import GupySource
from jobbot.sources.himalayas import HimalayasSource
from jobbot.sources.jooble import JoobleSource
from jobbot.sources.lever import LeverSource
from jobbot.sources.programathor import ProgramathorSource
from jobbot.sources.recruitee import RecruiteeSource
from jobbot.sources.vagas import VagasSource
from jobbot.sources.workable import WorkableSource

SOURCES: dict[str, type[Source]] = {
    source.name: source
    for source in (GreenhouseSource, LeverSource, WorkableSource, RecruiteeSource, HimalayasSource, JoobleSource,
                   GupySource, ProgramathorSource, VagasSource, EmailAlertsSource)
}


def _with_companies(name: str, config: SourceSettings | None, slugs: list[str]) -> SourceSettings:
    """A fonte do ATS com as empresas da tabela companies. Fonte desligada em settings.yaml acompanha só elas."""
    field = SUPPORTED[name]
    data = config.model_dump() if config else {}
    configured = list(data.get(field) or []) if data.get("enabled") else []
    merged = configured + [slug for slug in slugs if slug not in configured]
    return SourceSettings(**{**data, "enabled": True, field: merged})


def build_sources(settings: dict[str, SourceSettings], http: PoliteClient,
                  extra: dict[str, list[str]] | None = None) -> list[Source]:
    """Fontes ligadas em settings.yaml mais as empresas-alvo monitoradas (`extra`, da tabela companies)."""
    extra = extra or {}
    sources = []
    for name, config in settings.items():
        if extra.get(name):
            config = _with_companies(name, config, extra[name])
        if not config.enabled:
            continue
        if name not in SOURCES:
            raise ConfigError(f"fonte desconhecida em settings.yaml: {name}")
        sources.append(SOURCES[name](config, http))
    for name, slugs in extra.items():
        if name not in settings and slugs:
            sources.append(SOURCES[name](_with_companies(name, None, slugs), http))
    return sources
