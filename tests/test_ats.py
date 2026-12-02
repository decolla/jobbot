from pathlib import Path

import httpx
import pytest

from jobbot.sources.ats import detect, detect_in_text
from jobbot.sources.base import PoliteClient, SourceError

CAREERS = Path(__file__).parent / "fixtures" / "careers"


def _http(pages: dict[str, str], robots: str = ""):
    calls = []

    def route(request):
        calls.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=robots) if robots else httpx.Response(404)
        if str(request.url) in pages:
            return httpx.Response(200, text=pages[str(request.url)])
        return httpx.Response(404)

    client = PoliteClient(min_delay=0, max_delay=0, transport=httpx.MockTransport(route), sleep=lambda _: None)
    return client, calls


@pytest.mark.parametrize("text, ats, slug", [
    ("https://job-boards.greenhouse.io/ifoodcarreiras/jobs/8967484002", "greenhouse", "ifoodcarreiras"),
    ("https://boards.greenhouse.io/xpinc", "greenhouse", "xpinc"),
    ('<script src="https://boards.greenhouse.io/embed/job_board/js?for=btgpactual"></script>', "greenhouse", "btgpactual"),
    ("https://boards-api.greenhouse.io/v1/boards/anthropic/jobs", "greenhouse", "anthropic"),
    ("https://jobs.lever.co/neon/5cae0695", "lever", "neon"),
    ("https://apply.workable.com/huggingface/j/81B46579FE/", "workable", "huggingface"),
    ("https://channable.recruitee.com/o/engineer", "recruitee", "channable"),
    ("https://jobs.ashbyhq.com/nubank", "ashby", "nubank"),
    ("https://bradesco.gupy.io/jobs/123", "gupy", "bradesco"),
    ("https://mercadolibre.eightfold.ai/careers", "eightfold", "mercadolibre"),
    ("https://acme.wd5.myworkdayjobs.com/External", "workday", "acme"),
    ("https://jobs.smartrecruiters.com/Acme1/123", "smartrecruiters", "acme1"),
])
def test_detects_ats_and_slug_from_links(text, ats, slug):
    found = detect_in_text(text)[0]
    assert (found.ats, found.slug) == (ats, slug)


@pytest.mark.parametrize("ats, supported", [("greenhouse", True), ("lever", True), ("workable", True),
                                            ("recruitee", True), ("ashby", False), ("gupy", False),
                                            ("eightfold", False), ("workday", False)])
def test_only_ats_with_a_source_are_monitored(ats, supported):
    sample = {"greenhouse": "boards.greenhouse.io/x", "lever": "jobs.lever.co/x", "workable": "apply.workable.com/x",
              "recruitee": "x.recruitee.com", "ashby": "jobs.ashbyhq.com/x", "gupy": "x.gupy.io",
              "eightfold": "x.eightfold.ai", "workday": "x.wd1.myworkdayjobs.com"}[ats]
    found = detect_in_text(sample)[0]
    assert found.supported is supported
    assert found.supported or found.note  # o que não é monitorado diz por quê


@pytest.mark.parametrize("text", ["https://boards.greenhouse.io/embed/job_board", "https://www.gupy.io/",
                                  "https://apply.workable.com/api/v1/widget", "https://app.recruitee.com/"])
def test_platform_pages_are_not_companies(text):
    assert detect_in_text(text) == []


def test_most_cited_ats_comes_first():
    text = "jobs.lever.co/acme " + "boards.greenhouse.io/acme " * 3
    assert detect_in_text(text)[0].ats == "greenhouse"


def test_url_of_the_ats_itself_needs_no_download():
    http, calls = _http({})
    found = detect("https://jobs.lever.co/neon", http)
    assert (found.ats, found.slug) == ("lever", "neon")
    assert calls == []


def test_careers_page_is_downloaded_and_scanned():
    page = (CAREERS / "ifood.html").read_text(encoding="utf-8")
    http, _ = _http({"https://carreiras.ifood.com.br/": page})
    found = detect("https://carreiras.ifood.com.br/", http)
    assert (found.ats, found.slug, found.supported) == ("greenhouse", "ifoodcarreiras", True)


def test_ashby_careers_page_is_detected_but_not_monitored():
    page = (CAREERS / "nubank.html").read_text(encoding="utf-8")
    http, _ = _http({"https://nu.com/pt/carreiras": page})
    found = detect("https://nu.com/pt/carreiras", http)
    assert (found.ats, found.slug, found.supported) == ("ashby", "nubank", False)
    assert "robots.txt" in found.note


def test_page_without_known_ats_is_an_own_portal():
    http, _ = _http({"https://jobs.exemplo.com/": "<html><body>Vagas</body></html>"})
    found = detect("https://jobs.exemplo.com/", http)
    assert (found.ats, found.supported) == ("proprio", False)
    assert "alerta" in found.note


def test_page_blocked_by_robots_is_an_error():
    http, _ = _http({"https://jobs.exemplo.com/": "<html></html>"}, robots="User-agent: *\nDisallow: /\n")
    with pytest.raises(SourceError, match="robots.txt"):
        detect("https://jobs.exemplo.com/", http)
