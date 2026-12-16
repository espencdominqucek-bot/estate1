import argparse
import os
import time
import json
from pathlib import Path

from .compliance import check_ad_text
from .discovery import rank_candidates
from .models import GroupCandidate
from .countries import resolve_countries
from .outreach import DEFAULT_TEMPLATE, append_phones, confirm_sent, write_phones, check_message, invalid_phones, load_contacts, load_phone_list, prepare, render_html
from .realtors import REGIONS, collect, collect_local, discover, discover_postgis, enrich_website_contacts, check_sites, export, filter_mobile, google_places, google_places_cities, interleave, load_db_contacts, osm_cities, postgis_cities, save_new


def main() -> None:
    parser = argparse.ArgumentParser(description="Инструменты проверки и ранжирования групп недвижимости")
    subparsers = parser.add_subparsers(dest="command", required=True)
    rank = subparsers.add_parser("rank", help="Ранжировать группы из подготовленного JSON-файла")
    rank.add_argument("file", type=Path)
    rank.add_argument("--country", required=True, help="ISO-код страны, например ES")
    rank.add_argument("--keywords", nargs="+", default=[])
    check = subparsers.add_parser("check-ad", help="Выполнить базовую проверку текста объявления")
    check.add_argument("file", type=Path)
    realtors = subparsers.add_parser("realtors", help="Собрать бизнес-контакты агентств/риелторов (ES, Valencia)")
    realtors.add_argument("--discover", action="store_true", help="Найти агентства автоматически (OpenStreetMap)")
    realtors.add_argument("--google", action="store_true", help="Искать через Google Places API (ключ в GOOGLE_PLACES_API_KEY)")
    realtors.add_argument("--country", help="Страны вместо --region: US, EU, DE,FR, EU,US (коды ISO)")
    realtors.add_argument("--min-population", type=int, default=50000, help="С --country: минимум жителей в городе")
    realtors.add_argument("--max-cities", type=int, default=200, help="С --country: городов на страну (по убыванию населения)")
    realtors.add_argument("--max-queries", type=int, default=500, help="С --country: лимит платных запросов к Google (--google) или городов для обхода (--maps)")
    realtors.add_argument("--pages", type=int, default=1, help="Страниц по 20 результатов на город (каждая — отдельный запрос)")
    realtors.add_argument("--yes", action="store_true", help="Подтвердить большой лимит запросов (больше 1000)")
    realtors.add_argument("--maps", action="store_true", help="Парсить веб-карту Google Maps через Playwright (рискованно)")
    realtors.add_argument("--accept-maps-tos-risk", action="store_true", help="Подтвердить, что вы понимаете риск нарушения условий Google")
    realtors.add_argument("--max-per-city", type=int, default=40, help="С --maps: лимит агентств на город")
    realtors.add_argument("--show-browser", action="store_true", help="С --maps: показывать окно браузера")
    realtors.add_argument("--only-mobile", action="store_true", help="Оставить только мобильные номера (6xx/7xx)")
    realtors.add_argument("--db", type=Path, help="SQLite-база: запоминает найденное между запусками")
    realtors.add_argument("--new-only", action="store_true", help="С --db: выводить только новые контакты")
    realtors.add_argument("--js", action="store_true", help="Открывать сайты агентств в headless-браузере (Playwright) для страниц с JavaScript")
    realtors.add_argument("--enrich", action="store_true", help="С --discover: дозаполнить телефоны с сайтов агентств")
    realtors.add_argument("--postgis-service", help="С --discover: искать в локальной базе osm2pgsql через PostgreSQL service вместо Overpass")
    realtors.add_argument("--urls", nargs="*", default=[], help="Страницы агентств (http/https)")
    realtors.add_argument("--urls-file", type=Path, help="Файл со ссылками, по одной на строку")
    realtors.add_argument("--html", nargs="*", type=Path, default=[], help="Локальные сохранённые HTML-файлы")
    realtors.add_argument("--region", default="spain", choices=sorted(REGIONS), help="spain или valencia")
    realtors.add_argument("--all", action="store_true", help="Не отбрасывать контакты вне региона")
    realtors.add_argument("--delay", type=float, default=3.0, help="Пауза между запросами, сек (минимум 1)")
    realtors.add_argument("--out", type=Path, default=Path("realtors.csv"), help="CSV или JSON")
    sites = subparsers.add_parser("check-sites", help="Проверить, что сайты агентств из базы ещё открываются")
    sites.add_argument("--db", type=Path, default=Path("realtors.db"))
    sites.add_argument("--delay", type=float, default=2.0)
    sites.add_argument("--max-sites", type=int, default=500)
    sites.add_argument("--recheck-days", type=int, default=7, help="Не проверять повторно сайты, проверенные недавно")
    dbx = subparsers.add_parser("export-db", help="Выгрузить базу SQLite в CSV/JSON/XLSX")
    dbx.add_argument("--db", type=Path, default=Path("realtors.db"))
    dbx.add_argument("--out", type=Path, default=Path("realtors-db.csv"))
    dbx.add_argument("--alive-only", action="store_true", help="Без агентств, чей сайт не открывается")
    dbx.add_argument("--country", default="", help="Только одна страна (код ISO)")
    outreach = subparsers.add_parser("outreach", help="Ручная рассылка: wa.me-ссылки, opt-out список, проверка текста")
    outreach.add_argument("--contacts", type=Path, help="CSV/JSON из команды realtors")
    outreach.add_argument("--template", type=Path, help="Файл с текстом ({name} подставляется)")
    outreach.add_argument("--init-template", type=Path, help="Создать пример шаблона и выйти")
    outreach.add_argument("--optout", type=Path, default=Path("optout.txt"), help="Список номеров, которым писать нельзя")
    outreach.add_argument("--add-optout", nargs="+", metavar="PHONE", help="Добавить номера в opt-out и выйти")
    outreach.add_argument("--history", type=Path, default=Path("outreach-history.txt"), help="Уже подготовленные номера")
    outreach.add_argument("--pending", type=Path, default=Path("outreach-pending.txt"), help="Текущая пачка, отправка которой ещё не подтверждена")
    outreach.add_argument("--confirm-sent", nargs="*", metavar="PHONE", help="Подтвердить отправку: все номера пачки или только указанные")
    outreach.add_argument("--limit", type=int, default=30, help="Максимум сообщений в пачке")
    outreach.add_argument("--include-us", action="store_true", help="Не отсеивать номера США (+1); см. предупреждение про TCPA в README")
    outreach.add_argument("--include-landline", action="store_true", help="Не отсеивать городские номера")
    outreach.add_argument("--out", type=Path, default=Path("outreach.html"))
    outreach.add_argument("--dry-run", action="store_true", help="Показать счётчики, не создавая файл и не записывая историю")
    args = parser.parse_args()

    if args.command == "rank":
        data = json.loads(args.file.read_text(encoding="utf-8"))
        candidates = [GroupCandidate.from_dict(item) for item in data]
        results = rank_candidates(candidates, args.country, args.keywords)
        for score, candidate in results:
            print(f"{score}\t{candidate.platform}\t{candidate.title}\t{candidate.url}")
        if not results:
            print("Нет подходящих подтверждённых групп.")
    elif args.command == "check-sites":
        if not args.db.exists():
            parser.error(f"База не найдена: {args.db}")
        counts = check_sites(args.db, args.delay, args.max_sites, args.recheck_days)
        print(f"Проверено сайтов: {sum(counts.values())} (ok {counts['ok']}, ограничены {counts['restricted']}, не открываются {counts['dead']})")
    elif args.command == "export-db":
        if not args.db.exists():
            parser.error(f"База не найдена: {args.db}")
        rows = load_db_contacts(args.db, args.alive_only, args.country)
        export(rows, args.out)
        print(f"Выгружено агентств: {len(rows)} -> {args.out}")
    elif args.command == "outreach":
        if args.init_template:
            args.init_template.write_text(DEFAULT_TEMPLATE, encoding="utf-8")
            print(f"Шаблон создан: {args.init_template}. Заполните поля в [скобках].")
            return
        if args.add_optout:
            added = append_phones(args.optout, args.add_optout)
            print(f"Добавлено в {args.optout}: {len(added)}")
            for bad in invalid_phones(args.add_optout):
                print(f"! Не похоже на номер Испании, пропущено: {bad}")
            return
        if args.confirm_sent is not None:
            done = confirm_sent(args.pending, args.history, args.confirm_sent or None)
            print(f"Перенесено в историю: {len(done)}. Осталось в ожидании: {len(load_phone_list(args.pending))}")
            return
        if not args.contacts or not args.template:
            parser.error("Нужны --contacts и --template (шаблон: --init-template шаблон.txt)")
        template = args.template.read_text(encoding="utf-8")
        errors, warnings = check_message(template)
        for w in warnings:
            print(f"? check-ad: {w}")
        if errors:
            for e in errors:
                print(f"! {e}")
            raise SystemExit(1)
        items, skipped = prepare(load_contacts(args.contacts), template, load_phone_list(args.optout),
                                 load_phone_list(args.history), args.limit, not args.include_landline, args.include_us)
        if not args.dry_run:
            args.out.write_text(render_html(items), encoding="utf-8")
            write_phones(args.pending, [i.phone for i in items])
        if items and not args.dry_run:
            print("Отправив сообщения, подтвердите: outreach --confirm-sent (или --confirm-sent +34... для части)")
        print(f"{'[dry-run] ' if args.dry_run else ''}Готово: {len(items)} ссылок -> {args.out}. Пропущено: opt-out {skipped['optout']}, "
              f"уже были {skipped['history']}, городские {skipped['landline']}, США {skipped['us']}")
    elif args.command == "realtors":
        if args.postgis_service and not (args.discover or args.google or args.maps):
            parser.error("--postgis-service требует --discover, --google или --maps")
        urls = list(args.urls)
        if args.urls_file:
            urls += [ln.strip() for ln in args.urls_file.read_text(encoding="utf-8").splitlines()
                     if ln.strip() and not ln.startswith("#")]
        if not urls and not args.html and not args.discover and not args.google and not args.maps:
            parser.error("Укажите --discover, --google, --maps, --urls, --urls-file или --html")
        try:
            countries = resolve_countries(args.country) if args.country else []
        except ValueError as exc:
            parser.error(str(exc))
        if args.google and args.max_queries > 1000 and not args.yes:
            parser.error(f"--max-queries {args.max_queries}: это до {args.max_queries} платных запросов к Google. Проверьте тарифы и добавьте --yes")
        import contextlib
        js_ctx = contextlib.nullcontext(None)
        if args.js:
            from .realtors_maps import JsFetcher
            js_ctx = JsFetcher(headless=not args.show_browser)
        with js_ctx as fetcher:
            contacts, errors = collect(urls, args.region, args.delay, not args.all, fetcher) if urls else ([], [])
            found, disc_errors = [], []
            if args.discover:
                for region in (countries or [args.region]):
                    if args.postgis_service:
                        try:
                            part, part_errors = discover_postgis(
                                args.postgis_service, region, args.enrich, args.delay, fetcher=fetcher)
                        except (RuntimeError, ValueError) as exc:
                            parser.error(str(exc))
                    else:
                        part, part_errors = discover(region, args.enrich, args.delay, fetcher=fetcher)
                    found += part
                    disc_errors += part_errors
        if args.discover:
            contacts += found
            errors += disc_errors
        if args.google:
            key = os.environ.get("GOOGLE_PLACES_API_KEY", "")
            if not key:
                parser.error("Для --google задайте переменную окружения GOOGLE_PLACES_API_KEY")
            if countries:
                per_country, g_errors = {}, []
                for index, code in enumerate(countries):
                    if index:
                        time.sleep(2)
                    if args.postgis_service:
                        try:
                            cities, city_errors = postgis_cities(
                                args.postgis_service, code, args.min_population, args.max_cities)
                        except (RuntimeError, ValueError) as exc:
                            parser.error(str(exc))
                    else:
                        cities, city_errors = osm_cities(code, args.min_population, args.max_cities)
                    g_errors += city_errors
                    per_country[code] = cities
                all_cities = interleave(per_country)
                print(f"Городов для поиска: {len(all_cities)} ({', '.join(f'{c}:{len(v)}' for c, v in per_country.items())}); "
                      f"лимит запросов: {args.max_queries}")
                found, search_errors, used = google_places_cities(
                    all_cities, key, args.max_queries, args.pages,
                    progress=lambda u, m, n: print(f"  запросов {u}/{m}, контактов {n}") if u % 25 == 0 else None)
                g_errors += search_errors
                print(f"Использовано запросов Google: {used}")
            else:
                found, g_errors = google_places(args.region, key)
            if args.enrich:
                found, site_errors = enrich_website_contacts(found, args.delay)
                g_errors += site_errors
            else:
                found = [contact for contact in found if contact.phones]
            seen = {p for c in contacts for p in c.phones}
            for c in found:
                c.phones = [p for p in c.phones if p not in seen]
                if c.phones:
                    seen.update(c.phones)
                    contacts.append(c)
            errors += g_errors
        if args.maps:
            if not args.accept_maps_tos_risk:
                parser.error("--maps нарушает условия Google Maps; добавьте --accept-maps-tos-risk, если понимаете риск")
            from .realtors_maps import scrape_maps, scrape_maps_cities
            if countries:
                per_country, m_errors = {}, []
                for index, code in enumerate(countries):
                    if index:
                        time.sleep(2)
                    if args.postgis_service:
                        try:
                            cities, city_errors = postgis_cities(
                                args.postgis_service, code, args.min_population, args.max_cities)
                        except (RuntimeError, ValueError) as exc:
                            parser.error(str(exc))
                    else:
                        cities, city_errors = osm_cities(code, args.min_population, args.max_cities)
                    m_errors += city_errors
                    per_country[code] = cities
                all_cities = interleave(per_country)[: args.max_queries]
                print(f"Городов для обхода на карте: {len(all_cities)}")
                found, run_errors = scrape_maps_cities(
                    all_cities, args.max_per_city, not args.show_browser,
                    progress=lambda i, n, c: print(f"  город {i}/{n}, контактов {c}"))
                m_errors += run_errors
            else:
                found, m_errors = scrape_maps(args.region, None, args.max_per_city, not args.show_browser)
            if args.enrich:
                found, site_errors = enrich_website_contacts(found, args.delay)
                m_errors += site_errors
            else:
                found = [contact for contact in found if contact.phones]
            seen = {p for c in contacts for p in c.phones}
            for c in found:
                c.phones = [p for p in c.phones if p not in seen]
                if c.phones:
                    seen.update(c.phones)
                    contacts.append(c)
            errors += m_errors
        contacts += collect_local(args.html, args.region, not args.all)
        if args.only_mobile:
            contacts = filter_mobile(contacts)
        if args.db:
            fresh = save_new(contacts, args.db)
            if args.new_only:
                contacts = fresh
        export(contacts, args.out)
        for contact in contacts:
            print(f"{contact.name}\t{', '.join(contact.phones)}\t{contact.postcode}")
        for err in errors:
            print(f"! {err}")
        print(f"Найдено контактов: {len(contacts)} -> {args.out}")
    else:
        result = check_ad_text(args.file.read_text(encoding="utf-8"))
        print("Проверка пройдена." if result.ok else "Нужно проверить:")
        for issue in result.issues:
            print(f"- {issue}")


if __name__ == "__main__":
    main()
