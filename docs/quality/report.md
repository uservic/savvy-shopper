# Единый отчёт качества (Quality Report) — Savvy Shopper

* **Контрольная точка:** КТ-3 (Базовый MVP и сквозной конвейер)
* **Дата формирования:** 2026-12-09
* **Ветка / Ревизия:** `main` (тег `cp3`)
* **CI/CD Workflow:** `.github/workflows/ci-cd.yml` (`jobs: ci-quality-and-tests`, `cd-build-and-deploy`)

---

## 1. Автоматическое тестирование и покрытие (`pytest --cov`)

Запуск в изолированном окружении: `pytest -v --cov=savvy_shopper --cov-report=term-missing`  
**Итоговый результат:** `15 passed` | **Общее покрытие кода: `78%`** (399 / 514 statements).

| Модуль | Покрытие | Проверяемые классы и бизнес-логика |
| :--- | :---: | :--- |
| `core/strategies.py` | **100%** | Расчёт ценового коридора (Низ / Медиана / Верх), дедупликация карточек `(shop, title, price_rub)` |
| `core/interfaces.py` | **100%** | Абстрактные контракты `BaseLLMClient` и `PriceComparisonStrategy` |
| `core/agent_schemas.py` | **100%** | Строгая валидация JSON-контрактов `InterviewerOutput`, `TechExpertOutput`, `MarketAnalystOutput` |
| `db/models.py` | **100%** | ORM-модель `ResearchSession`, сериализация `JSONB` (`execution_trace`, `price_corridor`) |
| `api/schemas.py` | **100%** | Валидация входящих запросов и ответов REST API |
| `core/state_machine.py` | **96%** | 4-агентный конечный автомат, ветка уточнений `WAITING_FOR_INFO`, фильтрация SKU, обработка сбоев `FAILED` |
| `llm/ollama_client.py` | **93%** | Взаимодействие с Ollama API, парсинг структурированных схем и генерация отчёта |
| `config.py` | **92%** | Загрузка `.env` (`extra="ignore"`), наследование YAML-профилей доменов |
| `search/filters.py` | **85%** | Фильтрация `blacklisted_domains` и очистка рекламного спама с форумов |
| `api/routes.py` | **48%** | Эндпоинты `POST /sessions`, `GET /latest`, `GET /{id}`, `POST /{id}/reply`, коды `201`, `400`, `404`, `422` |

---

## 2. Статический анализ, типизация и безопасность

| Инструмент | Конфигурация | Статус | Детали проверки |
| :--- | :--- | :---: | :--- |
| **Ruff** (линтер и форматер) | `ruff.toml` (`E, F, I, UP`, `py311`) | `PASS` | `All checks passed!` (проверены `src/` и `tests/`, исправлен порядок импортов) |
| **Mypy** (типизация) | `mypy src --ignore-missing-imports --no-strict-optional` | `PASS` | Проверены аннотации типов в модулях `core`, `api`, `db`, `llm`, `search` |
| **Pip Check / Audit** | `pip check` + шаг `pip-audit` в CI | `PASS` | Конфликтов зависимостей в окружении не обнаружено |
| **Проверка секретов** | `.gitignore` + `.env.example` | `PASS` | Секреты вынесены в `.env` (исключён из Git); в репозитории хранится только шаблон `.env.example` |

---

## 3. Матрица проверенных требований (КТ-3)

| ID требования | Описание | Тесты / Артефакты проверки | Статус |
| :--- | :--- | :--- | :---: |
| **US-001** | Уточняющий диалог (Интервьюер, бюджет, память, подарок) | `test_api_happy_path_create_reply_and_latest`, `test_pipeline_clarification_then_completion` | `PASS` |
| **US-002** | Извлечение ключевых фич запроса (`key_features`) для поиска | `test_agent_schemas_validation`, живой прогон в `AT-002` | `PASS` |
| **US-003** | Сбор отзывов с доверенных форумов и антиспам-фильтрация | `test_domain_and_forum_spam_filters`, `test_pipeline_clarification_then_completion` | `PASS` |
| **US-004** | Поиск цен по площадкам, дедупликация и расчёт коридора | `test_price_strategy_deduplication_and_corridor`, `test_filter_valid_offers_fallback_from_snippets` | `PASS` |
| **US-005** | Формирование итогового отчёта в Markdown и экспорт | `test_api_happy_path_create_reply_and_latest`, UI-компонент `components.py` | `PASS` |
| **NFR-003** | Изоляция инференса LLM через семафор очереди (`Semaphore(1)`) | Проверка конвейера в `core/state_machine.py` | `PASS` |
| **NFR-004** | Гарантированная JSON-валидация ответов агентов | `test_agent_schemas_validation`, `test_ollama_client_structured_and_text` | `PASS` |
| **NFR-005 / 008** | Отсев аксессуаров/рефабов и проверка ценовых границ бюджета | `test_filter_valid_offers_budget_and_accessories` | `PASS` |
| **NFR-006** | Graceful degradation и перевод в `FAILED` при сбое сети/LLM | `test_pipeline_handles_exception_gracefully` | `PASS` |
