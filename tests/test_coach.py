"""Coach semanal (jobbot coach): números da semana, prioridades e uma recomendação que sai dos números."""

from datetime import date, timedelta

import pytest
import yaml

from jobbot import db, pipeline
from jobbot.cli import main
from jobbot.coach import (WeekData, collect, discard_kind, hours_split, recommendation, render, report_path,
                          trainee_note)
from jobbot.models import Job
from jobbot.notify.report import Funnel
from jobbot.profile import Profile, Settings
from jobbot.sources.base import PoliteClient

TODAY = date.today()


def _profile(**over):
    data = dict(personal=dict(name="Maria Souza", email="maria@real.com", city="Uberlândia"),
                objective="Vaga em dados", area="tecnologia", seniority=["estagio", "junior"],
                education=[dict(course="Ciência da Computação", institution="UFU", status="cursando",
                                expected_graduation="2027-12")],
                documents=dict(resume="documents/cv.pdf"), weekly_hours=6)
    data.update(over)
    return Profile.model_validate(data)


def _job(n, company="Acme"):
    return Job(title=f"Estágio Dev {n}", company=company, location="Remoto", modality="remote",
               description="Python", url=f"https://a.io/{n}", source="lever")


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "jobbot.db")
    yield connection
    connection.close()


def _scored(conn, n, score, status=None, company="Acme"):
    job_id, _ = db.upsert_job(conn, _job(n, company))
    db.set_score(conn, job_id, score, "ok", status or ("scored" if score >= 70 else "low_score"), "{}")
    return job_id


# Coleta

def test_top_jobs_are_the_best_open_ones_from_the_last_30_days(conn):
    best = _scored(conn, 1, 80)
    applied = _scored(conn, 2, 90)
    db.create_application(conn, applied, "dry-run")
    old = _scored(conn, 3, 85)
    conn.execute("UPDATE jobs SET first_seen_at = ? WHERE id = ?", ((TODAY - timedelta(days=40)).isoformat(), old))
    low = _scored(conn, 4, 30)
    for n in range(5, 10):
        _scored(conn, n, 20)
    data = collect(conn, Settings(), TODAY)
    ids = [row["id"] for row in data.top_jobs]
    assert ids[:2] == [best, low] and len(ids) == 5 and applied not in ids and old not in ids
    assert data.above_min == 1


def test_discard_reasons_are_grouped_by_kind(conn):
    reasons = ["fora das suas cidades: Recife", "fora das suas cidades: Manaus", "exige 3 anos de experiência",
               "exige 5 anos de experiência", "palavra negativa no título: vendas"]
    for n, reason in enumerate(reasons, 1):
        job_id, _ = db.upsert_job(conn, _job(n))
        db.set_job_status(conn, job_id, "discarded", reason)
    data = collect(conn, Settings(), TODAY)
    assert data.new_jobs == 5 and data.discarded == 5
    assert data.discard_reasons[:2] == [("fora das suas cidades", 2), ("exige N anos de experiência", 2)]


def test_relocation_reason_groups_without_the_city():
    assert discard_kind("mudança só a partir de 2027-12: São Paulo, SP") == "mudança só a partir de 2027-12"


def test_report_lists_the_done_criteria_and_uses_decimal_comma(conn, tmp_path):
    db.replace_suggestions(conn, [("project", "Pipeline AWS", ["AWS"], {"done": ["Deploy na AWS", "README"]})])
    text = render(collect(conn, Settings(), TODAY), Settings(), _profile(), None, tmp_path)
    assert "  - Deploy na AWS" in text and "['" not in text
    assert "3,5 h" in text


def test_task_is_the_item_in_progress_or_the_first_suggestion(conn):
    first, second = db.replace_suggestions(conn, [("project", "Pipeline AWS", ["AWS"], {}),
                                                  ("course", "Curso SQL", ["SQL"], {})])
    assert collect(conn, Settings(), TODAY).task["id"] == first
    db.set_improvement_status(conn, second, "doing")
    assert collect(conn, Settings(), TODAY).task["id"] == second


def test_contacts_without_messages_and_jobs_without_contacts(conn):
    job_id = _scored(conn, 1, 80, company="Empresa X")
    _scored(conn, 2, 85, company="Empresa Y")
    db.add_contact(conn, "Joana Lima", company="Empresa Y", relation="recruiter")
    contacted, _ = db.add_contact(conn, "Ana Reis", company="Empresa Z")
    db.add_outreach_message(conn, contacted, "linkedin")
    opted_out, _ = db.add_contact(conn, "Rui Melo", company="Empresa W")
    db.set_contact_optout(conn, opted_out)
    data = collect(conn, Settings(), TODAY)
    assert [c["company"] for c in data.fresh_contacts] == ["Empresa Y"]
    assert [row["id"] for row in data.uncontacted_jobs] == [job_id]


# Recomendação, horas e trainee

def test_without_jobs_above_the_minimum_the_bottleneck_is_fit():
    # O descarte mais comum costuma ser ruído (vagas sênior dos quadros grandes): a recomendação aponta o plano.
    task = {"id": 1, "title": "Pipeline Kafka na AWS", "status": "suggested", "detail_json": "{}"}
    data = WeekData(today=TODAY, discarded=10, discard_reasons=[("senioridade fora do perfil", 6)], task=task)
    text = recommendation(data, Settings())
    assert "score mínimo" in text and "Pipeline Kafka na AWS" in text and "senioridade" not in text


def test_with_good_jobs_and_outreach_left_use_them():
    data = WeekData(today=TODAY, above_min=3, outreach_usage=1)
    text = recommendation(data, Settings())
    assert "3 vaga(s)" in text and "4 abordagens" in text


def test_many_submissions_without_answers_point_to_the_resume():
    data = WeekData(today=TODAY, above_min=3, funnel=Funnel(submitted=12, answered=0))
    assert "currículo" in recommendation(data, Settings())


def test_hours_add_up_and_go_to_the_plan_when_nothing_fits():
    split = hours_split(6, applications_first=False)
    assert sum(hours for _, hours in split) == 6 and split[0][0].startswith("Plano")
    assert hours_split(6, applications_first=True)[0][0].startswith("Candidaturas")
    assert hours_split(None, applications_first=True) == []


def test_trainee_calendar_counts_down_to_the_season():
    note = trainee_note(_profile(), [8, 9, 10], date(2026, 12, 3))
    assert "2028" in note and "agosto de 2027" in note and "8 meses" in note


def test_trainee_calendar_during_the_season():
    assert "agora" in trainee_note(_profile(), [8, 9, 10], date(2027, 9, 1)).lower()


def test_no_trainee_note_without_graduation_date():
    profile = _profile(education=[dict(course="CC", institution="UFU", status="cursando")])
    assert trainee_note(profile, [8, 9, 10], date(2026, 12, 3)) is None


# Relatório e CLI

def test_report_has_recommendation_first_and_no_contact_names(conn, tmp_path):
    _scored(conn, 1, 80, company="Empresa Y")
    db.add_contact(conn, "Joana Lima", company="Empresa Y", relation="recruiter")
    data = collect(conn, Settings(), TODAY)
    text = render(data, Settings(), _profile(), None, tmp_path)
    assert text.index("## Recomendação") < text.index("## Vagas")
    assert "Joana" not in text and "#1" in text and "Estágio Dev 1" in text
    assert "jobbot cv audit" in text  # sem dica do currículo nesta execução


def _set(project, **values):
    path = project / "config" / "settings.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data.update(values)
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")


def test_cli_writes_the_weekly_report(project, capsys):
    assert main(["coach"]) == 0
    path = report_path(project, TODAY)
    assert path.exists() and "Recomendação" in capsys.readouterr().out


def test_coach_settings_validate_the_weekday():
    with pytest.raises(ValueError):
        Settings.model_validate({"coach": {"weekly_day": 7}})


@pytest.fixture
def offline(monkeypatch):
    import httpx
    monkeypatch.setattr(pipeline, "build_enabled_sources", lambda settings, companies=None: [])
    monkeypatch.setattr(pipeline, "build_llm", lambda settings: None)
    transport = httpx.MockTransport(lambda request: httpx.Response(404))
    monkeypatch.setattr(pipeline, "build_http", lambda settings: PoliteClient(0, 0, transport=transport,
                                                                             sleep=lambda _: None))


def test_run_daily_sends_the_coach_on_the_chosen_day(project, offline, monkeypatch):
    sent = []
    monkeypatch.setattr("jobbot.cli.notify", lambda settings, env, subject, text: sent.append(subject) or [])
    _set(project, coach={"weekly_day": TODAY.weekday()})
    assert main(["run-daily"]) == 0
    assert report_path(project, TODAY).exists() and any("semana" in subject for subject in sent)


def test_run_daily_skips_the_coach_on_other_days(project, offline, monkeypatch):
    monkeypatch.setattr("jobbot.cli.notify", lambda settings, env, subject, text: [])
    _set(project, coach={"weekly_day": (TODAY.weekday() + 1) % 7})
    assert main(["run-daily"]) == 0
    assert not report_path(project, TODAY).exists()
