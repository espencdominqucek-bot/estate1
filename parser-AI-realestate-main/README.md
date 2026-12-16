# Быстрый старт (для тех, кому не нужны команды)

1. Установите Python 3.10+ (python.org).
2. Запустите `start.py`: двойной клик по `start.bat` (Windows) или `start.command` (Mac), либо `python start.py`.
3. Выбирайте цифру в меню: **1** поиск через OpenStreetMap, **2** официальный Google Places API или **3** браузерный поиск Google Maps. Затем **5** сохранить результаты в Excel.

Все результаты лежат в папке `output/`. Настройки (ключ Google, лимит запросов) — в файле `settings.json`, он создаётся при первом запуске. Ниже описание для продвинутых (команды и флаги).

Для меню **3 (Google Maps / Playwright)** установите Playwright и Chromium:

```bash
python -m pip install playwright
python -m playwright install chromium
```

Этот режим работает только локально (сайт Vercel не может запускать браузер на вашем компьютере). Для выбора городов нужен загруженный PBF в PostGIS и PostgreSQL service `geofabrik`; меню спрашивает код страны, порог населения и лимиты. Режим может противоречить условиям Google Maps. Запускайте только если принимаете этот риск; не обходите CAPTCHA и прекращайте работу при ограничении доступа. Предпочтительный стабильный вариант — Places API (меню 2).

# EstateReach — планировщик размещений объявлений

Статический веб-интерфейс для подготовки черновиков и ручной проверки сообществ перед размещением. Данные не отправляются на сервер, черновик сохраняется только в `localStorage` браузера.

## Веб-приложение

Откройте `index.html` локально или разверните проект на Vercel. Страница адаптируется для мобильных устройств. Список Facebook-групп в интерфейсе взят из названий, присланных пользователем; это неподтверждённые подсказки, а не найденный и верифицированный каталог. Приложение не выполняет скрытый сбор Facebook, вход в аккаунт или публикацию. Проверка открывает поиск Facebook по названию — убедитесь вручную, что группа существует, подходит по стране и разрешает рекламу.

## Локальный Playwright review

Скрипт открывает по очереди только явно внесённые пользователем HTTPS-ссылки на Facebook/Telegram и ждёт ввода в терминале между страницами. Он не использует cookies или сохранённый профиль, не входит в аккаунт, не читает содержимое страниц, не заполняет формы и не нажимает кнопки публикации. Войдите в аккаунт вручную, если это нужно для просмотра, и соблюдайте правила площадки.

```bash
npm install
npx playwright install chromium
cp groups.example.json groups.json
```

Затем вручную добавьте `url` для каждого сообщества, которое вы уже проверили. Не вставляйте ссылки поисковых результатов вместо прямой ссылки на группу.

```json
[
  {"name":"Community name","country":"ES","platform":"facebook","url":"https://www.facebook.com/groups/example"}
]
```

Запуск:

```bash
npm run groups:review -- ./groups.json
```

Остановите процесс `Ctrl+C`. Скрипт не размещает объявления. Ручная публикация разрешена только после проверки правил, согласия администраторов и применимых рекламных требований.

## Замечание по охвату

Предоставленный список относится в основном к Испании. Названия групп сами по себе не подтверждают географию, актуальность или разрешение на рекламу. Для США и других стран добавляйте группы из разрешённых источников и вручную проверяйте каждую ссылку. Не размещайте одно и то же объявление массово.

## Парсинг контактов риелторов (Испания / Валенсия)

CLI-команда `realtors` достаёт название агентства, телефоны (нормализуются в `+34XXXXXXXXX`), e-mail и адрес со страниц, которые вы указали сами: сайты агентств, публичные каталоги. Сначала берутся данные schema.org (JSON-LD), затем `tel:`-ссылки и номера из текста.

```bash
export PYTHONPATH=src
# по ссылкам (учитывает robots.txt, пауза между запросами >= 1 с)
python -m realestate_agent.cli realtors --urls-file agencies.txt --region valencia --out realtors.csv
# по сохранённым HTML-файлам (без сети)
python -m realestate_agent.cli realtors --html pages/*.html --region valencia --out realtors.json
```

- `--discover` — поиск агентств без готовых ссылок: берёт их из OpenStreetMap через Overpass API (теги `office/shop=estate_agent` с телефоном и сайтом). `--enrich` дополнительно заходит на сайты агентств без телефона (с учётом robots.txt). Пример: `python -m realestate_agent.cli realtors --discover --enrich --region valencia --out realtors.csv`. Покрытие зависит от полноты данных OSM; при использовании указывайте источник «© OpenStreetMap contributors».
- `--google` — дополнительный поиск через Google Places API (New): по запросу «inmobiliaria <город>» для ~24 городов провинции Валенсия (или ~30 крупных городов Испании), до 60 результатов на город. Нужен ключ: `export GOOGLE_PLACES_API_KEY=...` (включите Places API (New) в Google Cloud, запросы платные по тарифу Google). Условия Google ограничивают долгое хранение данных Places, проверьте их перед использованием. Источники можно комбинировать: `--discover --google --enrich`.
- `--maps --accept-maps-tos-risk` — браузерный парсинг Google Maps через Playwright (`pip install playwright && playwright install chromium`; `--show-browser`, `--max-per-city`). Нарушает условия Google, возможны капча и блокировка IP, селекторы могут устареть. Используйте только если OSM и Places API не хватает.
- `--only-mobile` оставляет только мобильные (6xx/7xx); в CSV есть колонка `phone_type`. `--db realtors.db` запоминает номера между запусками, а с `--new-only` в файл попадают только новые контакты.
- `--js` — открывать сайты (`--urls`, `--enrich`) в headless-Chromium через Playwright, если контакты подгружаются JavaScript'ом; картинки и шрифты не грузятся. Окно браузера включает `--show-browser`. В режиме `--maps` браузер тоже headless по умолчанию.
- `--region spain` — вся Испания; `--region valencia` — только Валенсия (почтовые индексы `46xxx` или упоминание города/района). `--all` отключает фильтр.
- Платные и служебные номера (800/90x) отбрасываются, дубли по номеру удаляются.
- Страницы с запретом в `robots.txt` пропускаются. Крупные порталы (Idealista, Fotocasa и т. п.) запрещают автоматический сбор в условиях использования, для них используйте официальные API/партнёрский доступ.

**Правовое замечание.** Собирайте только деловые контакты организаций. Для холодных звонков и рассылок в Испании действуют LSSI-CE, LOPDGDD/GDPR и список исключений Lista Robinson; для массовой рассылки нужно законное основание. Это не юридическая консультация.

### Локальный поиск OSM через PostGIS (без Overpass)

Для повторных поисков можно импортировать PBF-регион Geofabrik один раз и искать агентства в локальной базе. Нужны PostgreSQL с PostGIS, `osm2pgsql`, `psql` и загруженный PBF-файл. Установите сервис подключения libpq в `~/.pg_service.conf`:

```ini
[geofabrik]
host=localhost
port=5432
dbname=osm
user=osm
```

Пароль при необходимости задайте через `~/.pgpass` (права файла `0600`), а не в команде. Создайте расширение и импортируйте, например, испанский дамп:

```bash
psql "service=geofabrik" -c 'CREATE EXTENSION IF NOT EXISTS postgis; CREATE EXTENSION IF NOT EXISTS hstore;'
osm2pgsql --create --slim --hstore-all --database='service=geofabrik' spain-latest.osm.pbf
psql "service=geofabrik" -c 'CREATE INDEX IF NOT EXISTS planet_osm_point_tags_gin ON planet_osm_point USING GIN (tags)'
psql "service=geofabrik" -c 'CREATE INDEX IF NOT EXISTS planet_osm_polygon_tags_gin ON planet_osm_polygon USING GIN (tags)'
```

Затем выполняйте локальный поиск вместо обращения к Overpass:

```bash
PYTHONPATH=src python -m realestate_agent.cli realtors --discover \
  --postgis-service geofabrik --region valencia --out realtors.csv
```

Для дампа Черногории укажите `--country ME`; поддерживается и поиск через `--discover --postgis-service geofabrik --country ME`. Для базы с дампом другой страны используйте её код, например `--country DE`. Повторный запуск `osm2pgsql --create` требует пустых импортируемых таблиц; для обновления данных используйте актуальную схему обновления osm2pgsql или переимпортируйте дамп. Публичные данные OSM распространяются по ODbL: сохраняйте требуемую атрибуцию OpenStreetMap при публикации результатов.

Чтобы дополнить локальный список результатами Google Places и проверять сайты без номера:

```bash
export GOOGLE_PLACES_API_KEY=...  # Places API (New) и billing должны быть включены
PYTHONPATH=src python -m realestate_agent.cli realtors --google --country ME \
  --postgis-service geofabrik --min-population 1000 --max-cities 50 \
  --max-queries 10 --pages 1 --enrich --out montenegro-places.csv
```

Для Google используются города из локального PBF, поэтому Overpass не нужен. Каждый запрос Places тарифицируется согласно условиям и тарифам Google; начинайте с малого `--max-queries` и увеличивайте его осознанно. `--enrich` проверяет только сайты из Places без найденного номера, до трёх страниц сайта (главная и ссылки Contact/Kontakt/About/Team), с проверкой `robots.txt` и паузами. Если у места нет публичного сайта/телефона или сайт запрещает обход, контакт пропускается. Не обходите CAPTCHA, robots.txt или ограничения Google; проверьте актуальные условия использования Places и сроки хранения его данных.

## Ручная рассылка (wa.me, opt-out, проверка текста)

Команда `outreach` ничего не отправляет сама: она готовит HTML-страницу со ссылками `wa.me`, а каждое сообщение вы открываете и отправляете вручную.

```bash
python -m realestate_agent.cli outreach --init-template msg.txt          # пример текста, заполните поля в [скобках]
python -m realestate_agent.cli outreach --contacts realtors.csv --template msg.txt --limit 30
python -m realestate_agent.cli outreach --add-optout +34600111222        # тем, кто попросил не писать
```

- Текст проверяется через `check-ad`; без строки отказа («responde BAJA») и с незаполненными `[полями]` команда не запускается.
- Номера из `optout.txt` исключаются всегда. Текущая пачка лежит в `outreach-pending.txt`; после реальной отправки выполните `outreach --confirm-sent` (все) или `--confirm-sent +34600111222` (часть): они переедут в `outreach-history.txt` и больше не выдаются. Неподтверждённые номера вернутся в следующую пачку.
- Экспорт: `--out realtors.xlsx` даёт Excel с закреплённой шапкой, фильтром и ссылками на сайты (нужен `pip install openpyxl`); `outreach --contacts` читает CSV, JSON и XLSX.
- По умолчанию берутся только мобильные номера (`--include-landline` отключает), размер пачки по умолчанию 30.
- Сразу добавляйте в `optout.txt` каждого, кто ответил «BAJA» или отказался. Для маркетинговых сообщений нужно законное основание (LSSI-CE, GDPR); это не юридическая консультация.

## США и ЕС: поиск по городам, расписание, проверка сайтов

```bash
export GOOGLE_PLACES_API_KEY=...
# 28 стран (ЕС + США); города берутся из OSM по убыванию населения, лимит запросов делится между странами
python -m realestate_agent.cli realtors --google --country EU,US --min-population 50000 --max-cities 150 \
  --max-queries 500 --db realtors.db --new-only --out new.xlsx
```

- `--country` принимает `US`, `EU`, `DE,FR`, `EU,US` (коды ISO). Для каждой страны используется местный запрос («Immobilienmakler», «agence immobilière», «real estate agent», …), а поиск привязан к координатам города.
- **Лимит запросов.** Каждый HTTP-запрос к Places API тарифицируется Google, поэтому есть жёсткий `--max-queries` (по умолчанию 500; больше 1000 — только с `--yes`). `--pages 1` = до 20 агентств на город, каждая дополнительная страница — ещё один запрос. Сколько это стоит, смотрите в актуальных тарифах Google: заранее оцените `число городов × --pages`. При ошибках 400/401/403/429 (ключ, квота, биллинг) поиск останавливается.
- Номера нормализуются в E.164. Для Испании правила строгие; для остальных стран принимается международный формат (`+49 …`), а национальный разбирается только при установленном `pip install phonenumbers` (для США — по правилам NANP, номера 800/888/… отбрасываются). Колонка `country` есть в CSV/XLSX и в базе.
- `--discover --country DE` ищет агентства по OSM для всей страны одним запросом; для больших стран (США, Германия) Overpass может не уложиться по времени, там надёжнее `--google` по городам.
- **Проверка сайтов:** `check-sites --db realtors.db` помечает сайты как `ok`, `restricted` (отвечает, но блокирует ботов) или `dead` и не проверяет повторно чаще раза в `--recheck-days`. `export-db --alive-only` выгружает базу без мёртвых сайтов (телефон агентства без сайта остаётся).
- **Расписание:** `.github/workflows/weekly-realtors.yml` запускается по понедельникам: собирает новые контакты, проверяет сайты и отдаёт XLSX артефактом (секрет `GOOGLE_PLACES_API_KEY`, переменные `REALTOR_COUNTRIES` и `REALTOR_MAX_QUERIES`). Локально то же самое делает cron: `0 6 * * 1 cd /path/parser-AI-realestate-main && PYTHONPATH=src python -m realestate_agent.cli realtors --discover --google --country ES --db realtors.db --new-only --out new.xlsx && PYTHONPATH=src python -m realestate_agent.cli check-sites --db realtors.db`.

**Правила для рассылки по другим странам.** `outreach` по умолчанию пропускает номера США (`+1`): для коммерческих SMS/WhatsApp-сообщений там действует TCPA, нужен предварительный письменный консент; флаг `--include-us` убирает этот фильтр на вашу ответственность. В ЕС действуют GDPR и национальные законы об электронных коммуникациях (ePrivacy), правила B2B-рассылок отличаются от страны к стране. Это не юридическая консультация.

### Без API-ключа: обход Google Maps по городам США и ЕС (Playwright)

```bash
pip install playwright && playwright install chromium
python -m realestate_agent.cli realtors --maps --accept-maps-tos-risk --country EU,US \
  --max-cities 100 --max-queries 300 --max-per-city 40 --db realtors.db --new-only --out new.xlsx
```

- Берёт города из OSM (как `--google`), открывает Google Maps с местным запросом и центрирует карту на городе, прокручивает выдачу и читает карточки (название, телефон, адрес, сайт). `--max-queries` здесь ограничивает число городов, `--max-per-city` — агентств на город.
- Работает медленно (случайные паузы 1,5–3 с на карточку): 100 городов по 40 карточек — это часы. `--show-browser` показывает окно.
- Номера США и Испании разбираются без дополнительных пакетов; для остальных стран Google Maps отдаёт национальный формат, поэтому нужен `pip install phonenumbers`, иначе такие контакты пропускаются (предупреждение появится в логе).
- Если Google показывает капчу или «необычный трафик», парсер останавливается. Обхода капчи, ротации прокси и подмены отпечатка браузера в проекте нет и не будет: это уже прямое противодействие защите сервиса.
- Режим нарушает условия Google Maps и хрупок к изменениям вёрстки (см. раздел про `--maps` выше). Для стабильной работы надёжнее `--google` с ключом.
