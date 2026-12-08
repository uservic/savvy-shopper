import uuid
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

from savvy_shopper.db.database import Base, get_db
from savvy_shopper.db.models import ResearchSession
from savvy_shopper.main import app


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(type_, compiler, **kw):
    return "JSON"


@pytest_asyncio.fixture
async def db_session():
    """Поднимает изолированную тестовую БД в памяти для интеграционных и API-тестов."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with session_factory() as session:
        yield session

    await engine.dispose()


@pytest_asyncio.fixture
async def client(db_session: AsyncSession):
    """HTTP-клиент FastAPI с переопределённой сессией БД."""
    async def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_db_persistence_and_trace_storage(db_session: AsyncSession):
    """Интеграционный тест сохранения сессии, ценового коридора и Trace в БД."""
    session_obj = ResearchSession(
        user_query="Смартфон Samsung 256GB",
        domain="smartphones",
        status="COMPLETED",
        current_step="Готово",
        price_corridor={"low": {"price_rub": 65000}},
        execution_trace=[{"step": "1. Интервьюер", "duration_ms": 500}],
    )
    db_session.add(session_obj)
    await db_session.commit()

    res = await db_session.execute(select(ResearchSession).where(ResearchSession.id == session_obj.id))
    saved = res.scalar_one()
    assert saved.status == "COMPLETED"
    assert saved.price_corridor["low"]["price_rub"] == 65000
    assert len(saved.execution_trace) == 1


@pytest.mark.asyncio
async def test_api_happy_path_create_reply_and_latest(client: AsyncClient, db_session: AsyncSession):
    """Сквозной API-сценарий: создание (201) -> уточнение (reply) -> получение /latest (US-001..US-005)."""
    with patch("savvy_shopper.api.routes.run_research_pipeline", new_callable=AsyncMock) as mock_pipeline:
        # 1. Создание сессии
        create_resp = await client.post(
            "/api/v1/sessions",
            json={"query": "Хочу топовый смартфон Samsung в подарок", "domain": "smartphones"},
        )
        assert create_resp.status_code == 201
        created = create_resp.json()
        session_id = created["id"]
        assert created["status"] == "PENDING"
        mock_pipeline.assert_awaited_once()

        # Имитируем переход в WAITING_FOR_INFO после 1-го шага конвейера
        res = await db_session.execute(select(ResearchSession).where(ResearchSession.id == uuid.UUID(session_id)))
        db_obj = res.scalar_one()
        db_obj.status = "WAITING_FOR_INFO"
        db_obj.clarification_questions = ["Какой у вас бюджет?"]
        await db_session.commit()

        # 2. Отправка ответа пользователя на уточняющий вопрос
        reply_resp = await client.post(
            f"/api/v1/sessions/{session_id}/reply",
            json={"answer": "Бюджет 75 000 рублей, память 256 ГБ"},
        )
        assert reply_resp.status_code == 200
        assert reply_resp.json()["status"] == "PENDING"

        # Имитируем успешное завершение отчёта
        db_obj.status = "COMPLETED"
        db_obj.result_markdown = "# Итоговый отчет: Samsung Galaxy S26"
        await db_session.commit()

        # 3. Получение последнего завершённого отчёта через /latest
        latest_resp = await client.get("/api/v1/sessions/latest")
        assert latest_resp.status_code == 200
        assert latest_resp.json()["id"] == session_id
        assert "Samsung Galaxy S26" in latest_resp.json()["result_markdown"]


@pytest.mark.asyncio
async def test_api_error_cases_validation_not_found_and_conflict(client: AsyncClient, db_session: AsyncSession):
    """Проверяет некорректные данные (422), отсутствие ресурса (404) и конфликт статуса (400)."""
    # 1. Пустой запрос -> 422 Unprocessable Entity
    bad_payload = await client.post("/api/v1/sessions", json={"query": "", "domain": "smartphones"})
    assert bad_payload.status_code == 422

    # 2. Невалидный UUID -> 422 Unprocessable Entity
    bad_uuid = await client.get("/api/v1/sessions/not-a-valid-uuid")
    assert bad_uuid.status_code == 422

    # 3. Несуществующий UUID -> 404 Not Found
    missing_id = uuid.uuid4()
    not_found = await client.get(f"/api/v1/sessions/{missing_id}")
    assert not_found.status_code == 404

    reply_missing = await client.post(f"/api/v1/sessions/{missing_id}/reply", json={"answer": "75000"})
    assert reply_missing.status_code == 404

    # 4. Попытка отправить reply в уже завершённую сессию -> 400 Bad Request
    completed_session = ResearchSession(
        user_query="Тест",
        domain="smartphones",
        status="COMPLETED",
        current_step="Завершено",
    )
    db_session.add(completed_session)
    await db_session.commit()

    conflict_resp = await client.post(
        f"/api/v1/sessions/{completed_session.id}/reply",
        json={"answer": "Запоздалый ответ"},
    )
    assert conflict_resp.status_code == 400
