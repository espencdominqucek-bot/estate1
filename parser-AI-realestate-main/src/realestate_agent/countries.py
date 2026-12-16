"""Справочник стран ЕС, Черногории и США: телефонные коды и поисковые термины."""
from __future__ import annotations

# code: (название, телефонный код, язык, поисковый запрос)
COUNTRIES: dict[str, tuple[str, str, str, str]] = {
    "AT": ("Austria", "43", "de", "Immobilienmakler"),
    "BE": ("Belgium", "32", "nl", "immokantoor"),
    "BG": ("Bulgaria", "359", "bg", "агенция за недвижими имоти"),
    "HR": ("Croatia", "385", "hr", "agencija za nekretnine"),
    "CY": ("Cyprus", "357", "en", "real estate agent"),
    "CZ": ("Czechia", "420", "cs", "realitní kancelář"),
    "DK": ("Denmark", "45", "da", "ejendomsmægler"),
    "EE": ("Estonia", "372", "et", "kinnisvarabüroo"),
    "FI": ("Finland", "358", "fi", "kiinteistönvälittäjä"),
    "FR": ("France", "33", "fr", "agence immobilière"),
    "DE": ("Germany", "49", "de", "Immobilienmakler"),
    "GR": ("Greece", "30", "el", "μεσιτικό γραφείο"),
    "HU": ("Hungary", "36", "hu", "ingatlanközvetítő"),
    "IE": ("Ireland", "353", "en", "estate agent"),
    "IT": ("Italy", "39", "it", "agenzia immobiliare"),
    "LV": ("Latvia", "371", "lv", "nekustamo īpašumu aģentūra"),
    "LT": ("Lithuania", "370", "lt", "nekilnojamojo turto agentūra"),
    "LU": ("Luxembourg", "352", "fr", "agence immobilière"),
    "MT": ("Malta", "356", "en", "real estate agent"),
    "ME": ("Montenegro", "382", "sr", "agencija za nekretnine"),
    "NL": ("Netherlands", "31", "nl", "makelaar"),
    "PL": ("Poland", "48", "pl", "biuro nieruchomości"),
    "PT": ("Portugal", "351", "pt", "imobiliária"),
    "RO": ("Romania", "40", "ro", "agenție imobiliară"),
    "SK": ("Slovakia", "421", "sk", "realitná kancelária"),
    "SI": ("Slovenia", "386", "sl", "nepremičninska agencija"),
    "ES": ("Spain", "34", "es", "inmobiliaria"),
    "SE": ("Sweden", "46", "sv", "fastighetsmäklare"),
    "US": ("United States", "1", "en", "real estate agent"),
}
EU_CODES = tuple(c for c in COUNTRIES if c not in {"US", "ME"})


def resolve_countries(spec: str) -> list[str]:
    """«EU», «US», «DE,FR», «EU,US» -> список кодов стран без дублей."""
    result: list[str] = []
    for part in spec.upper().replace(" ", "").split(","):
        if not part:
            continue
        codes = EU_CODES if part == "EU" else (part,)
        for code in codes:
            if code not in COUNTRIES:
                raise ValueError(f"Неизвестная страна: {code}. Доступно: EU, {', '.join(COUNTRIES)}")
            if code not in result:
                result.append(code)
    return result
