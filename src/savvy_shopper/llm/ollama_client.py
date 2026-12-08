from typing import TypeVar

import httpx
from pydantic import BaseModel

from savvy_shopper.config import load_prompts_for_model, settings
from savvy_shopper.core.interfaces import BaseLLMClient

T = TypeVar("T", bound=BaseModel)


class OllamaClient(BaseLLMClient):
    """Клиент локального движка Ollama с принудительной валидацией JSON Schema (NFR-001)."""

    def __init__(self, base_url: str | None = None, model: str | None = None, timeout: float = 360.0):
        self.base_url = (base_url or settings.ollama_base_url).rstrip("/")
        self.model = model or settings.ollama_model
        self.timeout = timeout
        self.prompts = load_prompts_for_model(self.model)

    async def generate_structured(self, prompt: str, system_prompt: str, response_model: type[T]) -> T:
        """Отправляет промпт в модель с JSON Schema целевой Pydantic-модели и возвращает строго структурированный объект."""
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "format": response_model.model_json_schema(),
            # температуру ставим пониже, чтобы модель выбирала наиболее вероятные и предсказуемые варианты слов
            "options": {"temperature": 0.1, "num_predict": self.prompts.get("max_tokens_structured", 1024)},
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(f"{self.base_url}/api/chat", json=payload)
            resp.raise_for_status()
            data = resp.json()

        raw_content = data["message"]["content"]

        return response_model.model_validate_json(raw_content)

    async def generate_text(self, prompt: str, system_prompt: str) -> str:
        """Используется на финальном шаге (Агент-редактор) для генерации связного Markdown-текста отчета."""
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            # температура 0.3 для более естественного слога
            "options": {"temperature": 0.3, "num_predict": self.prompts.get("max_tokens_text", 600)},
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(f"{self.base_url}/api/chat", json=payload)
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:
            raise RuntimeError(f"Ошибка генерации текста в Ollama ({type(exc).__name__}): {exc}") from exc

        return data["message"]["content"]
