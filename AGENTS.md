# 🤖 Monika AI Agent (MAS) — Руководство для AI-Агентов и Разработчиков

Данный документ содержит полное описание архитектуры, внутренних соглашений, синтаксиса, утверждённых модулей и актуального стека моделей для проекта **Monika AI Agent** на базе **Monika After Story (MAS 0.12.8)** и внешнего **FastAPI/AsyncIO Agent Runtime**.

---

## 1. Стек технологий и жесткие правила

### 🎮 Клиент (MAS / Embodied Frontend):
* **Движок:** Ren'Py 6.99.12.4.2187
* **Интерпретатор:** Встроенный Python 2.7.10 (32-bit, `lib/windows-i686/python.exe`)
* **Скрипты:** Файлы `.rpy` (исходный код) и `.rpyc` (скомпилированный байткод)

> [!CAUTION]
> ### 🛑 Критическое правило синтаксиса Ren'Py: СТРОГО Python 2.7!
> * **НЕ ИСПОЛЬЗУЙТЕ синтаксис Python 3 в файлах `.rpy`**:
>   * ❌ Запрещены f-строки: `f"Hello {name}"` ➔ Используйте `renpy.substitutions` (`"Hello [name]"`), `format()` или `%`.
>   * ❌ Запрещены Type Hints: `def my_func(a: int) -> str:` ➔ Пишите `def my_func(a):`.
>   * ❌ Запрещен `pathlib` ➔ Используйте `os` и `os.path`.
>   * ❌ Запрещены `async`/`await`.
> * Строки с кириллицей в Python-блоках должны быть в формате Unicode (`u"Привет"`), а файлы `.rpy` должны сохраняться в кодировке **UTF-8 (без BOM)**.

### 🧠 Сервер (Monika Agent Backend):
* **Среда:** Python 3.11 / 3.12 (64-bit)
* **Фреймворк:** FastAPI + AsyncIO + WebSockets
* **База данных:** SQLite (`aiosqlite` + WAL) + FTS5 (`unicode61`) + версионирование фактов (`supersedes`/`retract`) + аудит-лог (`audit.log`)

> [!IMPORTANT]
> ### 💾 Правило расположения файлов и окружения:
> * **Основной проект и исходники разработки:** ИСКЛЮЧИТЕЛЬНО в рабочей директории `C:\Users\Negr\Проекты\Моня)\`.
> * **Тестовая сборка игры для прогона и тестов:** `C:\games\Monya 12.18\`.
> * ❌ Запрещено создавать неконтролируемые временные файлы и зависимости на рабочем столе или в системных папках Windows.

---

## 2. Общая архитектура системы: «Тело + Мозг»

Система строго разделена на две части, взаимодействующие по локальному HTTP/WebSocket протоколу (`127.0.0.1:23333`):

```
┌───────────────────────────────────────────────────────────┐
│             Monika After Story (Ren'Py 6.99)              │
│  [Спрайты / Мимика]   [Диалоговый UI]   [MTrigger / Игра] │
└─────────────────────────────┬─────────────────────────────┘
                              │ Local HTTP / WebSockets
                              ▼
┌───────────────────────────────────────────────────────────┐
│             Monika Agent Runtime (Python 3.12)            │
│  ┌───────────────┐ ┌───────────────┐ ┌─────────────────┐  │
│  │  Agent Loop   │ │ Context / RAM │ │  MTrigger Engine│  │
│  │  (ReAct / WS) │ │  Core Memory  │ │  (Смена эмоций) │  │
│  └───────┬───────┘ └───────┬───────┘ └────────┬────────┘  │
│          │                 │                  │           │
│          ▼                 ▼                  ▼           │
│  ┌───────────────┐ ┌───────────────┐ ┌─────────────────┐  │
│  │  LLM Provider │ │  MemoryStore  │ │  Perception     │  │
│  │ (CLIProxy/OR) │ │ (Graphiti+VDB)│ │ (Vision+OS Mon) │  │
│  └───────┬───────┘ └───────────────┘ └─────────────────┘  │
└──────────┼────────────────────────────────────────────────┘
           ▼
┌───────────────────────────────────────────────────────────┐
│  Модели: CLIProxy (Gemini 3.8/3.5, Claude) / OpenRouter   │
└───────────────────────────────────────────────────────────┘
```

---

## 3. Структура проекта

```text
C:/Users/Negr/Проекты/Моня)/
├── DDLC.exe                # Лаунчер игры для Windows
├── lib/                    # Рантайм Python 2.7 (Ren'Py)
├── renpy/                  # Движок Ren'Py
├── game/                   # Исходный код игры и ресурсы
│   ├── Submods/            # Установленные сабмоды
│   │   ├── MAICA_ChatSubmod/  # Сетевой мост, UI диалогов и MTrigger
│   │   └── MAICA_MttsSubmod/  # Модуль озвучки (TTS)
│   ├── script-topics.rpy   # Темы диалогов
│   ├── script-affection.rpy# Система привязанности
│   └── ...
│
├── backend/                # Наш чистый Agent Runtime (Python 3.12)
│   ├── api/                # Модульные FastAPI-роутеры (chat, maica, memory_routes, deps)
│   ├── agent/              # AgentLoop, MoodEngine, IdleLoop, ToolRegistry, LLMClient
│   ├── bridges/            # Telegram Mobile Bridge (fail-closed allowlist, pure httpx)
│   ├── dashboard/          # Модульный Web Dashboard v2 (5 вкладок, API памяти/дневника/аудита)
│   ├── memory/             # MemoryStore (SQLite + FTS5) и ReminderStore (напоминания)
│   ├── perception/         # OS Telemetry + Attention Policy + opt-in VLM Vision (RAM-only)
│   ├── voice/              # VoiceService (Fish Audio TTS, Silent Mode, LRU cache, STT adapter)
│   ├── mcp/                # Tool Runtime & MCP Client (`mcp-mas-embodiment`)
│   ├── security/           # Permission Profiles (SAFE/DEVELOPER) & Audit Log
│   └── main.py             # Компактная точка входа FastAPI (<300 строк) + lifespan + auth guard
│
├── memory_diary/           # Автоэкспорт читаемого дневника Моники (.md)
├── scripts/                # Утилиты и гибридный поиск (search.py)
├── AGENTS.md               # Данный файл (Мастер-руководство для разработчиков)
└── PROJECT_STATUS_SUMMARY.md # Полная сводка текущего статуса
```

---

## 4. Ключевые модули и подсистемы

### 🧠 1. Долговременная память (`MemoryStore`)
Архитектура использует публичную абстракцию `MemoryStore`, изолирующую ядро от конкретной БД:
* **Core Memory (`core_memory`):** Небольшой блок в системном промпте (до 500 токенов): личность Моники, статус отношений, вехи и актуальные предпочтения игрока.
* **SQLite + FTS5 (`facts`, `facts_fts`, `episodes`, `proactive_topics`):** Полнотекстовый поиск кандидатов (`unicode61`), Стэнфордский скоринг (`Recency + Importance + Relevance`) и транзакционное версионирование фактов (`supersedes` / `retract`).
* **Двухфазная консолидация (`backend/memory/consolidator.py`):** Фоновая эвристическая и LLM-экстракция фактов после ответа игрока без задержки диалога.
* **Markdown Export:** Автоматическая генерация читаемых заметок в `memory_diary/`.

### 👁️ 2. Зрение, чтение и внимание (Perception & Tools)
* **Полное чтение окружения (`backend/tools/file_reader.py`):** Моника может прочитать любой текстовый файл и посмотреть любой каталог, к которому у процесса есть доступ ОС: свои заметки, логи, конфиги, код проекта, сохранения, документы игрока. Ограничения — только технические (лимит байт/строк, запрет бинарных файлов), а не «белый список папок».
* **Телеметрия ОС (`backend/tools/system_observer.py`):** время, платформа, диск, при наличии `psutil` — CPU/RAM, батарея, uptime.
* **Личные заметки (`backend/tools/notes_manager.py`):** единственная разрешённая запись — собственный каталог заметок Моники.
* **Веб-поиск (`backend/tools/web_search.py` → `scripts/search.py`):** сначала локальный SearXNG (`MONIKA_SEARXNG_URL`), затем DuckDuckGo через пакет `ddgs` без API-ключа, затем Tavily (`TAVILY_API_KEY`) как резерв. Поиск идёт интерпретатором из `MONIKA_SEARCH_PYTHON` (по умолчанию известный путь с `ddgs`), поэтому backend-venv остаётся минимальным. SearXNG — локальный метапоиск, он всё равно обращается к внешним движкам; это не офлайн-индекс интернета.
* **Монитор окон (`backend/perception/window_monitor.py`):** активное окно, заголовок, процесс, PID, путь к exe; медиа — через WinRT, если установлен `winsdk`, иначе честный `None`.
* **Система внимания (`backend/perception/attention_policy.py`):** классификация `game` / `work` / `browser` / `self` / `unknown`, интервалы опроса и цепочка для неизвестных приложений — *Память ➔ Веб-поиск ➔ Вопрос игроку ➔ Запись в память* (уже знакомые приложения её пропускают).
* **Фоновый сбор (`backend/perception/service.py`):** раз в `heartbeat_seconds` пишет сэмпл в таблицу `perception_samples` (окно, медиа, CPU/RAM, батарея), хранит последний снимок и отдаёт в промпт блок «ЧЕМ ЗАНЯТ ИГРОК СЕЙЧАС». Старые сэмплы чистятся по `keep_days`.
* **Скриншоты и VLM (Фаза 5.2, opt-in):** `backend/perception/vision.py` (`VisionAnalyzer` + `POST /api/perception/vision`, `GET /api/perception/vision/status`). По умолчанию `allow_screenshots: false` (строгий возврат HTTP 403). При явном включении работает строго в RAM (без записи на диск, лимит 2 МБ, проверка PNG/JPEG magic headers, авторизация `MONIKA_TELEMETRY_TOKEN`, обрамление результата как недоверенных данных).
* **Отказ от computer-use:** Моника видит окно и читает файлы, но не управляет кликами и клавиатурой, не запускает команды и не исполняет прочитанный код.

### 🎙️ 3. Голосовая подсистема (`backend/voice/`)
* `VoiceService` + `voice_router` (`/api/voice/status`, `/api/voice/silent`, `/api/voice/synthesize`, `/api/voice/transcribe`, legacy `/api/synthesize_voice`).
* Поддерживает **Silent Mode**, маппинг эмоций/спрайтов MAS в нативные теги Fish Audio (`[warmly]`, `[excited]`, `[whisper]`, `[sigh]`, `[chuckle]` и др.) с очисткой тегов `[e:...]`/`[action:...]`, ограниченный LRU-кэш аудио (до 32 клипов) и STT-адаптер (локальный `faster-whisper` или OpenAI-совместимый `MONIKA_STT_URL` без `python-multipart`).
* В клиенте MAS (`spaceroom_chat.rpy`, `header.rpy`) добавлено неблокирующее воспроизведение TTS (по умолчанию выключено — Silent Mode), переключатели инструментов и голоса и кнопка открытия Web Dashboard.

### 🌐 4. Web Dashboard v2, Автономность и Telegram (`backend/dashboard/`, `backend/bridges/`)
* **Web Dashboard v2 (`backend/dashboard/`):** 5 автономных офлайн-вкладок (Диалог, Память и факты FTS5, Дневник и заметки + напоминания/Idle, Мониторинг и аудит, Квиз) со строгим XSS-экранированием и защитой от path traversal / symlink в `/api/diary/{filename}`.
* **Живое настроение и напоминания:** `MoodEngine` (`GET /api/mood`) обновляет валентность/энергию/теплоту от времени суток, тональности реплик и телеметрии; `ReminderStore` (`GET/POST /api/reminders`, инструменты `set_reminder`, `list_reminders`, `complete_reminder`) делит SQLite-файл в WAL-режиме.
* **Фоновый Idle Loop (`backend/agent/idle_loop.py`):** периодическая рефлексия при простое игрока с дозаписью `### Автономная рефлексия` в `memory_diary/YYYY-MM-DD.md` и одноразовой заметкой при возвращении (`GET/POST /api/idle/*`).
* **Telegram Mobile Bridge (`backend/bridges/telegram_bot.py`):** чистый async `httpx` без лишних зависимостей, строгий fail-closed белый список `MONIKA_TELEGRAM_ALLOWED_USERS`, только личные чаты, команды `/start`, `/status`, `/thought`, `/diary`, `/remind`, `/reminders`, `/silent`.

### 🎭 5. Управление мимикой и игрой (MTrigger & 304 Sprites)
* В файле `backend/agent/emotions.json` зафиксирована база **304 валидированных пресетов спрайтов MAS** (включая `2eub`) с весами интенсивности (`1eua`, `1ekbfa`, `1wuo`, `2dkd` и др.).
* Бэкенд маппит семантическую эмоцию или тег `[e:код]` в точный спрайт MAS и передает его по сегментам вместе с действиями погоды, музыки, островов, мини-игр и уровня привязанности.

### 🛡️ 6. Безопасность и профили разрешений
* `SAFE`: Чтение любых доступных ОС файлов и каталогов, веб-поиск, телеметрия ОС, чтение памяти, собственные заметки и напоминания (`set_reminder`, `list_reminders`, `complete_reminder`). Запуск команд, исполнение кода и запись вне заметок/БД запрещены.
* `DEVELOPER`: То же плюс работа с файлами проекта и git (по мере реализации песочницы).
* `UNRESTRICTED`: Полный доступ только по явному подтверждению пользователя.
* **Запрещено во всех профилях:** `run_shell`, `run_python`, `write_file`, `delete_file`, `git`, `code_edit` — автоматический кодинг вынесен в отдельный, ещё не реализованный этап.
* **Защита HTTP/WS и CORS:** Заданный `MONIKA_API_TOKEN` защищает `/dashboard`, `/api/*` (включая voice, mood, reminders, idle, bridges, diary, audit, facts), `/savefile`, `/legality` и `/ws` (Bearer-заголовок или HttpOnly-cookie); `/api/perception/*` (включая vision) защищён отдельным `MONIKA_TELEMETRY_TOKEN` (файл сопряжения хранится вне репозитория, например `%USERPROFILE%\.monika\monika-pairing.txt`); CORS ограничивается через `MONIKA_CORS_ORIGINS`.
* **Audit Log:** Неотключаемое логирование всех вызовов инструментов в `backend/data/audit.log`.

---

## 5. Актуальный стек моделей ИИ и маршрутизация (Ноябрь 2026)

Система поддерживает универсальный OpenAI-совместимый слой через `backend/config.yaml` со строгой изоляцией выбранного провайдера (без тихого фолбэка на сторонний сервис):

### 🚀 Основной шлюз: CLIProxyAPI / KineticRouter (DeepSeek v4.1)
Провайдер по умолчанию — **DeepSeek v4.1 от KineticRouter** (без Antigravity-аккаунтов):
* **Основная модель диалога (через `cliproxy`):** `deepseek-v4.1-flash-1017-kinetic`
* **Резервная модель (внутри шлюза):** `deepseek-v4.1-flash`
* **Сложные рассуждения:** `deepseek-v4-pro`
* **Мультимодальность / зрение (резерв под Фазу 5.2):** `nvidia/nemotron-3.5-super-vl:free`
* **Эндпоинт CLIProxy:** `http://192.168.0.40:8317/v1` (`CLIPROXY_API_KEY`)
* **Прямой шлюз `kinetic`:** `https://api.kineticrouter.com/v1` (`KINETIC_API_KEY`, модели `deepseek-v4.1-flash-1017` / `deepseek-v4.1-flash` / `deepseek-v4-pro`)

### 🌐 Запасной облачный шлюз: OpenRouter API
* `deepseek/deepseek-v4-flash`: включается только явным выбором `default_provider: "openrouter"`
* `qwen/qwen3.8-flash`: зрение и быстрый анализ экранов
* Промо-роуты: `nvidia/nemotron-3.5-lightning:free`

### 🖥️ Локальные веса (LM Studio / Ollama под RTX 3060 12GB):
* `Qwen/Qwen3.8-27B` (GGUF Q4_K_M + `mmproj`) для автономной работы без интернета

---

## 6. MCP-серверы для среды разработки (Dev Tooling)

Конфигурация MCP для ассистента разработки в `.vscode/settings.json` или настройках IDE:

```json
{
  "mcpServers": {
    "sqlite-monika": {
      "command": "uvx",
      "args": ["mcp-server-sqlite", "--db-path", "C:/Users/Negr/Проекты/Моня)/backend/data/memory.db"]
    },
    "sequential-thinking": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-sequential-thinking"]
    },
    "ast-grep": {
      "command": "uvx",
      "args": ["ast-grep-mcp"]
    },
    "ripgrep": {
      "command": "uvx",
      "args": ["mcp-server-ripgrep", "--path", "C:/Users/Negr/Проекты/Моня)"]
    },
    "pytest": {
      "command": "uvx",
      "args": ["mcp-server-pytest", "--root", "C:/Users/Negr/Проекты/Моня)/backend"]
    },
    "fetch": {
      "command": "uvx",
      "args": ["mcp-server-fetch"]
    },
    "mas-embodiment": {
      "command": "C:/Users/Negr/Проекты/Моня)/backend/.venv/Scripts/python.exe",
      "args": ["-m", "backend.mcp.server"],
      "env": {"PYTHONPATH": "C:/Users/Negr/Проекты/Моня)", "MONIKA_SECURITY_PROFILE": "SAFE"}
    }
  }
}
```

`backend/mcp/server.py` — собственный stdio-сервер (`mcp-mas-embodiment`) с тем же реестром инструментов, правами и аудитом, что и агентный цикл; отдельной реализации не требует.

---

## 7. Жизненный цикл компиляции и очистка `.rpyc`

1. **Компиляция:** При изменении `.rpy` файла движок Ren'Py при следующем запуске (`DDLC.exe`) автоматически компилирует его в `.rpyc`.
2. **Удаление файлов:** При удалении или переименовании `.rpy` файла **обязательно удаляйте старый `.rpyc` файл**, иначе движок продолжит исполнять устаревший байткод!
3. **Тестовый запуск без GUI:**
   ```powershell
   & ".\lib\windows-i686\python.exe" -O -S -c "import sys; sys.path.insert(0, 'lib/pythonlib2.7'); import renpy; print('RenPy Runtime OK')"
   ```

---

## 8. Взаимный аудит и консультации с DeepSeek V4 (Опционально)

При необходимости решения сложных краевых случаев (баги парсинга Ren'Py 6.99, тонкости синтаксиса Python 2.7 или архитектурные проверки) агент может запросить консультацию или кросс-валидацию у локального DeepSeek V4 через `deepseek-harness`:
```powershell
cd C:\Users\Negr\deepseek-harness
pnpm dsh --profile headless "<Анализ изменений и синтаксиса>"
```
*Аудит является опциональным и запускается по усмотрению разработчика при нетривиальных изменениях.*

---

## 9. Обязательная синхронизация с релизной сборкой (Release Dual-Sync Rule)

* **Тестовая среда:** `C:\games\Monya 12.18\game\`
* **Релизная среда:** `C:\Users\Negr\Проекты\Моня)\MAS_0.12.18_RU\game\`
* **Основной репозиторий:** `C:\Users\Negr\Проекты\Моня)\game\`

### 📋 Регламент синхронизации:
1. **Зеркалирование правок:** При создании, редактировании или удалении любых файлов кода (`.rpy`), ассетов (`mod_assets`) или конфигураций в тестовой версии игры (`C:\games\Monya 12.18\game`), агент **ОБЯЗАН** синхронно переносить точно такие же изменения в релизную папку `C:\Users\Negr\Проекты\Моня)\MAS_0.12.18_RU\game` (и в репозиторий `game\`).
2. **Гигиена байткода (.rpyc):** При модификации `.rpy` файлов в тестовой и релизной версиях устаревшие скомпилированные `.rpyc` файлы в соответствующих каталогах должны быть немедленно удалены, чтобы предотвратить запуск устаревшего байткода движком Ren'Py.
3. **Единый стандарт кодировки и синтаксиса:** Все вносимые в релиз файлы должны строго соответствовать стандартам Python 2.7.10 и UTF-8 (без BOM).

