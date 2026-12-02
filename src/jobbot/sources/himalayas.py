"""Himalayas: API pública de vagas remotas (himalayas.app/jobs/api/search).

Termos da API (conferidos em 2026-12): uso pessoal permitido sem chave; citar o Himalayas como fonte, com
link; candidatar pelo applicationLink da API; descartar vagas expiradas; não repassar a terceiros. Por isso a
descrição começa com a fonte, a URL da vaga é o applicationLink e a vaga expirada nem entra.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

from jobbot.geo import COUNTRIES
from jobbot.models import Job
from jobbot.sources.base import Source, html_to_text

SEARCH_URL = "https://himalayas.app/jobs/api/search"
ATTRIBUTION = "Fonte: Himalayas (https://himalayas.app)"
MAX_COUNTRIES_SHOWN = 5


def _location(countries: list[str], searched: str) -> str:
    if not countries:
        return "Remote - Worldwide"
    names = {alias for alias in COUNTRIES.get(searched, ())}
    ordered = sorted(countries, key=lambda name: name.lower() not in names)
    shown = ", ".join(ordered[:MAX_COUNTRIES_SHOWN])
    rest = len(ordered) - MAX_COUNTRIES_SHOWN
    return f"Remote - {shown}" + (f" e mais {rest} países" if rest > 0 else "")


def parse_search(data: dict, country: str, now: float) -> list[Job]:
    jobs = []
    for item in data.get("jobs") or []:
        if item.get("expiryDate") and item["expiryDate"] < now:
            continue
        published = item.get("pubDate")
        jobs.append(Job(
            title=item["title"],
            company=item.get("companyName") or "",
            location=_location(item.get("locationRestrictions") or [], country),
            modality="remote",
            description=f"{ATTRIBUTION}\n\n{html_to_text(item.get('description') or '')}",
            url=item["applicationLink"],
            posted_at=datetime.fromtimestamp(published, timezone.utc).isoformat() if published else None,
            source="himalayas",
            apply_path="manual",
        ))
    return jobs


class HimalayasSource(Source):
    name = "himalayas"
    now = staticmethod(time.time)

    def fetch_jobs(self) -> list[Job]:
        country = getattr(self.config, "country", "BR")
        max_pages = getattr(self.config, "max_pages", 2)
        jobs: list[Job] = []
        for query in getattr(self.config, "queries", []):
            for page in range(1, max_pages + 1):
                data = self.http.get(SEARCH_URL, params={"q": query, "country": country, "page": page}).json()
                if not data.get("jobs"):
                    break
                jobs += parse_search(data, country, self.now())
        return jobs
