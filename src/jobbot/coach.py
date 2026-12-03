"""Coach semanal: os números da semana, o que fazer primeiro e uma recomendação que sai desses números.

Não usa o Claude. Junta o que as outras partes já guardam: vagas avaliadas, descartes das regras, abordagens e
follow-ups, pendências das candidaturas, o plano de melhoria, um ponto da auditoria do currículo e o funil. A
recomendação segue regras fixas, na ordem: candidaturas sem resposta, entrevistas sem proposta, falta de vaga
acima do mínimo (com a tarefa do plano por onde começar) e, por fim, abordagens que sobram na semana. Nome de contato não entra no relatório.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from jobbot import db
from jobbot.gaps import STATUS_LABELS as PLAN_STATUS
from jobbot.notify.report import CALIBRATION_MIN, Funnel, _funnel, _funnel_lines
from jobbot.outreach import RELATION_LABELS, due_contacts, week_bounds, week_usage
from jobbot.profile import Profile, Settings

TOP_JOBS = 5
RECENT_DAYS = 30
ACTION_HORIZON_DAYS = 7
MONTHS = ("", "janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
          "novembro", "dezembro")


@dataclass
class WeekData:
    today: date
    top_jobs: list = field(default_factory=list)
    new_jobs: int = 0
    discarded: int = 0
    discard_reasons: list[tuple[str, int]] = field(default_factory=list)
    above_min: int = 0  # vagas abertas acima do mínimo, dos últimos RECENT_DAYS dias
    outreach_usage: int = 0
    outreach_people: int = 0
    outreach_replied: int = 0
    fresh_contacts: list = field(default_factory=list)
    uncontacted_jobs: list = field(default_factory=list)
    due: list = field(default_factory=list)
    actions: list = field(default_factory=list)
    task: object | None = None
    funnel: Funnel = field(default_factory=Funnel)


def discard_kind(reason: str | None) -> str:
    """O tipo do descarte, sem o detalhe: "fora das suas cidades: Recife" vira "fora das suas cidades"."""
    kind = (reason or "sem motivo").split(":")[0].strip()
    return re.sub(r"\bexige \d+", "exige N", kind)


def _task(conn: sqlite3.Connection):
    items = db.list_improvements(conn)
    return (next((item for item in items if item["status"] == "doing"), None)
            or next((item for item in items if item["status"] == "suggested"), None))


def collect(conn: sqlite3.Connection, settings: Settings, today: date) -> WeekData:
    """Lê o banco. Como `jobbot outreach due`, marca sem resposta quem chegou ao fim da cadência."""
    recent = (today - timedelta(days=RECENT_DAYS)).isoformat()
    week_start = (today - timedelta(days=6)).isoformat()
    open_jobs = """FROM jobs WHERE status IN ('scored', 'low_score') AND first_seen_at >= ?
                   AND id NOT IN (SELECT job_id FROM applications)"""
    top_jobs = conn.execute(f"SELECT * {open_jobs} ORDER BY score DESC, id DESC LIMIT ?", (recent, TOP_JOBS)).fetchall()
    above_min = conn.execute(f"SELECT COUNT(*) {open_jobs} AND score >= ?", (recent, settings.min_score)).fetchone()[0]
    week = conn.execute("SELECT status, score_reason FROM jobs WHERE first_seen_at >= ?", (week_start,)).fetchall()
    discarded = [row["score_reason"] for row in week if row["status"] == "discarded"]
    contacts = db.list_contacts(conn)
    horizon = (today + timedelta(days=ACTION_HORIZON_DAYS)).isoformat()
    return WeekData(
        today=today,
        top_jobs=top_jobs,
        new_jobs=len(week),
        discarded=len(discarded),
        discard_reasons=Counter(discard_kind(reason) for reason in discarded).most_common(),
        above_min=above_min,
        outreach_usage=week_usage(conn, today),
        outreach_people=sum(contact["status"] != "new" for contact in contacts),
        outreach_replied=sum(contact["status"] == "replied" for contact in contacts),
        fresh_contacts=[c for c in contacts if c["status"] == "new" and not c["do_not_contact"]],
        uncontacted_jobs=[job for job in top_jobs
                          if job["score"] >= settings.min_score and not db.list_contacts(conn, job["company"])],
        due=due_contacts(conn, settings, today),
        actions=[item for item in db.open_action_items(conn) if not item["due_date"] or item["due_date"] <= horizon],
        task=_task(conn),
        funnel=_funnel(conn),
    )


def recommendation(data: WeekData, settings: Settings) -> str:
    funnel = data.funnel
    if funnel.submitted >= CALIBRATION_MIN and funnel.answered * 10 < funnel.submitted:
        return (f"{funnel.submitted - funnel.answered} de {funnel.submitted} candidaturas sem resposta: antes de "
                "enviar mais, faça a melhoria de currículo desta semana e confira se as vagas são do seu nível.")
    if funnel.interviews and not funnel.offers:
        return ("Você está chegando às entrevistas: prepare cada uma com `jobbot interview <id>` e treine as "
                "histórias em voz alta.")
    if not data.above_min:
        text = (f"Nenhuma vaga aberta passou do score mínimo ({settings.min_score}) nos últimos {RECENT_DAYS} dias: "
                "o gargalo é o encaixe, não o volume. Use a maior parte das horas no plano de melhoria e deixe a busca "
                "rodar; abordagem não muda local, nível nem formação.")
        if data.task is not None:
            text += f" Comece por: {data.task['title']}."
        return text
    remaining = max(0, settings.outreach.weekly_limit - data.outreach_usage)
    if remaining:
        return (f"Há {data.above_min} vaga(s) acima do mínimo: candidate-se e use as {remaining} abordagens que "
                "restam nelas, uma pessoa por vaga.")
    return (f"Há {data.above_min} vaga(s) acima do mínimo e as abordagens da semana acabaram: candidate-se e cuide "
            "dos follow-ups.")


def hours_split(weekly_hours: int | None, applications_first: bool) -> list[tuple[str, float]]:
    """Sugestão de divisão das horas da semana, em meias horas. A última parte fica com o que sobra."""
    if not weekly_hours:
        return []
    shares = ([("Candidaturas e abordagens", 0.4), ("Plano de melhoria", 0.4), ("Entrevistas e histórias", 0.2)]
              if applications_first else
              [("Plano de melhoria", 0.6), ("Currículo e LinkedIn", 0.2), ("Candidaturas e abordagens", 0.2)])
    hours = [round(weekly_hours * share * 2) / 2 for _, share in shares[:-1]]
    hours.append(weekly_hours - sum(hours))
    return [(label, value) for (label, _), value in zip(shares, hours)]


def trainee_note(profile: Profile, months: list[int], today: date) -> str | None:
    """Quando abre a inscrição de trainee para quem se forma na data prevista do perfil."""
    if not set(profile.seniority) & {"trainee", "junior"}:
        return None
    graduations = [entry.expected_graduation[:7] for entry in profile.education if entry.expected_graduation]
    if not graduations:
        return None
    year, month = (int(part) for part in max(graduations).split("-")[:2])
    start_year = year + 1 if month >= 7 else year
    season_year, first, last = start_year - 1, min(months), max(months)
    if today.year > start_year:
        return None
    season = f"{MONTHS[first]} a {MONTHS[last]} de {season_year}" if first != last else f"{MONTHS[first]} de {season_year}"
    months_left = (season_year - today.year) * 12 + first - today.month
    if months_left > 0:
        return (f"Trainee {start_year}: com formatura prevista em {month:02d}/{year}, os programas que começam em "
                f"{start_year} costumam abrir inscrição por volta de {season}. Faltam {months_left} meses para "
                f"{MONTHS[first]} de {season_year}: até lá, um projeto concluído do plano pesa mais que volume de "
                "candidaturas. Confira as datas de cada programa.")
    if (today.year, today.month) <= (season_year, last):
        return (f"Agora é a época de inscrição dos programas de trainee {start_year} ({season}): procure os das "
                "empresas-alvo e os que chegam pelos alertas, e confira o requisito de data de formatura de cada um.")
    return (f"A época principal de trainee {start_year} ({season}) passou; inscrições tardias ainda aparecem nos "
            "alertas.")


def week_label(today: date) -> str:
    year, week, _ = today.isocalendar()
    return f"{year}-{week:02d}"


def _evaluation(root: Path, job_id: int) -> str:
    return f" · [avaliação](vagas/{job_id}.md)" if (root / "reports" / "vagas" / f"{job_id}.md").exists() else ""


def _who(contact) -> str:
    return f"#{contact['id']} ({RELATION_LABELS.get(contact['relation'], 'contato')}, {contact['company'] or 'sem empresa'})"


def _task_lines(task) -> list[str]:
    if task is None:
        return ["Sem plano de melhoria: rode `jobbot gaps` para gerar um a partir das vagas avaliadas."]
    detail = json.loads(task["detail_json"] or "{}")
    lines = [f"- #{task['id']} {task['title']} ({PLAN_STATUS.get(task['status'], task['status'])})"]
    done = detail.get("done")
    if isinstance(done, list) and done:
        lines += ["- Pronto quando:", *(f"  - {item}" for item in done)]
    elif done:
        lines.append(f"- Pronto quando: {done}")
    if task["status"] == "suggested":
        lines.append(f"- Para começar: `jobbot plan start {task['id']}`")
    lines.append(f"- Ao concluir: `jobbot plan done {task['id']} --link <link>`, e registre o fato com "
                 "`jobbot fact add`: só então ele vale nos textos.")
    return lines


def render(data: WeekData, settings: Settings, profile: Profile, cv_tip, root: Path) -> str:
    start, end = week_bounds(data.today)
    lines = [f"# Sua semana: {week_label(data.today)} ({start:%d/%m} a {end - timedelta(days=1):%d/%m})", "",
             "## Recomendação", "", recommendation(data, settings), ""]
    note = trainee_note(profile, settings.coach.trainee_months, data.today)
    if note:
        lines += [f"Calendário: {note}", ""]
    split = hours_split(profile.weekly_hours, applications_first=bool(data.above_min))
    if split:
        lines += [f"## Suas {profile.weekly_hours} horas", ""]
        lines += [f"- {label}: {hours:g} h".replace(".", ",") for label, hours in split]
        lines.append("")
    lines += ["## Vagas", ""]
    for job in data.top_jobs:
        below = "" if job["score"] >= settings.min_score else f" (abaixo do mínimo {settings.min_score})"
        lines.append(f"- {job['score']} · {job['title']} ({job['company']}){below}: {job['url']}"
                     f"{_evaluation(root, job['id'])}")
    if not data.top_jobs:
        lines.append("- Nenhuma vaga avaliada e aberta nos últimos 30 dias.")
    reasons = ", ".join(f"{kind} ({count})" for kind, count in data.discard_reasons[:3])
    lines += ["", f"Últimos 7 dias: {data.new_jobs} vaga(s) nova(s), {data.discarded} descartada(s) pelas regras"
                  + (f". Motivos mais comuns: {reasons}." if reasons else "."), ""]
    lines += ["## Abordagens", "",
              f"- Esta semana: {data.outreach_usage} de {settings.outreach.weekly_limit} pessoas novas."]
    for item in data.due:
        if item.step.action == "due":
            lines.append(f"- Follow-up {item.step.attempt} vencido: {_who(item.contact)}. Rascunho na seção "
                         "\"Retomada\" do relatório da vaga.")
        else:
            lines.append(f"- {_who(item.contact)}: {len(item.messages)} mensagens sem resposta, fim da cadência.")
    lines += [f"- Registrado e ainda sem mensagem: {_who(contact)}" for contact in data.fresh_contacts]
    lines += [f"- Vaga acima do mínimo sem contato: #{job['id']} {job['title']} ({job['company']}): "
              f"`jobbot outreach draft {job['id']}`" for job in data.uncontacted_jobs]
    lines += ["", "## Pendências das candidaturas", ""]
    lines += [f"- [{item['due_date'] or 'sem prazo'}] {item['title']} ({item['company']}) · feito: "
              f"`jobbot resolve {item['id']}`" for item in data.actions] or ["- Nada para os próximos 7 dias."]
    lines += ["", "## Plano de melhoria: a tarefa da semana", "", *_task_lines(data.task), ""]
    lines += ["## Currículo: uma melhoria", ""]
    if cv_tip is None:
        lines.append("Rode `jobbot cv audit` para ver os pontos do seu currículo.")
    else:
        lines.append(f"**{cv_tip.title}**: {cv_tip.question or cv_tip.fix or cv_tip.detail}")
        lines.append("Detalhes em [cv-auditoria.md](cv-auditoria.md) (atualize com `jobbot cv audit`).")
    lines += ["", "## Funil", ""]
    lines += _funnel_lines(data.funnel) or ["- Nenhuma candidatura enviada ainda."]
    lines.append(f"- Abordagens: {data.outreach_people} pessoa(s) contatada(s), {data.outreach_replied} com resposta.")
    return "\n".join(lines) + "\n"


def summary(data: WeekData, settings: Settings, path: Path) -> str:
    """Texto curto para a notificação."""
    due = sum(item.step.action == "due" for item in data.due)
    lines = [f"jobbot: sua semana {week_label(data.today)}", "",
             f"Recomendação: {recommendation(data, settings)}", "",
             f"Vagas abertas acima do mínimo: {data.above_min}",
             f"Follow-ups vencidos: {due}",
             f"Tarefa do plano: {data.task['title'] if data.task else 'nenhuma'}",
             "", f"Relatório: {path}"]
    return "\n".join(lines)


def report_path(root: Path, today: date) -> Path:
    return root / "reports" / f"semana-{week_label(today)}.md"


def write_report(root: Path, today: date, text: str) -> Path:
    path = report_path(root, today)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path
