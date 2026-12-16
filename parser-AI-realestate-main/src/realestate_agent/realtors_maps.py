"""Сбор агентств из веб-карты Google Maps через Playwright (браузерная автоматизация).

ВНИМАНИЕ: автоматический сбор данных из интерфейса Google Maps нарушает условия
использования Google, может приводить к капче/блокировке IP, а вёрстка (селекторы)
меняется без предупреждения. Предпочитайте официальные источники: `--discover` (OSM)
и `--google` (Places API). Этот режим включается только флагом --accept-maps-tos-risk.

Установка: pip install playwright && playwright install chromium
"""
from __future__ import annotations

import random
import re
import time
from urllib.parse import quote

from .realtors import USER_AGENT, CITIES, RealtorContact, normalize_phone, region_matches, _POSTCODE_RE

SEARCH_URL = "https://www.google.com/maps/search/{query}?hl=es"
FEED = 'div[role="feed"]'
PLACE_LINK = f'{FEED} a[href*="/maps/place/"]'
END_MARKERS = ("has llegado al final", "you've reached the end")
CONSENT_BUTTONS = ("Rechazar todo", "Aceptar todo", "Reject all", "Accept all")


def phone_from_item_id(item_id: str, country: str = "ES") -> str | None:
    """`phone:tel:961234567` (атрибут data-item-id кнопки телефона) -> E.164 для страны."""
    match = re.search(r"phone:tel:([+\d]+)", item_id or "")
    return normalize_phone(match.group(1), country) if match else None


def build_contact(name: str, phone_ids: list[str], address: str, website: str, url: str,
                  region: str, country: str = "ES") -> RealtorContact | None:
    phones = [p for p in (phone_from_item_id(i, country) for i in phone_ids) if p]
    if not name or not (phones or website):
        return None
    match = _POSTCODE_RE.search(address)
    postcode = match.group(1) if match else ""
    return RealtorContact(
        name=name.strip(), phones=phones, source_url=url, address=address.strip(), postcode=postcode,
        website=website, region_match=region_matches(region, address, postcode=postcode) if country == "ES" else True,
        notes=["maps-web"], country=country,
    )


def _accept_consent(page) -> None:
    for label in CONSENT_BUTTONS:
        button = page.get_by_role("button", name=label)
        if button.count():
            button.first.click()
            page.wait_for_load_state("domcontentloaded")
            return


def _blocked(page) -> bool:
    """Google показал капчу/«необычный трафик» — дальше не продолжаем (обход не предусмотрен)."""
    return "google.com/sorry" in page.url or "unusual traffic" in (page.title() or "").casefold()


def _scroll_feed(page, limit: int) -> list[str]:
    links: dict[str, None] = {}
    stale = 0
    while len(links) < limit and stale < 4:
        before = len(links)
        for href in page.eval_on_selector_all(PLACE_LINK, "els => els.map(e => e.href)"):
            links.setdefault(href, None)
        page.eval_on_selector(FEED, "el => el.scrollBy(0, el.scrollHeight)")
        time.sleep(random.uniform(1.2, 2.2))
        body = (page.inner_text(FEED) or "").casefold()
        if any(marker in body for marker in END_MARKERS):
            for href in page.eval_on_selector_all(PLACE_LINK, "els => els.map(e => e.href)"):
                links.setdefault(href, None)
            break
        stale = stale + 1 if len(links) == before else 0
    return list(links)[:limit]


# (подпись города, URL поиска, страна)
Query = tuple[str, str, str]


def _run(queries: list[Query], region: str, max_per_city: int, headless: bool,
         progress=None) -> tuple[list[RealtorContact], list[str]]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return [], ["Playwright не установлен: pip install playwright && playwright install chromium"]

    errors: list[str] = []
    found: list[RealtorContact] = []
    seen: set[str] = set()
    seen_places: set[str] = set()
    national_warned = False
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=headless)
        context = browser.new_context(locale="es-ES", viewport={"width": 1280, "height": 900})
        page = context.new_page()
        for index, (label, url, country) in enumerate(queries, 1):
            try:
                page.goto(url, timeout=45000)
                _accept_consent(page)
                if _blocked(page):
                    errors.append("Google запросил капчу/ограничил трафик — остановлено. Подождите и запустите позже, "
                                  "либо используйте официальные источники (--discover, --google).")
                    break
                page.wait_for_selector(FEED, timeout=15000)
                links = _scroll_feed(page, max_per_city)
            except Exception as exc:  # таймаут, смена вёрстки
                errors.append(f"{label}: {type(exc).__name__}: {str(exc)[:120]}")
                continue
            blocked = False
            for link in links:
                try:
                    page.goto(link, timeout=45000)
                    if _blocked(page):
                        blocked = True
                        break
                    page.wait_for_selector("h1", timeout=10000)
                    name = page.inner_text("h1")
                    phone_ids = page.eval_on_selector_all(
                        'button[data-item-id^="phone:tel:"]', "els => els.map(e => e.getAttribute('data-item-id'))")
                    address = page.locator('button[data-item-id="address"]')
                    website = page.locator('a[data-item-id="authority"]')
                    contact = build_contact(
                        name, phone_ids,
                        (address.first.get_attribute("aria-label") or "").replace("Dirección:", "") if address.count() else "",
                        (website.first.get_attribute("href") or "") if website.count() else "",
                        link, region, country)
                    if contact and link in seen_places:
                        continue
                    if contact:
                        seen_places.add(link)
                    if not contact and phone_ids and country not in {"ES", "US"} and not national_warned:
                        national_warned = True
                        errors.append(f"{country}: номера в национальном формате не разобраны — установите phonenumbers")
                except Exception as exc:
                    errors.append(f"{link[:80]}: {type(exc).__name__}")
                    continue
                time.sleep(random.uniform(1.5, 3.0))
                if not contact or (country == "ES" and region.casefold() == "valencia" and not contact.region_match):
                    continue
                fresh = [p for p in contact.phones if p not in seen]
                if fresh:
                    seen.update(fresh)
                    contact.phones = fresh
                    found.append(contact)
                elif not contact.phones and contact.website:
                    found.append(contact)
            if blocked:
                errors.append("Google запросил капчу/ограничил трафик — остановлено.")
                break
            if progress:
                progress(index, len(queries), len(found))
        browser.close()
    return found, errors


def scrape_maps(region: str = "valencia", cities: list[str] | None = None, max_per_city: int = 40,
                headless: bool = True) -> tuple[list[RealtorContact], list[str]]:
    """Испания: города региона (как раньше)."""
    queries = [(city, SEARCH_URL.format(query=quote(f"inmobiliaria {city}")), "ES")
               for city in (cities or CITIES.get(region.casefold(), []))]
    return _run(queries, region, max_per_city, headless)


def scrape_maps_cities(cities: list, max_per_city: int = 40, headless: bool = True,
                       progress=None) -> tuple[list[RealtorContact], list[str]]:
    """США/ЕС: список City (из osm_cities/interleave); запрос на языке страны, карта центрируется на городе."""
    from .countries import COUNTRIES

    queries: list[Query] = []
    for city in cities:
        _, _, lang, term = COUNTRIES[city.country]
        url = (f"https://www.google.com/maps/search/{quote(f'{term} {city.name}')}/@{city.lat},{city.lon},12z?hl={lang}")
        queries.append((f"{city.name}, {city.country}", url, city.country))
    return _run(queries, "spain", max_per_city, headless, progress)


class JsFetcher:
    """Headless-браузер для сайтов, где контакты подгружаются JavaScript'ом.

    Использование: `with JsFetcher() as fetch: html = fetch(url)`. Картинки, шрифты и
    медиа не загружаются, чтобы страницы открывались быстрее.
    """

    def __init__(self, headless: bool = True, timeout_ms: int = 30000) -> None:
        self.headless = headless
        self.timeout_ms = timeout_ms

    def __enter__(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError("Playwright не установлен: pip install playwright && playwright install chromium") from exc
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=self.headless)
        context = self._browser.new_context(locale="es-ES", user_agent=USER_AGENT)
        context.route("**/*", lambda route: route.abort()
                      if route.request.resource_type in {"image", "font", "media"} else route.continue_())
        self._page = context.new_page()
        return self

    def __call__(self, url: str) -> str:
        self._page.goto(url, timeout=self.timeout_ms, wait_until="domcontentloaded")
        try:
            self._page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass  # часть сайтов никогда не «затихает» — берём то, что есть
        return self._page.content()

    def __exit__(self, *exc) -> None:
        self._browser.close()
        self._pw.stop()
