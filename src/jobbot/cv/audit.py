"""Auditoria do currículo: o que um ATS lê, o que o recrutador desconta e o que diverge do seu perfil.

Tudo aqui é determinístico, sem o Claude. O currículo é lido por dois leitores quando o Poppler (pdftotext)
está instalado: o pypdf, que o jobbot usa, e o Poppler, comum em sistemas de vagas. O que aparece nos dois é
problema do arquivo; o que aparece só no pypdf depende do leitor de cada ATS.

A auditoria não reescreve o currículo. Cada ponto fraco de conteúdo vira uma pergunta: só fatos que você
confirmar entram nos textos (`jobbot fact add`).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from xml.etree import ElementTree

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from jobbot.models import detect_language, match_key, strip_accents
from jobbot.profile import ConfigError, Profile, clean_pdf_text, read_document_text
from jobbot.scoring.evaluation import IMPORTANCE_LABELS, IMPORTANCE_ORDER
from jobbot.scoring.rules import title_levels

SEVERITIES = ("alta", "media", "baixa")
SEVERITY_LABELS = {"alta": "Alta", "media": "Média", "baixa": "Baixa"}
MIN_TEXT_CHARS = 40
MAX_PAGES = 2
LONG_STATEMENT = 260
MAX_GAPS = 15


@dataclass
class CvDocument:
    name: str
    text: str  # o que o jobbot lê (pypdf, com os acentos do LaTeX corrigidos)
    raw_text: str = ""  # pypdf sem correção, para ver se os acentos vêm em pedaços
    second_text: str = ""  # Poppler; vazio se não estiver instalado ou se o arquivo não for PDF
    pages: int | None = None
    images: int = 0
    links: list[str] = field(default_factory=list)
    latex: bool = False


@dataclass
class Finding:
    code: str
    severity: str
    title: str
    document: str = ""
    detail: str = ""
    examples: list[str] = field(default_factory=list)
    question: str = ""
    fix: str = ""


@dataclass
class Sections:
    parts: dict[str, list[str]]
    split: list[str]  # títulos que o leitor partiu ("CER TIFICAÇÕES")


@dataclass
class RequirementGap:
    requirement: str
    jobs: int
    importance: str


# Leitura dos arquivos

LATEX = re.compile(r"\b(?:pdf|xe|lua)?(?:la)?tex\b", re.I)
WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
RELS_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def poppler_text(path: Path) -> str:
    """Segunda leitura com o Poppler (pdftotext). Vazia se ele não estiver instalado."""
    if path.suffix.lower() != ".pdf" or not shutil.which("pdftotext"):
        return ""
    try:
        process = subprocess.run(["pdftotext", "-enc", "UTF-8", str(path), "-"], capture_output=True, text=True,
                                 encoding="utf-8", timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return process.stdout if process.returncode == 0 else ""


def load_document(path: Path, second_reader=poppler_text) -> CvDocument:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return _load_docx(path)
    if suffix != ".pdf":
        return CvDocument(name=path.name, text=read_document_text(path))  # erro de formato vem daqui
    try:
        reader = PdfReader(path)
        raw = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
        images, links = 0, []
        for page in reader.pages:
            try:
                images += len(page.images)
            except (PyPdfError, KeyError, ValueError):
                pass
            for annotation in page.get("/Annots") or []:
                action = annotation.get_object().get("/A")
                uri = action.get_object().get("/URI") if action else None
                if uri:
                    links.append(str(uri))
        metadata = reader.metadata or {}
        made_by = f"{metadata.get('/Creator', '')} {metadata.get('/Producer', '')}"
        pages = len(reader.pages)
    except (OSError, KeyError, PyPdfError) as exc:
        raise ConfigError(f"não foi possível ler {path.name}: {exc}") from exc
    return CvDocument(name=path.name, text=clean_pdf_text(raw), raw_text=raw, second_text=second_reader(path),
                      pages=pages, images=images, links=links, latex=bool(LATEX.search(made_by)))


def _load_docx(path: Path) -> CvDocument:
    text = read_document_text(path)
    links, images = [], 0
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        images = sum(name.startswith("word/media/") for name in names)
        if "word/_rels/document.xml.rels" in names:
            rels = ElementTree.fromstring(z.read("word/_rels/document.xml.rels"))
            links = [rel.get("Target", "") for rel in rels.iter(f"{RELS_NS}Relationship")
                     if rel.get("Type", "").endswith("/hyperlink")]
    return CvDocument(name=path.name, text=text, raw_text=text, images=images, links=links)


# Texto: comparação sem acentos preservando as posições, para mostrar o trecho original

def _fold(text: str) -> str:
    """strip_accents caractere por caractere: mesmo tamanho do original."""
    folded = []
    for char in text:
        base = "".join(c for c in unicodedata.normalize("NFKD", char) if not unicodedata.combining(c)).lower()
        folded.append(base[0] if base else char.lower())
    return "".join(folded)


def _flat(text: str) -> str:
    return " ".join(text.split())


def _snippet(flat: str, start: int, end: int, margin: int = 25) -> str:
    """O trecho em volta, sem cortar palavra e sem passar para o bullet vizinho."""
    first = flat.rfind("•", 0, start) + 1
    left = max(first, start - margin)
    if left > first:
        left = flat.rfind(" ", first, left) + 1 or first
    last = flat.find("•", end)
    last = len(flat) if last < 0 else last
    right = min(last, end + margin)
    if right < last:
        space = flat.find(" ", right, last)
        right = space if space >= 0 else last
    return ("…" if left else "") + flat[left:right].strip() + ("…" if right < len(flat) else "")


# Seções

HEADINGS = {
    "summary": ["objetivo", "objetivo profissional", "resumo", "resumo profissional", "perfil", "perfil profissional",
                "sobre", "sobre mim", "objective", "summary", "professional summary", "profile", "about", "about me",
                "resumen", "perfil profesional"],
    "education": ["educacao", "formacao", "formacao academica", "education", "educacion", "formacion",
                  "formacion academica", "academic background"],
    "experience": ["experiencia", "experiencias", "experiencia profissional", "experiencias profissionais",
                   "experience", "work experience", "professional experience", "experiencia laboral",
                   "experiencia profesional", "historico profissional", "employment"],
    "skills": ["competencias", "habilidades", "conhecimentos", "competencias tecnicas", "habilidades tecnicas",
               "skills", "technical skills", "tecnologias", "technologies"],
    "projects": ["projetos", "projetos pessoais", "projects", "personal projects", "proyectos"],
    "certifications": ["certificacoes", "certificados", "certifications", "certificates", "certificaciones",
                       "cursos", "courses", "licenses"],
    "languages": ["idiomas", "languages", "linguas"],
    "other": ["lideranca", "leadership", "atividades", "activities", "voluntariado", "volunteering", "premios",
              "awards", "publicacoes", "publications", "extracurriculares", "extracurricular"],
}
PHRASE_KIND = {phrase: kind for kind, phrases in HEADINGS.items() for phrase in phrases}
WORD_KIND: dict[str, str] = {}
for _phrase, _kind in PHRASE_KIND.items():
    WORD_KIND.setdefault(_phrase.split()[0], _kind)
HEADING_WORDS = {word for phrase in PHRASE_KIND for word in phrase.split()}
CONNECTORS = {"e", "and", "y", "de", "of"}


def _heading(line: str) -> tuple[str, bool] | None:
    """(tipo da seção, título partido?) se a linha é um título de seção."""
    stripped = line.strip()
    letters = [c for c in stripped if c.isalpha()]
    if not letters or len(stripped) > 50:
        return None
    tokens = re.findall(r"[a-z]+", strip_accents(stripped.replace("&", " e ")))
    words, split, i = [], False, 0
    while i < len(tokens):
        for size in (1, 2, 3):
            joined = "".join(tokens[i:i + size])
            if i + size <= len(tokens) and (joined in HEADING_WORDS or (size == 1 and joined in CONNECTORS)):
                if joined not in CONNECTORS:
                    words.append(joined)
                split = split or size > 1
                i += size
                break
        else:
            return None
    if not words:
        return None
    phrase = " ".join(words)
    # Título em maiúsculas, ou a linha inteira é um título conhecido ("Experiência Profissional").
    if not all(c.isupper() for c in letters) and phrase not in PHRASE_KIND:
        return None
    return PHRASE_KIND.get(phrase) or WORD_KIND[words[0]], split


def parse_sections(text: str) -> Sections:
    parts: dict[str, list[str]] = {"header": []}
    split, current = [], "header"
    for line in text.splitlines():
        heading = _heading(line)
        if heading:
            current = heading[0]
            parts.setdefault(current, [])
            if heading[1]:
                split.append(line.strip())
        elif line.strip():
            parts[current].append(line.strip())
    return Sections(parts, split)


# Datas e afirmações (bullets)

MONTHS = ("janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro|"
          "january|february|march|april|may|june|july|august|september|october|november|december|"
          "enero|febrero|marzo|mayo|junio|julio|septiembre|octubre|noviembre|diciembre")
MONTH_ABBR = r"\b(?:jan|fev|feb|mar|abr|apr|mai|jun|jul|ago|aug|set|sep|sept|out|oct|nov|dez|dec)\.?"
DATE = rf"(?:(?:{MONTHS})|{MONTH_ABBR})?\s*(?:de\s+)?(?:\d{{1,2}}/)?(?:19|20)\d{{2}}"
OPEN_END = r"presente|present|atual|atualmente|current|now|hoje|actualidad|o momento"
DATE_RANGE = re.compile(rf"({DATE})\s*(?:-|–|—|\ba\b|\bate\b|\bto\b|\buntil\b|\bhasta\b)\s*({DATE}|{OPEN_END})")
BULLET = re.compile(r"^\s*[•●◦▪\-–*]\s*")
LABEL = re.compile(r"^[A-ZÀ-Ý][^:]{2,90}:")
URL = re.compile(r"https?://|www\.|github\.com/|gitlab\.com/|\.github\.io|\.dev\b|\.app\b", re.I)


@dataclass
class Statement:
    label: str
    text: str


def _statements(lines: list[str]) -> list[Statement]:
    """Os bullets (ou, sem bullets, os parágrafos "Rótulo: texto") de experiência e projetos."""
    has_bullets = any(BULLET.match(line) for line in lines)
    found, current = [], None
    for line in lines:
        starts = BULLET.match(line) or (not has_bullets and LABEL.match(line))
        if DATE_RANGE.search(_fold(line)):
            current = None
        elif starts:
            current = [BULLET.sub("", line)]
            found.append(current)
        elif current is not None:
            if current[-1].endswith("-") and line[:1].islower():
                current[-1] = current[-1][:-1] + line  # palavra quebrada no fim da linha
            else:
                current.append(line)
    statements = []
    for parts in found:
        text = " ".join(parts)
        label = LABEL.match(text)
        statements.append(Statement(label.group(0)[:-1].strip() if label else text[:70], text))
    return statements


# Vocabulário das checagens (pt, en, es)

VAGUE = re.compile(
    r"\b(?:milhares|centenas|dezenas|diversos|diversas|varios|varias|inumeros|inumeras|muitos|muitas|"
    r"thousands|hundreds|dozens|several|numerous|many|miles de|cientos)\b|"
    r"\b(?:(?:quase|cerca de|aproximadamente|ate|almost|nearly|about|up to)\s+)?"
    r"(?:duas|dois|tres|quatro|cinco|dez|two|three|four|five|ten)\s+(?:vezes|times)\b|"
    r"\b(?:(?:quase|almost|nearly)\s+)?(?:twice|dobr\w*|doubl\w*|tripl\w*)"
)
BUZZWORDS = re.compile(
    r"\b(?:robust\w*|escalave(?:l|is)|scalable|alta performance|alto desempenho|alto rendimento|"
    r"high[- ]performance|cutting[- ]edge|state[- ]of[- ]the[- ]art|world[- ]class|inovador\w*|innovative|"
    r"apaixonad\w*|passionate|results[- ]driven|proativ\w*|proactive|dinamic\w*|dynamic)\b"
)
BIG_VERBS = re.compile(r"\b(?:arquitetou|arquitetei|liderou|liderei|chefiou|architected|led|spearheaded|headed)\b")
INFLATED = re.compile(
    r"\b(?:especialista|specialist|expert|senior|experiencia solida|solid experience|vasta experiencia|"
    r"ampla experiencia|extensive experience|experiencia comprovada|proven experience|experienced)\b"
)
LANGUAGE_NAMES = {
    "pt": ("portugues", "portuguese"), "en": ("ingles", "english"), "es": ("espanhol", "spanish", "espanol"),
    "fr": ("frances", "french"), "de": ("alemao", "german", "aleman"), "it": ("italiano", "italian"),
    "ja": ("japones", "japanese"), "zh": ("mandarim", "chines", "chinese", "mandarin"),
    "ko": ("coreano", "korean"), "ru": ("russo", "russian"), "ar": ("arabe", "arabic"),
    "nl": ("holandes", "dutch"), "libras": ("libras",),
}
LANGUAGE_LEVELS = {
    1: ("basico", "basica", "basic", "elementar", "elementary", "iniciante", "beginner", "a1", "a2"),
    2: ("intermediario", "intermediaria", "intermediate", "intermedio", "b1", "b2"),
    3: ("avancado", "avancada", "advanced", "avanzado", "c1"),
    4: ("fluente", "fluent", "fluido", "c2", "proficiente", "proficient"),
    5: ("nativo", "nativa", "native", "materna", "mother tongue", "bilingue", "bilingual"),
}
LEVEL_NAMES = {1: ("Básico", "Basic"), 2: ("Intermediário", "Intermediate"), 3: ("Avançado", "Advanced"),
               4: ("Fluente", "Fluent"), 5: ("Nativo", "Native")}
_LEVEL_WORD = re.compile(r"(?<![a-z0-9])(" + "|".join(w for words in LANGUAGE_LEVELS.values() for w in words) + r")(?![a-z0-9])")
_LEVEL_RANK = {word: rank for rank, words in LANGUAGE_LEVELS.items() for word in words}
MONTH_NAMES = {"pt": ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro",
                      "outubro", "novembro", "dezembro"],
               "en": ["January", "February", "March", "April", "May", "June", "July", "August", "September",
                      "October", "November", "December"]}
FACTOR = {"duas": 2, "dois": 2, "two": 2, "twice": 2, "tres": 3, "three": 3, "quatro": 4, "four": 4,
          "cinco": 5, "five": 5, "dez": 10, "ten": 10}
MULTIPLIER = re.compile(
    r"(?:\b(?P<approx>quase|cerca de|aproximadamente|almost|nearly|about|approximately|roughly)\s+)?"
    r"(?:\b(?P<number>duas|dois|tres|quatro|cinco|dez|two|three|four|five|ten|\d+)\s*(?:vezes|times|x)\b|"
    r"\b(?P<word>twice|dobr\w*|doubl\w*|tripl\w*))"
)


# Checagens

def _find(code, severity, title, document, **fields) -> Finding:
    return Finding(code=code, severity=severity, title=title, document=document, **fields)


def _term_status(term: str, text: str) -> str:
    """"ok" (palavra inteira), "glued" (só grudado em outra palavra) ou "absent"."""
    flat = _flat(text)
    plain, plain_term = _fold(flat), _fold(_flat(term))
    if re.search(rf"(?<![a-z0-9]){re.escape(plain_term)}(?![a-z0-9])", plain):
        return "ok"
    for match in re.finditer(re.escape(plain_term), plain):
        before = flat[match.start() - 1] if match.start() else " "
        after = flat[match.end()] if match.end() < len(flat) else " "
        if before.islower() or (plain_term[-1:].isalpha() and after.islower()):
            return "glued"
    return "absent"


def _line_breaks(text: str) -> list[str]:
    """Palavras quebradas com hífen no fim da linha, como "carac-/terísticas"."""
    lines = text.splitlines()
    broken = []
    for line, following in zip(lines, lines[1:]):
        end, start = re.search(r"([A-Za-zÀ-ÿ]+)-$", line.rstrip()), re.match(r"\s*([a-zà-ÿ]+)", following)
        if end and start:
            broken.append(f"{end.group(1)}-/{start.group(1)}")
    return broken


def _has_combining(word: str) -> bool:
    return any(unicodedata.combining(char) for char in word)


def _reading_checks(doc: CvDocument, sections: Sections, profile: Profile) -> list[Finding]:
    findings = []
    if sections.split:
        second_split = {match_key(h) for h in parse_sections(doc.second_text).split} if doc.second_text else set()
        pypdf_only = doc.second_text and not any(match_key(h) in second_split for h in sections.split)
        findings.append(_find(
            "split_headings", "baixa" if pypdf_only else "media", "Títulos de seção partidos na leitura", doc.name,
            detail="Um ATS que procura a seção pelo nome pode não achar o título partido.",
            examples=sections.split,
            fix="Nada a mudar: só o pypdf parte o título; o Poppler lê certo." if pypdf_only else
                "Costuma vir de espaçamento entre letras no título (\\scshape, \\textls, letterspace). "
                "Copie o texto do PDF para um editor e veja se o título sai inteiro."))
    glued, missing = [], []
    for term in profile.stack:
        status = _term_status(term, doc.text)
        if status == "glued":
            glued.append(term)
        elif status == "absent" and (not doc.second_text or _term_status(term, doc.second_text) == "absent"):
            missing.append(term)
    if glued:
        second = [_term_status(term, doc.second_text) for term in glued] if doc.second_text else []
        if second and all(status == "ok" for status in second):
            severity, fix = "baixa", "Nada a mudar: só o pypdf gruda essas palavras; o Poppler lê os espaços."
        else:
            severity = "alta" if second else "media"
            fix = ("Confira o espaço antes e depois do negrito, como em `com \\textbf{Apache Kafka}`." if doc.latex
                   else "Confira o espaço entre o termo e a palavra vizinha.")
        findings.append(_find("glued_terms", severity, "Termos da sua stack grudados em outras palavras", doc.name,
                              detail="O ATS busca a palavra inteira; grudada, ela não conta.", examples=glued, fix=fix))
    if missing:
        findings.append(_find("missing_stack", "media", "Stack do perfil que o currículo não cita", doc.name,
                              detail="Seu perfil lista estes termos, mas o currículo não. O ATS só vê o currículo.",
                              examples=missing,
                              question="Você usou estes de verdade? Se sim, em qual experiência ou projeto? "
                                       "Se não, tire do perfil."))
    broken = _line_breaks(doc.text)
    if broken:
        pypdf_only = bool(doc.second_text) and not _line_breaks(doc.second_text)
        findings.append(_find(
            "hyphenation", "baixa" if pypdf_only else "media", "Palavras quebradas com hífen no fim da linha",
            doc.name,
            detail="O leitor que não junta a quebra vê duas palavras (\"carac-\" e \"terísticas\") e não acha "
                   "nenhuma das duas."
                   + (" O Poppler junta, o pypdf não; desligar a hifenização tira a dúvida de vez." if pypdf_only else ""),
            examples=broken,
            fix="No preâmbulo do .tex: `\\usepackage[none]{hyphenat}` (ou `\\hyphenpenalty=10000 "
                "\\exhyphenpenalty=10000`)." if doc.latex else "Desligue a hifenização automática no editor."))
    loose = [word.strip(".,;:()") for word in re.findall(r"[^\s⋄]*[´˜¸ˆ¨]\s?[^\s⋄]*", doc.raw_text)]
    decomposed = [word.strip(".,;:()") for word in doc.second_text.split() if _has_combining(word)]
    if decomposed or len(loose) >= 2:
        composed = [unicodedata.normalize("NFC", word) for word in decomposed]
        stuck = [word for word in composed if _has_combining(word)]  # o "i" acentuado sem pingo não recompõe
        if decomposed:
            detail = ("O acento sai como um caractere à parte da letra. Só o leitor que normaliza o Unicode junta "
                      "de volta; os outros não acham \"Robótica\" numa busca. "
                      f"No Poppler: {len(decomposed)} palavra(s)"
                      + (f", e {len(stuck)} nem se recompõem (o \"i\" acentuado sai sem pingo)." if stuck else "."))
        else:
            detail = "Só o pypdf vê o acento separado, e o jobbot corrige isso na leitura."
        findings.append(_find(
            "accents", "media" if decomposed else "baixa", "Letras acentuadas montadas com peças separadas", doc.name,
            detail=detail,
            # A palavra recomposta parece normal; só ilustra com a explicação ao lado.
            examples=(list(dict.fromkeys(stuck + loose))
                      or [f"{word} (letra e acento separados no PDF)" for word in dict.fromkeys(composed)])[:6],
            fix="No preâmbulo do .tex: `\\usepackage[T1]{fontenc}` e `\\usepackage{lmodern}` (cada letra acentuada "
                "vira um caractere só) e, no pdfLaTeX, `\\input{glyphtounicode}` com `\\pdfgentounicode=1`."
                if doc.latex else "Exporte o PDF de novo com fontes embutidas e texto Unicode."))
    return findings


def _content_checks(doc: CvDocument, sections: Sections, profile: Profile, today: date) -> list[Finding]:
    findings = []
    language = detect_language(doc.text)
    flat_text = _flat(doc.text)
    if profile.personal.email and profile.personal.email.lower() not in flat_text.lower():
        findings.append(_find("no_email", "alta", "O e-mail não aparece no texto do currículo", doc.name,
                              detail=f"O ATS preenche o contato a partir do texto; {profile.personal.email} não foi encontrado."))
    if "education" not in sections.parts:
        findings.append(_find("missing_section", "media", "Sem seção de formação", doc.name))
    if "experience" not in sections.parts and "projects" not in sections.parts:
        findings.append(_find("missing_section", "media", "Sem seção de experiência nem de projetos", doc.name))
    findings += _graduation(doc, sections, profile, today, language)
    findings += _languages(doc, profile, language)
    findings += _titles(doc, sections)
    statements = [s for kind in ("experience", "projects") for s in _statements(sections.parts.get(kind, []))]
    findings += _statement_checks(doc, statements, sections)
    findings += _links(doc, sections, profile, statements)
    return findings


def _graduation(doc, sections, profile, today, language) -> list[Finding]:
    findings = []
    education_text = " ".join(sections.parts.get("education") or doc.text.splitlines())
    for entry in profile.education:
        expected = entry.expected_graduation
        if not re.fullmatch(r"\d{4}-\d{2}", expected) or expected < today.isoformat()[:7]:
            continue
        year, month = expected[:4], MONTH_NAMES[language if language == "en" else "pt"][int(expected[5:]) - 1]
        if year in education_text:
            continue
        found = DATE_RANGE.search(_fold(education_text))
        start = education_text[found.start(1):found.end(1)].strip() if found else ("Start" if language == "en" else "Início")
        line = f"{start} -- Expected {month} {year}" if language == "en" else f"{start} -- {month.capitalize()} de {year} (previsão)"
        fix = f"Troque \"Presente\" pela previsão de formatura: \"{line.replace('--', '–')}\"."
        if doc.latex:
            fix += f" No .tex: `{line}`."
        findings.append(_find(
            "graduation", "alta", "O currículo não diz quando você se forma", doc.name,
            detail=f"Seu perfil diz {expected} ({entry.course}). Recrutadores filtram candidatos pela data de "
                   "formatura, e \"Presente\" não responde.", fix=fix))
    return findings


def _languages(doc, profile, language) -> list[Finding]:
    findings = []
    flat = _flat(doc.text)
    plain = _fold(flat)
    english = language == "en"
    for entry in profile.languages:
        entry_plain = strip_accents(entry)
        code = next((c for c, names in LANGUAGE_NAMES.items() if any(n in entry_plain for n in names)), None)
        wanted = _LEVEL_WORD.search(entry_plain)
        if not code or not wanted:
            continue
        wanted_rank = _LEVEL_RANK[wanted.group(1)]
        found = None
        for name in LANGUAGE_NAMES[code]:
            for match in re.finditer(name, plain):
                level = _LEVEL_WORD.search(plain, match.end(), match.end() + 40)
                if level:
                    found = (flat[match.start():match.end()], flat[level.start():level.end()], _LEVEL_RANK[level.group(1)])
                    break
            if found:
                break
        if not found:
            findings.append(_find("language_missing", "baixa", "Idioma do perfil fora do currículo", doc.name,
                                  detail=f"Seu perfil tem \"{entry}\", mas o currículo não cita esse idioma com nível."))
            continue
        shown_name, shown_level, rank = found
        if rank == wanted_rank:
            continue
        right = LEVEL_NAMES[wanted_rank][1 if english else 0]
        above = rank > wanted_rank
        findings.append(_find(
            "language_level", "alta" if above else "baixa",
            "Nível de idioma acima do seu perfil" if above else "Nível de idioma abaixo do seu perfil", doc.name,
            detail=f"O currículo diz {shown_name} ({shown_level}); seu perfil diz \"{entry}\"."
                   + (" O nível costuma ser testado na entrevista, às vezes nela inteira." if above else ""),
            fix=f"Escreva {shown_name} ({right})."))
    return findings


def _titles(doc, sections) -> list[Finding]:
    titles = []
    lines = sections.parts.get("experience", [])
    for index, line in enumerate(lines):
        found = DATE_RANGE.search(_fold(line))
        if not found:
            continue
        title = line[:found.start()].strip(" -–|,") or (lines[index - 1] if index else "")
        if title and not title_levels(strip_accents(title)):
            titles.append(title)
    if not titles:
        return []
    return [_find(
        "title_without_level", "media", "Cargo sem nível nem vínculo", doc.name,
        detail="O cargo escrito é o que o recrutador compara com a checagem de referências e com o contrato.",
        examples=titles,
        question="Qual é o nível ou o vínculo de verdade em cada cargo (por exemplo: estágio, trainee, júnior, "
                 "efetivo)? Escrever no cargo evita parecer exagero.",
        fix="Ponha o nível no cargo: \"<cargo> (<nível>)\".")]


def _statement_checks(doc, statements, sections) -> list[Finding]:
    findings = []
    without_numbers = [s.label for s in statements if not re.search(r"\d", s.text)]
    if without_numbers:
        findings.append(_find(
            "no_numbers", "media", "Experiências e projetos sem nenhum número", doc.name,
            detail="Número mostra tamanho e resultado; sem ele, o recrutador não sabe o que você entregou.",
            examples=without_numbers,
            question="Algum destes tem número real que você consegue comprovar? Quantos usuários, volume por dia, "
                     "tempo ou custo economizado, latência antes e depois, acurácia do modelo, nota, colocação."))
    summary = " ".join(sections.parts.get("summary", []))
    vague, buzz, verbs = [], [], []
    for text in [summary, *(s.text for s in statements)]:
        flat = _flat(text)
        plain = _fold(flat)
        vague += [_snippet(flat, m.start(), m.end()) for m in VAGUE.finditer(plain)]
        buzz += [flat[m.start():m.end()] for m in BUZZWORDS.finditer(plain)]
        verbs += [flat[m.start():m.end()] for m in BIG_VERBS.finditer(plain)]
    if vague:
        findings.append(_find(
            "vague_numbers", "media", "Quantidades vagas", doc.name,
            detail="\"Milhares\" e \"duas vezes\" sem número parecem chute; o entrevistador vai perguntar quanto.",
            examples=vague,
            question="Qual é o número real em cada um? Como você mediu (antes e depois)? Se não houve medição, "
                     "é melhor descrever o que mudou sem número."))
    if buzz:
        findings.append(_find("buzzwords", "baixa", "Adjetivos sem prova", doc.name,
                              detail="\"Robusto\", \"escalável\" e \"alta performance\" não dizem nada sem um número "
                                     "ou um fato; troque pelo que comprova.",
                              examples=list(dict.fromkeys(buzz))))
    if verbs:
        findings.append(_find("big_verbs", "baixa", "Verbos de autoria grande", doc.name,
                              detail="Com \"arquitetou\" ou \"liderou\", o entrevistador vai perguntar qual foi o seu "
                                     "papel exato, quem decidiu e o que deu errado. Tenha a história pronta, ou "
                                     "troque por um verbo do tamanho do que você fez.",
                              examples=list(dict.fromkeys(verbs))))
    flat_summary = _flat(summary)
    inflated = list(dict.fromkeys(flat_summary[m.start():m.end()] for m in INFLATED.finditer(_fold(flat_summary))))
    if inflated:
        findings.append(_find(
            "inflated_summary", "media", "Resumo que promete mais do que a experiência mostra", doc.name,
            detail="Título de especialista ou \"experiência sólida\" ao lado de pouco tempo de carreira é descontado "
                   "pelo recrutador.",
            examples=inflated,
            question="Quanto tempo de experiência isso representa? Se for pouco, o resumo convence mais dizendo o que "
                     "você faz e com o quê do que com um título."))
    long_ones = [s.label for s in statements if len(s.text) > LONG_STATEMENT]
    if long_ones:
        findings.append(_find("long_statements", "baixa", "Bullets longos demais", doc.name,
                              detail=f"Mais de {LONG_STATEMENT} caracteres: o recrutador lê a primeira linha e pula.",
                              examples=long_ones))
    return findings


def _normalize_url(url: str) -> str:
    return re.sub(r"^(?:https?://)?(?:www\.)?|/+$", "", url.strip().lower())


def _links(doc, sections, profile, statements) -> list[Finding]:
    findings = []
    personal = profile.personal
    wanted = {"LinkedIn": personal.linkedin, "GitHub": personal.github, "portfólio": personal.portfolio}
    known = " ".join(_normalize_url(link) for link in doc.links) + " " + _flat(doc.text).lower()
    missing = [f"{label} ({_normalize_url(url)})" for label, url in wanted.items()
               if url and _normalize_url(url) not in known]
    if missing:
        fix = "Coloque no cabeçalho, junto do e-mail."
        if doc.latex:
            fix += " No .tex: " + ", ".join(f"`\\href{{{url}}}{{{_normalize_url(url)}}}`"
                                            for url in wanted.values() if url and _normalize_url(url) not in known)
        findings.append(_find("missing_link", "media", "Links do seu perfil fora do currículo", doc.name,
                              detail="Falta: " + ", ".join(missing) + ".", fix=fix))
    projects = sections.parts.get("projects")
    if projects:
        own = {_normalize_url(url) for url in wanted.values() if url}
        other_links = [link for link in doc.links
                       if not link.startswith("mailto:") and _normalize_url(link) not in own]
        if not URL.search(" ".join(projects)) and not other_links:
            names = [s.label for s in _statements(projects)] or projects[:3]
            findings.append(_find(
                "projects_without_links", "media", "Nenhum projeto tem link", doc.name,
                detail="Sem link, o recrutador não tem como ver o projeto, e ele vale menos que uma experiência.",
                examples=names,
                question="Estes projetos têm repositório ou demonstração públicos? Se sim, qual é o link de cada um? "
                         "Se o código é privado, dá para publicar um README com prints e o que você fez?"))
    return findings


def _multipliers(text: str) -> dict[tuple[int, bool], str]:
    flat = _flat(text)
    found = {}
    for match in MULTIPLIER.finditer(_fold(flat)):
        word = match.group("word") or ""
        factor = 2 if word.startswith(("dobr", "doubl", "twice")) else 3 if word.startswith("tripl") else 0
        number = match.group("number")
        if number:
            factor = int(number) if number.isdigit() else FACTOR[number]
        found.setdefault((factor, bool(match.group("approx"))), _snippet(flat, match.start(), match.end()))
    return found


def _version_checks(documents: list[CvDocument]) -> list[Finding]:
    findings = []
    first = documents[0]
    first_claims = _multipliers(first.text)
    for other in documents[1:]:
        claims = _multipliers(other.text)
        if first_claims and claims and set(first_claims) != set(claims):
            findings.append(_find(
                "versions_differ", "alta", "As versões do currículo dizem coisas diferentes",
                f"{first.name} e {other.name}",
                detail="O recrutador pode ver as duas (no portal e no LinkedIn). Medida diferente parece invenção.",
                examples=[f"{first.name}: {snippet}" for snippet in first_claims.values()]
                         + [f"{other.name}: {snippet}" for snippet in claims.values()],
                question="Qual foi a medição real? Use a mesma nas duas versões."))
    return findings


def audit(documents: list[CvDocument], profile: Profile, today: date | None = None) -> list[Finding]:
    today = today or date.today()
    findings = []
    readable = []
    for doc in documents:
        if doc.pages and doc.pages > MAX_PAGES:
            findings.append(_find("pages", "media", f"{doc.pages} páginas", doc.name,
                                  detail="Recrutador lê uma página em segundos. Até uns 5 anos de carreira, 1 página."))
        if doc.images:
            findings.append(_find("images", "baixa", "Imagens no currículo", doc.name,
                                  detail="O ATS ignora imagens: texto dentro de imagem, ícone ou foto não é lido."))
        if len(re.sub(r"\s", "", doc.text)) < MIN_TEXT_CHARS:
            findings.append(_find("no_text", "alta", "Quase nenhum texto extraído", doc.name,
                                  detail="PDF feito de imagem (escaneado) ou vazio: o ATS não lê nada.",
                                  fix="Exporte o currículo direto do editor, como texto, não como imagem."))
            continue
        readable.append(doc)
        sections = parse_sections(doc.text)
        findings += _reading_checks(doc, sections, profile)
        findings += _content_checks(doc, sections, profile, today)
    if len(readable) > 1:
        findings += _version_checks(readable)
    return sorted(findings, key=lambda f: SEVERITIES.index(f.severity))


def requirement_gaps(evaluations: list[dict]) -> list[RequirementGap]:
    """Requisitos que as vagas avaliadas pedem e você não atende (ou atende em parte), do mais frequente."""
    groups: dict[str, dict] = {}
    for evaluation in evaluations:
        seen = set()
        for req in evaluation.get("requirements") or []:
            if req.get("match") not in ("missing", "partial"):
                continue
            key = match_key(req.get("requirement", ""))
            if not key or key in seen:
                continue
            seen.add(key)
            group = groups.setdefault(key, {"requirement": req["requirement"].strip(), "jobs": 0, "importance": "low_signal"})
            group["jobs"] += 1
            importance = req.get("importance", "low_signal")
            if importance in IMPORTANCE_ORDER and IMPORTANCE_ORDER.index(importance) < IMPORTANCE_ORDER.index(group["importance"]):
                group["importance"] = importance
    ordered = sorted(groups.values(), key=lambda g: (-g["jobs"], IMPORTANCE_ORDER.index(g["importance"])))
    return [RequirementGap(**group) for group in ordered[:MAX_GAPS]]


# Relatório

def render(documents: list[CvDocument], findings: list[Finding], gaps: list[RequirementGap],
           today: date | None = None) -> str:
    today = today or date.today()
    counts = {severity: sum(f.severity == severity for f in findings) for severity in SEVERITIES}
    readers = "pypdf (o leitor do jobbot)"
    readers += (" e Poppler (pdftotext). O que aparece nos dois é problema do arquivo; o que aparece só no pypdf "
                "depende do leitor de cada ATS." if any(d.second_text for d in documents) else
                ". O Poppler (pdftotext) não está instalado: sem segunda leitura para comparar.")
    files = " · ".join(
        f"`{d.name}` ({f'{d.pages} página(s)' if d.pages else 'DOCX'}{', LaTeX' if d.latex else ''})" for d in documents)
    lines = [
        f"# Auditoria do currículo ({today.isoformat()})",
        "",
        f"Arquivos: {files}",
        "",
        f"Leitores: {readers}",
        "",
        f"**Resumo:** {counts['alta']} alta(s), {counts['media']} média(s), {counts['baixa']} baixa(s).",
        "",
        "## Perguntas para você",
        "",
        "Responda só com fatos verdadeiros que você consegue comprovar. Fato novo, registre com",
        "`jobbot fact add \"<fato>\" --evidence <link ou arquivo>`: a partir daí ele pode entrar em cartas e mensagens.",
        "Para mudar o currículo, edite o `.tex` (os trechos LaTeX estão em \"Como corrigir\"), gere o PDF e troque o",
        "arquivo em `documents/`.",
        "",
    ]
    # A mesma pergunta nas duas versões do currículo vira uma só.
    questions: dict[str, list[Finding]] = {}
    for finding in findings:
        if finding.question:
            questions.setdefault(finding.code, []).append(finding)
    for number, group in enumerate(questions.values(), start=1):
        named = ", ".join(f"`{f.document}`" for f in group)
        if len(group) == 1:
            items = f"Itens: {'; '.join(e.rstrip('.') for e in group[0].examples[:6])}." if group[0].examples else ""
        else:
            items = " ".join(f"Em `{f.document}`: {'; '.join(e.rstrip('.') for e in f.examples[:6])}."
                             for f in group if f.examples)
        lines.append(f"{number}. **{group[0].title}** ({named}): {group[0].question}" + (f" {items}" if items else ""))
    if not questions:
        lines.append("Nenhuma pergunta: o conteúdo não tem os pontos fracos que a auditoria procura.")
    lines += ["", "## Problemas", ""]
    for severity in SEVERITIES:
        group = [f for f in findings if f.severity == severity]
        if not group:
            continue
        lines += [f"### {SEVERITY_LABELS[severity]}", ""]
        for finding in group:
            lines.append(f"#### {finding.title} (`{finding.document}`)")
            lines.append("")
            if finding.detail:
                lines += [finding.detail, ""]
            if finding.examples:
                lines += [f"- {example}" for example in finding.examples[:10]] + [""]
            if finding.fix:
                lines += [f"**Como corrigir:** {finding.fix}", ""]
    lines += ["## Requisitos das vagas boas que o currículo não mostra", ""]
    if gaps:
        lines += ["Das vagas com score acima do mínimo. Se você tem o requisito de verdade, ele precisa aparecer no",
                  "currículo; se não tem, vira lacuna para o plano de melhoria (`jobbot gaps`, na Fase 3).", "",
                  "| Requisito | Vagas | Peso máximo |", "|---|---|---|"]
        lines += [f"| {gap.requirement} | {gap.jobs} | {IMPORTANCE_LABELS.get(gap.importance, gap.importance)} |"
                  for gap in gaps]
    else:
        lines.append("Nenhuma vaga avaliada ainda. Rode `jobbot score` e depois `jobbot cv audit` de novo.")
    lines.append("")
    return "\n".join(lines)


def audit_path(root: Path) -> Path:
    return root / "reports" / "cv-auditoria.md"


def write_audit(root: Path, text: str) -> Path:
    path = audit_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path
