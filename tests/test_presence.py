"""Presença online: rascunhos de LinkedIn conferidos contra os fatos e checklists de LinkedIn e GitHub."""

from datetime import date

import httpx

from jobbot import pipeline
from jobbot.cli import main
from jobbot.presence import (Draft, PostIdea, PresenceDrafts, build_drafts, fetch_github, github_checklist,
                             github_user, linkedin_checklist, render)
from jobbot.profile import Profile
from jobbot.sources.base import PoliteClient

TODAY = date(2026, 12, 2)
FACTS = ("Bacharelado em Ciência da Computação, UFU, previsão de formatura em dezembro de 2027. "
         "Estágio no Laboratório X desde novembro de 2025: pipelines com Apache Kafka e Python. "
         "Monitoria de Programação Funcional.")


def _profile(**over):
    data = dict(
        personal=dict(name="Maria Souza", email="maria@real.com", city="Uberlândia",
                      linkedin="https://linkedin.com/in/maria", github="https://github.com/maria",
                      portfolio="https://maria.github.io"),
        objective="Vaga em dados", area="tecnologia", target_roles=["Engenharia de Dados"],
        seniority=["estagio"], stack=["Python", "Apache Kafka", "SQL"],
        languages=["Português (nativo)", "Inglês (fluente)"],
        education=[dict(course="Ciência da Computação", institution="UFU", status="cursando",
                        expected_graduation="2027-12")],
        documents=dict(resume="documents/cv.pdf"),
    )
    data.update(over)
    return Profile.model_validate(data)


GOOD = PresenceDrafts(
    headlines=[Draft(language="pt", text="Ciência da Computação na UFU | Apache Kafka e Python",
                     evidence=["pipelines com Apache Kafka e Python"])],
    about=[Draft(language="pt", text="Estudo Ciência da Computação na UFU e faço pipelines com Apache Kafka e Python.",
                 evidence=["Estágio no Laboratório X desde novembro de 2025"])],
    posts=[PostIdea(title="O que aprendi com Apache Kafka", outline="Pipelines com Apache Kafka e Python no estágio.",
                    evidence=["pipelines com Apache Kafka e Python"])],
)


class FakeLLM:
    def __init__(self, *results):
        self.results = list(results)
        self.prompts = []

    def ask(self, prompt, schema, model, system=None):
        self.prompts.append(prompt)
        return self.results[min(len(self.prompts), len(self.results)) - 1]


def _with(**over):
    return GOOD.model_copy(update=over)


# Rascunhos

def test_verified_drafts_are_kept():
    result = build_drafts(FACTS, _profile(), FakeLLM(GOOD), "sonnet")
    assert (len(result.headlines), len(result.about), len(result.posts), result.dropped) == (1, 1, 1, [])


def test_draft_with_invented_term_is_dropped():
    bad = _with(headlines=[Draft(language="pt", text="Engenheira de Kubernetes", evidence=["Monitoria de Programação Funcional"])])
    result = build_drafts(FACTS, _profile(), FakeLLM(bad), "sonnet")
    assert result.headlines == [] and "Kubernetes" in result.dropped[0][2]


def test_headline_over_the_linkedin_limit_is_dropped():
    long = _with(headlines=[Draft(language="pt", text="Apache Kafka e Python | " * 12,
                                 evidence=["pipelines com Apache Kafka e Python"])])
    result = build_drafts(FACTS, _profile(), FakeLLM(long), "sonnet")
    assert result.headlines == [] and "220" in result.dropped[0][2]


def test_evidence_must_be_literal():
    bad = _with(about=[Draft(language="pt", text="Faço pipelines com Python.", evidence=["Liderei o time de dados"])])
    result = build_drafts(FACTS, _profile(), FakeLLM(bad), "sonnet")
    assert result.about == [] and "Liderei" in result.dropped[0][2]


def test_post_idea_with_invented_number_is_dropped():
    bad = _with(posts=[PostIdea(title="Kafka", outline="Pipeline com 300 usuários.", evidence=["Apache Kafka e Python"])])
    result = build_drafts(FACTS, _profile(), FakeLLM(bad), "sonnet")
    assert result.posts == [] and "300" in result.dropped[0][2]


def test_retry_explains_what_was_dropped_and_keeps_the_better_answer():
    bad = _with(headlines=[Draft(language="pt", text="Engenheira de Kubernetes", evidence=["Monitoria de Programação Funcional"])])
    llm = FakeLLM(bad, GOOD)
    result = build_drafts(FACTS, _profile(), llm, "sonnet")
    assert len(llm.prompts) == 2 and "Kubernetes" in llm.prompts[1]
    assert len(result.headlines) == 1 and result.dropped == []


def test_prompt_uses_profile_area_and_roles_and_facts():
    llm = FakeLLM(GOOD)
    build_drafts(FACTS, _profile(area="dados", target_roles=["Analista de Dados"]), llm, "sonnet")
    assert "dados" in llm.prompts[0] and "Analista de Dados" in llm.prompts[0] and "<fatos>" in llm.prompts[0]


# GitHub

def test_github_user_from_profile_url():
    assert github_user("https://github.com/maria") == "maria"
    assert github_user("github.com/maria/") == "maria"
    assert github_user("") == ""


REPOS = [
    {"name": "series", "description": "Previsão de séries", "fork": False, "topics": ["python"],
     "pushed_at": "2026-11-20T10:00:00Z", "html_url": "https://github.com/maria/series", "language": "Python"},
    {"name": "api", "description": None, "fork": False, "topics": [], "pushed_at": "2026-10-01T10:00:00Z",
     "html_url": "https://github.com/maria/api", "language": "C#"},
    {"name": "curso-x", "description": "fork", "fork": True, "topics": [], "pushed_at": "2025-01-01T10:00:00Z",
     "html_url": "https://github.com/maria/curso-x", "language": None},
]


def _github(readmes=("series",), account=None, status=None):
    calls = []

    def route(request):
        calls.append(request.url.path)
        path = request.url.path
        if path == "/robots.txt":
            return httpx.Response(404)
        if status:
            return httpx.Response(status)
        if path == "/users/maria":
            return httpx.Response(200, json=account or {"login": "maria", "bio": None, "blog": "", "public_repos": 3})
        if path == "/users/maria/repos":
            return httpx.Response(200, json=REPOS)
        name = path.split("/")[3] if path.startswith("/repos/maria/") else ""
        if path.endswith("/readme") and name in readmes:
            return httpx.Response(200, json={"name": "README.md"})
        return httpx.Response(404, json={"message": "Not Found"})

    return PoliteClient(0, 0, transport=httpx.MockTransport(route), sleep=lambda _: None), calls


def _items(snapshot, profile=None):
    return {item.code: item for item in github_checklist(snapshot, profile or _profile(), TODAY)}


def test_fetch_github_reads_account_repos_and_readmes():
    http, calls = _github()
    snapshot = fetch_github(http, "maria")
    assert snapshot.error == "" and [r["name"] for r in snapshot.repos] == ["series", "api", "curso-x"]
    assert snapshot.readmes == {"series": True, "api": False} and snapshot.profile_readme is False
    assert "/repos/maria/curso-x/readme" not in calls  # fork não conta


def test_github_checklist_points_what_is_missing():
    items = _items(fetch_github(_github()[0], "maria"))
    assert items["bio"].ok is False and items["website"].ok is False
    assert "maria.github.io" in items["website"].text
    assert items["profile_readme"].ok is False and "maria/maria" in items["profile_readme"].text
    assert items["descriptions"].ok is False and "api" in items["descriptions"].detail
    assert items["readmes"].ok is False and "api" in items["readmes"].detail
    assert items["activity"].ok is True
    assert items["pin"].ok is None  # o GitHub não mostra os fixados sem login: confira você


def test_github_checklist_all_good():
    account = {"login": "maria", "bio": "Dados e backend", "blog": "https://maria.github.io", "public_repos": 2}
    http, _ = _github(readmes=("series", "api", "maria"), account=account)
    items = _items(fetch_github(http, "maria"))
    assert items["bio"].ok and items["website"].ok and items["profile_readme"].ok and items["readmes"].ok


def test_github_without_recent_activity():
    snapshot = fetch_github(_github()[0], "maria")
    items = {i.code: i for i in github_checklist(snapshot, _profile(), date(2027, 6, 1))}
    assert items["activity"].ok is False and "dias" in items["activity"].text


def test_github_blocked_is_reported_not_raised():
    snapshot = fetch_github(_github(status=403)[0], "maria")
    assert "403" in snapshot.error
    assert github_checklist(snapshot, _profile(), TODAY) == []


# LinkedIn e relatório

def test_linkedin_checklist_uses_the_profile():
    items = {i.code: i for i in linkedin_checklist(_profile())}
    assert items["custom_url"].ok is True
    assert "2027" in items["education"].text
    assert "Python" in items["skills"].text
    assert "Inglês (fluente)" in items["languages"].text


def test_render_has_drafts_checklists_and_lengths():
    result = build_drafts(FACTS, _profile(), FakeLLM(GOOD), "sonnet")
    snapshot = fetch_github(_github()[0], "maria")
    text = render(result, snapshot, _profile(), TODAY)
    assert "# Presença online" in text and "## Headline" in text and "## Sobre" in text
    assert "(52/220)" in text  # tamanho do headline contra o limite
    assert "## Ideias de post" in text and "## LinkedIn" in text and "## GitHub" in text
    assert "nada é publicado" in text.lower()


def test_render_without_drafts_and_github():
    text = render(None, None, _profile(), TODAY)
    assert "jobbot presence" in text and "## LinkedIn" in text


def test_presence_command(project, monkeypatch, capsys):
    llm = FakeLLM(GOOD)
    http, calls = _github()
    monkeypatch.setattr(pipeline, "build_llm", lambda settings: llm)
    monkeypatch.setattr(pipeline, "build_http", lambda settings: http)
    assert main(["presence", "--no-github"]) == 0
    assert calls == [] and llm.prompts  # o Claude foi chamado e o GitHub não
    report = project / "reports" / "presenca-online.md"
    assert report.exists() and str(report) in capsys.readouterr().out


def test_presence_without_drafts_does_not_call_claude(project, monkeypatch):
    llm = FakeLLM(GOOD)
    monkeypatch.setattr(pipeline, "build_llm", lambda settings: llm)
    assert main(["presence", "--no-drafts", "--no-github"]) == 0
    assert llm.prompts == []


def test_prompt_asks_for_first_person_without_the_resume_weak_spots():
    llm = FakeLLM(GOOD)
    build_drafts(FACTS, _profile(), llm, "sonnet")
    prompt = llm.prompts[0]
    assert "primeira pessoa" in prompt and "quantidades vagas" in prompt and "nível real" in prompt


def test_render_warns_about_confidentiality_before_posting():
    result = build_drafts(FACTS, _profile(), FakeLLM(GOOD), "sonnet")
    posts = render(result, None, _profile(), TODAY).split("## Ideias de post")[1].split("## LinkedIn")[0]
    assert "supervisor" in posts


def test_intent_words_after_a_separator_are_not_names():
    ok = _with(headlines=[Draft(language="pt", text="Ciência da Computação na UFU | Procuro estágio em dados | Apache Kafka",
                                evidence=["pipelines com Apache Kafka e Python"])])
    result = build_drafts(FACTS, _profile(), FakeLLM(ok), "sonnet")
    assert len(result.headlines) == 1 and result.dropped == []


def test_invented_name_after_a_separator_is_still_dropped():
    bad = _with(headlines=[Draft(language="pt", text="Ciência da Computação na UFU | Procuro estágio | Kubernetes",
                                 evidence=["pipelines com Apache Kafka e Python"])])
    result = build_drafts(FACTS, _profile(), FakeLLM(bad, bad), "sonnet")
    assert result.headlines == [] and "Kubernetes" in result.dropped[0][2]
