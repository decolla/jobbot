"""Jooble: REST API de busca (POST https://<host>/api/<chave>), com a chave grátis do .env (JOOBLE_API_KEY).

Agrega vagas de muitos sites, inclusive locais. A listagem traz só um resumo e o link da página do Jooble, que
o robots.txt deles não deixa visitar: a descrição fica no resumo e a candidatura é sempre do usuário.
A chave vale só para o domínio (país) em que foi pedida: a de jooble.org traz vagas dos EUA e recebe 403 em
br.jooble.org. Formato tirado da documentação; resposta com vagas ainda não testada contra a API real.
"""

from __future__ import annotations

import httpx

from jobbot.models import Job, detect_modality
from jobbot.profile import load_env
from jobbot.sources.base import BlockedByRobots, Source, SourceBlocked, SourceError

API_URL = "https://{}/api/{}"
ATTRIBUTION = "Fonte: Jooble"


def parse_search(data: dict) -> list[Job]:
    jobs = []
    for item in data.get("jobs") or []:
        location = item.get("location") or ""
        summary = " · ".join(part for part in (item.get("type"), item.get("salary")) if part)
        description = "\n\n".join(part for part in (ATTRIBUTION, summary, item.get("snippet") or "") if part)
        jobs.append(Job(
            title=item["title"],
            company=item.get("company") or "",
            location=location,
            modality=detect_modality(f"{item['title']} {location} {item.get('type') or ''}"),
            description=description,
            url=item["link"],
            posted_at=(item.get("updated") or "")[:10] or None,
            source="jooble",
            apply_path="manual",
        ))
    return jobs


class JoobleSource(Source):
    name = "jooble"

    def fetch_jobs(self) -> list[Job]:
        key = load_env().get("JOOBLE_API_KEY", "")
        if not key:
            raise SourceError("jooble: falta JOOBLE_API_KEY no .env (chave grátis em https://jooble.org/api/about)")
        host = getattr(self.config, "host", "br.jooble.org")
        url = API_URL.format(host, key)
        jobs: list[Job] = []
        for query in getattr(self.config, "queries", []):
            try:
                jobs += parse_search(self.http.post_json(url, dict(query)).json())
            # A chave vai na URL: nenhuma mensagem pode repetir a URL.
            except BlockedByRobots:
                raise SourceError("jooble: o robots.txt não permite acessar a API") from None
            except SourceBlocked as exc:
                hint = (f": a chave não vale para {host}. Cada país do Jooble tem a sua chave; peça a do país em "
                        f"https://{host}/api/about") if "HTTP 403" in str(exc) else ""
                raise SourceError(f"jooble: {exc}{hint}") from None
            except httpx.HTTPStatusError as exc:
                raise SourceError(f"jooble: a API respondeu HTTP {exc.response.status_code} "
                                  "(confira JOOBLE_API_KEY)") from None
            except httpx.HTTPError as exc:
                raise SourceError(f"jooble: falha de rede ({type(exc).__name__})") from None
        return jobs
