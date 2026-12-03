"""Fontes adicionadas na Fase 1: Workable, Recruitee, Himalayas e Jooble. Sem internet: fixtures reais cortadas."""

import json
from pathlib import Path

import httpx
import pytest

from jobbot.profile import SourceSettings
from jobbot.sources import SOURCES
from jobbot.sources.base import PoliteClient, SourceError

FIX = Path(__file__).parent / "fixtures" / "sources"
NOW = 1796000000  # 2026-11-29, entre a publicação e a expiração das vagas da fixture do Himalayas


def _json(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def _http(handler, robots=None):
    def route(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=robots) if robots else httpx.Response(404)
        return handler(request)

    return PoliteClient(min_delay=0, max_delay=0, transport=httpx.MockTransport(route), sleep=lambda _: None)


def _source(name, handler, **config):
    return SOURCES[name](SourceSettings(enabled=True, **config), _http(handler))


# ---------- Workable ----------

def test_workable_maps_widget_jobs():
    from jobbot.sources.workable import parse_widget

    job = parse_widget(_json("workable_widget.json"), "huggingface")[0]
    assert job.title == "Open-Source Machine Learning Engineer - EMEA Remote"
    assert job.company == "Hugging Face"
    assert job.location == "Paris, Île-de-France, France"
    assert job.modality == "remote"
    assert job.url == "https://apply.workable.com/huggingface/j/81B46579FE/"
    assert job.posted_at == "2026-05-29"
    assert (job.source, job.apply_path) == ("workable", "manual")


def test_workable_hidden_city_keeps_only_the_country():
    from jobbot.sources.workable import parse_widget

    assert parse_widget(_json("workable_widget.json"), "huggingface")[2].location == "France"


def test_workable_enrich_reads_the_job_detail():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, json=_json("workable_job.json"))

    description = _source("workable", handler, accounts=["huggingface"]).enrich(
        "https://apply.workable.com/huggingface/j/81B46579FE/")
    assert calls == ["/api/v2/accounts/huggingface/jobs/81B46579FE"]
    assert "Hugging Face" in description and "<p>" not in description


def test_workable_fetches_every_account_and_survives_a_broken_one():
    def handler(request):
        if "quebrada" in request.url.path:
            return httpx.Response(404)
        return httpx.Response(200, json=_json("workable_widget.json"))

    source = _source("workable", handler, accounts=["quebrada", "huggingface"])
    assert len(source.fetch_jobs()) == 3
    assert any("quebrada" in w for w in source.warnings)


# ---------- Recruitee ----------

def test_recruitee_maps_offer_fields():
    from jobbot.sources.recruitee import parse_offers

    job = parse_offers(_json("recruitee_offers.json"))[0]
    assert job.title == "Senior Engineering Manager - Infra Platform Group"
    assert job.company == "Channable"
    assert job.location == "Utrecht, Utrecht, Netherlands"
    assert job.modality == "hybrid"
    assert job.url == "https://jobs.channable.com/o/senior-engineering-manager-infra-platform-group"
    assert job.posted_at == "2026-11-25T13:20:12+00:00"
    assert (job.source, job.apply_path) == ("recruitee", "manual")


def test_recruitee_description_joins_description_and_requirements_as_text():
    from jobbot.sources.recruitee import parse_offers

    description = parse_offers(_json("recruitee_offers.json"))[0].description
    assert "Channable" in description and "What do we offer?" in description and "<" not in description


def test_recruitee_calls_the_company_careers_api():
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, json=_json("recruitee_offers.json"))

    jobs = _source("recruitee", handler, companies=["channable"]).fetch_jobs()
    assert calls == ["https://channable.recruitee.com/api/offers/"]
    assert len(jobs) == 3


# ---------- Himalayas ----------

def _himalayas(handler, **config):
    source = _source("himalayas", handler, **{"queries": ["software engineer"], "country": "BR", **config})
    source.now = lambda: NOW
    return source


def test_himalayas_searches_by_country_and_maps_jobs():
    calls = []

    def handler(request):
        calls.append(dict(request.url.params))
        return httpx.Response(200, json=_json("himalayas_search.json"))

    jobs = _himalayas(handler, max_pages=1).fetch_jobs()
    assert calls == [{"q": "software engineer", "country": "BR", "page": "1"}]
    gran = next(job for job in jobs if job.company == "GRAN")
    assert gran.title == "Software Engineer I - GenAI (CLT) | Remoto"
    assert gran.location == "Remote - Brazil"
    assert gran.modality == "remote"
    assert gran.url.startswith("https://himalayas.app/companies/gran/jobs/")
    assert (gran.source, gran.apply_path) == ("himalayas", "manual")


def test_himalayas_credits_the_source_in_the_description():
    jobs = _himalayas(lambda request: httpx.Response(200, json=_json("himalayas_search.json")), max_pages=1).fetch_jobs()
    assert all(job.description.startswith("Fonte: Himalayas (https://himalayas.app)") for job in jobs)


def test_himalayas_worldwide_and_long_country_lists():
    jobs = _himalayas(lambda request: httpx.Response(200, json=_json("himalayas_search.json")), max_pages=1).fetch_jobs()
    by_company = {job.company: job for job in jobs}
    assert by_company["Canonical"].location == "Remote - Worldwide"
    # A lista do Sezzle tem 45 países: o país buscado vem primeiro e o resto vira contagem.
    assert by_company["Sezzle"].location.startswith("Remote - Brazil, ")
    assert by_company["Sezzle"].location.endswith("e mais 40 países")


def test_himalayas_drops_expired_jobs():
    data = _json("himalayas_search.json")
    data["jobs"][0]["expiryDate"] = NOW - 1
    jobs = _himalayas(lambda request: httpx.Response(200, json=data), max_pages=1).fetch_jobs()
    assert "Canonical" not in {job.company for job in jobs}


def test_himalayas_stops_paging_when_results_end():
    calls = []

    def handler(request):
        calls.append(request.url.params["page"])
        data = _json("himalayas_search.json")
        if request.url.params["page"] == "2":
            data["jobs"] = []
        return httpx.Response(200, json=data)

    _himalayas(handler, max_pages=5).fetch_jobs()
    assert calls == ["1", "2"]


# ---------- Jooble ----------

def _jooble(handler, monkeypatch, key="chave-secreta-123", **config):
    if key:
        monkeypatch.setenv("JOOBLE_API_KEY", key)
    else:
        monkeypatch.delenv("JOOBLE_API_KEY", raising=False)
    return _source("jooble", handler, **{"queries": [{"keywords": "estágio desenvolvedor", "location": "Uberlândia"}],
                                         **config})


def test_jooble_posts_each_query_and_maps_jobs(monkeypatch):
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(200, json=_json("jooble_search.json"))

    jobs = _jooble(handler, monkeypatch).fetch_jobs()
    assert calls == [("POST", "/api/chave-secreta-123", {"keywords": "estágio desenvolvedor", "location": "Uberlândia"})]
    job = jobs[0]
    assert job.title == "Estagiário de Desenvolvimento de Software"
    assert job.company == "Empresa Exemplo"
    assert job.location == "Uberlândia, MG"
    assert job.description.startswith("Fonte: Jooble")
    assert (job.source, job.apply_path) == ("jooble", "manual")


def test_jooble_without_key_explains_how_to_configure(monkeypatch):
    with pytest.raises(SourceError, match="JOOBLE_API_KEY"):
        _jooble(lambda request: httpx.Response(200, json={}), monkeypatch, key=None).fetch_jobs()


def test_jooble_errors_never_show_the_api_key(monkeypatch):
    source = _jooble(lambda request: httpx.Response(403), monkeypatch)
    with pytest.raises(SourceError) as error:
        source.fetch_jobs()
    assert "chave-secreta-123" not in str(error.value)
    assert all("chave-secreta-123" not in w for w in source.warnings)


def test_jooble_respects_robots_without_leaking_the_key(monkeypatch):
    monkeypatch.setenv("JOOBLE_API_KEY", "chave-secreta-123")
    http = _http(lambda request: httpx.Response(200, json={}), robots="User-agent: *\nDisallow: /api/\n")
    source = SOURCES["jooble"](SourceSettings(enabled=True, queries=[{"keywords": "dev", "location": "Brasil"}]), http)
    with pytest.raises(SourceError) as error:
        source.fetch_jobs()
    assert "robots.txt" in str(error.value) and "chave-secreta-123" not in str(error.value)


def test_jooble_403_explains_that_each_country_has_its_own_key(monkeypatch):
    source = _jooble(lambda request: httpx.Response(403), monkeypatch, host="br.jooble.org")
    with pytest.raises(SourceError) as error:
        source.fetch_jobs()
    assert "https://br.jooble.org/api/about" in str(error.value)
    assert "chave-secreta-123" not in str(error.value)
