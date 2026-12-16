"""Простой запуск: python start.py  — дальше выбирайте цифру в меню. Ничего больше знать не нужно."""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "src"))

from realestate_agent import cli  # noqa: E402

OUT = HERE / "output"
OUT.mkdir(exist_ok=True)
SETTINGS = HERE / "settings.json"
DB = str(OUT / "realtors.db")
DEFAULTS = {
    "google_api_key": "",          # ключ Google Places (нужен только для пункта 2)
    "max_google_queries": 300,     # сколько платных запросов к Google разрешено за запуск
    "message_file": "output/сообщение.txt",
}


def settings() -> dict:
    data = dict(DEFAULTS)
    if SETTINGS.exists():
        data.update(json.loads(SETTINGS.read_text(encoding="utf-8")))
    else:
        SETTINGS.write_text(json.dumps(DEFAULTS, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def ask(question: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    answer = input(f"{question}{suffix}: ").strip()
    return answer or default


def yes(question: str, default: bool = False) -> bool:
    return ask(f"{question} (д/н)", "д" if default else "н").lower().startswith(("д", "y"))


def run(args: list[str]) -> None:
    """Запустить команду проекта; ошибки показываем по-человечески."""
    sys.argv = ["realestate"] + args
    try:
        cli.main()
    except SystemExit as stop:
        if stop.code not in (0, None):
            print("\n⚠ Не получилось — прочитайте сообщение выше и попробуйте ещё раз.")
    except Exception as error:  # noqa: BLE001
        print(f"\n⚠ Ошибка: {error}")


def where() -> list[str]:
    print("Где искать?  1) Валенсия   2) вся Испания   3) другая страна (код, например DE, FR, US или EU)")
    choice = ask("Номер", "1")
    if choice == "1":
        return ["--region", "valencia"]
    if choice == "2":
        return ["--region", "spain"]
    code = choice if choice != "3" else ask("Код страны", "US")
    return ["--country", code.upper()]


def find_free() -> None:
    args = ["realtors", "--discover", "--db", DB, "--out", str(OUT / "новые_агентства.xlsx")] + where()
    if yes("Дозаполнять телефоны с сайтов агентств? (дольше)", False):
        args.append("--enrich")
    if yes("Только мобильные номера?", False):
        args.append("--only-mobile")
    run(args)
    print(f"\nГотово. Файл: {OUT / 'новые_агентства.xlsx'}")


def find_google(cfg: dict) -> None:
    key = cfg["google_api_key"] or os.environ.get("GOOGLE_PLACES_API_KEY", "")
    if not key:
        print("Нужен ключ Google Places. Впишите его в settings.json (поле google_api_key) и запустите снова.")
        return
    os.environ["GOOGLE_PLACES_API_KEY"] = key
    limit = ask("Максимум платных запросов к Google", str(cfg["max_google_queries"]))
    countries = ask("Страны (ES, US, EU, DE,FR ...)", "ES")
    args = ["realtors", "--google", "--country", countries, "--max-queries", limit, "--db", DB,
            "--new-only", "--out", str(OUT / "новые_агентства.xlsx")]
    if int(limit) > 1000:
        args.append("--yes")
    run(args)


def make_message_file(path: Path) -> bool:
    if path.exists():
        return True
    path.parent.mkdir(exist_ok=True)
    run(["outreach", "--init-template", str(path)])
    print(f"\nОткройте файл {path}, замените всё, что в [квадратных скобках], на свой текст и сохраните. Потом выберите этот пункт снова.")
    return False


def prepare_messages(cfg: dict) -> None:
    message = HERE / cfg["message_file"]
    if not make_message_file(message):
        return
    if not Path(DB).exists():
        print("Сначала найдите агентства (пункт 1 или 2).")
        return
    contacts = OUT / "для_рассылки.xlsx"
    run(["export-db", "--db", DB, "--alive-only", "--out", str(contacts)])
    run(["outreach", "--contacts", str(contacts), "--template", str(message),
         "--optout", str(OUT / "не_писать.txt"), "--history", str(OUT / "история.txt"),
         "--pending", str(OUT / "в_ожидании.txt"), "--out", str(OUT / "сообщения.html")])
    print(f"\nОткройте {OUT / 'сообщения.html'} в браузере и отправляйте по одному. Потом выберите пункт 7.")


def main() -> None:
    cfg = settings()
    actions = {
        "1": ("Найти агентства (бесплатно, OpenStreetMap)", find_free),
        "2": ("Найти агентства через Google (нужен ключ, платно)", lambda: find_google(cfg)),
        "3": ("Проверить, что сайты агентств живы", lambda: run(["check-sites", "--db", DB])),
        "4": ("Сохранить всё найденное в Excel", lambda: run(["export-db", "--db", DB, "--alive-only", "--out", str(OUT / "все_агентства.xlsx")])),
        "5": ("Подготовить сообщения в WhatsApp (вручную)", lambda: prepare_messages(cfg)),
        "6": ("Этому номеру больше не писать", lambda: run(["outreach", "--optout", str(OUT / "не_писать.txt"), "--add-optout", ask("Номер")])),
        "7": ("Я отправил сообщения — запомнить", lambda: run(["outreach", "--pending", str(OUT / "в_ожидании.txt"), "--history", str(OUT / "история.txt"), "--confirm-sent"])),
    }
    while True:
        print("\n=== Агентства недвижимости ===")
        for number, (title, _) in actions.items():
            print(f"  {number}) {title}")
        print("  0) Выход")
        choice = ask("Что делаем? Введите цифру")
        if choice == "0":
            return
        if choice in actions:
            actions[choice][1]()
        else:
            print("Введите цифру из списка.")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nПока!")
