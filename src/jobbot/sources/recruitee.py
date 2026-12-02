"""Recruitee: API pública da página de vagas de cada empresa (<empresa>.recruitee.com/api/offers/).

A candidatura fica para o usuário: o preenchimento automático só foi testado com Greenhouse e Lever.
"""

from __future__ import annotations

from datetime import datetime, timezone

import httpx

from jobbot.models import Job, detect_modality
from jobbot.sources.base import Source, html_to_text

OFFERS_URL = "https://{}.recruitee.com/api/offers/"


def _modality(item: dict, location: str):
    if item.get("remote"):
        return "remote"
    if item.get("hybrid"):
        return "hybrid"
    if item.get("on_site"):
        return "onsite"
    return detect_modality(f"{item['title']} {location}")


def _published(stamp: str | None) -> str | None:
    # "2026-11-25 13:20:12 UTC"
    if not stamp:
        return None
    try:
        return datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc).isoformat()
    except ValueError:
        return stamp


def parse_offers(data: dict) -> list[Job]:
    jobs = []
    for item in data.get("offers") or []:
        location = item.get("location") or ""
        description = "\n\n".join(html_to_text(item.get(key) or "") for key in ("description", "requirements"))
        jobs.append(Job(
            title=item["title"],
            company=item.get("company_name") or "",
            location=location,
            modality=_modality(item, location),
            description=description.strip(),
            url=item["careers_url"],
            posted_at=_published(item.get("published_at")),
            source="recruitee",
            apply_path="manual",
        ))
    return jobs


class RecruiteeSource(Source):
    name = "recruitee"

    def fetch_jobs(self) -> list[Job]:
        jobs: list[Job] = []
        for company in self.config.companies:
            try:
                jobs += parse_offers(self.http.get(OFFERS_URL.format(company)).json())
            except httpx.HTTPStatusError as exc:
                self.warnings.append(f"recruitee: empresa {company} respondeu HTTP {exc.response.status_code}")
        return jobs
