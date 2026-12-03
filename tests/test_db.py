import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from jobbot import db
from jobbot.models import Job


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "jobbot.db")
    yield connection
    connection.close()


def _job(**over):
    base = dict(title="Estágio Dev", company="Acme", location="SP", url="https://a.io/1", source="lever", description="Python")
    return Job(**{**base, **over})


def test_new_job_is_inserted_as_new(conn):
    job_id, created = db.upsert_job(conn, _job())
    assert created is True
    assert db.get_job(conn, job_id)["status"] == "new"


def test_same_job_from_another_source_is_not_duplicated(conn):
    first, _ = db.upsert_job(conn, _job())
    second, created = db.upsert_job(conn, _job(url="https://b.io/2", source="gupy"))
    assert (second, created) == (first, False)
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1


def test_same_url_with_different_text_is_not_duplicated(conn):
    first, _ = db.upsert_job(conn, _job())
    second, created = db.upsert_job(conn, _job(title="Estágio Desenvolvimento"))
    assert (second, created) == (first, False)


def test_seeing_a_job_again_keeps_its_score(conn):
    job_id, _ = db.upsert_job(conn, _job())
    db.set_score(conn, job_id, 88, "bom", "scored")
    db.upsert_job(conn, _job())
    row = db.get_job(conn, job_id)
    assert (row["score"], row["status"]) == (88, "scored")


def test_database_rejects_second_application_for_same_job(conn):
    job_id, _ = db.upsert_job(conn, _job())
    db.create_application(conn, job_id, "dry-run")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO applications (job_id, status, mode) VALUES (?, 'draft', 'auto')", (job_id,))


def test_create_application_returns_existing_row(conn):
    job_id, _ = db.upsert_job(conn, _job())
    assert db.create_application(conn, job_id, "dry-run") == db.create_application(conn, job_id, "auto")


def test_claim_for_submission_succeeds_only_once(conn):
    job_id, _ = db.upsert_job(conn, _job())
    app_id = db.create_application(conn, job_id, "auto")
    assert db.claim_for_submission(conn, app_id) is True
    assert db.claim_for_submission(conn, app_id) is False


def test_claim_is_refused_after_submitted(conn):
    job_id, _ = db.upsert_job(conn, _job())
    app_id = db.create_application(conn, job_id, "auto")
    db.claim_for_submission(conn, app_id)
    db.mark_submitted(conn, app_id)
    assert db.claim_for_submission(conn, app_id) is False


def test_mark_submitted_records_applied_stage(conn):
    job_id, _ = db.upsert_job(conn, _job())
    app_id = db.create_application(conn, job_id, "auto")
    db.claim_for_submission(conn, app_id)
    db.mark_submitted(conn, app_id)
    assert [s["stage"] for s in db.get_stages(conn, app_id)] == ["applied"]
    assert db.get_application(conn, app_id)["status"] == "submitted"


def test_uncertain_submission_cannot_be_claimed_again(conn):
    job_id, _ = db.upsert_job(conn, _job())
    app_id = db.create_application(conn, job_id, "auto")
    db.claim_for_submission(conn, app_id)
    db.set_application_status(conn, app_id, "submit_uncertain", reason="sem confirmação")
    assert db.claim_for_submission(conn, app_id) is False


def test_submissions_today_counts_only_today(conn):
    now = datetime(2026, 11, 5, 15, 0, tzinfo=timezone.utc)
    for n, when in enumerate([now, now - timedelta(days=1)]):
        job_id, _ = db.upsert_job(conn, _job(title=f"Vaga {n}", url=f"https://a.io/{n}"))
        app_id = db.create_application(conn, job_id, "auto")
        db.claim_for_submission(conn, app_id)
        db.mark_submitted(conn, app_id, when=when)
    assert db.submissions_on(conn, now.date()) == 1


def test_submissions_today_count_attempts_that_may_have_gone_out(conn):
    # Envio incerto pode ter chegado: conta no limite do dia, para o modo auto não passar dele.
    job_id, _ = db.upsert_job(conn, _job())
    app_id = db.create_application(conn, job_id, "auto")
    db.claim_for_submission(conn, app_id)
    db.log_event(conn, "application_submit_attempt", application_id=app_id, job_id=job_id)
    db.set_application_status(conn, app_id, "submit_uncertain")
    assert db.submissions_on(conn, datetime.now().date()) == 1
    db.mark_submitted(conn, app_id)
    assert db.submissions_on(conn, datetime.now().date()) == 1


def test_event_payload_round_trips_and_is_auditable(conn):
    db.log_event(conn, "application_submitted", application_id=None, payload={"email": "a@b.c"})
    event = db.get_events(conn, "application_submitted")[0]
    assert event["payload"] == {"email": "a@b.c"}


def test_message_is_seen_only_once(conn):
    assert db.mark_message_seen(conn, "<id-1@x>") is True
    assert db.mark_message_seen(conn, "<id-1@x>") is False


def test_action_item_is_not_duplicated_for_same_stage_kind(conn):
    job_id, _ = db.upsert_job(conn, _job())
    app_id = db.create_application(conn, job_id, "auto")
    first = db.add_action_item(conn, app_id, "test", "Teste técnico", link="https://t.io", due_date="2026-11-10")
    second = db.add_action_item(conn, app_id, "test", "Teste técnico", link="https://t.io", due_date="2026-11-10")
    assert first == second
    assert len(db.open_action_items(conn)) == 1


def test_transaction_commits_on_success(conn):
    with db.transaction(conn):
        db.upsert_job(conn, _job())
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1


def test_transaction_rolls_back_on_error(conn):
    with pytest.raises(RuntimeError):
        with db.transaction(conn):
            db.upsert_job(conn, _job())
            raise RuntimeError("falhou")
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0


def test_connect_is_idempotent(tmp_path):
    path = tmp_path / "x.db"
    db.connect(path).close()
    connection = db.connect(path)
    assert connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
    connection.close()


# Formato do banco antes das colunas evaluation_json e completed_at, sem versão de schema.
OLD_SCHEMA = """
CREATE TABLE jobs (id INTEGER PRIMARY KEY, hash TEXT NOT NULL UNIQUE, url TEXT NOT NULL, title TEXT NOT NULL,
    company TEXT NOT NULL, location TEXT NOT NULL DEFAULT '', modality TEXT NOT NULL DEFAULT 'unknown',
    description TEXT NOT NULL DEFAULT '', posted_at TEXT, source TEXT NOT NULL, apply_path TEXT NOT NULL DEFAULT 'form',
    status TEXT NOT NULL DEFAULT 'new', score INTEGER, score_reason TEXT, first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL);
CREATE TABLE applications (id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL UNIQUE REFERENCES jobs(id),
    status TEXT NOT NULL, mode TEXT NOT NULL, reason TEXT, cover_letter TEXT, plan_json TEXT, submitted_at TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE action_items (id INTEGER PRIMARY KEY, application_id INTEGER NOT NULL REFERENCES applications(id),
    kind TEXT NOT NULL, title TEXT NOT NULL, link TEXT, due_date TEXT, prep_path TEXT,
    status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL);
INSERT INTO jobs (hash, url, title, company, source, status, score, first_seen_at, last_seen_at)
    VALUES ('h1', 'https://a.io/1', 'Estágio Dev', 'Acme', 'lever', 'scored', 88, '2026-01-01', '2026-01-01');
INSERT INTO applications (job_id, status, mode, created_at, updated_at)
    VALUES (1, 'submitted', 'manual', '2026-01-02', '2026-01-02');
INSERT INTO action_items (application_id, kind, title, created_at) VALUES (1, 'interview', 'Entrevista', '2026-01-03');
"""


def _old_database(path):
    old = sqlite3.connect(path)
    old.executescript(OLD_SCHEMA)
    old.close()


def _columns(conn, table):
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def test_new_database_starts_at_latest_schema_version(tmp_path):
    conn = db.connect(tmp_path / "jobbot.db")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    conn.close()


def test_old_database_is_migrated_without_losing_data(tmp_path):
    path = tmp_path / "jobbot.db"
    _old_database(path)
    conn = db.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert "evaluation_json" in _columns(conn, "jobs") and "completed_at" in _columns(conn, "action_items")
    job = db.get_job(conn, 1)
    assert (job["title"], job["status"], job["score"]) == ("Estágio Dev", "scored", 88)
    assert db.get_application(conn, 1)["status"] == "submitted"
    assert conn.execute("SELECT title FROM action_items").fetchone()[0] == "Entrevista"
    conn.close()


def test_existing_database_is_backed_up_before_migrating(tmp_path):
    path = tmp_path / "jobbot.db"
    _old_database(path)
    db.connect(path).close()
    backups = list(tmp_path.glob("jobbot.db.bak-v0-*"))
    assert len(backups) == 1
    copy = sqlite3.connect(backups[0])
    assert copy.execute("SELECT title FROM jobs").fetchone()[0] == "Estágio Dev"
    assert copy.execute("PRAGMA user_version").fetchone()[0] == 0
    copy.close()


def test_up_to_date_database_is_not_backed_up_again(tmp_path):
    path = tmp_path / "jobbot.db"
    db.connect(path).close()
    db.connect(path).close()
    assert not list(tmp_path.glob("*.bak-*"))


def test_failed_migration_rolls_back_and_keeps_version(tmp_path, monkeypatch):
    path = tmp_path / "jobbot.db"
    db.connect(path).close()
    broken = (db.SCHEMA_VERSION + 1, ["CREATE TABLE novidade (id INTEGER PRIMARY KEY)", "INSERT INTO inexistente VALUES (1)"])
    monkeypatch.setattr(db, "MIGRATIONS", [*db.MIGRATIONS, broken])
    monkeypatch.setattr(db, "SCHEMA_VERSION", db.SCHEMA_VERSION + 1)
    with pytest.raises(sqlite3.OperationalError):
        db.connect(path)
    monkeypatch.undo()
    conn = db.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert "novidade" not in {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    conn.close()


def test_database_from_newer_jobbot_is_refused(tmp_path):
    path = tmp_path / "jobbot.db"
    db.connect(path).close()
    newer = sqlite3.connect(path)
    newer.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 1}")
    newer.close()
    with pytest.raises(db.SchemaError, match="mais nova"):
        db.connect(path)


def test_companies_table_arrives_by_migration_on_old_databases(tmp_path):
    path = tmp_path / "jobbot.db"
    _old_database(path)
    conn = db.connect(path)
    assert {"name", "careers_url", "ats", "slug", "monitored", "note", "added_at"} <= _columns(conn, "companies")
    conn.close()


def test_add_company_and_list_monitored_slugs_by_ats(conn):
    db.add_company(conn, "iFood", "https://carreiras.ifood.com.br/", "greenhouse", "ifoodcarreiras", True)
    db.add_company(conn, "Nubank", "https://nu.com/pt/carreiras", "ashby", "nubank", False, note="robots.txt")
    db.add_company(conn, "Hugging Face", "", "workable", "huggingface", True)
    assert db.monitored_companies(conn) == {"greenhouse": ["ifoodcarreiras"], "workable": ["huggingface"]}
    assert [row["name"] for row in db.list_companies(conn)] == ["Hugging Face", "iFood", "Nubank"]


def test_same_company_is_not_added_twice(conn):
    first, created = db.add_company(conn, "iFood", "", "greenhouse", "ifoodcarreiras", True)
    second, again = db.add_company(conn, "IFOOD", "", "greenhouse", "ifoodcarreiras", True)
    assert (second, created, again) == (first, True, False)


def test_same_board_under_another_name_is_not_added_twice(conn):
    first, _ = db.add_company(conn, "iFood", "", "greenhouse", "ifoodcarreiras", True)
    assert db.add_company(conn, "iFood Carreiras", "", "greenhouse", "ifoodcarreiras", True) == (first, False)


def test_remove_company(conn):
    company_id, _ = db.add_company(conn, "iFood", "", "greenhouse", "ifoodcarreiras", True)
    assert db.remove_company(conn, company_id) is True
    assert db.remove_company(conn, company_id) is False
    assert db.monitored_companies(conn) == {}


def test_improvement_items_table_arrives_by_migration_on_old_databases(tmp_path):
    path = tmp_path / "jobbot.db"
    _old_database(path)
    conn = db.connect(path)
    assert {"kind", "title", "title_key", "gaps_json", "detail_json", "status", "link", "created_at", "started_at",
            "done_at"} <= _columns(conn, "improvement_items")
    conn.close()


def test_contact_tables_arrive_by_migration_on_old_databases(tmp_path):
    path = tmp_path / "jobbot.db"
    _old_database(path)
    conn = db.connect(path)
    assert {"name", "company", "relation", "email", "status", "do_not_contact"} <= _columns(conn, "contacts")
    assert {"contact_id", "job_id", "channel", "attempt", "sent_at", "replied_at"} <= _columns(conn, "outreach_messages")
    conn.close()
