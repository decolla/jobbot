"""Filtro rápido por regras, antes de gastar uma chamada ao Claude."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from jobbot.geo import places_in, without_places
from jobbot.models import Job, strip_accents
from jobbot.profile import Profile

# Níveis reconhecidos no título (pt, en, es). O título pode ter mais de um ("Júnior/Pleno"): basta um no perfil.
LEVELS = {
    "estagio": re.compile(r"estagi|\bintern\b|\binternship\b|\baprendiz\b|\bpasante\b|\bpracticante\b|\bbecari[oa]\b"),
    "trainee": re.compile(r"\btrainee\b"),
    "junior": re.compile(r"\bjunior\b|\bjr\b|entry[- ]level"),
    "pleno": re.compile(r"\bpleno\b|\bpl\b(?!/)|\bmid\b|\bmiddle\b|semi[- ]?senior|\bssr\b|\bii\b"),
    "senior": re.compile(
        r"(?<!semi )(?<!semi-)(?<!semi)\bsenior\b|\bsr\b|\bstaff\b|\bprincipal\b|\bespecialista\b|\bspecialist\b|"
        r"\biii\b|\biv\b|"
        # "Master" é nível na CI&T e em outras; "Master Data" é uma área.
        r"\bmaster\b(?!\s+data)"
    ),
    "lider": re.compile(
        r"\blead\b|\blider\b|\bhead\b|\bgerente\b|\bmanager\b|\bcoordenador[a]?\b|\bdiretor[a]?\b|\bdirector\b|"
        r"\barquitet[oa]\b|\barchitect\b"
    ),
}
# Quem busca júnior sempre aceitou trainee (antes os dois eram um nível só).
IMPLIED_LEVELS = {"junior": {"trainee"}}
# Elegibilidade para vaga afirmativa é decisão pessoal: o jobbot não declara nada em nome do usuário.
AFFIRMATIVE = re.compile(
    r"afirmativ|exclusiv\w*\b.*\b(pcd|pessoas|mulher|negr|trans|lgbt|deficien)|\bpcd\b|comunidade negra|pessoas com deficiencia"
)
# Tipo de contrato escrito no título ("Desenvolvedor (PJ)"). Na descrição fica para o Claude: o texto institucional
# cita CLT, PJ e estágio por motivos demais.
CONTRACTS = {
    "estagio": re.compile(r"estagi"),
    "clt": re.compile(r"\bclt\b"),
    "pj": re.compile(r"\bpj\b|pessoa juridica"),
    "temporario": re.compile(r"temporari|\btemporary\b"),
    "freelance": re.compile(r"\bfreela\b|freelanc"),
}
YEARS = [
    re.compile(r"(\d{1,2})\s*\+?\s*(?:anos?|years?|yrs?)\s+(?:de\s+|of\s+)?(?:experiencia|experience|atuacao|vivencia)"),
    re.compile(r"(?:experiencia|experience|vivencia)\s+(?:minima\s+)?(?:de|of)\s+(\d{1,2})\s*\+?\s*(?:anos?|years?)"),
    re.compile(r"minimo\s+de\s+(\d{1,2})\s*anos?"),
    re.compile(r"at least\s+(\d{1,2})\s*years?"),
    re.compile(r"(\d{1,2})\s*\+\s*(?:anos?|years?)"),
]
# Faixa ("2 a 4 anos", "2-4 years", "between 1 and 3 years"): o requisito é o mínimo. "e"/"and" só depois de
# "entre"/"between", para "Java 8 e 2 anos" não virar faixa.
YEAR_RANGE = re.compile(
    r"\b(?:(?:entre|between)\s+(\d{1,2})\s*(?:e|and)|(\d{1,2})\s*(?:-|–|to|a|ate))\s*(\d{1,2})"
    r"(?=\s*\+?\s*(?:anos?|years?|yrs?)\b)"
)
# Textos institucionais citam o tempo de casa da empresa, como "com 30 anos de experiência".
MAX_PLAUSIBLE_YEARS = 15
COMPANY_CONTEXT = re.compile(r"\b(temos|somos|empresa|companhia|nossa|nosso|ja sao|acumulamos)\b[^.]{0,40}$")
STACK_TERMS_IN_DESCRIPTION = 2


@dataclass(frozen=True)
class RuleResult:
    passed: bool
    reason: str = ""


def _plural(plain_term: str) -> str:
    """Plural opcional: "developers", "desenvolvedores". Só "s" nos outros, para "go" não casar com "goes"."""
    last = plain_term[-1:]
    if last in ("r", "z"):
        return "(?:es|s)?"
    return "s?" if last.isalpha() and last != "s" else ""


def _has_term(term: str, plain_text: str) -> bool:
    plain_term = strip_accents(term)
    pattern = rf"(?<![a-z0-9]){re.escape(plain_term)}{_plural(plain_term)}(?![a-z0-9])"
    return re.search(pattern, plain_text) is not None


def _range_minimum(match: re.Match) -> str:
    low, high = int(match.group(1) or match.group(2)), int(match.group(3))
    return str(low) if low < high else match.group(0)


def years_required(text: str) -> int:
    plain = YEAR_RANGE.sub(_range_minimum, strip_accents(text))
    required = 0
    for pattern in YEARS:
        for match in pattern.finditer(plain):
            years = int(match.group(1))
            about_company = COMPANY_CONTEXT.search(plain[max(0, match.start() - 60):match.start()])
            if years <= MAX_PLAUSIBLE_YEARS and not about_company:
                required = max(required, years)
    return required


def title_levels(plain_title: str) -> list[str]:
    return [level for level, pattern in LEVELS.items() if pattern.search(plain_title)]


def wanted_levels(profile: Profile) -> set[str]:
    wanted = set(profile.seniority)
    for level in profile.seniority:
        wanted |= IMPLIED_LEVELS.get(level, set())
    return wanted


def _seniority_problem(plain_title: str, profile: Profile) -> str | None:
    found = title_levels(plain_title)
    if found and not set(found) & wanted_levels(profile):
        return f"senioridade fora do perfil: {', '.join(found)}"
    return None


def _location_problem(job: Job, plain_title: str, profile: Profile, today: date) -> str | None:
    prefs = profile.locations
    allowed = {"remote": prefs.remote, "hybrid": prefs.hybrid, "onsite": prefs.onsite, "unknown": True}
    if not allowed[job.modality]:
        return f"modalidade fora do perfil: {job.modality}"
    plain = strip_accents(job.location)
    if not plain:
        return None
    countries, anywhere = places_in(job.location)
    if countries and not anywhere and not countries & set(prefs.countries):
        return f"local fora dos seus países: {job.location}"
    if job.modality == "remote" or not without_places(job.location):
        return None
    if any(strip_accents(city) in plain for city in prefs.cities):
        return None
    relocation = prefs.relocation
    if any(strip_accents(city) in plain for city in relocation.cities):
        # A mudança só vale a partir de relocation.after (a formatura, por exemplo). Antes disso, só passa trainee:
        # o programa abre inscrição meses antes, e a turma pode começar depois da mudança.
        before = relocation.after and today.isoformat()[:len(relocation.after)] < relocation.after
        if before and "trainee" not in title_levels(plain_title):
            return f"mudança só a partir de {relocation.after}: {job.location}"
        return None
    return f"fora das suas cidades: {job.location}"


def _contract_problem(plain_title: str, profile: Profile) -> str | None:
    if not profile.contract_types:
        return None
    found = [kind for kind, pattern in CONTRACTS.items() if pattern.search(plain_title)]
    if found and not set(found) & set(profile.contract_types):
        return f"tipo de contrato fora do perfil: {', '.join(found)}"
    return None


def _keyword_match(job: Job, plain_title: str, profile: Profile) -> bool:
    title_terms = [*profile.keywords.positive, *profile.target_roles, *profile.role_synonyms]
    if not title_terms and not profile.stack:
        return True
    if any(_has_term(term, plain_title) for term in title_terms):
        return True
    plain_description = strip_accents(job.description)
    return sum(_has_term(term, plain_description) for term in profile.stack) >= STACK_TERMS_IN_DESCRIPTION


def evaluate(job: Job, profile: Profile, today: date | None = None) -> RuleResult:
    plain_title = strip_accents(job.title)
    plain_text = f"{plain_title}\n{strip_accents(job.description)}"
    for term in profile.dealbreakers:
        if _has_term(term, plain_text):
            return RuleResult(False, f"critério eliminatório seu: {term}")
    if AFFIRMATIVE.search(plain_title):
        return RuleResult(False, "vaga afirmativa: avalie sua elegibilidade e use jobbot add se for o seu caso")
    for term in profile.keywords.negative:
        if _has_term(term, plain_title):
            return RuleResult(False, f"palavra negativa no título: {term}")
    problem = (_seniority_problem(plain_title, profile) or _contract_problem(plain_title, profile)
               or _location_problem(job, plain_title, profile, today or date.today()))
    if problem:
        return RuleResult(False, problem)
    years = years_required(job.description)
    if years > profile.max_years_required:
        return RuleResult(False, f"exige {years} anos de experiência")
    if not _keyword_match(job, plain_title, profile):
        return RuleResult(False, "nenhuma palavra-chave do perfil")
    return RuleResult(True)
