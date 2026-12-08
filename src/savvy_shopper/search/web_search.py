import asyncio
import logging
from datetime import datetime
from urllib.parse import urlparse

import httpx
import trafilatura
from charset_normalizer import from_bytes
from ddgs import DDGS

from savvy_shopper.search.filters import filter_forum_spam, is_domain_allowed

logger = logging.getLogger("savvy_shopper.search")

class WebSearchService:
    """Поисковый сервис на базе доркинга по сниппетам (ADR-003) с защитой от сбоев сети (NFR-006)."""

    def __init__(self, domain_config: dict):
        self.config = domain_config
        self.blacklisted = domain_config.get("blacklisted_domains", [])
        self.spam_patterns = domain_config.get("spam_regex_patterns", [])

    def _ddg_search_sync(self, query: str, max_results: int = 10) -> list[dict]:
        """Синхронный вызов DDGS в режиме auto с защитой от сбоев (NFR-006)."""
        import time
        for attempt in range(2):
            if attempt > 0:
                time.sleep(1.5)
            try:
                with DDGS(timeout=6) as ddgs:
                    results = list(ddgs.text(query, max_results=max_results))
                    if results:
                        logger.info("DDGS query='%s' -> найдено %d результатов", query, len(results))
                        return results
            except Exception as exc:
                logger.warning("Попытка %d DDGS для query='%s': %r", attempt + 1, query, exc)
        return []

    async def search_forum_discussions(self, search_queries: list[str], max_per_forum: int = 3) -> list[dict]:
        """Ищет обсуждения моделей строго на доверенных форумах из YAML-профиля."""
        forums = self.config.get("trusted_forums", [])
        template = self.config.get("search_templates", {}).get(
            "forum_research", "site:{domain} {model} отзывы"
        )
        collected: list[dict] = []
        seen_urls: set[str] = set()

        for model_query in search_queries[:2]:
            for forum in forums:
                dork = template.format(domain=forum, model=model_query)
                raw_results = await asyncio.to_thread(self._ddg_search_sync, dork, max_per_forum)
                for item in raw_results:
                    url = item.get("href", "")
                    if not url or url in seen_urls:
                        continue
                    if not is_domain_allowed(url, self.blacklisted):
                        continue
                    seen_urls.add(url)
                    collected.append(
                        {
                            "title": item.get("title", ""),
                            "url": url,
                            "snippet": filter_forum_spam(item.get("body", ""), self.spam_patterns),
                            "source_forum": forum,
                        }
                    )

        return collected

    async def fetch_and_clean_page(self, url: str, max_chars: int = 3500) -> str:
        """Скачивает страницу форума, корректно декодирует windows-1251 и чистит спам (NFR-006)."""
        if not is_domain_allowed(url, self.blacklisted):
            return ""
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36"
        }
        try:
            async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
                resp = await client.get(url, headers=headers)
                if resp.status_code >= 400:
                    logger.warning("HTTP %d при загрузке страницы %s", resp.status_code, url)
                    return ""
                best_match = from_bytes(resp.content).best()
                html_text = str(best_match) if best_match else resp.text
        except Exception as exc:
            logger.warning("Сбой загрузки страницы %s: %r", url, exc)
            return ""

        extracted = trafilatura.extract(html_text) or ""
        cleaned = filter_forum_spam(extracted, self.spam_patterns)

        return cleaned[:max_chars]

    async def search_fresh_models(self, user_query: str) -> str:
        """Собирает свежую сводку актуальных моделей текущего и прошлого поколений."""
        current_year = datetime.now().year
        dork = f"{user_query} {current_year - 1} {current_year} цена".strip()
        raw = await asyncio.to_thread(self._ddg_search_sync, dork, 6)
        snippets = [f"- {r.get('title', '')}: {r.get('body', '')}" for r in raw if r.get("body")]
        return "\n".join(snippets) or "Свежие данные недоступны."

    async def search_marketplace_offers(self, model_name: str, memory_config: str = "", max_results: int = 8) -> list[dict]:
        """Собирает рыночные предложения по площадкам из YAML-профиля без перегрузки поисковика (ADR-003)."""
        marketplaces = self.config.get("trusted_marketplaces", [])
        offers: list[dict] = []
        seen_urls: set[str] = set()

        queries: list[tuple[str, int]] = [
            (f"{model_name} {memory_config} купить цена руб".strip(), 10),
            (f"{model_name} {memory_config} cifrus biggeek citilink wishmaster цена".strip(), 8),
        ]

        if marketplaces:
            sites_clause = " OR ".join(f"site:{shop}" for shop in marketplaces[:6])
            queries.append((f"({sites_clause}) {model_name} {memory_config} цена".strip(), max_results))

        for dork, limit in queries:
            raw_results = await asyncio.to_thread(self._ddg_search_sync, dork, limit)
            for item in raw_results:
                url = item.get("href", "")
                if not url or not url.startswith("http") or url in seen_urls:
                    continue
                parsed = urlparse(url)
                if parsed.path in ("", "/"):
                    continue
                if not is_domain_allowed(url, self.blacklisted):
                    continue
                domain = parsed.netloc.removeprefix("www.")
                seen_urls.add(url)
                offers.append(
                    {
                        "title": item.get("title", ""),
                        "url": url,
                        "snippet": item.get("body", ""),
                        "shop": domain,
                    }
                )

        return offers


    async def enrich_offers_with_page_prices(self, offers: list[dict]) -> list[dict]:
        """Параллельно извлекает реальные цены из HTML-разметки карточек товаров (schema.org / OpenGraph)."""
        import re

        skip_paths = ("/blog/", "/digest/", "/news/", "/review/", "/catalog/")

        async def _fetch_price(offer: dict) -> dict:
            url = offer.get("url", "")
            if any(p in url for p in skip_paths):
                return offer
            try:
                async with httpx.AsyncClient(timeout=4.0, follow_redirects=True) as client:
                    resp = await client.get(
                        url,
                        headers={
                            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                            "Accept-Language": "ru-RU,ru;q=0.9",
                        },
                    )
                    if resp.status_code != 200:
                        return offer
                    m = re.search(
                        r'(?:"price"|product:price:amount["\s]+content)\s*[:=]\s*["\']?(\d{4,7})(?:[.,]\d+)?["\']?',
                        resp.text,
                    )
                    if m:
                        offer["snippet"] = f"Цена на странице: {m.group(1)} руб. | {offer['snippet']}"
            except Exception:
                pass
            return offer

        tasks = [_fetch_price(o) for o in offers[:10]]
        enriched = await asyncio.gather(*tasks)
        return [*enriched, *offers[10:]]
