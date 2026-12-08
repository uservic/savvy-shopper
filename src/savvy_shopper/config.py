from pathlib import Path
from typing import Any
import yaml
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "postgresql+asyncpg://savvy:savvy_pass@db:5432/savvy_db"
    ollama_base_url: str = "http://ollama:11434"
    ollama_model: str = "qwen2.5:14b"
    domains_dir: Path = Path("configs/domains")
    prompts_dir: Path = Path("configs/prompts")

    class Config:
        env_file = ".env"
        extra = "ignore"


settings = Settings()


def load_domain_config(domain_name: str = "smartphones") -> dict[str, Any]:
    """Загружает YAML-профиль домена с поддержкой наследования (ADR-002)."""
    target_path = settings.domains_dir / f"{domain_name}.yaml"
    if not target_path.exists():
        raise FileNotFoundError(f"Конфигурация домена не найдена: {target_path}")

    with open(target_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    if "extends" in config:
        base_path = settings.domains_dir / config["extends"]
        with open(base_path, "r", encoding="utf-8") as f:
            base_config = yaml.safe_load(f)
        merged = {**base_config, **config}
        merged.pop("extends", None)
        return merged

    return config

def load_prompts_for_model(model_name: str | None = None) -> dict[str, Any]:
    """Подбирает YAML-профиль промптов в зависимости от размера модели (3b vs 14b)."""
    target_model = (model_name or settings.ollama_model).lower()
    profile_name = "full_14b" if any(tag in target_model for tag in ("14b", "32b", "70b", "72b")) else "compact_3b"
    prompt_path = settings.prompts_dir / f"{profile_name}.yaml"

    if not prompt_path.exists():
        raise FileNotFoundError(f"Файл промптов не найден: {prompt_path}")

    with open(prompt_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)
