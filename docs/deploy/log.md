# Журнал развёртывания (Deploy Log) — Savvy Shopper

| Дата (UTC+3) | Версия / Тег | Окружение | Конфигурация | Результат Smoke-теста | Примечания |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 2026-12-06 18:10 | `cp2` | Local Staging (Docker Compose) | CPU (`qwen2.5:3b`) | `PASS` (`GET /health` 200 OK) | Базовый каркас, миграции Alembic `0001_initial`, скелетные тесты. |
| 2026-12-08 19:45 | `cp3-rc1` | Staging GPU (RTX 4090, Docker Compose) | GPU (`qwen2.5:14b`) | `PASS` (E2E сценарий `Samsung Galaxy S26 256GB`) | Добавлен 4-агентный конвейер, парсинг цен со страниц, двухколоночный UI и трассировка `execution_trace`. |
| 2026-12-09 00:05 | `cp3` | Staging GPU + CPU Profiles (`.env`) | `.env` (`14b` / `3b`) | `PASS` (`15/15` автотестов, E2E прогон `Samsung Galaxy S25 Ultra`) | Добавлены `key_features`, дедупликация лотов, `GET /api/v1/sessions/latest`, CI/CD пайплайн и ПСИ. |

## Регламент проверки после развёртывания (Smoke-тест)
1. Проверка доступности API: `GET http://localhost:8000/health` возвращает HTTP `200`.
2. Проверка применения миграций БД: `docker compose exec backend alembic current` показывает актуальную ревизию `head`.
3. Проверка постановки задачи в очередь: `POST http://localhost:8000/api/v1/sessions` возвращает HTTP `201` с валидным UUID сессии.
4. Проверка доступности UI: `http://localhost:8501` загружает рабочее пространство и позволяет открыть последний отчёт из БД.
