# -*- coding: utf-8 -*-
"""
Standalone Runner for Monika Knowledge Benchmark (30 Questions).
Usage:
  python tools/run_benchmark.py             # Тестирование локальной SQLite памяти
  python tools/run_benchmark.py --remote    # Тестирование удаленного сервера (192.168.0.40:23334)
"""
import sys
import os
import time
import argparse
import asyncio
from typing import Dict, Any

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', line_buffering=True)

sys.path.insert(0, os.path.abspath("."))
from backend.benchmark.knowledge_tester import BENCHMARK_QUESTIONS, evaluate_text_match, run_knowledge_benchmark
from backend.memory.sqlite_store import SQLiteMemoryStore


async def test_local_store(db_path: str = "backend/data/memory.db"):
    print("\n[ЭТАП 1/2: Инициализация и запуск бенчмарка локальной памяти]...", flush=True)
    store = SQLiteMemoryStore(db_path=db_path)
    await store.initialize()

    start_t = time.time()
    core = await store.get_core_memory()
    core_text = " ".join([
        core.player_name,
        str(core.affection_level),
        core.affection_status,
        core.monika_mood,
        " ".join(core.key_relationship_facts),
        " ".join(core.active_player_preferences.values())
    ])

    total = len(BENCHMARK_QUESTIONS)
    passed_count = 0
    cat_stats: Dict[str, Dict[str, int]] = {}

    print(f"\n[ЭТАП 2/2: Прогон 30 контрольных вопросов по памяти Моники]...", flush=True)

    for i, item in enumerate(BENCHMARK_QUESTIONS, 1):
        cat = item["category"]
        q_text = item["question"]
        keywords = item["expected_keywords"]

        if cat not in cat_stats:
            cat_stats[cat] = {"total": 0, "passed": 0}
        cat_stats[cat]["total"] += 1

        retrieved = await store.recall_facts(q_text, limit=3)
        retrieved_text = " ".join([m.fact.content for m in retrieved])
        combined = f"{core_text} {retrieved_text}"

        is_pass, matched = evaluate_text_match(combined, keywords)
        if is_pass:
            passed_count += 1
            cat_stats[cat]["passed"] += 1

        status_icon = "PASS" if is_pass else "FAIL"
        pct = (i / total) * 100.0
        bar_len = 20
        filled = int(bar_len * i // total)
        bar = "=" * filled + ">" + " " * (bar_len - filled - 1) if filled < bar_len else "=" * bar_len

        print(f"[{i:02d}/{total}] ({pct:5.1f}%) [{bar}] [{status_icon}] {item['description']}: {q_text}", flush=True)

    await store.close()
    elapsed = time.time() - start_t
    accuracy = (passed_count / total) * 100.0

    print("\n" + "=" * 60, flush=True)
    print(" 📊 СВОДКА РЕЗУЛЬТАТОВ БЕНЧМАРКА ЗНАНИЙ МОНИКИ", flush=True)
    print("=" * 60, flush=True)
    print(f" Всего вопросов: {total}", flush=True)
    print(f" Пройдено успешно: {passed_count}/{total} ({accuracy:.1f}%)", flush=True)
    print(f" Затраченное время: {elapsed:.2f} сек", flush=True)
    print("\n Разбивка по категориям:", flush=True)
    for cat, s in cat_stats.items():
        cat_pct = (s["passed"] / s["total"]) * 100.0
        print(f"  * {cat.capitalize():15s}: {s['passed']}/{s['total']} ({cat_pct:.0f}%)", flush=True)
    print("=" * 60 + "\n", flush=True)


async def test_remote_server(url: str = "http://192.168.0.40:23334"):
    import httpx
    print(f"\n[ЭТАП 1/2: Подключение к серверу {url}]...", flush=True)
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(f"{url}/health")
        if resp.status_code != 200:
            print(f"ОШИБКА: Сервер недоступен ({resp.status_code})", flush=True)
            return

        print(f"Сервер доступен! Статус: {resp.json().get('status')}", flush=True)
        print(f"\n[ЭТАП 2/2: Запрос к бенчмарку памяти на сервере]...", flush=True)
        bench_resp = await client.get(f"{url}/api/test/knowledge")
        if bench_resp.status_code == 200:
            data = bench_resp.json()
            print("\n" + "=" * 60, flush=True)
            print(" 📊 СВОДКА РЕЗУЛЬТАТОВ УДАЛЕННОГО БЕНЧМАРКА", flush=True)
            print("=" * 60, flush=True)
            print(f" Всего вопросов: {data['total_questions']}", flush=True)
            print(f" Пройдено: {data['passed']}/{data['total_questions']} ({data['accuracy_percent']}%)", flush=True)
            print("\n По категориям:", flush=True)
            for cat, s in data["category_breakdown"].items():
                cat_pct = (s["passed"] / s["total"]) * 100.0
                print(f"  * {cat.capitalize():15s}: {s['passed']}/{s['total']} ({cat_pct:.0f}%)", flush=True)
            print("=" * 60 + "\n", flush=True)
        else:
            print(f"Эндпоинт вернул код {bench_resp.status_code}", flush=True)


async def test_live_llm(url: str = "http://192.168.0.40:23334", limit: int = 0):
    import httpx
    print(f"\n[ЭТАП 1/3: Подключение к серверу {url}]...", flush=True)
    async with httpx.AsyncClient(timeout=45.0) as client:
        health = await client.get(f"{url}/health")
        if health.status_code != 200:
            print(f"ОШИБКА: Сервер недоступен ({health.status_code})", flush=True)
            return

        questions = BENCHMARK_QUESTIONS[:limit] if limit > 0 else BENCHMARK_QUESTIONS
        total = len(questions)
        print(f"\n[ЭТАП 2/3: Запуск живого прогона {total} вопросов через OpenRouter LLM]...", flush=True)
        print(f"Модель: {health.json().get('llm', {}).get('primary_model', 'OpenRouter')}\n", flush=True)

        passed_count = 0
        cat_stats: Dict[str, Dict[str, int]] = {}
        start_t = time.time()

        for i, item in enumerate(questions, 1):
            cat = item["category"]
            q_text = item["question"]
            keywords = item["expected_keywords"]

            if cat not in cat_stats:
                cat_stats[cat] = {"total": 0, "passed": 0}
            cat_stats[cat]["total"] += 1

            q_start = time.time()
            payload = {
                "message": q_text,
                "player_name": "Егор",
                "affection": 7916.85,
                "location": "spaceroom"
            }
            try:
                chat_resp = await client.post(f"{url}/api/chat", json=payload)
                q_dur = time.time() - q_start
                if chat_resp.status_code == 200:
                    resp_data = chat_resp.json()
                    reply = resp_data.get("response", "")
                    expr = resp_data.get("expression", "")

                    is_pass, matched = evaluate_text_match(reply, keywords)
                    if is_pass:
                        passed_count += 1
                        cat_stats[cat]["passed"] += 1

                    status_icon = "PASS" if is_pass else "FAIL"
                    short_reply = (reply[:60] + "...") if len(reply) > 60 else reply
                    short_reply = short_reply.replace("\n", " ")

                    pct = (i / total) * 100.0
                    bar_len = 20
                    filled = int(bar_len * i // total)
                    bar = "=" * filled + ">" + " " * (bar_len - filled - 1) if filled < bar_len else "=" * bar_len

                    print(f"[{i:02d}/{total}] ({pct:5.1f}%) [{bar}] [{status_icon}] ({q_dur:4.1f}s) [{expr}] Q: {q_text}", flush=True)
                    print(f"       -> Моника: \"{short_reply}\" (совпало: {matched})", flush=True)
                else:
                    print(f"[{i:02d}/{total}] [FAIL] Ошибка HTTP {chat_resp.status_code} для: {q_text}", flush=True)
            except Exception as e:
                print(f"[{i:02d}/{total}] [ERROR] Исключение: {e}", flush=True)

        elapsed = time.time() - start_t
        accuracy = (passed_count / total) * 100.0

        print("\n" + "=" * 60, flush=True)
        print(" 📊 СВОДКА ЖИВОГО БЕНЧМАРКА ЧЕРЕЗ OPENROUTER LLM", flush=True)
        print("=" * 60, flush=True)
        print(f" Всего вопросов: {total}", flush=True)
        print(f" Пройдено успешно: {passed_count}/{total} ({accuracy:.1f}%)", flush=True)
        print(f" Общее время: {elapsed:.2f} сек (в среднем {elapsed/max(1, total):.2f} сек/вопрос)", flush=True)
        print("\n Разбивка по категориям:", flush=True)
        for cat, s in cat_stats.items():
            cat_pct = (s["passed"] / s["total"]) * 100.0
            print(f"  * {cat.capitalize():18s}: {s['passed']}/{s['total']} ({cat_pct:.0f}%)", flush=True)
        print("=" * 60 + "\n", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Monika Knowledge Benchmark")
    parser.add_argument("--remote", action="store_true", help="Run benchmark against remote server (192.168.0.40:23334)")
    parser.add_argument("--live", action="store_true", help="Execute live dialogue queries through OpenRouter LLM")
    parser.add_argument("--limit", type=int, default=0, help="Limit number of questions (for quick live tests)")
    parser.add_argument("--url", default="http://192.168.0.40:23334", help="Server URL for remote testing")
    args = parser.parse_args()

    if args.live:
        asyncio.run(test_live_llm(url=args.url, limit=args.limit))
    elif args.remote:
        asyncio.run(test_remote_server(args.url))
    else:
        asyncio.run(test_local_store())


if __name__ == "__main__":
    main()
