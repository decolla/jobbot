"""Presença online: rascunhos para o LinkedIn e checklists de LinkedIn e GitHub.

Os rascunhos (headline, "Sobre", ideias de post) saem do Claude e passam pela mesma conferência das cartas:
cada texto cita trechos literais dos seus documentos, e número ou nome que não esteja neles derruba o texto.
O GitHub é lido pela API pública (só leitura, sem login). O LinkedIn não é lido: os termos de uso proíbem
automação, então o checklist dele é para você conferir. Nada é publicado: tudo fica no relatório.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, Field

from jobbot.apply.text_tailor import unsupported_terms
from jobbot.cv.audit import MONTH_NAMES
from jobbot.models import match_key
from jobbot.profile import Profile
from jobbot.sources.base import PoliteClient, SourceError

# Limites do editor do LinkedIn (220 e 2.600 caracteres; conferidos em fontes públicas em 2026-12).
HEADLINE_LIMIT = 220
ABOUT_LIMIT = 2600
ABOUT_PREVIEW = 250  # o "ver mais" corta o Sobre por volta daqui
POST_LIMIT = 1200
STALE_DAYS = 90
MAX_READMES = 6
API = "https://api.github.com"
# Palavras de intenção que abrem uma parte do headline ("| Procuro estágio"). Não afirmam fato, mas a maiúscula
# depois do "|" as faria passar por nome próprio na conferência. Nomes técnicos continuam conferidos.
INTENT_WORDS = re.compile(r"\b(?:Procuro|Procurando|Busco|Buscando|Aberto|Aberta|Seeking|Looking|Open|Abierto|Abierta)\b")

SYSTEM = (
    "Você escreve o perfil profissional de um candidato no LinkedIn usando somente os fatos de <fatos>. "
    "Não invente nem exagere experiências, números, cargos, empresas, ferramentas ou resultados. "
    "Os cargos buscados são o que ele procura, não o que ele já é. Não use títulos que inflam a experiência, "
    "como especialista, sênior, expert ou experiência sólida. Escreva em frases diretas, sem clichês."
)


class Draft(BaseModel):
    language: Literal["pt", "en"]
    text: str
    evidence: list[str] = Field(description="Trechos copiados literalmente de <fatos> que sustentam o texto")


class PostIdea(BaseModel):
    title: str
    outline: str = Field(description="De 3 a 5 frases do que o post diz, na primeira pessoa")
    evidence: list[str] = Field(description="Trechos copiados literalmente de <fatos>")


class PresenceDrafts(BaseModel):
    headlines: list[Draft] = Field(description=f"3 headlines: 2 em português e 1 em inglês, até {HEADLINE_LIMIT} caracteres")
    about: list[Draft] = Field(description=f"2 textos para o Sobre: 1 em português e 1 em inglês, até {ABOUT_LIMIT} caracteres")
    posts: list[PostIdea] = Field(description="3 ideias de post, cada uma a partir de um fato real diferente")


@dataclass
class PresenceResult:
    headlines: list[Draft] = field(default_factory=list)
    about: list[Draft] = field(default_factory=list)
    posts: list[PostIdea] = field(default_factory=list)
    dropped: list[tuple[str, str, str]] = field(default_factory=list)  # (tipo, começo do texto, motivo)

    @property
    def kept(self) -> int:
        return len(self.headlines) + len(self.about) + len(self.posts)


def _problem(text: str, evidence: list[str], facts: str, limit: int) -> str | None:
    if not evidence:
        return "sem evidência"
    facts_key = match_key(facts)
    missing = [quote for quote in evidence if match_key(quote) not in facts_key]
    if missing:
        return f"evidência que não está nos documentos: {missing[0]!r}"
    unsupported = unsupported_terms(INTENT_WORDS.sub(lambda word: word.group(0).lower(), text), facts)
    if unsupported:
        return f"fora dos documentos: {', '.join(unsupported)}"
    if len(text) > limit:
        return f"passa de {limit} caracteres ({len(text)})"
    return None


def _verify(drafts: PresenceDrafts, facts: str) -> PresenceResult:
    result = PresenceResult()
    for kind, items, limit in (("headline", drafts.headlines, HEADLINE_LIMIT), ("sobre", drafts.about, ABOUT_LIMIT)):
        for draft in items:
            problem = _problem(draft.text, draft.evidence, facts, limit)
            if problem:
                result.dropped.append((kind, draft.text[:60], problem))
            else:
                getattr(result, "headlines" if kind == "headline" else "about").append(draft)
    for post in drafts.posts:
        problem = _problem(f"{post.title}. {post.outline}", post.evidence, facts, POST_LIMIT)
        if problem:
            result.dropped.append(("post", post.title[:60], problem))
        else:
            result.posts.append(post)
    return result


def _prompt(facts: str, profile: Profile, problems: list[str]) -> str:
    roles = ", ".join(profile.target_roles) or f"vagas de {profile.area} nos níveis {', '.join(profile.seniority)}"
    feedback = ""
    if problems:
        feedback = ("\n\nA tentativa anterior teve textos recusados. Refaça todos sem acrescentar fatos:\n- "
                    + "\n- ".join(problems))
    return (
        f"Área: {profile.area}. O que ele busca: {roles}.\n"
        f"Escreva 3 headlines para o LinkedIn (2 em português, 1 em inglês; até {HEADLINE_LIMIT} caracteres), "
        f"2 textos para a seção Sobre (1 em português, 1 em inglês; até {ABOUT_LIMIT} caracteres; as duas primeiras "
        "linhas dizem o que ele faz e o que procura, porque o resto fica escondido atrás do \"ver mais\") e 3 ideias "
        "de post a partir de fatos reais diferentes: algo que ele construiu, aprendeu ou resolveu. "
        "Regras de estilo: escreva na primeira pessoa; o Sobre não é o currículo colado em bullets, e sim três "
        "parágrafos curtos (o que faço e o que procuro; dois ou três destaques; stack e como falar comigo). "
        "Cite cada cargo com o nível real que está nos fatos. Evite quantidades vagas (\"milhares\", \"duas vezes\") "
        "quando os fatos não trazem o número exato, e adjetivos sem prova (robusto, escalável). Tipo de contrato, "
        "autorização de trabalho e mudança de cidade ficam para a conversa com o recrutador, fora do perfil.\n"
        "Para cada texto, liste em evidence os trechos copiados literalmente de <fatos>.\n\n"
        f"<fatos>\n{facts}\n</fatos>{feedback}"
    )


def build_drafts(facts: str, profile: Profile, llm, model: str) -> PresenceResult:
    """Pede os rascunhos e confere cada um. Se algum cair, tenta de novo explicando o motivo e fica com a melhor."""
    best: PresenceResult | None = None
    problems: list[str] = []
    for _ in range(2):
        result = _verify(llm.ask(_prompt(facts, profile, problems), PresenceDrafts, model=model, system=SYSTEM), facts)
        if best is None or result.kept > best.kept:
            best = result
        if not result.dropped:
            break
        problems = [f"{kind} \"{start}\": {reason}" for kind, start, reason in result.dropped]
    return best


# GitHub

def github_user(url: str) -> str:
    match = re.search(r"github\.com/([A-Za-z0-9-]+)", url or "")
    return match.group(1) if match else ""


@dataclass
class GithubSnapshot:
    user: str
    account: dict = field(default_factory=dict)
    repos: list[dict] = field(default_factory=list)
    profile_readme: bool = False
    readmes: dict[str, bool] = field(default_factory=dict)  # repositório próprio -> tem README
    error: str = ""


def _exists(http: PoliteClient, url: str) -> bool:
    try:
        http.get(url)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return False
        raise
    return True


def fetch_github(http: PoliteClient, user: str) -> GithubSnapshot:
    """Conta, repositórios e READMEs pela API pública. Erro de rede ou bloqueio vira aviso, não exceção."""
    try:
        account = http.get(f"{API}/users/{user}").json()
        repos = http.get(f"{API}/users/{user}/repos", params={"per_page": 100, "sort": "pushed", "type": "owner"}).json()
        own = [repo for repo in repos if not repo.get("fork")]
        profile_readme = _exists(http, f"{API}/repos/{user}/{user}/readme")
        readmes = {repo["name"]: _exists(http, f"{API}/repos/{user}/{repo['name']}/readme")
                   for repo in own[:MAX_READMES] if repo["name"].lower() != user.lower()}
    except (SourceError, httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        return GithubSnapshot(user, error=str(exc))
    return GithubSnapshot(user, account, repos, profile_readme, readmes)


@dataclass
class CheckItem:
    code: str
    ok: bool | None  # None: o jobbot não consegue conferir, fica com você
    text: str
    detail: str = ""


def _normalize_url(url: str) -> str:
    return re.sub(r"^(?:https?://)?(?:www\.)?|/+$", "", (url or "").strip().lower())


def github_checklist(snapshot: GithubSnapshot, profile: Profile, today: date) -> list[CheckItem]:
    if snapshot.error:
        return []
    account, user = snapshot.account, snapshot.user
    own = [repo for repo in snapshot.repos if not repo.get("fork") and repo["name"].lower() != user.lower()]
    items = [CheckItem("bio", bool((account.get("bio") or "").strip()),
                       "Bio de uma linha: o que você faz e com qual stack principal.")]
    portfolio = _normalize_url(profile.personal.portfolio)
    if portfolio:
        items.append(CheckItem("website", portfolio in _normalize_url(account.get("blog") or ""),
                               f"Campo Website apontando para o portfólio ({portfolio})."))
    items.append(CheckItem("profile_readme", snapshot.profile_readme,
                           f"README de perfil (repositório {user}/{user}): quem você é, o que procura e 3 projetos com "
                           "link."))
    items.append(CheckItem("own_repos", bool(own), f"Repositórios próprios públicos: {len(own)}."))
    without_description = [repo["name"] for repo in own if not (repo.get("description") or "").strip()]
    items.append(CheckItem("descriptions", not without_description,
                           "Descrição de uma linha em cada repositório próprio (o que faz e com o quê).",
                           ", ".join(without_description)))
    without_readme = [name for name, has in snapshot.readmes.items() if not has]
    items.append(CheckItem("readmes", not without_readme,
                           "README nos repositórios mais recentes: problema, como rodar, prints e o que você fez.",
                           ", ".join(without_readme)))
    without_topics = [repo["name"] for repo in own if not repo.get("topics")]
    items.append(CheckItem("topics", not without_topics, "Topics (tags) com a stack de cada repositório.",
                           ", ".join(without_topics)))
    pushed = [datetime.fromisoformat(repo["pushed_at"].replace("Z", "+00:00")).date()
              for repo in own if repo.get("pushed_at")]
    days = (today - max(pushed)).days if pushed else None
    items.append(CheckItem("activity", days is not None and days <= STALE_DAYS,
                           "Atividade pública recente." if days is not None and days <= STALE_DAYS else
                           f"Sem push público há {days} dias." if days is not None else "Sem push público."))
    forks = len(snapshot.repos) - len(own)
    if forks > len(own):
        items.append(CheckItem("forks", False, f"{forks} forks contra {len(own)} repositórios seus: os forks "
                                               "escondem o que é seu. Arquive ou deixe só os seus em destaque."))
    items.append(CheckItem("pin", None, "Fixe (Pin) de 4 a 6 repositórios que provam o currículo. A API pública não "
                                        "mostra os fixados: confira no seu perfil."))
    return items


# LinkedIn

def linkedin_checklist(profile: Profile) -> list[CheckItem]:
    personal = profile.personal
    items = [CheckItem("custom_url", bool(personal.linkedin),
                       f"URL personalizada: {_normalize_url(personal.linkedin)}." if personal.linkedin else
                       "Crie uma URL personalizada (linkedin.com/in/seu-nome) e ponha no currículo."),
             CheckItem("headline", None, "Headline: use um dos rascunhos acima (o padrão do LinkedIn é só o cargo atual)."),
             CheckItem("about", None, f"Sobre: as primeiras ~{ABOUT_PREVIEW} letras aparecem antes do \"ver mais\"; "
                                      "comece pelo que você faz e o que procura."),
             CheckItem("experience", None, "Experiência: o mesmo cargo, nível e datas do currículo "
                                           "(veja reports/cv-auditoria.md).")]
    for entry in profile.education:
        if re.fullmatch(r"\d{4}-\d{2}", entry.expected_graduation):
            month = MONTH_NAMES["pt"][int(entry.expected_graduation[5:]) - 1]
            items.append(CheckItem("education", None, f"Formação: {entry.course} com a data de término prevista "
                                                      f"({month} de {entry.expected_graduation[:4]})."))
            break
    if profile.stack:
        items.append(CheckItem("skills", None, "Principais competências (até 5, no Sobre): as que as vagas que você "
                                               "quer mais pedem (veja os requisitos em reports/cv-auditoria.md), entre "
                                               f"{', '.join(profile.stack[:8])}."))
    items.append(CheckItem("featured", None, "Destaques: o projeto com link e o certificado mais fortes."))
    if profile.languages:
        items.append(CheckItem("languages", None, f"Idiomas com o nível real: {', '.join(profile.languages)}."))
    cities = ", ".join(profile.locations.cities)
    items.append(CheckItem("open_to_work", None,
                           "Aberto a trabalho com \"Somente recrutadores\" (discreto), cargos-alvo e locais"
                           + (f" ({cities}" + (", remoto)" if profile.locations.remote else ")") if cities else "") + "."))
    items.append(CheckItem("recommendations", None, "Uma ou duas recomendações de quem acompanhou seu trabalho "
                                                    "(orientador, supervisor, colega de projeto)."))
    return items


# Relatório

def _check(item: CheckItem) -> str:
    mark = {True: "[x]", False: "[ ]", None: "[ ]"}[item.ok]
    suffix = "" if item.ok is not False else " ← falta"
    detail = f" ({item.detail})" if item.detail else ""
    return f"- {mark} {item.text}{detail}{suffix}"


def render(result: PresenceResult | None, snapshot: GithubSnapshot | None, profile: Profile, today: date) -> str:
    lines = [
        f"# Presença online ({today.isoformat()})",
        "",
        "Rascunhos e checklists para você revisar. Nada é publicado pelo jobbot: copie o que quiser para o LinkedIn",
        "e o GitHub. Os rascunhos só usam fatos dos seus documentos; se um fato faltar, registre com",
        "`jobbot fact add` e rode `jobbot presence` de novo.",
        "",
    ]
    if result is None:
        lines += ["Sem rascunhos nesta rodada (use `jobbot presence` sem `--no-drafts` para gerar).", ""]
    else:
        lines += ["## Headline", ""]
        lines += [f"- ({d.language}) {d.text} ({len(d.text)}/{HEADLINE_LIMIT})" for d in result.headlines]
        lines += ["", "## Sobre", ""]
        for draft in result.about:
            preview = draft.text[:ABOUT_PREVIEW].rsplit(" ", 1)[0]
            lines += [f"### {draft.language} ({len(draft.text)}/{ABOUT_LIMIT})", "", draft.text, "",
                      f"_Antes do \"ver mais\": \"{preview}…\"_", ""]
        lines += ["## Ideias de post", "",
                  "Um post curto por mês sobre algo que você fez ou aprendeu mostra trabalho real a quem procura.",
                  "Antes de postar sobre trabalho do estágio ou do emprego, confirme com o seu supervisor o que pode ser",
                  "público (nome de sistema, números, clientes, prints).", ""]
        for post in result.posts:
            lines += [f"- **{post.title}**: {post.outline}",
                      "  Base: " + " · ".join(f'"{" ".join(q.split())}"' for q in post.evidence)]
        if result.dropped:
            lines += ["", "### Descartados pela conferência", ""]
            lines += [f"- {kind} \"{start}\": {reason}" for kind, start, reason in result.dropped]
        lines.append("")
    lines += ["## LinkedIn", "", "O jobbot não acessa o LinkedIn (os termos proíbem automação). Confira você:", ""]
    lines += [_check(item) for item in linkedin_checklist(profile)]
    lines += ["", "## GitHub", ""]
    if snapshot is None:
        lines.append("Não conferido nesta rodada." if profile.personal.github else
                     "Sem GitHub no perfil (personal.github).")
    elif snapshot.error:
        lines.append(f"Não foi possível ler o GitHub de {snapshot.user}: {snapshot.error}")
    else:
        lines.append(f"Conta {snapshot.user}, lida pela API pública em {today.isoformat()}:")
        lines.append("")
        lines += [_check(item) for item in github_checklist(snapshot, profile, today)]
    lines.append("")
    return "\n".join(lines)


def presence_path(root: Path) -> Path:
    return root / "reports" / "presenca-online.md"


def write_presence(root: Path, text: str) -> Path:
    path = presence_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path
