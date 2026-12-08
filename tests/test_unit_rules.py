import pytest
from pydantic import ValidationError

from savvy_shopper.config import load_domain_config
from savvy_shopper.core.agent_schemas import (
    InterviewerOutput,
    MarketAnalystOutput,
    NormalizedOffer,
    RiskItem,
    TechExpertOutput,
)
from savvy_shopper.core.state_machine import filter_valid_offers
from savvy_shopper.core.strategies import BasicPriceStrategy
from savvy_shopper.search.filters import filter_forum_spam, is_domain_allowed


def test_price_strategy_deduplication_and_corridor():
    """Проверяет расчёт коридора и дедупликацию одинаковых карточек магазина (US-004)."""
    offers = [
        {"shop": "citilink.ru", "title": "Galaxy S26 12/256", "price_rub": 75790, "url": "https://citilink.ru"},
        {"shop": "citilink.ru", "title": "Galaxy S26 12/256", "price_rub": 75790, "url": "https://citilink.ru"},
        {"shop": "biggeek.ru", "title": "Galaxy S26 12/256", "price_rub": 65990, "url": "https://biggeek.ru"},
        {"shop": "market.yandex.ru", "title": "Galaxy S26 12/256", "price_rub": 70000, "url": "https://ya.ru"},
    ]
    result = BasicPriceStrategy().evaluate_and_rank(offers)

    assert len(result["offers"]) == 3
    assert result["low"]["price_rub"] == 65990
    assert result["median"]["price_rub"] == 70000
    assert result["high"]["price_rub"] == 75790


def test_price_strategy_empty_offers():
    """Проверяет безопасное поведение стратегии при пустом списке предложений."""
    result = BasicPriceStrategy().evaluate_and_rank([])
    assert result == {"low": None, "median": None, "high": None, "offers": []}


def test_filter_valid_offers_budget_and_accessories():
    """Проверяет отсев чехлов/рефабов, проверку порога бюджета и RegEx-парсинг цены (NFR-005, NFR-008)."""
    raw_offers = [
        {"title": "Чехол для S26", "url": "https://shop.ru", "snippet": "Цена 1500 ₽", "shop": "shop.ru"},
        {"title": "S26 256GB (подозрительно дешево)", "url": "https://shop.ru", "snippet": "15 000 руб", "shop": "shop.ru"},
        {"title": "S26 256GB", "url": "https://shop.ru", "snippet": "Цена на странице: 69 990 руб.", "shop": "shop.ru"},
        {"title": "S26 256GB", "url": "https://shop.ru", "snippet": "74 500 ₽ в наличии", "shop": "shop.ru"},
    ]
    analyst_out = MarketAnalystOutput(
        offers=[
            NormalizedOffer(index=0, normalized_model="Case", is_accessory_or_refurb=True, price_rub=1500),
            NormalizedOffer(index=1, normalized_model="Galaxy S26", is_accessory_or_refurb=False, price_rub=15000),
            NormalizedOffer(index=2, normalized_model="Galaxy S26", ram_gb=12, rom_gb=256, region_version="Global", is_accessory_or_refurb=False),
            NormalizedOffer(index=3, normalized_model="Galaxy S26", ram_gb=12, rom_gb=256, is_accessory_or_refurb=False),
        ]
    )

    valid = filter_valid_offers(raw_offers, analyst_out, budget_rub=75000)
    assert len(valid) == 2
    assert valid[0]["price_rub"] == 69990
    assert "(Global)" in valid[0]["title"]
    assert valid[1]["price_rub"] == 74500


def test_filter_valid_offers_fallback_from_snippets():
    """Проверяет резервный добор карточек из сниппетов, если LLM не вернула цены (US-004)."""
    raw_offers = [
        {"title": "Galaxy S25 Ultra 256GB", "url": "https://pitergsm.ru", "snippet": "Цена от 69 990 ₽", "shop": "pitergsm.ru"},
        {"title": "Galaxy S25 Ultra", "url": "https://yandex.ru", "snippet": "Цена на странице: 74 500 руб.", "shop": "market.yandex.ru"},
    ]
    analyst_out = MarketAnalystOutput(offers=[])

    valid = filter_valid_offers(raw_offers, analyst_out, budget_rub=75000)
    assert len(valid) == 2
    assert {item["shop"] for item in valid} == {"pitergsm.ru", "market.yandex.ru"}


def test_domain_and_forum_spam_filters():
    """Проверяет фильтрацию чёрного списка доменов и рекламного спама с форумов (US-003)."""
    cfg = load_domain_config("smartphones")
    blacklist = cfg["blacklisted_domains"]
    spam_patterns = cfg.get("forum_spam_patterns") or cfg.get("spam_patterns") or ["промокод"]

    assert is_domain_allowed("https://4pda.to", blacklist) is True
    assert is_domain_allowed("https://youtube.com", blacklist) is False

    raw_text = "Экран отличный, ШИМ низкий.\nПолучите промокод на скидку по ссылке!\nАвтономность 7 часов."
    cleaned = filter_forum_spam(raw_text, spam_patterns)
    assert "промокод" not in cleaned
    assert "Автономность 7 часов" in cleaned


def test_agent_schemas_validation():
    """Проверяет строгую валидацию контрактов ответов LLM (NFR-004)."""
    valid_interview = InterviewerOutput(
        brand_or_category="Samsung",
        budget_rub=75000,
        preferred_memory="256GB",
        is_gift=True,
        needs_clarification=False,
    )
    assert valid_interview.is_gift is True

    with pytest.raises(ValidationError):
        InterviewerOutput(
            brand_or_category="Samsung",
            preferred_memory="очень длинный текст рассуждений вместо объема памяти",
            needs_clarification=True,
        )

    expert = TechExpertOutput(
        recommended_model="Samsung Galaxy S25 Ultra",
        risks=[RiskItem(model_name="S25 Ultra", risk_title="ШИМ", details="Мерцание на низкой яркости")],
        forum_summary="Надежный флагман со стилусом.",
    )
    assert expert.recommended_model == "Samsung Galaxy S25 Ultra"
