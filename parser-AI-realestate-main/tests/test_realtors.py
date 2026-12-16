from realestate_agent.realtors import extract_contacts, find_phones, normalize_es_phone, region_matches

JSONLD = """<html><head><title>Inmobiliaria Sol</title>
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"RealEstateAgent","name":"Inmobiliaria Sol",
 "telephone":"+34 961 23 45 67","email":"info@sol.example",
 "address":{"streetAddress":"Calle Colón 1","postalCode":"46004","addressLocality":"Valencia"}}
</script></head><body></body></html>"""

PLAIN = """<html><head><title>Casas Madrid</title></head><body>
<a href="tel:+34 912 345 678">Llamar</a> <p>Calle Mayor 3, 28013 Madrid. Móvil 600 11 22 33</p>
<script>var x = "611223344";</script></body></html>"""


def test_normalize_phone():
    assert normalize_es_phone("961 23 45 67") == "+34961234567"
    assert normalize_es_phone("0034 600-112-233") == "+34600112233"
    assert normalize_es_phone("+34 900 123 456") is None
    assert normalize_es_phone("12345") is None
    assert normalize_es_phone("666666666") is None


def test_find_phones_dedupes():
    assert find_phones("Tel 961234567 / +34 961 23 45 67 / 600112233") == ["+34961234567", "+34600112233"]


def test_jsonld_valencia():
    (c,) = extract_contacts(JSONLD, "https://sol.example/contacto", "valencia")
    assert c.phones == ["+34961234567"]
    assert c.postcode == "46004" and c.region_match


def test_plain_html_region_filter_and_script_ignored():
    (c,) = extract_contacts(PLAIN, "https://casas.example", "valencia")
    assert c.phones == ["+34912345678", "+34600112233"]
    assert not c.region_match  # Madrid
    assert "+34611223344" not in c.phones


def test_region_unknown():
    import pytest
    with pytest.raises(ValueError):
        region_matches("mars", "x")


def test_overpass_parse_and_query():
    from realestate_agent.realtors import build_overpass_query, parse_overpass
    data = {"elements": [
        {"type": "node", "id": 1, "tags": {"name": "Finques Mar", "office": "estate_agent", "phone": "+34 961 11 22 33;600 111 222",
         "website": "https://mar.example", "addr:postcode": "46001", "addr:city": "València"}},
        {"type": "way", "id": 2, "tags": {"name": "Sin datos"}},
    ]}
    (c,) = parse_overpass(data, "valencia")
    assert c.phones == ["+34961112233", "+34600111222"]
    assert c.website == "https://mar.example" and c.postcode == "46001"
    assert "estate_agent" in build_overpass_query("valencia")


def test_postgis_discovery_queries_local_osm_tables_and_filters_region(monkeypatch):
    import json
    from types import SimpleNamespace
    from realestate_agent.realtors import discover_postgis

    rows = [
        {"type": "node", "id": 11, "tags": {
            "name": "Inmobiliaria Turia", "office": "estate_agent", "phone": "+34 963 12 34 56",
            "addr:postcode": "46002", "addr:city": "València",
        }},
        {"type": "way", "id": 22, "tags": {
            "name": "Madrid Realty", "shop": "estate_agent", "phone": "+34 912 34 56 78",
            "addr:postcode": "28013", "addr:city": "Madrid",
        }},
    ]
    calls = {}

    def fake_run(command, **kwargs):
        calls["command"] = command
        calls["kwargs"] = kwargs
        return SimpleNamespace(returncode=0, stdout="\n".join(map(json.dumps, rows)), stderr="")

    monkeypatch.setattr("realestate_agent.realtors.subprocess.run", fake_run)
    contacts, errors = discover_postgis("geofabrik", "valencia")

    assert not errors
    assert [contact.name for contact in contacts] == ["Inmobiliaria Turia"]
    assert contacts[0].phones == ["+34963123456"]
    assert contacts[0].source_url.endswith("/node/11")
    assert calls["kwargs"]["env"]["PGSERVICE"] == "geofabrik"
    assert "planet_osm_point" in calls["command"][calls["command"].index("-c") + 1]


def test_postgis_discovery_surfaces_database_errors(monkeypatch):
    from types import SimpleNamespace
    import pytest
    from realestate_agent.realtors import discover_postgis

    monkeypatch.setattr(
        "realestate_agent.realtors.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(returncode=2, stdout="", stderr="database unavailable"),
    )
    with pytest.raises(RuntimeError, match="database unavailable"):
        discover_postgis("geofabrik")


def test_postgis_cities_reads_local_osm_points(monkeypatch):
    import json
    from types import SimpleNamespace
    from realestate_agent.realtors import postgis_cities

    calls = {}
    row = {"type": "node", "id": 101, "lat": 42.4415, "lon": 19.2621,
           "tags": {"name": "Podgorica", "place": "city", "population": "150799"}}

    def fake_run(command, **kwargs):
        calls.update(command=command, kwargs=kwargs)
        return SimpleNamespace(returncode=0, stdout=json.dumps(row), stderr="")

    monkeypatch.setattr("realestate_agent.realtors.subprocess.run", fake_run)
    cities, errors = postgis_cities("geofabrik", "ME", 10000, 25)

    assert not errors
    assert [(city.name, city.country, city.population) for city in cities] == [("Podgorica", "ME", 150799)]
    assert calls["kwargs"]["env"]["PGSERVICE"] == "geofabrik"
    assert "planet_osm_point" in calls["command"][calls["command"].index("-c") + 1]


def test_website_enrichment_adds_only_published_valid_phones(monkeypatch):
    from realestate_agent.realtors import RealtorContact, enrich_website_contacts

    monkeypatch.setattr("realestate_agent.realtors._robots_allows", lambda url, cache: True)
    contact = RealtorContact("Montenegro Estate", [], "google", website="https://estate.example", country="ME")
    pages = {
        "https://estate.example": '<html><a href="/contact">Contact</a></html>',
        "https://estate.example/contact": '<html><head><title>Montenegro Estate</title></head><body>Call us: +382 67 123 456</body></html>',
    }

    found, errors = enrich_website_contacts([contact], delay=0, fetcher=pages.__getitem__)

    assert not errors
    assert found == [contact]
    assert contact.phones == ["+38267123456"]
    assert "phone-from-website" in contact.notes


def test_google_places_cities_keeps_website_only_contacts(monkeypatch):
    import json
    from io import BytesIO
    from realestate_agent.realtors import City, google_places_cities

    response = BytesIO(json.dumps({"places": [{
        "id": "place-1", "displayName": {"text": "Estate ME"},
        "formattedAddress": "Podgorica, Montenegro", "websiteUri": "https://estate.example",
    }]}).encode())
    monkeypatch.setattr("realestate_agent.realtors.urllib.request.urlopen", lambda *args, **kwargs: response)
    monkeypatch.setattr("realestate_agent.realtors.time.sleep", lambda _: None)

    contacts, errors, used = google_places_cities(
        [City("Podgorica", 42.44, 19.26, 150799, "ME")], "test-key", max_queries=1)

    assert not errors and used == 1
    assert len(contacts) == 1 and contacts[0].name == "Estate ME"
    assert not contacts[0].phones and contacts[0].website == "https://estate.example"


def test_places_parse():
    from realestate_agent.realtors import parse_places
    data = {"places": [
        {"id": "X1", "displayName": {"text": "Inmobiliaria Turia"}, "formattedAddress": "C/ Xàtiva 5, 46002 València, España",
         "internationalPhoneNumber": "+34 963 12 34 56", "nationalPhoneNumber": "963 12 34 56", "websiteUri": "https://turia.example"},
        {"id": "X2", "displayName": {"text": "Sin tel"}},
        {"id": "X3", "displayName": {"text": "Website only"}, "websiteUri": "https://agent.example"},
    ]}
    (c,) = [contact for contact in parse_places(data, "valencia") if contact.phones]
    assert c.phones == ["+34963123456"] and c.postcode == "46002" and c.region_match
    assert any(contact.name == "Website only" and not contact.phones for contact in parse_places(data, "valencia"))


def test_maps_build_contact():
    from realestate_agent.realtors_maps import build_contact, phone_from_item_id
    assert phone_from_item_id("phone:tel:961234567") == "+34961234567"
    c = build_contact("Finca X", ["phone:tel:961234567"], "C/ Colón 2, 46004 València", "https://x.example", "u", "valencia")
    assert c.postcode == "46004" and c.region_match
    assert build_contact("Sin tel", [], "", "", "u", "valencia") is None
    website_only = build_contact("Estate with website", [], "Podgorica", "https://estate.example", "u", "spain", "ME")
    assert website_only and not website_only.phones and website_only.website == "https://estate.example"
    us = build_contact("Realty", ["phone:tel:+12125550147"], "NYC", "", "u", "spain", "US")
    assert us.phones == ["+12125550147"] and us.country == "US"
    assert phone_from_item_id("phone:tel:+49301234567", "DE") == "+49301234567"
    assert phone_from_item_id("phone:tel:0301234567", "DE") is None  # национальный формат без phonenumbers


def test_mobile_filter_and_db(tmp_path):
    from realestate_agent.realtors import RealtorContact, filter_mobile, phone_type, save_new
    assert phone_type("+34600111222") == "mobile" and phone_type("+34961234567") == "landline"
    make = lambda: [RealtorContact("A", ["+34600111222", "+34961234567"], "u")]
    mobile = filter_mobile(make())
    assert mobile[0].phones == ["+34600111222"]
    db = tmp_path / "r.db"
    assert len(save_new(make(), db)) == 1
    assert save_new(make(), db) == []


def test_international_phones():
    from realestate_agent.realtors import find_phones, normalize_any, normalize_phone
    from realestate_agent.countries import EU_CODES, resolve_countries
    assert normalize_phone("+49 (0) 30 1234 5678", "DE") == "+493012345678"
    assert normalize_phone("+33 1 42 68 53 00", "DE") is None  # чужой код страны
    assert normalize_phone("(212) 555-0147", "US") == "+12125550147"
    assert normalize_phone("+1 800 555 0199", "US") is None  # toll-free
    assert normalize_any("+49 30 12345678") == "+493012345678" and normalize_any("961 23 45 67") == "+34961234567"
    assert find_phones("Tel +49 30 12345678", "DE") == ["+493012345678"]
    assert normalize_phone("+382 67 123 456", "ME") == "+38267123456"
    assert resolve_countries("ME") == ["ME"] and "ME" not in EU_CODES


def test_osm_cities_and_places_country():
    from realestate_agent.realtors import interleave, parse_osm_cities, parse_places
    data = {"elements": [{"tags": {"name": "Berlin", "population": "3600000"}, "lat": 52.5, "lon": 13.4},
                         {"tags": {"name": "Tiny", "population": "900"}, "lat": 1, "lon": 1}]}
    cities = parse_osm_cities(data, "DE", 50000)
    assert [c.name for c in cities] == ["Berlin"]
    assert [c.country for c in interleave({"DE": cities, "FR": []})] == ["DE"]
    (c,) = parse_places({"places": [{"id": "1", "displayName": {"text": "Makler Müller"}, "formattedAddress": "Berlin",
                                     "internationalPhoneNumber": "+49 30 1234567"}]}, country="DE")
    assert c.phones == ["+49301234567"] and c.country == "DE"


def test_check_sites_and_export_db(tmp_path):
    from realestate_agent.realtors import RealtorContact, check_sites, load_db_contacts, save_new
    db = tmp_path / "r.db"
    save_new([RealtorContact("Vivo", ["+34600111222"], "u", website="https://vivo.example", country="ES"),
              RealtorContact("Muerto", ["+34600333444"], "u", website="https://muerto.example", country="ES")], db)
    counts = check_sites(db, delay=0, checker=lambda url: "dead" if "muerto" in url else "ok")
    assert counts["ok"] == 1 and counts["dead"] == 1
    assert check_sites(db, delay=0, checker=lambda url: "dead") == {"ok": 0, "restricted": 0, "dead": 0}  # свежие не перепроверяются
    assert [c.name for c in load_db_contacts(db, alive_only=True)] == ["Vivo"]
    assert len(load_db_contacts(db)) == 2 and load_db_contacts(db, country="DE") == []
