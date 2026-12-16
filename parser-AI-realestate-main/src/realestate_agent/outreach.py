"""Ручная рассылка: генерация персональных wa.me-ссылок. Ничего не отправляется автоматически.

Каждое сообщение вы открываете и отправляете сами. Модуль:
  * не включает номера из opt-out списка (те, кто просил не писать);
  * пропускает номера из истории (уже подготовленные раньше);
  * требует в тексте строку отказа от рассылки;
  * прогоняет текст через check-ad и показывает замечания;
  * ограничивает размер пачки (по умолчанию 30), чтобы это оставалось ручной работой.
Это не юридическая консультация: для маркетинговых сообщений нужно законное основание (LSSI-CE, GDPR).
"""
from __future__ import annotations

import csv
import html
import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from .compliance import check_ad_text
from .realtors import normalize_any, phone_type

OPTOUT_RE = re.compile(
    r"(responde|escribe|env[ií]a|contesta|reply|send)\s+[«\"“']?\s*(baja|stop|no)\b"
    r"|no\s+(quieres|deseas|quiere|desea)\s+recibir"
    r"|darte?\s+de\s+baja|unsubscribe|напиш\w*\s+[«\"“']?(baja|stop)",
    re.IGNORECASE,
)
# check-ad даёт универсальные советы для объявлений; для личных сообщений эти два неуместны.
IRRELEVANT_WARNINGS = ("числовые условия", "способ связи")
MAX_URL_MESSAGE = 1500
DEFAULT_TEMPLATE = (
    "Hola {name}, soy [ВАШЕ ИМЯ] de [ВАША КОМПАНИЯ]. Escribo por [КОНКРЕТНОЕ ПРЕДЛОЖЕНИЕ], "
    "más información: [ССЫЛКА]. Si no quieres recibir más mensajes, responde BAJA y no volveré a escribirte."
)


@dataclass
class OutreachItem:
    name: str
    phone: str
    link: str
    message: str


def _norm_many(values) -> set[str]:
    return {p for p in (normalize_any(str(v)) for v in values) if p}


def load_phone_list(path: Path | None) -> set[str]:
    if not path or not path.exists():
        return set()
    tokens = path.read_text(encoding="utf-8").replace(",", "\n").replace(";", "\n").splitlines()
    return _norm_many(t.split("#")[0].strip() for t in tokens)


def invalid_phones(phones) -> list[str]:
    return [str(p) for p in phones if not normalize_any(str(p))]


def append_phones(path: Path, phones) -> list[str]:
    """Дописать номера в список (opt-out или историю); вернуть реально добавленные."""
    existing = load_phone_list(path)
    new = sorted(_norm_many(phones) - existing)
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write("".join(p + "\n" for p in new))
    return new


def clean_name(name: str) -> str:
    """«Inmobiliaria Sol | Pisos en Valencia» -> «Inmobiliaria Sol»."""
    name = re.split(r"\s+[|–—-]\s+|\s*[|•·]\s*", (name or "").strip(), maxsplit=1)[0]
    return re.sub(r"\s+", " ", name).strip()


def write_phones(path: Path, phones) -> None:
    """Перезаписать список номеров (используется для текущей пачки «в ожидании»)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(p + "\n" for p in sorted(_norm_many(phones))), encoding="utf-8")


def confirm_sent(pending: Path, history: Path, phones=None) -> list[str]:
    """Перенести номера из пачки «в ожидании» в историю. Без phones — все; вернуть перенесённые."""
    waiting = load_phone_list(pending)
    chosen = waiting if not phones else waiting & _norm_many(phones)
    done = append_phones(history, chosen)
    write_phones(pending, waiting - chosen)
    return done


def build_wa_link(phone: str, message: str) -> str:
    return f"https://wa.me/{phone.lstrip('+')}?text={quote(message, safe='')}"


def check_message(template: str) -> tuple[list[str], list[str]]:
    """Вернуть (блокирующие ошибки, предупреждения check-ad)."""
    errors = []
    if not OPTOUT_RE.search(template):
        errors.append("В тексте нет строки отказа от рассылки (например: «responde BAJA»). Добавьте её.")
    if "[" in template and "]" in template:
        errors.append("В шаблоне остались незаполненные поля в [квадратных скобках].")
    if len(template) > MAX_URL_MESSAGE:
        errors.append(f"Текст длиннее {MAX_URL_MESSAGE} символов: ссылка wa.me может не открыться. Сократите его.")
    warnings = [w for w in check_ad_text(template).issues if not any(k in w for k in IRRELEVANT_WARNINGS)]
    return errors, warnings


def load_contacts(path: Path) -> list[dict]:
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook
        rows_x = list(load_workbook(path, read_only=True).active.iter_rows(values_only=True))
        head = [str(h or "") for h in rows_x[0]]
        out = []
        for values in rows_x[1:]:
            r = dict(zip(head, values))
            out.append({"name": str(r.get("name") or ""),
                        "phones": [p.strip() for p in str(r.get("phones") or "").split(";")]})
        return out
    if path.suffix.lower() == ".json":
        rows = json.loads(path.read_text(encoding="utf-8"))
        return [{"name": r.get("name", ""), "phones": r.get("phones", [])} for r in rows]
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return [{"name": r.get("name", ""), "phones": [p.strip() for p in (r.get("phones") or "").split(";")]}
                for r in csv.DictReader(fh)]


def prepare(contacts: list[dict], template: str, optout: set[str], history: set[str],
            limit: int = 30, mobile_only: bool = True,
            include_us: bool = False) -> tuple[list[OutreachItem], dict[str, int]]:
    items: list[OutreachItem] = []
    skipped = {"optout": 0, "history": 0, "landline": 0, "us": 0}
    seen: set[str] = set()
    for contact in contacts:
        for raw in contact["phones"]:
            phone = normalize_any(raw)
            if not phone or phone in seen:
                continue
            seen.add(phone)
            if phone in optout:
                skipped["optout"] += 1
            elif phone in history:
                skipped["history"] += 1
            elif phone.startswith("+1") and not include_us:
                skipped["us"] += 1
            elif mobile_only and phone_type(phone) == "landline":
                skipped["landline"] += 1
            elif len(items) < limit:
                greeting = clean_name(contact["name"])
                message = template.replace("{name}", greeting)
                items.append(OutreachItem(greeting or contact["name"], phone, build_wa_link(phone, message), message))
    return items, skipped


def render_html(items: list[OutreachItem]) -> str:
    rows = "\n".join(
        f'<tr><td>{i}</td><td>{html.escape(it.name)}</td><td>{html.escape(it.phone)}</td>'
        f'<td class="m">{html.escape(it.message)}</td>'
        f'<td><a href="{html.escape(it.link)}" target="_blank" rel="noopener">Открыть в WhatsApp</a></td></tr>'
        for i, it in enumerate(items, 1))
    return (
        '<!doctype html><meta charset="utf-8"><title>Ручная рассылка</title>'
        '<style>body{font-family:system-ui;margin:2rem}td,th{padding:.4rem .8rem;border-bottom:1px solid #ccc;text-align:left;vertical-align:top}.m{max-width:34rem;color:#444;font-size:.9rem}</style>'
        f"<h1>Ручная рассылка ({len(items)})</h1><p>Проверьте текст и отправьте каждое сообщение сами.</p>"
        f"<table><tr><th>#</th><th>Агентство</th><th>Телефон</th><th>Сообщение</th><th></th></tr>{rows}</table>"
    )
