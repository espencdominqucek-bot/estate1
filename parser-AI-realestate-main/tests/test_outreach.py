from realestate_agent.outreach import confirm_sent, write_phones, clean_name, invalid_phones, append_phones, build_wa_link, check_message, load_phone_list, prepare, render_html

TPL = "Hola {name}, ofrezco servicios, info https://x.example. Si no quieres recibir más, responde BAJA."
CONTACTS = [
    {"name": "A <b>", "phones": ["+34600111222", "+34961234567"]},
    {"name": "B", "phones": ["600 333 444"]},
    {"name": "C", "phones": ["+34600555666"]},
]


def test_link_encoding():
    assert build_wa_link("+34600111222", "Hola & adiós") == "https://wa.me/34600111222?text=Hola%20%26%20adi%C3%B3s"


def test_template_checks():
    errors, _ = check_message("Hola, compra ya https://x.example 100%")
    assert errors and "отказа" in errors[0]
    assert not check_message(TPL)[0]
    assert any("квадрат" in e for e in check_message(TPL + " [ИМЯ]")[0])


def test_prepare_filters(tmp_path):
    opt = tmp_path / "o.txt"
    assert append_phones(opt, ["600333444", "bad"]) == ["+34600333444"]
    assert append_phones(opt, ["+34 600 333 444"]) == []
    items, skipped = prepare(CONTACTS, TPL, load_phone_list(opt), {"+34600555666"}, limit=5)
    assert [i.phone for i in items] == ["+34600111222"]
    assert skipped == {"optout": 1, "history": 1, "landline": 1, "us": 0}
    assert "&lt;b&gt;" in render_html(items)


def test_limit():
    items, _ = prepare(CONTACTS, TPL, set(), set(), limit=1)
    assert len(items) == 1


def test_optout_regex_is_strict():
    # «baja» как обычное слово больше не считается строкой отказа
    assert check_message("El precio baja esta semana, info https://x.example")[0]
    assert not check_message("Hola. Si no quieres recibir más mensajes, responde BAJA.")[0]
    assert not check_message("Reply STOP to opt out")[0]
    assert not check_message("Si prefieres no recibir mensajes, escribe «BAJA».")[0]


def test_irrelevant_warnings_and_length():
    _, warnings = check_message(TPL)
    assert not any("числовые" in w or "способ связи" in w for w in warnings)
    assert any("1500" in e for e in check_message(TPL + "x" * 1600)[0])


def test_clean_name_and_invalid():
    assert clean_name("Inmobiliaria Sol | Pisos en Valencia") == "Inmobiliaria Sol"
    assert clean_name("Finques  Mar - Valencia") == "Finques Mar"
    assert clean_name("Casa-Mar") == "Casa-Mar"
    assert invalid_phones(["600111222", "abc", "123"]) == ["abc", "123"]


def test_confirm_sent_flow(tmp_path):
    pend, hist = tmp_path / "p.txt", tmp_path / "h.txt"
    write_phones(pend, ["600111222", "600333444"])
    assert confirm_sent(pend, hist, ["600111222"]) == ["+34600111222"]
    assert load_phone_list(pend) == {"+34600333444"}
    assert confirm_sent(pend, hist) == ["+34600333444"]
    assert load_phone_list(pend) == set() and len(load_phone_list(hist)) == 2
    write_phones(pend, ["600555666"])  # новая пачка перезаписывает неподтверждённую
    assert load_phone_list(pend) == {"+34600555666"}


def test_xlsx_roundtrip(tmp_path):
    from realestate_agent.outreach import load_contacts
    from realestate_agent.realtors import RealtorContact, export
    out = tmp_path / "r.xlsx"
    export([RealtorContact("Finca", ["+34600111222", "+34961234567"], "u", website="https://f.example")], out)
    assert load_contacts(out) == [{"name": "Finca", "phones": ["+34600111222", "+34961234567"]}]


def test_us_blocked_by_default_and_foreign_numbers():
    contacts = [{"name": "US Inc", "phones": ["+12125550147"]}, {"name": "Makler", "phones": ["+4915112345678"]}]
    items, skipped = prepare(contacts, TPL, set(), set())
    assert [i.phone for i in items] == ["+4915112345678"] and skipped["us"] == 1
    items, _ = prepare(contacts, TPL, set(), set(), include_us=True)
    assert len(items) == 2
