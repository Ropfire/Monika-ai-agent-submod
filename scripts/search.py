"""Поиск в интернете для Моники.

Порядок источников:
1. SearXNG — локальный метапоиск (``MONIKA_SEARXNG_URL``), если поднят;
   он всё равно опрашивает внешние поисковики, это не офлайн-индекс.
2. DuckDuckGo (``ddgs`` / ``duckduckgo_search``) — без API-ключа.
3. Tavily — резерв, если задан ``TAVILY_API_KEY``.

Скрипт печатает JSON-массив: {engine, title, href, body}.
"""
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import warnings

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
warnings.filterwarnings("ignore")

TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")
SEARXNG_URL = os.getenv("MONIKA_SEARXNG_URL", "").rstrip("/")
SEARCH_PROXY = (
    os.getenv("MONIKA_SEARCH_PROXY")
    or os.getenv("HTTPS_PROXY")
    or os.getenv("HTTP_PROXY")
    or ""
).strip()
SEARCH_TIMEOUT = int(os.getenv("MONIKA_SEARCH_TIMEOUT", "6"))


def _result(engine, title, href, body):
    return {
        "engine": engine,
        "title": title or "",
        "href": href or "",
        "body": body or "",
    }


def search_searxng(query, max_results=5):
    """Локальный SearXNG: обычный JSON API, без ключей."""
    if not SEARXNG_URL:
        return None
    try:
        params = urllib.parse.urlencode({
            "q": query,
            "format": "json",
            "language": "ru-RU",
        })
        request = urllib.request.Request(
            "%s/search?%s" % (SEARXNG_URL, params),
            headers={
                "User-Agent": "Mozilla/5.0 (MAS-MonikaAI)",
                "Accept": "application/json",
                "X-Forwarded-For": "127.0.0.1",
            },
        )
        # Локальный SearXNG не должен идти через внешний HTTP_PROXY
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=max(SEARCH_TIMEOUT, 8)) as response:
            payload = json.loads(response.read().decode("utf-8"))
        results = [
            _result("searxng", item.get("title"), item.get("url"), item.get("content"))
            for item in payload.get("results", [])[:max_results]
        ]
        return results or None
    except Exception:
        return None


def search_duckduckgo(query, max_results=5, attempts=1):
    """Поиск через ddgs (bing -> duckduckgo -> wikipedia) с прокси и строгим таймаутом.

    Избегаем дефолтного backend='auto', который перебирает медленные/заблокированные
    движки подряд и легко уходит в 30-секундный таймаут.
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                from ddgs import DDGS
            except ImportError:
                from duckduckgo_search import DDGS
    except ImportError:
        return None

    backends = ("bing", "duckduckgo", "wikipedia")
    proxy_arg = SEARCH_PROXY or None
    deadline = time.monotonic() + max(SEARCH_TIMEOUT * 3, 18)

    for attempt in range(attempts):
        for backend_name in backends:
            if time.monotonic() >= deadline:
                return None
            try:
                kwargs = {"timeout": SEARCH_TIMEOUT}
                if proxy_arg:
                    kwargs["proxy"] = proxy_arg
                with DDGS(**kwargs) as engine:
                    try:
                        raw = list(engine.text(query, max_results=max_results, backend=backend_name))
                    except TypeError:
                        raw = list(engine.text(query, max_results=max_results))
                results = [
                    _result(
                        "ddgs:%s" % backend_name,
                        item.get("title"),
                        item.get("href") or item.get("url") or item.get("link"),
                        item.get("body") or item.get("snippet"),
                    )
                    for item in raw
                ]
                if results:
                    return results
            except Exception:
                continue
        if attempt + 1 < attempts:
            time.sleep(0.5)
    return None


def search_tavily(query, max_results=5):
    if not TAVILY_API_KEY:
        return None
    try:
        request = urllib.request.Request(
            "https://api.tavily.com/search",
            data=json.dumps({
                "api_key": TAVILY_API_KEY,
                "query": query,
                "max_results": max_results,
                "search_depth": "basic",
                "include_answer": True,
            }).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            },
        )
        if SEARCH_PROXY:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": SEARCH_PROXY, "https": SEARCH_PROXY})
            )
            ctx = opener.open(request, timeout=8)
        else:
            ctx = urllib.request.urlopen(request, timeout=8)
        with ctx as response:
            payload = json.loads(response.read().decode("utf-8"))
        results = [
            _result("tavily", item.get("title"), item.get("url"), item.get("content"))
            for item in payload.get("results", [])[:max_results]
        ]
        return results or None
    except Exception:
        return None


def main():
    if len(sys.argv) < 2:
        print("[]")
        return

    query = sys.argv[1]
    limit = 5
    if len(sys.argv) > 2:
        try:
            limit = max(1, min(int(sys.argv[2]), 10))
        except ValueError:
            pass

    for backend in (search_searxng, search_duckduckgo, search_tavily):
        results = backend(query, max_results=limit)
        if results:
            print(json.dumps(results, ensure_ascii=False, indent=2))
            return

    print(json.dumps([{
        "engine": "error",
        "title": "Search Error",
        "href": "",
        "body": "Ни один поисковый бэкенд не ответил",
    }], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
