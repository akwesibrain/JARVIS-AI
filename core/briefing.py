"""
core/briefing.py — which language and place the opening briefing is for.

The briefing speaks before the user has said a word, so it cannot follow
their language the way an answer does. It used to take only the language
memory had picked up, and a German user with nothing in memory heard the news
in English (reported 2026-10-22). Now, first to last:

    1. what the user asked for this briefing (routines: builtin 'briefing',
       language) — their own words beat every guess
    2. the Speaking language setting
    3. the language memory knows them by
    4. the interface's language

News searches are limited to recent stories about Ghana.
"""
from __future__ import annotations


def language(options: dict | None, remembered: str = "") -> tuple[str, str]:
    """(the language's English name for the model, its code for the search).
    The code is "" when only a name is known that is not a language name."""
    from core import speech_languages as SL

    def setting() -> str:
        try:
            from memory.config_manager import get_speaking_language
            return get_speaking_language()
        except Exception:
            return ""

    def interface() -> str:
        try:
            from core import i18n
            return i18n.current()
        except Exception:
            return ""

    for get in (lambda: (options or {}).get("language"), setting, lambda: remembered, interface):
        value = " ".join(str(get() or "").split())[:60]
        if not value:
            continue
        found = SL.from_name(value)
        if found:
            return SL.english_name(found), found
        return value, ""
    return "", ""


DEFAULT_TOPIC = "trending Ghanaian news"


def news_query(topic: str, country: str = "", language: str = "") -> str:
    """Scope news to Ghana, including old routines saved with a world default."""
    topic = " ".join(str(topic or "").split())
    if topic.casefold() in ("", "news", "headlines", "latest news", "world news",
                            "top world news today", DEFAULT_TOPIC):
        return DEFAULT_TOPIC
    return f"{DEFAULT_TOPIC}: {topic}"


def country() -> str:
    """Where the user lives (ISO code), or "" when the system does not say."""
    try:
        from core.region import home_country
        return home_country()
    except Exception:
        return ""
