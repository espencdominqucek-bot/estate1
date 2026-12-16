"""Парсинг публичных бизнес-контактов риелторов/агентств (Испания, Валенсия).

Модуль извлекает название агентства, телефоны и адрес из HTML-страниц, которые
пользователь указал сам (сайты агентств, публичные каталоги). Он:
  * учитывает robots.txt и ставит паузу между запросами;
  * собирает только бизнес-контакты агентств (не личные профили);
  * нормализует испанские номера в формат E.164 (+34XXXXXXXXX);
  * фильтрует по региону (Valencia = провинция, почтовые индексы 46xxx).
"""
from __future__ import annotations

import csv
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

USER_AGENT = "EstateReachContactParser/0.1 (+manual-review; respects robots.txt)"

# Регионы: ключевые слова в тексте/адресе и префиксы почтовых индексов.
REGIONS: dict[str, dict] = {
    "spain": {"keywords": (), "postcodes": ()},
    "valencia": {
        "keywords": ("valencia", "valència", "torrent", "paterna", "gandia", "gandía",
                     "sagunto", "alzira", "mislata", "burjassot", "xàtiva", "xativa"),
        "postcodes": ("46",),
    },
}

_PHONE_RE = re.compile(r"(?<![\d.])(?:(?:\+|00)\s?34[\s.-]?)?(?:\d[\s.-]?){8}\d(?![\d])")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_POSTCODE_RE = re.compile(r"\b(\d{5})\b")


@dataclass
class RealtorContact:
    name: str
    phones: list[str]
    source_url: str
    address: str = ""
    postcode: str = ""
    email: str = ""
    website: str = ""
    region_match: bool = True
    notes: list[str] = field(default_factory=list)
    country: str = ""

    def to_row(self) -> dict:
        row = asdict(self)
        row["phones"] = "; ".join(self.phones)
        row["phone_type"] = "; ".join(sorted({phone_type(p) for p in self.phones}))
        row["notes"] = "; ".join(self.notes)
        return row


def normalize_es_phone(raw: str) -> str | None:
    """Вернуть номер в формате +34XXXXXXXXX или None, если это не обычный номер Испании.

    Принимаются мобильные (6xx, 7xx) и стационарные (8xx, 9xx). Служебные и
    платные линии (800/80x/90x) отбрасываются.
    """
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("0034"):
        digits = digits[4:]
    elif digits.startswith("34") and len(digits) == 11:
        digits = digits[2:]
    if len(digits) != 9 or digits[0] not in "6789":
        return None
    if digits[:2] in {"80", "90"}:
        return None
    if digits[0] == "7" and digits[1] not in "1234":  # 71–74 — мобильные
        return None
    if len(set(digits)) <= 2:  # 666666666 и подобный мусор
        return None
    return "+34" + digits


_INTL_RE = re.compile(r"(?<![\d])(?:\+|00)\s?\d(?:[\s().-]?\d){7,14}(?![\d])")
_US_RE = re.compile(r"(?<![\d])(?:\+?1[\s.-]?)?\(?[2-9]\d{2}\)?[\s.-]?[2-9]\d{2}[\s.-]?\d{4}(?![\d])")


def normalize_phone(raw: str, country: str = "ES") -> str | None:
    """Привести номер к E.164 для страны ES/US/ЕС.

    Для ES действуют строгие правила нумерации. Для остальных стран номер должен быть в
    международном формате (+код...); национальный формат разбирается, только если установлен
    пакет `phonenumbers` (а для US — по правилам NANP).
    """
    from .countries import COUNTRIES

    country = country.upper()
    if country == "ES":
        return normalize_es_phone(raw)
    if country not in COUNTRIES:
        return None
    calling = COUNTRIES[country][1]
    try:  # точный разбор, если библиотека установлена
        import phonenumbers
        parsed = phonenumbers.parse(raw, country)
        return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164) \
            if phonenumbers.is_valid_number(parsed) and phonenumbers.region_code_for_number(parsed) == country else None
    except ImportError:
        pass
    except Exception:
        return None
    cleaned = re.sub(r"\(0\)", "", raw or "")
    digits = re.sub(r"\D", "", cleaned)
    stripped = cleaned.strip()
    if stripped.startswith("+"):
        pass
    elif stripped.startswith("00"):
        digits = digits[2:]
    elif country == "US" and len(digits) == 10:
        digits = "1" + digits
    elif country == "US" and len(digits) == 11 and digits[0] == "1":
        pass
    else:
        return None  # национальный формат без библиотеки не разбираем
    if not digits.startswith(calling) or not 8 <= len(digits) <= 15 or len(set(digits[len(calling):])) <= 2:
        return None
    if country == "US":
        local = digits[1:]
        if len(local) != 10 or local[0] in "01" or local[3] in "01" or local[1:3] == "11" or local[:3] in {"800", "888", "877", "866", "855", "844", "833"}:
            return None
    return "+" + digits


def normalize_any(raw: str) -> str | None:
    """Принять номер уже в формате E.164/международном (любая страна из справочника) либо испанский национальный."""
    from .countries import COUNTRIES

    text = (raw or "").strip()
    if text.startswith(("+", "00")):
        digits = re.sub(r"\D", "", re.sub(r"\(0\)", "", text))
        digits = digits[2:] if text.startswith("00") else digits
        for code, (_, calling, _, _) in COUNTRIES.items():
            if digits.startswith(calling):
                result = normalize_phone("+" + digits, code)
                if result:
                    return result
        return None
    return normalize_es_phone(text)


def find_phones(text: str, country: str = "ES") -> list[str]:
    seen: dict[str, None] = {}
    if country.upper() == "ES":
        candidates = [m.group(0) for m in _PHONE_RE.finditer(text)]
    else:
        candidates = [m.group(0) for m in _INTL_RE.finditer(text)]
        if country.upper() == "US":
            candidates += [m.group(0) for m in _US_RE.finditer(text)]
    for raw in candidates:
        phone = normalize_phone(raw, country)
        if phone:
            seen.setdefault(phone, None)
    return list(seen)


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.tel_links: list[str] = []
        self.mail_links: list[str] = []
        self.links: list[str] = []
        self.jsonld: list[str] = []
        self.text_parts: list[str] = []
        self._in_title = False
        self._skip = 0
        self._in_jsonld = False

    def handle_starttag(self, tag, attrs):
        attrs_d = dict(attrs)
        if tag == "title":
            self._in_title = True
        elif tag in {"script", "style", "noscript"}:
            if tag == "script" and (attrs_d.get("type") or "").lower() == "application/ld+json":
                self._in_jsonld = True
                self.jsonld.append("")
            else:
                self._skip += 1
        elif tag == "a":
            href = (attrs_d.get("href") or "").strip()
            if href and not href.lower().startswith(("tel:", "mailto:", "javascript:", "#")):
                self.links.append(href)
            if href.lower().startswith("tel:"):
                self.tel_links.append(href[4:])
            elif href.lower().startswith("mailto:"):
                self.mail_links.append(href[7:].split("?")[0])

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag in {"script", "style", "noscript"}:
            if tag == "script" and self._in_jsonld:
                self._in_jsonld = False
            elif self._skip:
                self._skip -= 1

    def handle_data(self, data):
        if self._in_jsonld:
            self.jsonld[-1] += data
        elif self._in_title:
            self.title += data
        elif not self._skip:
            self.text_parts.append(data)


_AGENT_TYPES = {"realestateagent", "realestateorganization", "localbusiness", "organization"}


def _iter_jsonld_nodes(raw: str):
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return
    stack = [data]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, dict):
            if "@graph" in node:
                stack.append(node["@graph"])
            yield node


def _node_types(node: dict) -> set[str]:
    raw = node.get("@type", [])
    raw = raw if isinstance(raw, list) else [raw]
    return {str(t).casefold() for t in raw}


def _address_text(addr) -> tuple[str, str]:
    if isinstance(addr, dict):
        parts = [addr.get(k, "") for k in ("streetAddress", "postalCode", "addressLocality", "addressRegion")]
        return ", ".join(str(p) for p in parts if p), str(addr.get("postalCode", "") or "")
    if isinstance(addr, str):
        match = _POSTCODE_RE.search(addr)
        return addr, match.group(1) if match else ""
    return "", ""


def region_matches(region: str, *texts: str, postcode: str = "") -> bool:
    cfg = REGIONS.get(region.casefold())
    if cfg is None:
        raise ValueError(f"Неизвестный регион: {region}. Доступно: {', '.join(REGIONS)}")
    if not cfg["keywords"] and not cfg["postcodes"]:
        return True
    if postcode and any(postcode.startswith(p) for p in cfg["postcodes"]):
        return True
    haystack = " ".join(texts).casefold()
    return any(k in haystack for k in cfg["keywords"])


def extract_contacts(html: str, source_url: str = "", region: str = "spain", country: str = "ES") -> list[RealtorContact]:
    """Достать контакты агентства из одной HTML-страницы."""
    parser = _PageParser()
    parser.feed(html)
    page_text = " ".join(parser.text_parts)
    website = ""
    if source_url:
        u = urlparse(source_url)
        website = f"{u.scheme}://{u.netloc}" if u.scheme and u.netloc else ""

    contacts: list[RealtorContact] = []

    # 1) Структурированные данные schema.org — самый надёжный источник.
    for raw in parser.jsonld:
        for node in _iter_jsonld_nodes(raw):
            if not (_node_types(node) & _AGENT_TYPES):
                continue
            phones = find_phones(str(node.get("telephone", "")), country)
            if not phones:
                continue
            address, postcode = _address_text(node.get("address"))
            name = str(node.get("name") or parser.title).strip()
            email = str(node.get("email") or "").replace("mailto:", "").strip()
            contacts.append(RealtorContact(
                name=name, phones=phones, source_url=source_url, address=address,
                postcode=postcode, email=email, website=str(node.get("url") or website),
                region_match=region_matches(region, address, name, postcode=postcode),
                notes=["schema.org"],
            ))

    # 2) Запасной вариант: tel:-ссылки и номера в тексте страницы.
    if not contacts:
        phones = find_phones(" ".join(parser.tel_links), country)
        for phone in find_phones(page_text, country):
            if phone not in phones:
                phones.append(phone)
        if phones:
            postcode_match = next(
                (m.group(1) for m in _POSTCODE_RE.finditer(page_text) if 1000 <= int(m.group(1)) <= 52999),
                "",
            )
            email = (parser.mail_links[:1] or _EMAIL_RE.findall(page_text)[:1] or [""])[0]
            name = re.sub(r"\s+", " ", parser.title).strip()
            contacts.append(RealtorContact(
                name=name or website or source_url, phones=phones[:5], source_url=source_url,
                postcode=postcode_match, email=email, website=website,
                region_match=region_matches(region, page_text[:20000], postcode=postcode_match),
                notes=["html-text"],
            ))
    return contacts


def _robots_allows(url: str, cache: dict[str, urllib.robotparser.RobotFileParser]) -> bool:
    u = urlparse(url)
    base = f"{u.scheme}://{u.netloc}"
    rp = cache.get(base)
    if rp is None:
        rp = urllib.robotparser.RobotFileParser()
        rp.set_url(base + "/robots.txt")
        try:
            rp.read()
        except Exception:
            # Не удалось прочитать robots.txt — на всякий случай не парсим.
            rp.disallow_all = True
        cache[base] = rp
    return rp.can_fetch(USER_AGENT, url)


def fetch_html(url: str, timeout: int = 15) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "es,en;q=0.8"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read(3_000_000).decode(charset, errors="replace")


def collect(urls: list[str], region: str = "spain", delay: float = 3.0,
            only_region: bool = True, fetcher=None) -> tuple[list[RealtorContact], list[str]]:
    """Скачать страницы (с учётом robots.txt) и собрать контакты без дублей по номеру."""
    robots: dict[str, urllib.robotparser.RobotFileParser] = {}
    results: list[RealtorContact] = []
    errors: list[str] = []
    seen_phones: set[str] = set()
    for index, url in enumerate(urls):
        if urlparse(url).scheme not in {"http", "https"}:
            errors.append(f"{url}: поддерживаются только http(s)")
            continue
        if not _robots_allows(url, robots):
            errors.append(f"{url}: запрещено robots.txt — пропущено")
            continue
        if index:
            time.sleep(max(delay, 1.0))
        try:
            html = (fetcher or fetch_html)(url)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            errors.append(f"{url}: {exc}")
            continue
        for contact in extract_contacts(html, url, region):
            if only_region and not contact.region_match:
                continue
            fresh = [p for p in contact.phones if p not in seen_phones]
            if not fresh:
                continue
            seen_phones.update(fresh)
            contact.phones = fresh
            results.append(contact)
    return results, errors


def collect_local(paths: list[Path], region: str = "spain",
                  only_region: bool = True) -> list[RealtorContact]:
    """То же, но из сохранённых HTML-файлов (без сети)."""
    results: list[RealtorContact] = []
    seen_phones: set[str] = set()
    for path in paths:
        html = path.read_text(encoding="utf-8", errors="replace")
        for contact in extract_contacts(html, path.name, region):
            if only_region and not contact.region_match:
                continue
            fresh = [p for p in contact.phones if p not in seen_phones]
            if fresh:
                seen_phones.update(fresh)
                contact.phones = fresh
                results.append(contact)
    return results


def export(contacts: list[RealtorContact], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.suffix.lower() == ".json":
        out.write_text(json.dumps([asdict(c) for c in contacts], ensure_ascii=False, indent=2), encoding="utf-8")
        return
    columns = ["name", "phones", "phone_type", "email", "address", "postcode", "website", "source_url", "region_match", "notes", "country"]
    if out.suffix.lower() == ".xlsx":
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font
        except ImportError as exc:
            raise RuntimeError("Для .xlsx нужен openpyxl: pip install openpyxl") from exc
        wb = Workbook()
        ws = wb.active
        ws.title = "realtors"
        ws.append(columns)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for contact in contacts:
            row = contact.to_row()
            ws.append([row[k] for k in columns])
            site = row["website"]
            if site.startswith(("http://", "https://")):
                ws.cell(row=ws.max_row, column=columns.index("website") + 1).hyperlink = site
        for index, column in enumerate(columns, 1):
            width = max([len(column)] + [len(str(ws.cell(row=r, column=index).value or "")) for r in range(2, ws.max_row + 1)])
            ws.column_dimensions[ws.cell(row=1, column=index).column_letter].width = min(width + 2, 60)
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        wb.save(out)
        return
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        for contact in contacts:
            writer.writerow({k: contact.to_row()[k] for k in columns})


# ---------------------------------------------------------------------------
# Автоматический поиск агентств через OpenStreetMap (Overpass API, открытые данные ODbL)
# ---------------------------------------------------------------------------
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
_OSM_AREAS = {
    "valencia": '["boundary"="administrative"]["admin_level"="6"]["name"~"^Val[eè]ncia"]',
    "spain": '["boundary"="administrative"]["admin_level"="2"]["ISO3166-1"="ES"]',
}
_OSM_PHONE_KEYS = ("phone", "contact:phone", "mobile", "contact:mobile")


def build_overpass_query(region: str) -> str:
    from .countries import COUNTRIES
    area = _OSM_AREAS.get(region.casefold())
    if area is None and region.upper() in COUNTRIES:
        area = f'["boundary"="administrative"]["admin_level"="2"]["ISO3166-1"="{region.upper()}"]'
    if area is None:
        raise ValueError(f"Неизвестный регион: {region}")
    return (
        f"[out:json][timeout:300];area{area}->.a;"
        '(nwr["office"="estate_agent"](area.a);nwr["shop"="estate_agent"](area.a););'
        "out tags center;"
    )


def parse_overpass(data: dict, region: str = "spain", country: str = "ES") -> list[RealtorContact]:
    contacts: list[RealtorContact] = []
    for element in data.get("elements", []):
        tags = element.get("tags") or {}
        name = (tags.get("name") or tags.get("operator") or "").strip()
        raw_phones = ";".join(tags.get(k, "") for k in _OSM_PHONE_KEYS)
        phones = find_phones(raw_phones.replace(";", " / "), country)
        website = (tags.get("website") or tags.get("contact:website") or "").strip()
        email = (tags.get("email") or tags.get("contact:email") or "").strip()
        street = " ".join(filter(None, (tags.get("addr:street"), tags.get("addr:housenumber"))))
        postcode = tags.get("addr:postcode", "")
        address = ", ".join(filter(None, (street, postcode, tags.get("addr:city"))))
        if not name or not (phones or website):
            continue
        contacts.append(RealtorContact(
            name=name, phones=phones, source_url=f"https://www.openstreetmap.org/{element.get('type')}/{element.get('id')}",
            address=address, postcode=postcode, email=email, website=website,
            region_match=region_matches(region, address, postcode=postcode) if country == "ES" and region != "valencia" else True,
            notes=["osm"], country=country,
        ))
    return contacts


def discover_postgis(service: str = "geofabrik", region: str = "valencia",
                     enrich: bool = False, delay: float = 3.0,
                     max_sites: int = 200, fetcher=None) -> tuple[list[RealtorContact], list[str]]:
    """Искать контакты локально в стандартных таблицах osm2pgsql/PostGIS."""
    from .countries import COUNTRIES

    if not re.fullmatch(r"[A-Za-z0-9_.-]+", service):
        raise ValueError("Имя PostgreSQL service может содержать только буквы, цифры, '.', '_' и '-'")

    query = """
        SELECT json_build_object(
            'type', osm_type,
            'id', osm_id,
            'tags', hstore_to_json(tags)
        )::text
        FROM (
            SELECT 'node'::text AS osm_type, osm_id, tags
            FROM planet_osm_point
            UNION ALL
            SELECT CASE WHEN osm_id < 0 THEN 'relation' ELSE 'way' END,
                   abs(osm_id), tags
            FROM planet_osm_polygon
        ) AS features
        WHERE ((tags ? 'office' AND tags->'office' = 'estate_agent')
            OR (tags ? 'shop' AND tags->'shop' = 'estate_agent'))
          AND tags ?| ARRAY['phone', 'contact:phone', 'mobile', 'contact:mobile',
                            'website', 'contact:website']
        ORDER BY osm_type, osm_id
    """
    try:
        result = subprocess.run(
            ["psql", "-X", "-A", "-t", "-q", "--set=ON_ERROR_STOP=1", "-c", query],
            check=False, capture_output=True, text=True, timeout=300,
            env={**os.environ, "PGSERVICE": service},
        )
    except FileNotFoundError as exc:
        raise RuntimeError("Не найден psql. Установите PostgreSQL client и настройте ~/.pg_service.conf.") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Локальный запрос PostGIS не завершился за 5 минут.") from exc
    if result.returncode:
        detail = result.stderr.strip() or f"psql завершился с кодом {result.returncode}"
        raise RuntimeError(f"Ошибка чтения PostGIS service '{service}': {detail}")

    elements = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        try:
            elements.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise RuntimeError("psql вернул некорректный JSON; проверьте настройки базы osm2pgsql.") from exc

    country = region.upper() if region.upper() in COUNTRIES else "ES"
    parse_region = "spain" if region.upper() == "ES" else region
    contacts = parse_overpass({"elements": elements}, parse_region, country)
    if country == "ES" and region.casefold() == "valencia":
        for contact in contacts:
            contact.region_match = region_matches("valencia", contact.name, contact.address, postcode=contact.postcode)
        contacts = [contact for contact in contacts if contact.region_match]

    errors: list[str] = []
    if enrich:
        contacts, errors = enrich_website_contacts(contacts, delay, max_sites, fetcher=fetcher)

    seen: set[str] = set()
    unique: list[RealtorContact] = []
    for contact in contacts:
        fresh = [phone for phone in contact.phones if phone not in seen]
        if contact.phones and not fresh:
            continue
        seen.update(fresh)
        contact.phones = fresh
        unique.append(contact)
    return [contact for contact in unique if contact.phones], errors


def postgis_cities(service: str, country: str, min_population: int = 50000,
                   limit: int = 200) -> tuple[list["City"], list[str]]:
    """Получить города из локальных planet_osm_point таблиц osm2pgsql."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", service):
        raise ValueError("Имя PostgreSQL service может содержать только буквы, цифры, '.', '_' и '-'")
    if min_population < 0 or limit < 1:
        raise ValueError("Порог населения должен быть неотрицательным, а лимит городов — больше нуля")
    query = """
        SELECT json_build_object(
            'type', 'node',
            'id', osm_id,
            'lat', ST_Y(ST_Transform(way, 4326)),
            'lon', ST_X(ST_Transform(way, 4326)),
            'tags', hstore_to_json(tags)
        )::text
        FROM planet_osm_point
        WHERE tags->'place' IN ('city', 'town')
          AND tags ? 'population'
          AND tags->'population' ~ '^[0-9]+$'
          AND (tags->'population')::bigint >= %d
        ORDER BY (tags->'population')::bigint DESC
        LIMIT %d
    """ % (min_population, limit)
    try:
        result = subprocess.run(
            ["psql", "-X", "-A", "-t", "-q", "--set=ON_ERROR_STOP=1", "-c", query],
            check=False, capture_output=True, text=True, timeout=300,
            env={**os.environ, "PGSERVICE": service},
        )
    except FileNotFoundError as exc:
        raise RuntimeError("Не найден psql. Установите PostgreSQL client и настройте ~/.pg_service.conf.") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Поиск городов в PostGIS не завершился за 5 минут.") from exc
    if result.returncode:
        detail = result.stderr.strip() or f"psql завершился с кодом {result.returncode}"
        raise RuntimeError(f"Ошибка чтения городов из PostGIS service '{service}': {detail}")
    elements = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        try:
            elements.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise RuntimeError("psql вернул некорректный JSON при чтении городов.") from exc
    return parse_osm_cities({"elements": elements}, country, min_population, limit), []


def enrich_website_contacts(contacts: list[RealtorContact], delay: float = 1.0,
                            max_sites: int = 200, max_pages_per_site: int = 3,
                            fetcher=None) -> tuple[list[RealtorContact], list[str]]:
    """Дозаполнить телефоны с сайта и его контактных страниц, соблюдая robots.txt."""
    errors: list[str] = []
    robots: dict[str, urllib.robotparser.RobotFileParser] = {}
    todo = [contact for contact in contacts
            if not contact.phones and contact.website.startswith(("http://", "https://"))][:max_sites]
    for index, contact in enumerate(todo):
        country = contact.country or "ES"
        website_host = (urlparse(contact.website).hostname or "").casefold()
        queue = [contact.website]
        visited: set[str] = set()
        while queue and len(visited) < max_pages_per_site and not contact.phones:
            page_url = queue.pop(0)
            if page_url in visited:
                continue
            visited.add(page_url)
            if not _robots_allows(page_url, robots):
                errors.append(f"{page_url}: запрещено robots.txt — пропущено")
                continue
            if index or len(visited) > 1:
                time.sleep(max(delay, 1.0))
            try:
                html = (fetcher or fetch_html)(page_url)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                errors.append(f"{page_url}: {exc}")
                continue
            for item in extract_contacts(html, page_url, "spain", country):
                for phone in item.phones:
                    if phone not in contact.phones:
                        contact.phones.append(phone)
                contact.email = contact.email or item.email
            if contact.phones:
                break
            parser = _PageParser()
            parser.feed(html)
            contact_links = []
            for link in parser.links:
                absolute = urllib.parse.urljoin(page_url, link)
                parsed = urlparse(absolute)
                path = parsed.path.casefold()
                if (parsed.scheme in {"http", "https"} and parsed.hostname
                        and parsed.hostname.casefold() == website_host
                        and re.search(r"(contact|kontakt|about|team|staff|agency|office|impressum)", path)
                        and absolute not in visited and absolute not in queue):
                    contact_links.append(absolute)
            queue.extend(contact_links[:max_pages_per_site - len(visited)])
        if contact.phones:
            contact.notes.append("phone-from-website")
    return [contact for contact in contacts if contact.phones], errors


def discover(region: str = "valencia", enrich: bool = False, delay: float = 3.0,
             max_sites: int = 200, fetcher=None) -> tuple[list[RealtorContact], list[str]]:
    """Найти агентства в регионе через Overpass; при enrich=True дозаполнить телефоны с их сайтов."""
    from .countries import COUNTRIES
    errors: list[str] = []
    country = region.upper() if region.upper() in COUNTRIES else "ES"
    body = urllib.parse.urlencode({"data": build_overpass_query(region)}).encode()
    request = urllib.request.Request(OVERPASS_URL, data=body, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=330) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        return [], [f"Overpass API: {exc}"]
    contacts = parse_overpass(data, region, country)

    if enrich:
        contacts, site_errors = enrich_website_contacts(contacts, delay, max_sites, fetcher=fetcher)
        errors.extend(site_errors)

    seen: set[str] = set()
    unique: list[RealtorContact] = []
    for contact in contacts:
        fresh = [p for p in contact.phones if p not in seen]
        if contact.phones and not fresh:
            continue
        seen.update(fresh)
        contact.phones = fresh
        unique.append(contact)
    return [c for c in unique if c.phones], errors


# ---------------------------------------------------------------------------
# Google Places API (New) — Text Search. Нужен свой ключ: переменная GOOGLE_PLACES_API_KEY.
# ---------------------------------------------------------------------------
PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
PLACES_FIELDS = ("places.id,places.displayName,places.formattedAddress,places.internationalPhoneNumber,"
                 "places.nationalPhoneNumber,places.websiteUri,nextPageToken")
CITIES = {
    "valencia": ["València", "Torrent", "Paterna", "Gandia", "Sagunto", "Alzira", "Mislata", "Burjassot",
                 "Xàtiva", "Ontinyent", "Cullera", "Sueca", "Requena", "Alaquàs", "Manises", "Catarroja",
                 "Benetússer", "Oliva", "Llíria", "Alfafar", "Xirivella", "Godella", "Cheste", "Utiel"],
    "spain": ["Madrid", "Barcelona", "València", "Sevilla", "Zaragoza", "Málaga", "Murcia", "Palma",
              "Las Palmas", "Bilbao", "Alicante", "Córdoba", "Valladolid", "Vigo", "Gijón", "Granada",
              "A Coruña", "Vitoria", "Elche", "Oviedo", "Santa Cruz de Tenerife", "Pamplona", "Almería",
              "San Sebastián", "Santander", "Castellón", "Burgos", "Albacete", "Marbella", "Tarragona"],
}


def parse_places(data: dict, region: str = "spain", country: str = "ES") -> list[RealtorContact]:
    contacts: list[RealtorContact] = []
    for place in data.get("places", []):
        name = (place.get("displayName") or {}).get("text", "").strip()
        phones = find_phones(f"{place.get('internationalPhoneNumber', '')} / {place.get('nationalPhoneNumber', '')}", country)
        address = place.get("formattedAddress", "")
        match = _POSTCODE_RE.search(address)
        postcode = match.group(1) if match else ""
        website = place.get("websiteUri", "")
        if not name or not (phones or website):
            continue
        contacts.append(RealtorContact(
            name=name, phones=phones[:1] if len(phones) > 1 and phones[0] == phones[-1] else phones,
            source_url=f"https://www.google.com/maps/place/?q=place_id:{place.get('id', '')}",
            address=address, postcode=postcode, website=website,
            region_match=region_matches(region, address, postcode=postcode) if country == "ES" else True,
            notes=["google-places"], country=country,
        ))
    return contacts


def google_places(region: str, api_key: str, cities: list[str] | None = None,
                  delay: float = 0.3) -> tuple[list[RealtorContact], list[str]]:
    """Искать агентства по городам региона. Каждый запрос отдаёт до 60 результатов (3 страницы)."""
    import urllib.parse  # noqa: F401  (на случай прямого импорта)
    errors: list[str] = []
    found: list[RealtorContact] = []
    seen_phones: set[str] = set()
    seen_places: set[str] = set()
    for city in cities or CITIES.get(region.casefold(), []):
        token = ""
        for _page in range(3):
            payload = {"textQuery": f"inmobiliaria {city}", "languageCode": "es", "regionCode": "ES", "pageSize": 20}
            if token:
                payload["pageToken"] = token
            request = urllib.request.Request(
                PLACES_URL, data=json.dumps(payload).encode(), method="POST",
                headers={"Content-Type": "application/json", "X-Goog-Api-Key": api_key,
                         "X-Goog-FieldMask": PLACES_FIELDS, "User-Agent": USER_AGENT},
            )
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    data = json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                errors.append(f"Google Places ({city}): HTTP {exc.code} {exc.read()[:200].decode('utf-8', 'replace')}")
                break
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
                errors.append(f"Google Places ({city}): {exc}")
                break
            for contact in parse_places(data, region):
                if region.casefold() == "valencia" and not contact.region_match:
                    continue
                if contact.source_url in seen_places:
                    continue
                seen_places.add(contact.source_url)
                fresh = [p for p in contact.phones if p not in seen_phones]
                if fresh:
                    seen_phones.update(fresh)
                    contact.phones = fresh
                    found.append(contact)
                elif not contact.phones and contact.website:
                    found.append(contact)
            token = data.get("nextPageToken", "")
            time.sleep(delay)
            if not token:
                break
    return found, errors


# ---------------------------------------------------------------------------
# Тип номера, фильтры и инкрементальная база SQLite
# ---------------------------------------------------------------------------
def phone_type(phone: str) -> str:
    """mobile/landline для +34 (6xx/7xx — мобильные); для других стран — по `phonenumbers`, иначе unknown."""
    if phone.startswith("+34"):
        return "mobile" if phone[3:4] in {"6", "7"} else "landline"
    try:
        import phonenumbers
        kind = phonenumbers.number_type(phonenumbers.parse(phone))
        if kind == phonenumbers.PhoneNumberType.MOBILE:
            return "mobile"
        if kind == phonenumbers.PhoneNumberType.FIXED_LINE:
            return "landline"
    except Exception:
        pass
    return "unknown"


def filter_mobile(contacts: list[RealtorContact]) -> list[RealtorContact]:
    """Оставить только мобильные номера; контакты без них убираются."""
    result = []
    for contact in contacts:
        mobiles = [p for p in contact.phones if phone_type(p) == "mobile"]
        if mobiles:
            contact.phones = mobiles
            result.append(contact)
    return result


def save_new(contacts: list[RealtorContact], db_path: Path) -> list[RealtorContact]:
    """Записать контакты в SQLite (ключ — номер) и вернуть только те, которых там ещё не было."""
    import sqlite3
    from datetime import datetime, timezone

    db_path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    new: list[RealtorContact] = []
    with sqlite3.connect(db_path) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS realtors (
            phone TEXT PRIMARY KEY, name TEXT, email TEXT, address TEXT, postcode TEXT,
            website TEXT, source_url TEXT, notes TEXT, first_seen TEXT)""")
        have = {row[1] for row in db.execute("PRAGMA table_info(realtors)")}
        for column in ("country", "site_status", "site_checked"):
            if column not in have:
                db.execute(f"ALTER TABLE realtors ADD COLUMN {column} TEXT")
        for contact in contacts:
            fresh = []
            for phone in contact.phones:
                cursor = db.execute(
                    "INSERT OR IGNORE INTO realtors (phone, name, email, address, postcode, website, source_url,"
                    " notes, first_seen, country) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (phone, contact.name, contact.email, contact.address, contact.postcode,
                     contact.website, contact.source_url, "; ".join(contact.notes), now, contact.country))
                if cursor.rowcount:
                    fresh.append(phone)
            if fresh:
                contact.phones = fresh
                new.append(contact)
    return new


# ---------------------------------------------------------------------------
# Города США и ЕС: список из OSM + поиск агентств через Google Places по каждому городу
# ---------------------------------------------------------------------------
@dataclass
class City:
    name: str
    lat: float
    lon: float
    population: int
    country: str


def osm_cities(country: str, min_population: int = 50000, limit: int = 200) -> tuple[list[City], list[str]]:
    """Крупнейшие города/городки страны (place=city|town с тегом population) из OpenStreetMap."""
    digits = max(len(str(min_population)), 1)
    query = (f'[out:json][timeout:180];area["boundary"="administrative"]["admin_level"="2"]'
             f'["ISO3166-1"="{country.upper()}"]->.a;'
             f'node["place"~"^(city|town)$"]["population"~"^[0-9]{{{digits},}}$"](area.a);out body;')
    body = urllib.parse.urlencode({"data": query}).encode()
    request = urllib.request.Request(OVERPASS_URL, data=body, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=200) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        return [], [f"Overpass (города {country}): {exc}"]
    return parse_osm_cities(data, country, min_population, limit), []


def parse_osm_cities(data: dict, country: str, min_population: int = 50000, limit: int = 200) -> list[City]:
    cities: dict[str, City] = {}
    for element in data.get("elements", []):
        tags = element.get("tags") or {}
        name = (tags.get("name:en") if country.upper() != "US" else None) or tags.get("name") or ""
        try:
            population = int(str(tags.get("population", "0")).replace(",", "").replace(" ", ""))
        except ValueError:
            continue
        if not name or population < min_population or "lat" not in element:
            continue
        key = f"{name}|{round(element['lat'], 1)}|{round(element['lon'], 1)}"
        cities[key] = City(name, element["lat"], element["lon"], population, country.upper())
    return sorted(cities.values(), key=lambda c: c.population, reverse=True)[:limit]


def interleave(per_country: dict[str, list[City]]) -> list[City]:
    """Чередовать города стран по убыванию населения, чтобы лимит запросов делился между странами."""
    import itertools
    mixed = itertools.zip_longest(*per_country.values())
    return [city for group in mixed for city in group if city is not None]


def google_places_cities(cities: list[City], api_key: str, max_queries: int = 500, pages: int = 1,
                         radius_m: float = 15000.0, delay: float = 0.3,
                         progress=None) -> tuple[list[RealtorContact], list[str], int]:
    """Искать агентства по списку городов. Каждый HTTP-запрос тарифицируется Google; лимит — max_queries."""
    from .countries import COUNTRIES

    errors: list[str] = []
    found: list[RealtorContact] = []
    seen_phones: set[str] = set()
    seen_places: set[str] = set()
    used = 0
    for city in cities:
        if used >= max_queries:
            errors.append(f"Достигнут лимит запросов ({max_queries}); остальные города пропущены")
            break
        _, _, lang, term = COUNTRIES[city.country]
        token = ""
        for _page in range(max(1, pages)):
            if used >= max_queries:
                break
            payload = {
                "textQuery": f"{term} {city.name}", "languageCode": lang, "regionCode": city.country, "pageSize": 20,
                "locationBias": {"circle": {"center": {"latitude": city.lat, "longitude": city.lon}, "radius": radius_m}},
            }
            if token:
                payload["pageToken"] = token
            request = urllib.request.Request(
                PLACES_URL, data=json.dumps(payload).encode(), method="POST",
                headers={"Content-Type": "application/json", "X-Goog-Api-Key": api_key,
                         "X-Goog-FieldMask": PLACES_FIELDS, "User-Agent": USER_AGENT})
            used += 1
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    data = json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                errors.append(f"Google Places ({city.name}, {city.country}): HTTP {exc.code}")
                if exc.code in (400, 401, 403, 429):  # ключ/квота/биллинг — дальше нет смысла
                    return found, errors + ["Остановлено из-за ошибки доступа к API"], used
                break
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
                errors.append(f"Google Places ({city.name}, {city.country}): {exc}")
                break
            for contact in parse_places(data, "spain", city.country):
                if contact.source_url in seen_places:
                    continue
                seen_places.add(contact.source_url)
                fresh = [p for p in contact.phones if p not in seen_phones]
                if fresh:
                    seen_phones.update(fresh)
                    contact.phones = fresh
                    found.append(contact)
                elif not contact.phones and contact.website:
                    found.append(contact)
            token = data.get("nextPageToken", "")
            time.sleep(delay)
            if not token:
                break
        if progress:
            progress(used, max_queries, len(found))
    return found, errors, used


# ---------------------------------------------------------------------------
# Проверка сайтов из базы и выгрузка базы
# ---------------------------------------------------------------------------
def check_url_alive(url: str, timeout: int = 15) -> str:
    """ok — сайт отвечает; restricted — отвечает, но блокирует ботов (403/429); dead — не открывается."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "es,en;q=0.8"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return "ok" if response.status < 400 else "dead"
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 429):
            return "restricted"
        return "dead"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return "dead"


def check_sites(db_path: Path, delay: float = 2.0, max_sites: int = 500, recheck_days: int = 7,
                checker=check_url_alive) -> dict[str, int]:
    import sqlite3
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    threshold = (now - timedelta(days=recheck_days)).isoformat(timespec="seconds")
    counts = {"ok": 0, "restricted": 0, "dead": 0}
    with sqlite3.connect(db_path) as db:
        have = {row[1] for row in db.execute("PRAGMA table_info(realtors)")}
        for column in ("country", "site_status", "site_checked"):
            if column not in have:
                db.execute(f"ALTER TABLE realtors ADD COLUMN {column} TEXT")
        sites = [row[0] for row in db.execute(
            "SELECT DISTINCT website FROM realtors WHERE website LIKE 'http%' AND "
            "(site_checked IS NULL OR site_checked < ?) LIMIT ?", (threshold, max_sites))]
        for index, site in enumerate(sites):
            if index:
                time.sleep(max(delay, 1.0))
            status = checker(site)
            counts[status] = counts.get(status, 0) + 1
            db.execute("UPDATE realtors SET site_status=?, site_checked=? WHERE website=?",
                       (status, now.isoformat(timespec="seconds"), site))
    return counts


def load_db_contacts(db_path: Path, alive_only: bool = False, country: str = "") -> list[RealtorContact]:
    import sqlite3

    query = ("SELECT phone, name, email, address, postcode, website, source_url, notes, country, site_status "
             "FROM realtors WHERE 1=1")
    params: list = []
    if alive_only:
        query += " AND (site_status IS NULL OR site_status != 'dead')"
    if country:
        query += " AND country = ?"
        params.append(country.upper())
    grouped: dict[tuple, RealtorContact] = {}
    with sqlite3.connect(db_path) as db:
        for phone, name, email, address, postcode, website, source_url, notes, ctry, status in db.execute(query, params):
            key = (name, website or address)
            contact = grouped.get(key)
            if contact is None:
                note_list = [n for n in (notes or "").split("; ") if n] + ([f"site:{status}"] if status else [])
                grouped[key] = RealtorContact(name or "", [phone], source_url or "", address or "", postcode or "",
                                              email or "", website or "", True, note_list, ctry or "")
            else:
                contact.phones.append(phone)
    return list(grouped.values())
