import pytest

from realestate_agent.compliance import check_ad_text
from realestate_agent.discovery import rank_candidates
from realestate_agent.models import GroupCandidate
from realestate_agent.publishing import PublishError, TelegramPublisher


def candidate(**overrides):
    data = dict(
        platform="telegram", title="Аренда недвижимости", url="https://t.me/example",
        country="ES", description="Объявления об аренде жилья", allows_ads=True,
        rules_checked=True, source="manual", chat_id="-1001",
    )
    data.update(overrides)
    return GroupCandidate(**data)


def test_rank_filters_unverified_and_other_countries():
    results = rank_candidates([
        candidate(), candidate(title="Запрет рекламы", allows_ads=False),
        candidate(title="Не проверено", rules_checked=False), candidate(country="FR"),
    ], "es", ["аренда"])
    assert len(results) == 1
    assert results[0][1].title == "Аренда недвижимости"


def test_ad_text_basic_check():
    assert check_ad_text("Квартира 80 м2, цена 1200 EUR. Контакт: https://example.com").ok
    assert not check_ad_text("Квартира").ok


def test_publisher_requires_human_approval():
    publisher = TelegramPublisher(token="dummy", allowed_chat_ids={"-1001"})
    with pytest.raises(PublishError, match="ручного подтверждения"):
        publisher.publish(candidate(), "Квартира 80 м2, цена 1200 EUR. Контакт: https://example.com")


def test_publisher_checks_allowlist_before_network():
    publisher = TelegramPublisher(token="dummy", allowed_chat_ids={"-2000"})
    with pytest.raises(PublishError, match="TELEGRAM_ALLOWED_CHAT_IDS"):
        publisher.publish(candidate(), "Квартира 80 м2, цена 1200 EUR. Контакт: https://example.com", approved=True)
