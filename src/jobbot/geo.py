"""Países e regiões citados no local de uma vaga, para comparar com os países em que o usuário pode trabalhar.

Os nomes estão sem acento e em minúsculas, como `strip_accents` devolve. Cada país tem o código ISO de duas
letras usado no perfil (`locations.countries`).
"""

from __future__ import annotations

import re

from jobbot.models import strip_accents

COUNTRIES: dict[str, tuple[str, ...]] = {
    "BR": ("brasil", "brazil"),
    "AR": ("argentina",),
    "BO": ("bolivia",),
    "CL": ("chile",),
    "CO": ("colombia",),
    "CR": ("costa rica",),
    "EC": ("ecuador", "equador"),
    "MX": ("mexico",),
    "PE": ("peru",),
    "PY": ("paraguay", "paraguai"),
    "UY": ("uruguay", "uruguai"),
    "US": ("united states", "estados unidos", "usa", "us", "u.s."),
    "CA": ("canada",),
    "PT": ("portugal", "lisboa", "lisbon"),  # "porto" casaria com Porto Alegre
    "ES": ("spain", "espanha", "espana", "madrid", "barcelona"),
    "FR": ("france", "franca", "paris"),
    "DE": ("germany", "alemanha", "deutschland", "berlin", "munich"),
    "IT": ("italy", "italia", "milan", "milao"),
    "IE": ("ireland", "irlanda", "dublin"),
    "NL": ("netherlands", "holanda", "paises baixos", "amsterdam"),
    "PL": ("poland", "polonia"),
    "GB": ("united kingdom", "reino unido", "uk", "england", "inglaterra", "london", "londres"),
    "IN": ("india",),
    "JP": ("japan", "japao", "tokyo"),
    "SG": ("singapore", "singapura"),
    "AU": ("australia",),
}

_LATAM = {"BR", "AR", "BO", "CL", "CO", "CR", "EC", "MX", "PE", "PY", "UY"}
_EUROPE = {"PT", "ES", "FR", "DE", "IT", "IE", "NL", "PL", "GB"}
REGIONS: dict[tuple[str, ...], set[str]] = {
    ("latam", "latin america", "america latina", "latinoamerica", "south america", "america do sul",
     "sudamerica"): _LATAM,
    ("americas",): _LATAM | {"US", "CA"},
    ("europe", "europa", "eu", "european union", "uniao europeia"): _EUROPE,
    ("emea",): _EUROPE | {"IN"},
    ("apac", "asia", "asia pacific"): {"IN", "JP", "SG", "AU"},
    ("north america", "america do norte"): {"US", "CA", "MX"},
}
# Vaga aberta a qualquer país.
WORLDWIDE = ("worldwide", "anywhere", "global", "qualquer lugar", "todo o mundo", "work from anywhere")
REMOTE_WORDS = ("remote", "remoto", "remota", "home office", "teletrabalho")
# Palavras que acompanham países no local da vaga e não são cidade: conectivos, modalidade, "only", "todo o país".
NOT_PLACE_WORDS = {"and", "or", "e", "ou", "y", "o", "et", "in", "em", "en", "the", "only", "apenas", "solo", "based",
                   "hybrid", "hibrido", "hibrida", "presencial", "onsite", "on", "site", "office", "friendly",
                   "todo", "toda", "pais", "country", "nationwide"}


def _term(term: str) -> re.Pattern:
    return re.compile(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])")


_COUNTRY_TERMS = [(code, _term(alias)) for code, aliases in COUNTRIES.items() for alias in aliases]
_REGION_TERMS = [(codes, _term(alias)) for aliases, codes in REGIONS.items() for alias in aliases]
_WORLD_TERMS = [_term(term) for term in WORLDWIDE]


def normalize_country(code: str) -> str:
    """Código do perfil ("br", " BR ") para a forma canônica. Erro se não for um país conhecido."""
    clean = code.strip().upper()
    if clean not in COUNTRIES:
        raise ValueError(f"país desconhecido: {code!r} (use o código de duas letras: {', '.join(sorted(COUNTRIES))})")
    return clean


def places_in(location: str) -> tuple[set[str], bool]:
    """Países citados no local (regiões contam como todos os seus países) e se a vaga aceita qualquer país."""
    plain = strip_accents(location)
    codes = {code for code, pattern in _COUNTRY_TERMS if pattern.search(plain)}
    for region_codes, pattern in _REGION_TERMS:
        if pattern.search(plain):
            codes |= region_codes
    return codes, any(pattern.search(plain) for pattern in _WORLD_TERMS)


def without_places(location: str) -> str:
    """O que sobra do local sem países, regiões e palavras de trabalho remoto: em geral, a cidade."""
    plain = strip_accents(location)
    names = [alias for aliases in COUNTRIES.values() for alias in aliases]
    names += [alias for aliases in REGIONS for alias in aliases] + list(WORLDWIDE) + list(REMOTE_WORDS)
    for name in sorted(names, key=len, reverse=True):
        plain = _term(name).sub(" ", plain)
    return "".join(word for word in re.findall(r"[a-z]+", plain) if word not in NOT_PLACE_WORDS)
