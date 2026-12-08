import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

from savvy_shopper.core.agent_schemas import (
    InterviewerOutput,
    MarketAnalystOutput,
    NormalizedOffer,
    RiskItem,
    TechExpertOutput,
)
from savvy_shopper.core.state_machine import run_research_pipeline
from savvy_shopper.db.database import Base
from savvy_shopper.db.models import ResearchSession
from savvy_shopper.llm.ollama_client import OllamaClient
from savvy_shopper.search.web_search import WebSearchService


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(type_, compiler, **kw):
    return "JSON"


@pytest_asyncio.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    yield factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_pipeline_clarification_then_completion(session_factory):
    """Проверяет полный цикл state_machine: уточнение (WAITING_FOR_INFO) -> финальный отчёт (COMPLETED)."""
    async with session_factory() as db:
        s = ResearchSession(
            user_query="Хочу смартфон Samsung в подарок",
            domain="smartphones",
            chat_history=[{"role": "user", "content": "Хочу смартфон Samsung в подарок"}],
        )
        db.add(s)
        await db.commit()
        session_id = s.id

    with patch("savvy_shopper.core.state_machine.AsyncSessionLocal", session_factory), patch(
        "savvy_shopper.core.state_machine.OllamaClient"
    ) as mock_llm_cls, patch("savvy_shopper.core.state_machine.WebSearchService") as mock_search_cls:
        mock_llm = AsyncMock()
        mock_llm.model = "qwen2.5:14b"
        mock_llm_cls.return_value = mock_llm
        mock_search = AsyncMock()
        mock_search_cls.return_value = mock_search

        # Шаг 1: Агент-интервьюер просит уточнить бюджет
        mock_llm.generate_structured = AsyncMock(
            return_value=InterviewerOutput(
                brand_or_category="Samsung",
                preferred_memory="256GB",
                is_gift=True,
                needs_clarification=True,
                questions=["Какой у вас бюджет?"],
            )
        )
        await run_research_pipeline(session_id)

        async with session_factory() as db:
            res = await db.execute(select(ResearchSession).where(ResearchSession.id == session_id))
            updated = res.scalar_one()
            assert updated.status == "WAITING_FOR_INFO"
            assert updated.clarification_questions == ["Какой у вас бюджет?"]

            # Имитируем ответ пользователя
            updated.chat_history = [*updated.chat_history, {"role": "user", "content": "Бюджет 75000 руб"}]
            updated.status = "PENDING"
            await db.commit()

        # Шаг 2: Полный прогон всех 4 агентов до COMPLETED
        mock_llm.generate_structured = AsyncMock(
            side_effect=[
                InterviewerOutput(
                    brand_or_category="Samsung",
                    budget_rub=75000,
                    preferred_memory="256GB",
                    is_gift=True,
                    key_features="стилус",
                    needs_clarification=False,
                ),
                TechExpertOutput(
                    recommended_model="Samsung Galaxy S25 Ultra",
                    risks=[RiskItem(model_name="S25 Ultra", risk_title="Пломбы", details="Проверить коробку")],
                    forum_summary="Отличный выбор со стилусом.",
                ),
                MarketAnalystOutput(
                    offers=[
                        NormalizedOffer(
                            index=0,
                            normalized_model="Samsung Galaxy S25 Ultra 256GB",
                            price_rub=71990,
                            is_accessory_or_refurb=False,
                        )
                    ]
                ),
            ]
        )
        mock_llm.generate_text = AsyncMock(return_value="# Итоговый отчет по Samsung Galaxy S25 Ultra")
        mock_search.search_fresh_models = AsyncMock(return_value="- Samsung Galaxy S25 Ultra: 72000 руб.")
        mock_search.search_forum_discussions = AsyncMock(
            return_value=[
                {
                    "url": "https://4pda.to",
                    "title": "4PDA",
                    "snippet": "Отзывы",
                    "source_forum": "4pda.to",
                }
            ]
        )
        mock_search.fetch_clean_page_text = AsyncMock(return_value="Подробный текст обсуждения с форума 4PDA.")
        mock_search.search_marketplace_offers = AsyncMock(
            return_value=[
                {
                    "title": "Samsung Galaxy S25 Ultra 256GB",
                    "url": "https://citilink.ru",
                    "snippet": "Цена 71 990 ₽",
                    "shop": "citilink.ru",
                }
            ]
        )
        mock_search.enrich_offers_with_page_prices = AsyncMock(
            return_value=[
                {
                    "title": "Samsung Galaxy S25 Ultra 256GB",
                    "url": "https://citilink.ru",
                    "snippet": "Цена на странице: 71990 руб. | Цена 71 990 ₽",
                    "shop": "citilink.ru",
                }
            ]
        )

        await run_research_pipeline(session_id)

        async with session_factory() as db:
            res = await db.execute(select(ResearchSession).where(ResearchSession.id == session_id))
            final_obj = res.scalar_one()
            assert final_obj.status == "COMPLETED", f"Pipeline failed: {final_obj.error_message}"
            assert "Samsung Galaxy S25 Ultra" in final_obj.result_markdown
            assert final_obj.price_corridor["low"]["price_rub"] == 71990
            assert len(final_obj.execution_trace) >= 4


@pytest.mark.asyncio
async def test_pipeline_handles_exception_gracefully(session_factory):
    """Проверяет перевод сессии в статус FAILED при сбое LLM (NFR-006)."""
    async with session_factory() as db:
        s = ResearchSession(user_query="Тест ошибки", domain="smartphones", chat_history=[])
        db.add(s)
        await db.commit()
        session_id = s.id

    with patch("savvy_shopper.core.state_machine.AsyncSessionLocal", session_factory), patch(
        "savvy_shopper.core.state_machine.OllamaClient"
    ) as mock_llm_cls:
        mock_llm_cls.return_value.generate_structured = AsyncMock(side_effect=RuntimeError("Ollama timeout"))
        await run_research_pipeline(session_id)

    async with session_factory() as db:
        res = await db.execute(select(ResearchSession).where(ResearchSession.id == session_id))
        failed = res.scalar_one()
        assert failed.status == "FAILED"
        assert "Ollama timeout" in failed.error_message


@pytest.mark.asyncio
async def test_web_search_service_methods():
    """Проверяет методы WebSearchService с замоканным поисковым движком."""
    service = WebSearchService(
        {
            "trusted_forums": ["4pda.to"],
            "trusted_marketplaces": ["citilink.ru"],
            "blacklisted_domains": ["youtube.com"],
            "forum_spam_patterns": ["промокод"],
        }
    )

    with patch.object(
        service,
        "_ddg_search_sync",
        return_value=[
            {"title": "Galaxy S26", "href": "https://citilink.ru", "body": "Цена 75 000 руб."},
            {"title": "Видео", "href": "https://youtube.com", "body": "Обзор"},
        ],
    ):
        fresh = await service.search_fresh_models("Samsung")
        assert "Galaxy S26" in fresh

        offers = await service.search_marketplace_offers("Samsung Galaxy S26", "256GB")
        assert isinstance(offers, list)


@pytest.mark.asyncio
async def test_ollama_client_structured_and_text():
    """Проверяет парсинг структурированного JSON и текста в OllamaClient."""
    client = OllamaClient(base_url="http://mock-ollama:11434", model="qwen2.5:14b")
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.raise_for_status = MagicMock()
    mock_response.json.return_value = {
        "message": {
            "content": json.dumps(
                {
                    "brand_or_category": "Samsung",
                    "budget_rub": 75000,
                    "preferred_memory": "256GB",
                    "is_gift": False,
                    "target_models": [],
                    "needs_clarification": False,
                    "questions": [],
                    "key_features": "",
                }
            )
        }
    }

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=mock_response):
        parsed = await client.generate_structured("sys", "user", InterviewerOutput)
        assert parsed.brand_or_category == "Samsung"
        assert parsed.budget_rub == 75000

    mock_response.json.return_value = {"message": {"content": "Готовый текст отчёта"}}
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=mock_response):
        text = await client.generate_text("sys", "user")
        assert text == "Готовый текст отчёта"
