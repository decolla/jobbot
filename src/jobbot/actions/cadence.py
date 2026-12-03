"""Cadência de follow-up, comum a candidaturas e abordagens: esperar, retomar ou parar.

Depois de cada contato sem resposta, espera-se `after_days`. Passada a espera, vem a próxima tentativa, até
`limit` tentativas; depois disso, para. Quem envia é sempre o usuário.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal


@dataclass(frozen=True)
class Step:
    action: Literal["wait", "due", "stop"]
    due_on: date
    attempt: int = 0  # número da próxima tentativa, quando action == "due"


def next_step(since: date, done: int, limit: int, after_days: int, today: date) -> Step:
    """`since`: o último contato; `done`: tentativas feitas; `limit`: o máximo de tentativas."""
    due_on = since + timedelta(days=after_days)
    if today < due_on:
        return Step("wait", due_on)
    if done >= limit:
        return Step("stop", due_on)
    return Step("due", due_on, done + 1)
