"""Workable: widget público da página de vagas de cada empresa (apply.workable.com/<conta>).

O widget lista as vagas sem a descrição; o detalhe vem do mesmo endpoint que a página da vaga usa, e só é
buscado para as vagas que passam pelas regras (enrich). A candidatura fica para o usuário: o preenchimento
automático só foi testado com Greenhouse e Lever.
"""

from __future__ import annotations

import re

import httpx

from jobbot.models import Job, detect_modality
from jobbot.sources.base import Source, html_to_text

WIDGET_URL = "https://apply.workable.com/api/v1/widget/accounts/{}"
DETAIL_URL = "https://apply.workable.com/api/v2/accounts/{}/jobs/{}"
JOB_URL = "https://apply.workable.com/{}/j/{}/"
JOB_URL_PATTERN = re.compile(r"apply\.workable\.com/([^/]+)/j/([^/]+)")


def _location(item: dict) -> str:
    places = item.get("locations") or [{"city": item.get("city"), "region": item.get("state"),
                                         "country": item.get("country")}]
    place = places[0]
    if place.get("hidden"):
        return place.get("country") or ""
    return ", ".join(part for part in (place.get("city"), place.get("region"), place.get("country")) if part)


def parse_widget(data: dict, account: str) -> list[Job]:
    company = data.get("name") or account
    jobs = []
    for item in data.get("jobs") or []:
        location = _location(item)
        remote = str(item.get("telecommuting")).lower() == "true"
        jobs.append(Job(
            title=item["title"],
            company=company,
            location=location,
            modality="remote" if remote else detect_modality(f"{item['title']} {location}"),
            url=JOB_URL.format(account, item["shortcode"]),
            posted_at=item.get("published_on") or item.get("created_at"),
            source="workable",
            apply_path="manual",
        ))
    return jobs


class WorkableSource(Source):
    name = "workable"

    def fetch_jobs(self) -> list[Job]:
        jobs: list[Job] = []
        for account in self.config.accounts:
            try:
                jobs += parse_widget(self.http.get(WIDGET_URL.format(account)).json(), account)
            except httpx.HTTPStatusError as exc:
                self.warnings.append(f"workable: conta {account} respondeu HTTP {exc.response.status_code}")
        return jobs

    def enrich(self, url: str) -> str | None:
        match = JOB_URL_PATTERN.search(url)
        if not match:
            return None
        data = self.http.get(DETAIL_URL.format(*match.groups())).json()
        parts = [html_to_text(data.get(key) or "") for key in ("description", "requirements", "benefits")]
        return "\n\n".join(part for part in parts if part) or None
