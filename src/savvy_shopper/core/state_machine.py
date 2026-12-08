import asyncio
import json
import uuid
from sqlalchemy import select
from savvy_shopper.config import load_domain_config, load_prompts_for_model
from savvy_shopper.core.agent_schemas import InterviewerOutput, MarketAnalystOutput, TechExpertOutput
from savvy_shopper.core.interfaces import BaseLLMClient
from savvy_shopper.core.strategies import BasicPriceStrategy
from savvy_shopper.db.database import async_session_maker
from savvy_shopper.db.models import ResearchSession
from savvy_shopper.llm.ollama_client import OllamaClient
from savvy_shopper.search.web_search import WebSearchService
import logging
import time
from savvy_shopper.db.database import async_session_maker as AsyncSessionLocal


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

logger = logging.getLogger("savvy_shopper.pipeline")
# Глобальный семафор для защиты ресурсов локальной LLM (NFR-003: очередь FIFO, строго <= 1 инференса)
llm_semaphore = asyncio.Semaphore(1)

import re


def filter_valid_offers(
    raw_offers: list[dict],
    analyst_output: MarketAnalystOutput,
    budget_rub: int | None,
    min_budget_ratio: float = 0.45,
) -> list[dict]:
    """Фильтрация аксессуаров, проверка попадания в бюджет и привязка реальных URL (NFR-005, NFR-008)."""
    valid_items: list[dict] = []
    min_price_threshold = max(int(budget_rub * min_budget_ratio), 25000) if budget_rub else 25000
    max_price_threshold = int(budget_rub * 1.15) if budget_rub else None

    for item in analyst_output.offers:
        if item.is_accessory_or_refurb:
            continue
        if 0 <= item.index < len(raw_offers):
            source = raw_offers[item.index]
            price = item.price_rub
            if not price:
                match = re.search(r"(\d[\d\s\u00a0]{3,6})\s*(?:₽|руб)", source.get("snippet", ""))
                if match:
                    price = int(re.sub(r"\D", "", match.group(1)))

            if not price or price < min_price_threshold:
                continue
            if max_price_threshold and price > max_price_threshold:
                continue

            mem_label = f"{item.ram_gb}/{item.rom_gb} ГБ" if item.ram_gb and item.rom_gb else ""
            region_label = f" ({item.region_version})" if item.region_version != "Unknown" else ""
            valid_items.append(
                {
                    "title": f"{item.normalized_model} {mem_label}{region_label}".strip(),
                    "price_rub": price,
                    "url": source["url"],
                    "shop": source["shop"],
                }
            )

    if len(valid_items) < 2:
        seen_urls = {v["url"] for v in valid_items}
        for source in raw_offers:
            url = source.get("url", "")
            if not url or url in seen_urls:
                continue
            text = f"{source.get('snippet', '')} {source.get('title', '')}"
            match = re.search(r"(\d[\d\s\u00a0]{3,6})\s*(?:₽|руб)", text)
            if match:
                price = int(re.sub(r"\D", "", match.group(1)))
                if price < min_price_threshold:
                    continue
                if max_price_threshold and price > max_price_threshold:
                    continue
                valid_items.append(
                    {
                        "title": source.get("title", "Предложение")[:80],
                        "price_rub": price,
                        "url": url,
                        "shop": source.get("shop", "unknown"),
                    }
                )
                seen_urls.add(url)

    return valid_items


"""Детерминированный конечный автомат (ADR-001), который строго по шагам дирижирует всеми четырьмя агентами"""
async def run_research_pipeline(
    session_id: uuid.UUID,
    llm_client: BaseLLMClient | None = None,
    search_service: WebSearchService | None = None,
) -> None:
    """Живой многоагентный конвейер SavvyShopper с пошаговой трассировкой (ADR-001)."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(ResearchSession).where(ResearchSession.id == session_id))
        session = result.scalar_one_or_none()
        if not session:
            return

        try:
            llm = llm_client or OllamaClient()
            prompts = load_prompts_for_model(getattr(llm, "model", None))
            domain_cfg = load_domain_config(session.domain)
            search = search_service or WebSearchService(domain_cfg)
            pricing_strategy = BasicPriceStrategy()

            session.status = "PROCESSING"
            session.current_step = "Шаг 1/4: Анализ запроса (Агент-интервьюер)"
            await db.commit()

            trace = list(session.execution_trace or [])
            dialog_text = "\n".join(f"{m['role']}: {m['content']}" for m in (session.chat_history or []))
            has_user_reply = len([m for m in (session.chat_history or []) if m["role"] == "user"]) > 1

            # --- ШАГ 1: Агент-интервьюер ---
            t1 = time.perf_counter()
            interview: InterviewerOutput = await llm.generate_structured(
                prompt=prompts["interviewer"]["user_template"].format(
                    dialog_text=dialog_text,
                    has_user_reply=has_user_reply,
                ),
                system_prompt=prompts["interviewer"]["system"],
                response_model=InterviewerOutput,
            )
            trace = _append_trace(trace, "1. Агент-интервьюер (JSON)", t1, interview.model_dump())
            session.execution_trace = trace

            if interview.needs_clarification and not has_user_reply:
                session.status = "WAITING_FOR_INFO"
                session.current_step = "Ожидание уточнений от пользователя"
                session.clarification_questions = interview.questions or [
                    "Какой у вас максимальный бюджет в рублях?",
                    "Какие характеристики важнее всего (камера, автономность, игры, компактность)?",
                    "Какой объем встроенной памяти предпочтителен?",
                ]
                await db.commit()

                return


            target_models = interview.target_models or [interview.brand_or_category]

            # --- ШАГ 2: Поиск свежих моделей + отзывы с форумов + Агент-техноэксперт ---
            session.current_step = "Шаг 2/4: Анализ актуального рынка и форумов"
            await db.commit()

            t2_rag = time.perf_counter()
            clean_query = f"{interview.brand_or_category} {interview.key_features}".strip()
            fresh_context = await search.search_fresh_models(clean_query)

            trace = _append_trace(
                trace,
                "2a. Поиск свежих моделей и цен (RAG)",
                t2_rag,
                {"query": clean_query, "fresh_context": fresh_context},
            )

            t2 = time.perf_counter()
            forum_results = await search.search_forum_discussions(target_models)
            forum_texts: list[str] = []
            for item in forum_results[:4]:
                page_text = await search.fetch_and_clean_page(item["url"])
                snippet_or_body = page_text[:2500] if page_text else item["snippet"]
                forum_texts.append(f"Источник ({item['url']}):\n{snippet_or_body}")

            combined_forum_context = "\n\n---\n\n".join(forum_texts) or "Прямые ветки форумов не найдены."

            expert: TechExpertOutput = await llm.generate_structured(
                prompt=prompts["tech_expert"]["user_template"].format(
                    market_fresh_context=fresh_context[:2000],
                    dialog_text=dialog_text,
                    target_models=target_models,
                    is_gift=interview.is_gift,
                    forum_context=combined_forum_context[:6000],
                ),
                system_prompt=prompts["tech_expert"]["system"],
                response_model=TechExpertOutput,
            )
            trace = _append_trace(
                trace,
                "2b. Техноэксперт и форумы",
                t2,
                {
                    "forum_urls_checked": [r["url"] for r in forum_results],
                    "forum_context_chars": len(combined_forum_context),
                    "expert_output": expert.model_dump(),
                },
            )
            session.execution_trace = trace

            chosen_model = expert.recommended_model.strip() or ", ".join(target_models)

            # --- ШАГ 3: Поиск предложений и SKU Matching (Агент-аналитик) ---
            session.current_step = f"Шаг 3/4: Поиск цен на {chosen_model}"
            await db.commit()

            t3 = time.perf_counter()
            raw_offers = await search.search_marketplace_offers(
                model_name=chosen_model,
                memory_config=interview.preferred_memory,
            )
            raw_offers = await search.enrich_offers_with_page_prices(raw_offers)

            numbered_cards = [
                {"index": idx, "shop": o["shop"], "title": o["title"], "snippet": o["snippet"]}
                for idx, o in enumerate(raw_offers[:20])
            ]

            analyst: MarketAnalystOutput = await llm.generate_structured(
                prompt=prompts["market_analyst"]["user_template"].format(
                    recommended_model=expert.recommended_model,
                    preferred_memory=interview.preferred_memory,
                    cards_json=json.dumps(numbered_cards, ensure_ascii=False),
                ),
                system_prompt=prompts["market_analyst"]["system"],
                response_model=MarketAnalystOutput,
            )

            valid_offers = filter_valid_offers(
                raw_offers=raw_offers,
                analyst_output=analyst,
                budget_rub=interview.budget_rub,
                min_budget_ratio=domain_cfg["pricing_rules"]["min_budget_ratio"],
            )
            corridor = pricing_strategy.evaluate_and_rank(valid_offers)

            trace = _append_trace(
                trace,
                "3. Поиск цен и SKU-фильтрация",
                t3,
                {
                    "raw_offers_found": len(raw_offers),
                    "raw_snippets_sample": raw_offers[:5],
                    "analyst_output": analyst.model_dump(),
                    "valid_offers_after_filter": valid_offers,
                },
            )
            session.execution_trace = trace

            # --- ШАГ 4: Сборка отчета без галлюцинаций URL (US-005 / NFR-008) ---
            session.current_step = "Шаг 4/4: Формирование аналитической справки"
            await db.commit()

            model_title = expert.recommended_model.strip() or ", ".join(target_models)
            risks_md = (
                "\n".join(f"- **{r.risk_title}:** {r.details}" for r in expert.risks)
                or "- Критических аномалий не выявлено."
            )
            if corridor["low"]:
                links_md = (
                    f"- **Низ рынка:** {corridor['low']['price_rub']} ₽ — [{corridor['low']['title']}]({corridor['low']['url']})\n"
                    f"- **Золотая середина:** {corridor['median']['price_rub']} ₽ — [{corridor['median']['title']}]({corridor['median']['url']})\n"
                    f"- **Верх рынка:** {corridor['high']['price_rub']} ₽ — [{corridor['high']['title']}]({corridor['high']['url']})"
                )
            else:
                links_md = "_Подходящих товарных предложений в заданном бюджете не найдено._"

            budget_label = f"{interview.budget_rub} руб. (₽)" if interview.budget_rub else "не ограничен"
            intro_summary = await llm.generate_text(
                prompt=prompts["editor"]["user_template"].format(
                    recommended_model=model_title,
                    dialog_text=f"{dialog_text} (Бюджет строго в рублях: {budget_label})",
                    forum_summary=expert.forum_summary,
                ),
                system_prompt=prompts["editor"]["system"],
            )

            disclaimer = domain_cfg["pricing_rules"]["disclaimer"]
            session.price_corridor = corridor
            session.result_markdown = (
                f"# Аналитическая справка SavvyShopper: {model_title}\n\n"
                f"{intro_summary}\n\n"
                f"### ⚠️ Динамический чек-лист рисков (по данным форумов)\n{risks_md}\n\n"
                f"### 💰 Ценовой коридор ({interview.preferred_memory})\n{links_md}\n\n"
                f"> *{disclaimer}*"
            )
            session.status = "COMPLETED"
            session.current_step = "Исследование завершено"
            await db.commit()

        except Exception as exc:
            logger.exception("Сбой выполнения пайплайна для сессии %s", session_id)
            session.status = "FAILED"
            session.error_message = f"{type(exc).__name__}: {exc}"
            session.current_step = "Ошибка выполнения"
            await db.commit()


def _append_trace(trace: list[dict], step: str, started_at: float, data: dict) -> list[dict]:
    """Добавляет шаг в трассировку выполнения конвейера с временем работы в мс."""
    elapsed_ms = int((time.perf_counter() - started_at) * 1000)
    return [*trace, {"step": step, "duration_ms": elapsed_ms, "data": data}]
