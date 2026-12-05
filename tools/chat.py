# -*- coding: utf-8 -*-
"""
Interactive CLI Chat with Monika AI Backend.
Usage:
  python tools/chat.py                       # Чат с домашним сервером (192.168.0.40:23334)
  python tools/chat.py --url http://localhost:23333
"""
import sys
import os
import argparse
import httpx

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', line_buffering=True)

DEFAULT_SERVER_URL = "http://192.168.0.40:23334"


def print_banner(server_url: str):
    print("=" * 60)
    print("  🌸 Monika AI Agent — Интерактивный диалог")
    print(f"  Подключение: {server_url}")
    print("  Команды: 'exit' или 'quit' для выхода")
    print("=" * 60 + "\n")


def chat_loop(server_url: str):
    print_banner(server_url)

    # Проверка доступности сервера
    try:
        r = httpx.get(f"{server_url}/health", timeout=5.0)
        if r.status_code == 200:
            data = r.json()
            player = data.get("memory", {}).get("player_name", "Егор")
            status = data.get("memory", {}).get("status", "ENAMORED")
            aff = data.get("memory", {}).get("affection", 7916.85)
            print(f"✅ Сервер на связи! Игрок: {player} | Статус: {status} ({aff:.1f})\n")
        else:
            print(f"⚠️ Предупреждение: Сервер вернул код {r.status_code}\n")
    except Exception as e:
        print(f"❌ Ошибка подключения к {server_url}: {e}\n")
        return

    while True:
        try:
            user_input = input("Егор > ").strip()
            if not user_input:
                continue
            if user_input.lower() in ["exit", "quit", "выход"]:
                print("\nДо встречи в Spaceroom! 🌸")
                break

            payload = {
                "message": user_input,
                "player_name": "Егор",
                "affection": 7916.85,
                "location": "spaceroom"
            }

            resp = httpx.post(
                f"{server_url}/api/chat",
                json=payload,
                timeout=45.0
            )

            if resp.status_code == 200:
                res = resp.json()
                reply = res.get("response", "")
                expr = res.get("expression", "1eua")
                emotion = res.get("emotion", "smile")
                print(f"\nМоника [{expr} | {emotion}]:")
                print(f"  {reply}\n")
            else:
                print(f"\n❌ Ошибка сервера: HTTP {resp.status_code} ({resp.text})\n")

        except KeyboardInterrupt:
            print("\nСессия завершена.")
            break
        except Exception as e:
            print(f"\n❌ Ошибка запроса: {e}\n")


def main():
    parser = argparse.ArgumentParser(description="Monika CLI Chat")
    parser.add_argument("--url", default=DEFAULT_SERVER_URL, help="Backend URL")
    args = parser.parse_args()
    chat_loop(args.url)


if __name__ == "__main__":
    main()
