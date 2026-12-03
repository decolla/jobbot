"""Interface de linha de comando do jobbot."""

from __future__ import annotations

import argparse
import json
import shlex
import sys
import traceback
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from jobbot import coach, db, facts, gaps, interview, outreach, pipeline, presence
from jobbot.actions.followup import plan_followups
from jobbot.actions.stories import build_stories, stories_path, write_stories
from jobbot.apply.text_tailor import build_facts
from jobbot.apply import manual
from jobbot.apply.base import Applier, ApplySummary, mark_done, recover_interrupted, reject_application
from jobbot.apply.form_filler import login_interactively
from jobbot.cv import audit as cv_audit
from jobbot.llm import LLMError
from jobbot.models import Job, match_key
from jobbot.notify import notify
from jobbot.notify.email import send_email
from jobbot.notify.report import render_summary, write_report
from jobbot.profile import (
    ConfigError,
    check_setup,
    load_env,
    load_profile,
    load_settings,
    project_root,
    read_document_text,
)
from jobbot.sources import build_sources
from jobbot.sources.ats import detect
from jobbot.sources.base import SourceError
from jobbot.tracking.mailbox import Mailbox, MailboxError
from jobbot.tracking.status_checker import check_open_jobs, run_tracking


def open_db(root):
    return db.connect(root / "data" / "jobbot.db")


def confirm_on_terminal(preview: str) -> bool:
    print(preview)
    return input("Enviar esta candidatura? [s/N] ").strip().lower() in ("s", "sim")


def _build_applier(conn, root, settings) -> Applier:
    confirm = confirm_on_terminal if sys.stdin.isatty() else None
    return Applier(conn, settings, load_profile(root), root, pipeline.build_llm(settings), confirm=confirm)


def _print_apply_summary(mode: str, summary: ApplySummary) -> None:
    print(
        f"Modo: {mode} | enviadas: {summary.submitted} | dry-run: {summary.dry_run} | "
        f"aguardando aprovação: {summary.pending_approval} | para você enviar: {summary.manual} | "
        f"paradas: {summary.blocked} | envio incerto: {summary.uncertain} | encerradas: {summary.closed} | "
        f"fora do limite: {summary.skipped_by_limit}"
    )


def cmd_search(args: argparse.Namespace) -> int:
    root = project_root()
    settings = load_settings(root)
    conn = open_db(root)
    try:
        sources = pipeline.build_enabled_sources(settings, db.monitored_companies(conn))
        summary = pipeline.run_search(conn, sources)
    finally:
        conn.close()
    for name, (found, new) in summary.per_source.items():
        print(f"{name}: {found} encontradas, {new} nova(s)")
    for name, reason in summary.failures.items():
        print(f"[FALHA] {name}: {reason}")
    print(f"Total de vagas novas: {summary.new_jobs}")
    return 1 if sources and len(summary.failures) == len(sources) else 0


def cmd_score(args: argparse.Namespace) -> int:
    root = project_root()
    settings = load_settings(root)
    profile = load_profile(root)
    conn = open_db(root)
    try:
        sources = pipeline.build_enabled_sources(settings, db.monitored_companies(conn))
        summary = pipeline.run_score(conn, settings, profile, root, pipeline.build_llm(settings), sources)
    finally:
        conn.close()
    print(
        f"{summary.approved} aprovada(s), {summary.low_score} abaixo do score mínimo, "
        f"{summary.discarded} descartada(s) pelas regras, {summary.errors} erro(s)"
    )
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    root = project_root()
    settings = load_settings(root)
    mode = args.mode or settings.mode
    conn = open_db(root)
    try:
        recovered = recover_interrupted(conn)
        if recovered:
            print(f"[AVISO] {recovered} envio(s) interrompido(s) viraram pendência para você conferir.")
        summary = _build_applier(conn, root, settings).run(mode, retry_blocked=args.retry_blocked)
    finally:
        conn.close()
    _print_apply_summary(mode, summary)
    return 0


def cmd_approve(args: argparse.Namespace) -> int:
    root = project_root()
    settings = load_settings(root)
    conn = open_db(root)
    try:
        status = _build_applier(conn, root, settings).approve(args.id)
    finally:
        conn.close()
    print(f"Candidatura {args.id}: {status}")
    return 0 if status == "submitted" else 1


def cmd_reject(args: argparse.Namespace) -> int:
    conn = open_db(project_root())
    try:
        reject_application(conn, args.id)
    finally:
        conn.close()
    print(f"Candidatura {args.id} descartada.")
    return 0


def cmd_done(args: argparse.Namespace) -> int:
    conn = open_db(project_root())
    try:
        mark_done(conn, args.id)
    finally:
        conn.close()
    print(f"Candidatura {args.id} registrada como enviada.")
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    root = project_root()
    settings = load_settings(root)
    profile = load_profile(root)
    conn = open_db(root)
    try:
        result = manual.add_manual_job(conn, settings, profile, root, pipeline.build_llm(settings), args.url)
    finally:
        conn.close()
    if not result.created:
        print(f"Esta vaga já está registrada (vaga {result.job_id}).")
        return 0
    print(f"Score: {result.score} ({result.reason})")
    print(f"Material pronto em: {result.pack_path}")
    return 0


def _email_sender(env: dict[str, str]):
    def send(to: str, subject: str, body: str, in_reply_to: str | None = None) -> None:
        send_email(env, to, subject, body, in_reply_to=in_reply_to)

    return send


def cmd_track(args: argparse.Namespace) -> int:
    root = project_root()
    settings = load_settings(root)
    profile = load_profile(root)
    conn = open_db(root)
    failed = False
    try:
        if settings.tracking.email:
            env = load_env(root)
            send = _email_sender(env) if settings.auto_reply.enabled else None
            try:
                summary = run_tracking(conn, settings, profile, root, Mailbox.from_env(env),
                                       pipeline.build_llm(settings), send=send)
            except (MailboxError, ConfigError) as exc:
                failed = True
                db.log(conn, "error", "track", str(exc))
                print(f"[FALHA] e-mail: {exc}")
            else:
                print(
                    f"E-mails novos: {summary.messages} | etapas registradas: {summary.stage_changes} | "
                    f"pendências criadas: {summary.actions} | envios confirmados: {summary.confirmed} | "
                    f"respostas automáticas: {summary.replies} | para conferir: {summary.ambiguous + summary.unverified} | "
                    f"erros: {summary.errors}"
                )
        else:
            print("Acompanhamento por e-mail desligado (tracking.email em settings.yaml).")
        closed = check_open_jobs(conn, pipeline.build_http(settings))
        followups = plan_followups(conn, root, profile, settings, date.today())
    finally:
        conn.close()
    print(f"Portais: {closed} vaga(s) encerrada(s).")
    print(f"Follow-ups: {followups.created} rascunho(s) novo(s) | marcadas sem resposta: {followups.cold}")
    return 1 if failed else 0


def cmd_resolve(args: argparse.Namespace) -> int:
    conn = open_db(project_root())
    try:
        done = db.complete_action_item(conn, args.id)
        if done:
            db.log_event(conn, "action_resolved", payload={"action_item": args.id})
    finally:
        conn.close()
    if not done:
        print(f"[ERRO] pendência {args.id} não existe ou já foi resolvida", file=sys.stderr)
        return 1
    print(f"Pendência {args.id} resolvida.")
    return 0


def _write_report(root, settings) -> tuple:
    conn = open_db(root)
    try:
        path, data = write_report(conn, root, date.today(), settings.min_score)
    finally:
        conn.close()
    return path, render_summary(data, path)


def _document_facts(root, profile) -> str:
    """Tudo o que os textos gerados podem afirmar: perfil, fatos confirmados e documentos."""
    resume_text = read_document_text(root / profile.documents.resume)
    # Os dois currículos são documentos seus: um fato de qualquer um deles vale.
    others = [profile.documents.resume_en, *profile.documents.extras] if profile.documents.resume_en else profile.documents.extras
    return build_facts(profile, resume_text, [read_document_text(root / path) for path in others])


def cmd_gaps(args: argparse.Namespace) -> int:
    root = project_root()
    settings = load_settings(root)
    profile = load_profile(root)
    min_score = gaps.DEFAULT_MIN_SCORE if args.min_score is None else args.min_score
    dropped: list = []
    conn = open_db(root)
    try:
        rows = conn.execute(
            "SELECT id, title, company, score, evaluation_json FROM jobs "
            "WHERE evaluation_json IS NOT NULL AND score >= ? ORDER BY score DESC", (min_score,)).fetchall()
        groups = gaps.group_exact(gaps.mentions_from(rows))
        if groups and not args.no_llm:
            llm = pipeline.build_llm(settings)
            try:
                groups = gaps.group_with_llm(groups, llm, settings.llm.scoring_model)
            except LLMError as exc:
                print(f"[FALHA] Claude ao agrupar: {exc} (sigo com os requisitos como vieram)")
            try:
                top = [group for group in groups if group.actionable][:gaps.TOP_GAPS]
                plan = gaps.build_plan(top, _document_facts(root, profile), profile, llm,
                                       settings.llm.writing_model)
            except LLMError as exc:
                print(f"[FALHA] Claude no plano: {exc} (as sugestões anteriores continuam)")
            else:
                db.replace_suggestions(conn, gaps.suggestions(plan))
                dropped = plan.dropped
        items = db.list_improvements(conn)
    finally:
        conn.close()
    text = gaps.render(groups, items, dropped, evaluated=len(rows), min_score=min_score,
                       weekly_hours=profile.weekly_hours, today=date.today())
    path = gaps.write_plan(root, text)
    print(f"{len(rows)} vaga(s) avaliada(s) com score a partir de {min_score}, {len(groups)} lacuna(s)"
          + (f" | {len(dropped)} sugestão(ões) descartada(s) pela conferência" if dropped else ""))
    print(f"Relatório: {path}")
    return 0


def _plan_change(conn, item, target: str, link: str = "") -> str | None:
    """Muda o estado do item; devolve o erro, se a mudança não vale."""
    if item["status"] not in gaps.ALLOWED_FROM[target]:
        return (f"o item {item['id']} está {gaps.STATUS_LABELS[item['status']]}: não dá para marcar como "
                f"{gaps.STATUS_LABELS[target]}")
    db.set_improvement_status(conn, item["id"], target, link=link)
    kind = {"doing": "plan_started", "done": "plan_done", "dropped": "plan_dropped"}[target]
    db.log_event(conn, kind, payload={"id": item["id"], "title": item["title"], **({"link": link} if link else {})})
    return None


def _fact_hint(item, link: str) -> str:
    detail = json.loads(item["detail_json"] or "{}")
    if item["kind"] == "course":
        text = f"Concluí {item['title']} ({detail.get('provider', '')})"
    else:
        text = detail.get("cv_line") or f"<o que você fez em {item['title']}, com os números medidos>"
    # O texto vem do Claude, que leu anúncios de vaga: quote para o comando colado não executar nada.
    return f"uv run jobbot fact add {shlex.quote(text)} --evidence {shlex.quote(link) if link else '<link>'}"


def _scaffold(root, item, folder: str) -> str | None:
    if item["kind"] != "project":
        return "só projetos têm esqueleto"
    target = Path(folder).expanduser().resolve()
    if target == root.resolve() or target.is_relative_to(root.resolve()):
        return f"crie o projeto fora do repositório do jobbot (não em {target})"
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        return f"a pasta {target} não está vazia"
    for name, content in gaps.scaffold_files(item["title"], json.loads(item["detail_json"] or "{}")).items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return None


def cmd_plan(args: argparse.Namespace) -> int:
    root = project_root()
    conn = open_db(root)
    try:
        if args.plan_command == "list":
            items = [item for item in db.list_improvements(conn) if item["status"] != "dropped"]
            for item in items:
                print(f"{item['id']}. [{gaps.STATUS_LABELS[item['status']]}] {item['title']}"
                      + (f" | {item['link']}" if item["link"] else ""))
            if not items:
                print("Plano vazio. Rode `uv run jobbot gaps` para receber sugestões.")
            return 0
        item = db.get_improvement(conn, args.id)
        if item is None:
            print(f"[ERRO] não existe o item {args.id} (veja jobbot plan list)", file=sys.stderr)
            return 1
        if args.plan_command == "scaffold":
            error = _scaffold(root, item, args.folder)
            if error:
                print(f"[ERRO] {error}", file=sys.stderr)
                return 1
            db.log_event(conn, "plan_scaffolded", payload={"id": item["id"], "folder": args.folder})
            print(f"Esqueleto criado em {Path(args.folder).expanduser().resolve()}: README.md, docs/decisoes.md, .gitignore")
            if item["status"] == "suggested":
                print(f"Para marcar como começado: uv run jobbot plan start {item['id']}")
            return 0
        target = {"start": "doing", "done": "done", "drop": "dropped"}[args.plan_command]
        link = getattr(args, "link", "") or ""
        error = _plan_change(conn, item, target, link)
        if error:
            print(f"[ERRO] {error}", file=sys.stderr)
            return 1
    finally:
        conn.close()
    print(f"{item['title']}: {gaps.STATUS_LABELS[target]}")
    if target == "done":
        print("Agora registre o resultado como fato, com os números reais no lugar de cada [N]:")
        print(f"  {_fact_hint(item, link)}")
    return 0


def cmd_contact(args: argparse.Namespace) -> int:
    root = project_root()
    conn = open_db(root)
    try:
        if args.contact_command == "add":
            contact_id, created = db.add_contact(conn, name=" ".join(args.name.split()), company=args.company,
                                                 role=args.role, relation=args.relation, url=args.url,
                                                 email=args.email, notes=args.notes)
            if not created:
                contact = db.get_contact(conn, contact_id)
                optout = " Essa pessoa pediu para não ser contatada." if contact["do_not_contact"] else ""
                print(f"Já registrado: #{contact_id} {contact['name']} ({contact['company']}).{optout}")
                return 0
            db.log_event(conn, "contact_added", payload={"contact_id": contact_id})
            print(f"Contato #{contact_id} salvo: {args.name} ({args.company or 'sem empresa'}).")
            return 0
        if args.contact_command == "list":
            contacts = db.list_contacts(conn)
            for contact in contacts:
                relation = outreach.RELATION_LABELS.get(contact["relation"], contact["relation"])
                status = outreach.STATUS_LABELS.get(contact["status"], contact["status"])
                optout = " | NÃO CONTATAR" if contact["do_not_contact"] else ""
                print(f"#{contact['id']} {contact['name']} | {contact['company']} | {relation}"
                      + (f" | {contact['role']}" if contact["role"] else "") + f" | {status}{optout}")
            if not contacts:
                print("Nenhum contato. Registre com: uv run jobbot contact add \"Nome\" --company \"Empresa\"")
            return 0
        contact = db.get_contact(conn, args.id)
        if contact is None:
            print(f"[ERRO] não existe o contato #{args.id} (veja jobbot contact list)", file=sys.stderr)
            return 1
        if args.contact_command == "delete":
            db.delete_contact(conn, args.id)
            db.log_event(conn, "contact_deleted", payload={"contact_id": args.id})
            print(f"Contato #{args.id} apagado, com o histórico de mensagens. Os eventos guardam só o número.")
            return 0
        db.set_contact_optout(conn, args.id)
        db.log_event(conn, "contact_optout", payload={"contact_id": args.id})
        print(f"Contato #{args.id}: não contatar mais. Rascunhos e registros para essa pessoa ficam bloqueados.")
        return 0
    finally:
        conn.close()


def _careers_url(conn, profile, company: str) -> str:
    key = match_key(company)
    row = conn.execute("SELECT careers_url FROM companies WHERE name_key = ?", (key,)).fetchone()
    if row and row["careers_url"]:
        return row["careers_url"]
    return next((target.careers_url for target in profile.target_companies
                 if match_key(target.name) == key and target.careers_url), "")


def _outreach_draft(args, root, settings, conn) -> int:
    profile = load_profile(root)
    row = db.get_job(conn, args.job_id)
    if row is None:
        print(f"[ERRO] não existe a vaga #{args.job_id}", file=sys.stderr)
        return 1
    min_score = settings.min_score if args.min_score is None else args.min_score
    if row["score"] is None or row["score"] < min_score:
        print(f"[ERRO] a vaga #{args.job_id} tem score {row['score']}, abaixo do mínimo {min_score}: abordagem gasta "
              "o seu limite semanal. Para fazer mesmo assim, use --min-score.", file=sys.stderr)
        return 1
    contact = None
    if args.contact is not None:
        contact = db.get_contact(conn, args.contact)
        if contact is None:
            print(f"[ERRO] não existe o contato #{args.contact}", file=sys.stderr)
            return 1
        if contact["do_not_contact"]:
            print(f"[ERRO] o contato #{args.contact} não quer ser contatado (opt-out).", file=sys.stderr)
            return 1
    job = Job.from_row(row)
    if not job.description.strip():
        print(f"[ERRO] a vaga #{args.job_id} está sem descrição: sem ela não há gancho para a mensagem.",
              file=sys.stderr)
        return 1
    try:
        result = outreach.build_drafts(job, _document_facts(root, profile), profile, pipeline.build_llm(settings),
                                       settings.llm.writing_model, contact=contact)
    except LLMError as exc:
        print(f"[FALHA] Claude: {exc} (o relatório sai sem rascunhos)")
        result = None
    today = date.today()
    text = outreach.render(job, args.job_id, row["score"], result, db.list_contacts(conn, job.company),
                           outreach.week_usage(conn, today), settings, _careers_url(conn, profile, job.company),
                           profile, today, reason=row["score_reason"] or "")
    path = outreach.write_report(root, args.job_id, text)
    if result is not None:
        print(f"{len(result.drafts)} rascunho(s)"
              + (f" | {len(result.dropped)} descartado(s) pela conferência" if result.dropped else ""))
    print(f"Relatório: {path}")
    return 0


def _outreach_sent(args, settings, conn) -> int:
    contact = db.get_contact(conn, args.contact_id)
    if contact is None:
        print(f"[ERRO] não existe o contato #{args.contact_id} (veja jobbot contact list)", file=sys.stderr)
        return 1
    if contact["do_not_contact"]:
        print(f"[ERRO] o contato #{args.contact_id} não quer ser contatado (opt-out): nada foi registrado.",
              file=sys.stderr)
        return 1
    if args.job is not None and db.get_job(conn, args.job) is None:
        print(f"[ERRO] não existe a vaga #{args.job}", file=sys.stderr)
        return 1
    config, today = settings.outreach, date.today()
    messages = db.contact_messages(conn, args.contact_id)
    warnings = []
    if contact["status"] != "replied" and len(messages) >= config.max_messages:
        warnings.append(f"o contato #{args.contact_id} já tinha {len(messages)} mensagem(ns) sem resposta; a "
                        "cadência para aqui")
    usage = outreach.week_usage(conn, today)
    if not messages and usage >= config.weekly_limit:
        warnings.append(f"limite semanal de abordagens novas passou: {usage + 1} de {config.weekly_limit}")
    attempt = db.add_outreach_message(conn, args.contact_id, channel=args.channel, kind=args.kind, job_id=args.job)
    db.log_event(conn, "outreach_sent", job_id=args.job, payload={
        "contact_id": args.contact_id, "channel": args.channel, "attempt": attempt, "kind": args.kind})
    print(f"Registrado: mensagem {attempt} para o contato #{args.contact_id} por {args.channel}.")
    for warning in warnings:
        print(f"[AVISO] {warning}.")
    if contact["status"] != "replied" and attempt < config.max_messages:
        follow = today + timedelta(days=config.followup_after_days)
        print(f"Sem resposta, o follow-up é a partir de {follow.strftime('%d/%m')} (jobbot outreach due).")
    return 0


def cmd_outreach(args: argparse.Namespace) -> int:
    root = project_root()
    settings = load_settings(root)
    conn = open_db(root)
    try:
        if args.outreach_command == "draft":
            return _outreach_draft(args, root, settings, conn)
        if args.outreach_command == "sent":
            return _outreach_sent(args, settings, conn)
        if args.outreach_command == "replied":
            if db.get_contact(conn, args.contact_id) is None:
                print(f"[ERRO] não existe o contato #{args.contact_id}", file=sys.stderr)
                return 1
            db.mark_replied(conn, args.contact_id)
            db.log_event(conn, "outreach_replied", payload={"contact_id": args.contact_id})
            print(f"Contato #{args.contact_id}: respondeu. Daqui em diante é conversa: sem cadência nem limite.")
            return 0
        today = date.today()
        print(f"Esta semana: {outreach.week_usage(conn, today)} de {settings.outreach.weekly_limit} abordagens novas.")
        items = outreach.due_contacts(conn, settings, today)
        due = [item for item in items if item.step.action == "due"]
        stopped = [item for item in items if item.step.action == "stop"]
        for item in due:
            last = item.messages[-1]
            job = f" --job {last['job_id']}" if last["job_id"] else ""
            print(f"Follow-up {item.step.attempt} para #{item.contact['id']} ({item.contact['company']}): última "
                  f"mensagem em {last['sent_at'][:10]} por {last['channel']}. Rascunho na seção \"Retomada\" do "
                  f"relatório da vaga; depois: jobbot outreach sent {item.contact['id']} --channel {last['channel']}{job}")
        for item in stopped:
            print(f"#{item.contact['id']} ({item.contact['company']}): {len(item.messages)} mensagens sem resposta. "
                  "Fim da cadência: marcado sem resposta.")
        if not due:
            print("Nenhum follow-up vencido.")
        return 0
    finally:
        conn.close()


def cmd_presence(args: argparse.Namespace) -> int:
    root = project_root()
    settings = load_settings(root)
    profile = load_profile(root)
    result = None
    if not args.no_drafts:
        try:
            result = presence.build_drafts(_document_facts(root, profile), profile, pipeline.build_llm(settings),
                                           settings.llm.writing_model)
        except LLMError as exc:
            print(f"[FALHA] Claude: {exc} (o relatório sai só com os checklists)")
    snapshot = None
    user = presence.github_user(profile.personal.github)
    if user and not args.no_github:
        snapshot = presence.fetch_github(pipeline.build_http(settings), user)
        if snapshot.error:
            print(f"[AVISO] GitHub: {snapshot.error}")
    path = presence.write_presence(root, presence.render(result, snapshot, profile, date.today()))
    if result is not None:
        print(f"{len(result.headlines)} headline(s), {len(result.about)} Sobre, {len(result.posts)} ideia(s) de post"
              + (f" | {len(result.dropped)} descartado(s) pela conferência" if result.dropped else ""))
    print(f"Relatório: {path}")
    return 0


def cmd_stories(args: argparse.Namespace) -> int:
    root = project_root()
    settings = load_settings(root)
    profile = load_profile(root)
    try:
        kept, dropped = build_stories(_document_facts(root, profile), pipeline.build_llm(settings),
                                      settings.llm.writing_model)
    except LLMError as exc:
        print(f"[FALHA] Claude: {exc}")
        return 1
    path = write_stories(root, kept, dropped)
    print(f"{len(kept)} história(s) em {path}" + (f" | {len(dropped)} descartada(s) pela conferência" if dropped else ""))
    return 0


def cmd_interview(args: argparse.Namespace) -> int:
    root = project_root()
    settings = load_settings(root)
    profile = load_profile(root)
    conn = open_db(root)
    try:
        row = db.get_job(conn, args.job_id)
        if row is None:
            print(f"[ERRO] não existe a vaga #{args.job_id}", file=sys.stderr)
            return 1
        job = Job.from_row(row)
        evaluation = json.loads(row["evaluation_json"] or "{}")
        plan = [item for item in db.list_improvements(conn) if item["status"] != "dropped"]
        careers_url = _careers_url(conn, profile, job.company)
    finally:
        conn.close()
    bank = stories_path(root)
    stories = interview.story_titles(bank.read_text(encoding="utf-8")) if bank.exists() else []
    result = None
    if args.no_llm:
        pass
    elif not job.description.strip():
        print(f"[AVISO] a vaga #{args.job_id} está sem descrição: o relatório sai sem as perguntas do Claude.")
    else:
        try:
            result = interview.build_prep(job, _document_facts(root, profile), stories, profile.area,
                                          pipeline.build_llm(settings), settings.llm.writing_model)
        except LLMError as exc:
            print(f"[FALHA] Claude: {exc} (o relatório sai sem as perguntas)")
    text = interview.render(job, args.job_id, result, interview.gap_items(evaluation), evaluation.get("gaps") or [],
                            plan, stories, careers_url, date.today())
    path = interview.write_report(root, args.job_id, text)
    if result is not None:
        print(f"{len(result.questions)} pergunta(s) provável(is), {len(result.ask_back)} para você fazer"
              + (f" | {len(result.dropped)} descartada(s) pela conferência" if result.dropped else ""))
    print(f"Relatório: {path}")
    return 0


def _cv_tip(root: Path, profile):
    """O ponto mais grave da auditoria do currículo, sem o Claude. Sem documento legível, nada."""
    documents = []
    for relative in [profile.documents.resume, profile.documents.resume_en]:
        if relative and (root / relative).exists():
            try:
                documents.append(cv_audit.load_document(root / relative))
            except ConfigError:
                continue
    findings = cv_audit.audit(documents, profile) if documents else []
    return next((finding for finding in findings if finding.question or finding.fix), None)


def _write_coach(root: Path, settings) -> tuple[Path, str]:
    profile = load_profile(root)
    today = date.today()
    conn = open_db(root)
    try:
        data = coach.collect(conn, settings, today)
    finally:
        conn.close()
    path = coach.write_report(root, today, coach.render(data, settings, profile, _cv_tip(root, profile), root))
    return path, coach.summary(data, settings, path)


def cmd_coach(args: argparse.Namespace) -> int:
    root = project_root()
    _, text = _write_coach(root, load_settings(root))
    print(text)
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    root = project_root()
    path, summary = _write_report(root, load_settings(root))
    print(summary)
    return 0


DAILY_STEPS = (("busca", cmd_search), ("pontuação", cmd_score), ("candidatura", cmd_apply), ("acompanhamento", cmd_track))


def cmd_run_daily(args: argparse.Namespace) -> int:
    """Roda tudo em sequência. A falha de uma etapa fica no relatório e não impede as seguintes."""
    root = project_root()
    settings = load_settings(root)
    failures = []
    for name, step in DAILY_STEPS:
        print(f"== {name} ==", flush=True)
        try:
            if step(argparse.Namespace(mode=None, retry_blocked=False)) != 0:
                failures.append(name)
        except Exception as exc:  # execução sem ninguém olhando: registra e segue para a próxima etapa
            failures.append(name)
            print(f"[FALHA] {name}: {exc}", file=sys.stderr)
            traceback.print_exc()
            conn = open_db(root)
            try:
                db.log(conn, "error", "run-daily", f"{name}: {type(exc).__name__}: {exc}")
            finally:
                conn.close()
    print("== relatório ==", flush=True)
    path, summary = _write_report(root, settings)
    print(summary)
    for error in notify(settings, load_env(root), f"jobbot: relatório de {date.today().isoformat()}", summary):
        print(f"[AVISO] notificação: {error}")
    if settings.coach.weekly_day == date.today().weekday():
        print("== semana ==", flush=True)
        try:
            _, text = _write_coach(root, settings)
        except Exception as exc:  # o relatório do dia já saiu: a falha do coach só é registrada
            failures.append("semana")
            print(f"[FALHA] semana: {exc}", file=sys.stderr)
            traceback.print_exc()
        else:
            print(text)
            for error in notify(settings, load_env(root), f"jobbot: sua semana {coach.week_label(date.today())}", text):
                print(f"[AVISO] notificação: {error}")
    return 1 if failures else 0


def cmd_login(args: argparse.Namespace) -> int:
    print("Faça login na janela do navegador e feche-a ao terminar. O jobbot não vê nem guarda sua senha.")
    login_interactively(project_root() / "data" / "browser_profile", args.url)
    return 0


def _print_counts(title: str, rows) -> None:
    counts = ", ".join(f"{row[0]}: {row[1]}" for row in rows)
    print(f"{title}: {counts or 'nenhuma'}")


def cmd_status(args: argparse.Namespace) -> int:
    root = project_root()
    issues = check_setup(root)
    try:
        settings = load_settings(root)
    except ConfigError:
        settings = None
    if settings:
        print(f"Modo: {settings.mode} | Score mínimo: {settings.min_score} | Limite diário: {settings.daily_application_limit}")
        on = [name for name, src in settings.sources.items() if src.enabled]
        off = [name for name, src in settings.sources.items() if not src.enabled]
        print(f"Fontes ligadas: {', '.join(on) or 'nenhuma'}")
        print(f"Fontes desligadas: {', '.join(off) or 'nenhuma'}")
    conn = open_db(root)
    try:
        _print_counts("Vagas", conn.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall())
        _print_counts("Candidaturas", conn.execute("SELECT status, COUNT(*) FROM applications GROUP BY status").fetchall())
        actions = db.open_action_items(conn)
        if actions:
            print("Pendências:")
        for item in actions:
            line = f"  - #{item['id']} [{item['due_date'] or 'sem prazo'}] {item['title']} ({item['company']}) {item['link'] or ''}"
            print(line.rstrip())
    finally:
        conn.close()
    labels = {"error": "ERRO", "warning": "AVISO"}
    for issue in issues:
        print(f"[{labels[issue.level]}] {issue.message}")
    if not issues:
        print("Configuração OK.")
    return 1 if any(i.level == "error" for i in issues) else 0


def _add_company(conn, settings, url: str, name: str | None) -> int:
    """Detecta o ATS da empresa, confere que a fonte funciona e registra. Nada é gravado se a conferência falhar."""
    http = pipeline.build_http(settings)
    try:
        found = detect(url, http)
    except SourceError as exc:
        print(f"[ERRO] {exc}", file=sys.stderr)
        return 1
    open_jobs = None
    if found.supported:
        source = build_sources({}, http, extra={found.ats: [found.slug]})[0]
        try:
            open_jobs = len(source.fetch_jobs())
        except (SourceError, httpx.HTTPError, ValueError) as exc:
            print(f"[ERRO] {found.ats}/{found.slug}: {exc}", file=sys.stderr)
            return 1
        if source.warnings:
            print(f"[ERRO] {'; '.join(source.warnings)}", file=sys.stderr)
            return 1
    name = name or found.slug or urlsplit(url).netloc
    company_id, created = db.add_company(conn, name, url, found.ats, found.slug, found.supported, found.note)
    where = f"{found.ats}/{found.slug}" if found.slug else found.ats
    if not created:
        print(f"{name} já está na lista (empresa {company_id}).")
        return 0
    db.log_event(conn, "company_added",
                 payload={"name": name, "ats": found.ats, "slug": found.slug, "monitored": found.supported})
    if found.supported:
        print(f"{name}: {where} monitorada; {open_jobs} vaga(s) abertas agora. Entra no próximo jobbot search.")
    else:
        print(f"{name}: {where} não é monitorada: {found.note}.")
    return 0


def cmd_company(args: argparse.Namespace) -> int:
    root = project_root()
    settings = load_settings(root)
    conn = open_db(root)
    try:
        if args.action == "add":
            return _add_company(conn, settings, args.url, args.name)
        if args.action == "sync":
            failed = 0
            for company in load_profile(root).target_companies:
                if not company.careers_url:
                    print(f"{company.name}: sem careers_url no profile.yaml, fica fora da detecção "
                          "(portal próprio? acompanhe pelos alertas do LinkedIn ou com jobbot add <url>).")
                    continue
                failed += _add_company(conn, settings, company.careers_url, company.name)
            return 1 if failed else 0
        if args.action == "remove":
            if not db.remove_company(conn, args.id):
                print(f"[ERRO] empresa {args.id} não existe", file=sys.stderr)
                return 1
            db.log_event(conn, "company_removed", payload={"company": args.id})
            print(f"Empresa {args.id} removida da lista.")
            return 0
        rows = db.list_companies(conn)
        for row in rows:
            where = f"{row['ats']}/{row['slug']}" if row["slug"] else row["ats"]
            state = "monitorada" if row["monitored"] else f"manual: {row['note']}"
            print(f"#{row['id']} {row['name']} | {where} | {state}")
        if not rows:
            print("Nenhuma empresa na lista. Use jobbot company add <url-da-página-de-carreiras>.")
        return 0
    finally:
        conn.close()


def cmd_cv(args: argparse.Namespace) -> int:
    root = project_root()
    settings = load_settings(root)
    profile = load_profile(root)
    documents = []
    for relative in [profile.documents.resume, profile.documents.resume_en]:
        if not relative:
            continue
        if not (root / relative).exists():
            print(f"[ERRO] documento não encontrado: {relative}", file=sys.stderr)
            return 1
        try:
            documents.append(cv_audit.load_document(root / relative))
        except ConfigError as exc:
            print(f"[ERRO] {exc}", file=sys.stderr)
            return 1
    conn = open_db(root)
    try:
        rows = conn.execute("SELECT evaluation_json FROM jobs WHERE evaluation_json IS NOT NULL AND score >= ?",
                            (settings.min_score,)).fetchall()
    finally:
        conn.close()
    evaluations = [json.loads(row["evaluation_json"]) for row in rows]
    findings = cv_audit.audit(documents, profile)
    gaps = cv_audit.requirement_gaps(evaluations)
    path = cv_audit.write_audit(root, cv_audit.render(documents, findings, gaps))
    counts = {s: sum(f.severity == s for f in findings) for s in cv_audit.SEVERITIES}
    questions = sum(bool(f.question) for f in findings)
    print(f"{len(findings)} ponto(s): {counts['alta']} alto(s), {counts['media']} médio(s), {counts['baixa']} baixo(s); "
          f"{questions} pergunta(s) para você. Relatório: {path}")
    if not evaluations:
        print("Sem vagas avaliadas: rode jobbot score para ver os requisitos que o currículo não mostra.")
    return 0


def cmd_fact(args: argparse.Namespace) -> int:
    root = project_root()
    load_profile(root)  # falha cedo se o perfil ou o facts.yaml estiverem inválidos
    try:
        if args.action == "add":
            fact, created = facts.add_fact(root, args.text, args.evidence or "")
        elif args.action == "remove":
            fact = facts.remove_fact(root, args.number)
        else:
            entries = facts.load_facts(root)
            for number, entry in enumerate(entries, start=1):
                evidence = f" | evidência: {entry.evidence}" if entry.evidence else " | sem evidência"
                print(f"{number}. {entry.text}{evidence} | {entry.added}")
            if not entries:
                print('Nenhum fato confirmado. Use jobbot fact add "<fato>" --evidence <link ou arquivo>.')
            print("Os facts do profile.yaml continuam valendo junto com estes.")
            return 0
    except ConfigError as exc:
        print(f"[ERRO] {exc}", file=sys.stderr)
        return 1
    conn = open_db(root)
    try:
        if args.action == "remove":
            db.log_event(conn, "fact_removed", payload={"text": fact.text})
            print(f"Fato {args.number} apagado: {fact.text}")
            return 0
        if not created:
            print(f"Esse fato já está registrado: {fact.text}")
            return 0
        db.log_event(conn, "fact_added", payload={"text": fact.text, "evidence": fact.evidence})
    finally:
        conn.close()
    print(f"Fato salvo em {facts.facts_path(root)}: {fact.text}")
    print("A partir de agora ele vale como verdade em cartas, respostas, histórias e mensagens. "
          "Confira se está exato; se não estiver, jobbot fact remove <número>.")
    if not fact.evidence:
        print("Sem evidência: guarde um link ou arquivo que comprove e registre com --evidence.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jobbot", description="Agente pessoal de candidaturas a vagas")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="mostra configuração e situação atual").set_defaults(func=cmd_status)
    commands.add_parser("search", help="busca vagas nas fontes ligadas").set_defaults(func=cmd_search)
    commands.add_parser("score", help="filtra e pontua as vagas novas").set_defaults(func=cmd_score)

    apply_parser = commands.add_parser("apply", help="prepara e envia candidaturas conforme o modo")
    apply_parser.add_argument("--mode", choices=["dry-run", "approval", "auto"], help="sobrepõe o modo de settings.yaml")
    apply_parser.add_argument("--retry-blocked", action="store_true", help="tenta de novo as candidaturas paradas")
    apply_parser.set_defaults(func=cmd_apply)

    add_parser = commands.add_parser("add", help="registra uma vaga cujo texto você copiou (LinkedIn, Indeed...)")
    add_parser.add_argument("url")
    add_parser.set_defaults(func=cmd_add)

    commands.add_parser("track", help="acompanha e-mails do processo e vagas encerradas").set_defaults(func=cmd_track)
    commands.add_parser("report", help="gera o relatório do dia em reports/").set_defaults(func=cmd_report)
    commands.add_parser("stories", help="gera suas histórias para entrevista a partir dos documentos").set_defaults(
        func=cmd_stories)
    commands.add_parser("coach", help="relatório da semana: prioridades, plano, funil e recomendação").set_defaults(
        func=cmd_coach)
    interview_parser = commands.add_parser("interview", help="preparação para a entrevista de uma vaga")
    interview_parser.add_argument("job_id", type=int)
    interview_parser.add_argument("--no-llm", action="store_true", help="só lacunas, pesquisa e guia, sem o Claude")
    interview_parser.set_defaults(func=cmd_interview)
    commands.add_parser("run-daily", help="busca, pontua, candidata, acompanha e gera o relatório").set_defaults(
        func=cmd_run_daily
    )

    for name, func, description in (
        ("approve", cmd_approve, "aprova e envia uma candidatura"),
        ("reject", cmd_reject, "descarta uma candidatura"),
        ("done", cmd_done, "registra uma candidatura que você enviou à mão"),
        ("resolve", cmd_resolve, "marca uma pendência (teste, entrevista...) como resolvida"),
    ):
        command = commands.add_parser(name, help=description)
        command.add_argument("id", type=int)
        command.set_defaults(func=func)

    contact_parser = commands.add_parser("contact", help="pessoas para networking (ficam só no banco)")
    contact_commands = contact_parser.add_subparsers(dest="contact_command", required=True)
    add_contact = contact_commands.add_parser("add", help="registra uma pessoa")
    add_contact.add_argument("name")
    add_contact.add_argument("--company", default="")
    add_contact.add_argument("--role", default="", help="cargo da pessoa")
    add_contact.add_argument("--relation", default="other", choices=db.CONTACT_RELATIONS,
                             help="recruiter, manager, team, alumni ou other")
    add_contact.add_argument("--url", default="", help="onde você encontrou (perfil, página da empresa)")
    add_contact.add_argument("--email", default="", help="só e-mail público ou dado pela pessoa")
    add_contact.add_argument("--notes", default="")
    contact_commands.add_parser("list", help="contatos e o estado de cada um")
    for name, text in (("delete", "apaga a pessoa e o histórico (de fato)"), ("optout", "não contatar mais")):
        sub = contact_commands.add_parser(name, help=text)
        sub.add_argument("id", type=int)
    contact_parser.set_defaults(func=cmd_contact)

    outreach_parser = commands.add_parser("outreach", help="abordagens: rascunhos, registro e follow-up")
    outreach_commands = outreach_parser.add_subparsers(dest="outreach_command", required=True)
    draft_parser = outreach_commands.add_parser("draft", help="quem procurar e rascunhos para uma vaga")
    draft_parser.add_argument("job_id", type=int)
    draft_parser.add_argument("--contact", type=int, default=None, help="contato que vai ler (opcional)")
    draft_parser.add_argument("--min-score", type=int, default=None, help="padrão: min_score do settings")
    sent_parser = outreach_commands.add_parser("sent", help="registra uma mensagem que você enviou")
    sent_parser.add_argument("contact_id", type=int)
    sent_parser.add_argument("--channel", required=True, choices=("email", "linkedin"))
    sent_parser.add_argument("--job", type=int, default=None)
    sent_parser.add_argument("--kind", default="", choices=("", *outreach.KINDS))
    replied_parser = outreach_commands.add_parser("replied", help="a pessoa respondeu")
    replied_parser.add_argument("contact_id", type=int)
    outreach_commands.add_parser("due", help="follow-ups vencidos e o limite da semana")
    outreach_parser.set_defaults(func=cmd_outreach)

    gaps_parser = commands.add_parser("gaps", help="lacunas das vagas avaliadas e plano de melhoria")
    gaps_parser.add_argument("--min-score", type=int, default=None,
                             help=f"vagas a partir deste score (padrão {gaps.DEFAULT_MIN_SCORE})")
    gaps_parser.add_argument("--no-llm", action="store_true", help="sem Claude: sem agrupar e sem sugestões novas")
    gaps_parser.set_defaults(func=cmd_gaps)

    plan_parser = commands.add_parser("plan", help="acompanha o plano de melhoria")
    plan_commands = plan_parser.add_subparsers(dest="plan_command", required=True)
    plan_commands.add_parser("list", help="itens do plano e o estado de cada um")
    for name, text in (("start", "marca como começado"), ("drop", "descarta o item")):
        sub = plan_commands.add_parser(name, help=text)
        sub.add_argument("id", type=int)
    done_parser = plan_commands.add_parser("done", help="marca como concluído")
    done_parser.add_argument("id", type=int)
    done_parser.add_argument("--link", default="", help="repositório, demo ou certificado")
    scaffold_parser = plan_commands.add_parser("scaffold", help="cria o esqueleto do projeto fora deste repositório")
    scaffold_parser.add_argument("id", type=int)
    scaffold_parser.add_argument("folder")
    plan_parser.set_defaults(func=cmd_plan)

    presence_parser = commands.add_parser("presence", help="rascunhos de LinkedIn e checklists de LinkedIn e GitHub")
    presence_parser.add_argument("--no-drafts", action="store_true", help="só os checklists, sem chamar o Claude")
    presence_parser.add_argument("--no-github", action="store_true", help="não lê o GitHub")
    presence_parser.set_defaults(func=cmd_presence)

    cv_parser = commands.add_parser("cv", help="currículo: auditoria de leitura por ATS e de conteúdo")
    cv_actions = cv_parser.add_subparsers(dest="action", required=True)
    cv_actions.add_parser("audit", help="gera reports/cv-auditoria.md com problemas e perguntas")
    cv_parser.set_defaults(func=cmd_cv)

    fact_parser = commands.add_parser("fact", help="fatos verdadeiros que não estão no currículo")
    fact_actions = fact_parser.add_subparsers(dest="action", required=True)
    fact_add = fact_actions.add_parser("add", help="registra um fato confirmado por você")
    fact_add.add_argument("text")
    fact_add.add_argument("--evidence", help="link ou arquivo que comprova o fato")
    fact_actions.add_parser("list", help="lista os fatos confirmados")
    fact_remove = fact_actions.add_parser("remove", help="apaga um fato pelo número da lista")
    fact_remove.add_argument("number", type=int)
    fact_parser.set_defaults(func=cmd_fact)

    company_parser = commands.add_parser("company", help="empresas-alvo: detecta o sistema de vagas e acompanha")
    company_actions = company_parser.add_subparsers(dest="action", required=True)
    company_add = company_actions.add_parser("add", help="acrescenta pela URL da página de carreiras")
    company_add.add_argument("url")
    company_add.add_argument("--name", help="nome da empresa (padrão: o nome no sistema de vagas)")
    company_actions.add_parser("list", help="lista as empresas e se são monitoradas")
    company_actions.add_parser("sync", help="acrescenta as target_companies do profile.yaml que têm careers_url")
    company_remove = company_actions.add_parser("remove", help="tira da lista")
    company_remove.add_argument("id", type=int)
    company_parser.set_defaults(func=cmd_company)

    login_parser = commands.add_parser("login", help="abre o navegador para você entrar em um portal")
    login_parser.add_argument("url")
    login_parser.set_defaults(func=cmd_login)
    return parser


def main(argv: list[str] | None = None) -> int:
    # O console do Windows usa cp1252 por padrão e quebraria acentos e símbolos.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ConfigError, LLMError) as exc:
        print(f"[ERRO] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
