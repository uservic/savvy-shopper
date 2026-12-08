import re
from urllib.parse import urlparse


def is_domain_allowed(url: str, blacklisted_domains: list[str]) -> bool:
    """Проверяет, что ссылка не ведет на запрещенные видеохостинги и соцсети (NFR-004)."""
    if not url:
        return False
    hostname = urlparse(url).netloc.lower()
    return not any(blocked.lower() in hostname for blocked in blacklisted_domains)


def filter_forum_spam(text: str, spam_regex_patterns: list[str]) -> str:
    """Очищает текст ветки форума от постов со спамом, промокодами и реферальными ссылками (NFR-004)."""
    if not text:
        return ""
    compiled_patterns = [re.compile(pattern) for pattern in spam_regex_patterns]
    clean_lines: list[str] = []

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if any(regex.search(stripped) for regex in compiled_patterns):
            continue
        clean_lines.append(stripped)

    return "\n".join(clean_lines)
