from dataclasses import dataclass


@dataclass(frozen=True)
class AdCheck:
    ok: bool
    issues: tuple[str, ...]


def check_ad_text(text: str) -> AdCheck:
    """Basic hygiene checks only; this is not legal advice or a platform-policy verdict."""
    issues = []
    cleaned = text.strip()
    if len(cleaned) < 30:
        issues.append("Объявление слишком короткое; добавьте конкретную и проверяемую информацию.")
    if len(cleaned) > 4000:
        issues.append("Объявление длиннее 4000 символов; сократите его.")
    if not any(char.isdigit() for char in cleaned):
        issues.append("Проверьте, указаны ли важные числовые условия (например, цена или площадь), если они применимы.")
    if not any(marker in cleaned.casefold() for marker in ("http://", "https://", "тел", "contact", "контакт")):
        issues.append("Добавьте понятный способ связи или ссылку, если это разрешено правилами группы.")
    return AdCheck(ok=not issues, issues=tuple(issues))
