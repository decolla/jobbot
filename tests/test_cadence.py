"""Cadência comum a follow-ups de candidatura e de abordagem: esperar, retomar ou parar."""

from datetime import date

from jobbot.actions.cadence import next_step

SENT = date(2026, 11, 20)


def test_waits_until_the_interval_passes():
    step = next_step(SENT, done=1, limit=2, after_days=6, today=date(2026, 11, 25))
    assert step.action == "wait" and step.due_on == date(2026, 11, 26)


def test_next_attempt_is_due_after_the_interval():
    step = next_step(SENT, done=1, limit=2, after_days=6, today=date(2026, 11, 26))
    assert (step.action, step.attempt) == ("due", 2)


def test_stops_when_the_limit_was_reached_and_the_wait_is_over():
    assert next_step(SENT, done=2, limit=2, after_days=6, today=date(2026, 11, 26)).action == "stop"
    assert next_step(SENT, done=2, limit=2, after_days=6, today=date(2026, 11, 22)).action == "wait"
