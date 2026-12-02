"""Descobre qual sistema de vagas (ATS) uma empresa usa, a partir da URL ou da página de carreiras.

Só os ATS com fonte implementada são monitorados. Para os outros o jobbot diz por quê e indica o caminho
manual: alerta de vaga por e-mail (LinkedIn, Indeed) ou `jobbot add <url>`.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

import httpx

from jobbot.sources.base import PoliteClient, SourceError

# Fonte do jobbot que lê cada ATS e o campo de settings.yaml que recebe o nome da empresa nele.
SUPPORTED = {"greenhouse": "boards", "lever": "companies", "workable": "accounts", "recruitee": "companies"}

MANUAL = "acompanhe por alerta de vaga no e-mail (LinkedIn, Indeed) ou registre cada vaga com jobbot add <url>"
NOTES = {
    "ashby": f"o robots.txt da API do Ashby nega acesso; {MANUAL}",
    "gupy": f"os termos de uso da Gupy proíbem coleta; {MANUAL}",
    "eightfold": f"o robots.txt do Eightfold proíbe qualquer acesso automatizado; {MANUAL}",
    "workday": f"o Workday não tem API pública estável; {MANUAL}",
    "smartrecruiters": f"o robots.txt do SmartRecruiters proíbe robôs; {MANUAL}",
    "inhire": f"sem fonte implementada para o InHire; {MANUAL}",
    "teamtailor": f"sem fonte implementada para o Teamtailor; {MANUAL}",
    "proprio": f"nenhum sistema de vagas conhecido na página (portal próprio ou carregado por JavaScript); {MANUAL}",
}

SLUG = r"([a-z0-9][a-z0-9_.-]*)"
PATTERNS = [
    ("greenhouse", re.compile(r"greenhouse\.io/embed/job_board(?:/js)?\?for=" + SLUG)),
    ("greenhouse", re.compile(r"boards-api\.greenhouse\.io/v1/boards/" + SLUG)),
    ("greenhouse", re.compile(r"(?:job-)?boards\.greenhouse\.io/" + SLUG)),
    ("lever", re.compile(r"(?:jobs|api)\.lever\.co/(?:v0/postings/)?" + SLUG)),
    ("workable", re.compile(r"apply\.workable\.com/(?:api/v\d/(?:widget/)?accounts/)?" + SLUG)),
    ("recruitee", re.compile(SLUG + r"\.recruitee\.com")),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/" + SLUG)),
    ("gupy", re.compile(SLUG + r"\.gupy\.io")),
    ("eightfold", re.compile(SLUG + r"\.eightfold\.ai")),
    ("workday", re.compile(SLUG + r"\.wd\d+\.myworkdayjobs\.com")),
    ("smartrecruiters", re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/" + SLUG)),
    ("inhire", re.compile(SLUG + r"\.inhire\.app")),
    ("teamtailor", re.compile(SLUG + r"\.teamtailor\.com")),
]
# Partes das URLs das plataformas que não são o nome de uma empresa.
NOT_A_COMPANY = {"embed", "api", "v0", "v1", "j", "www", "app", "portal", "login", "careers", "jobs", "help",
                 "static", "assets", "cdn", "blog", "support", "docs"}


@dataclass(frozen=True)
class Detection:
    ats: str
    slug: str = ""

    @property
    def supported(self) -> bool:
        return self.ats in SUPPORTED

    @property
    def note(self) -> str:
        return "" if self.supported else NOTES.get(self.ats, MANUAL)


def detect_in_text(text: str) -> list[Detection]:
    """ATS citados no texto, o mais citado primeiro."""
    counts: Counter[Detection] = Counter()
    lowered = text.lower()
    for ats, pattern in PATTERNS:
        for match in pattern.finditer(lowered):
            slug = match.group(1).rstrip(".-_")
            if slug and slug not in NOT_A_COMPANY:
                counts[Detection(ats, slug)] += 1
    return [detection for detection, _ in counts.most_common()]


def detect(url: str, http: PoliteClient) -> Detection:
    """Pela própria URL, quando ela já é do ATS; senão, baixa a página de carreiras (respeitando robots.txt)."""
    found = detect_in_text(url)
    if found:
        return found[0]
    try:
        page = http.get(url).text
    except httpx.HTTPError as exc:
        raise SourceError(f"não foi possível abrir {url}: {exc}") from exc
    found = detect_in_text(page)
    return found[0] if found else Detection("proprio")
