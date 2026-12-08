from pydantic import BaseModel, Field


class InterviewerOutput(BaseModel):
    brand_or_category: str = Field(..., max_length=40, description="Бренд или категория товара (1-3 слова, например: Samsung)")
    budget_rub: int | None = Field(default=None, description="Бюджет в рублях числом или null")
    preferred_memory: str = Field(default="256GB", max_length=15, description="Только объем памяти (например: 128GB, 256GB, 512GB)")
    is_gift: bool = Field(default=False, description="True, если в запросе есть слова 'подарок', 'подарить', 'на НГ', 'на ДР'; иначе False")
    target_models: list[str] = Field(default_factory=list, description="Конкретные модели, если названы пользователем")
    needs_clarification: bool = Field(..., description="Нужны ли уточнения по бюджету или параметрам")
    questions: list[str] = Field(default_factory=list, description="2-3 коротких вопроса пользователю, если needs_clarification=True")
    key_features: str = Field(default="", max_length=60, description="Ключевые требования или фичи из запроса (например: стилус, хорошая камера, игровой)")

class RiskItem(BaseModel):
    """Отдельный технический нюанс или риск модели с форума."""
    model_name: str
    risk_title: str = Field(description="Краткое название риска (например: Регион прошивки CAU/Global)")
    details: str = Field(description="Суть проблемы и как проверить при покупке")

class TechExpertOutput(BaseModel):
    """Шаг 2 (US-003): Динамический чек-лист рисков, извлеченный из веток форумов."""
    recommended_model: str = Field(description="Лучшая модель под запрос пользователя")
    risks: list[RiskItem] = Field(default_factory=list, description="Список найденных рисков и нюансов")
    forum_summary: str = Field(description="Краткий вывод по реальному опыту владельцев")

class NormalizedOffer(BaseModel):
    """Нормализованная товарная карточка после SKU Matching (US-004 / NFR-005)."""
    index: int = Field(description="Порядковый номер исходной карточки из списка")
    normalized_model: str
    ram_gb: int | None = None
    rom_gb: int | None = None
    region_version: str = Field(default="Unknown")
    has_nfc: bool = Field(default=True)
    price_rub: int | None = Field(default=None, description="Цена в рублях, извлеченная из сниппета")
    is_accessory_or_refurb: bool = Field(
        description="True, если это чехол, стекло, реплика, витринный образец или уценка"
    )

class MarketAnalystOutput(BaseModel):
    """Шаг 3 (US-004): Результат разбора и фильтрации сырых карточек с площадок."""
    offers: list[NormalizedOffer] = Field(default_factory=list)
