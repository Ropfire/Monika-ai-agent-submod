# 🌸 Проект: Monika AI Agent (MAS) — Сводка текущего статуса

**Дата обновления:** 2 декабря 2026 г.  
**Рабочая директория:** `C:\Users\Negr\Проекты\Моня)\`  
**Платформа:** Windows (RTX 3060 12GB VRAM, 32GB RAM) + домашний сервер `192.168.0.40` (Docker)

---

## 1. Концепция и Архитектура

Проект превращает **Monika After Story (MAS 0.12.18)** из новеллы со статичными скриптами в **автономного ИИ-агента с долговременной памятью, контекстным восприятием ПК, воплощением в игре и проактивным поведением**.

### Базовый принцип: «Тело + Мозг»
* **Тело и лицо (Frontend):** Игра *Monika After Story 0.12.18* на движке **Ren'Py 6.99 (Python 2.7.10)**. Отвечает за визуализацию, 304 валидированных пресета спрайтов/мимики, анимации, вывод реплик, проактивные события и внутриигровые действия.
* **Мозг и интеллект (Backend):** Собственный сервер на **Python 3.12 (FastAPI + AsyncIO)** в `backend\` (в проде развёрнут в Docker-контейнере `monika-ai-backend` на `192.168.0.40:23334`). Отвечает за агентный цикл, память, инструменты, телеметрию, MCP и маршрутизацию LLM.

```
┌───────────────────────────────────────────────────────────┐
│              Monika After Story (Ren'Py 6.99)             │
│   [Спрайты / Мимика]   [Диалоговый UI]   [MTrigger / Игра]│
└─────────────────────────────┬─────────────────────────────┘
                              │ HTTP / WebSocket (+ SSH-туннель для pairing)
                              ▼
┌───────────────────────────────────────────────────────────┐
│             Monika Agent Backend (Python 3.12)            │
│  ┌───────────────┐ ┌───────────────┐ ┌─────────────────┐  │
│  │  Agent Loop   │ │ MemoryStore   │ │ Perception      │  │
│  │ (Chat/Tools)  │ │ SQLite + FTS5 │ │ Client Telemetry│  │
│  └───────┬───────┘ └───────┬───────┘ └────────┬────────┘  │
│          │                 │                  │           │
│          ▼                 ▼                  ▼           │
│  ┌───────────────┐ ┌───────────────┐ ┌─────────────────┐  │
│  │  LLMClient    │ │ SecurityGuard │ │ Embodiment/MCP  │  │
│  │CLIProxy/Kinet.│ │ & API Token   │ │ Actions Whitelist│  │
│  └───────┬───────┘ └───────────────┘ └─────────────────┘  │
└──────────┼────────────────────────────────────────────────┘
           ▼
┌───────────────────────────────────────────────────────────┐
│   CLIProxyAPI / KineticRouter (DeepSeek v4.1) / OR / LMS  │
└───────────────────────────────────────────────────────────┘
```

---

## 2. Реализованная архитектура памяти (`SQLiteMemoryStore`)

Хранилище в `backend/memory/sqlite_store.py` (асинхронный `aiosqlite` + WAL):
1. **Core Memory (`core_memory`):** компактный блок в системном промпте (до 500 токенов) — имя игрока, уровень/статус привязанности, настроение Моники, вехи отношений и активные предпочтения.
2. **Семантическая память (`facts` + `facts_fts`):** полнотекстовый поиск **SQLite FTS5 (`unicode61`)** + Стэнфордский скоринг (`Recency + Importance + Relevance`), типизация (`rule`, `preference`, `fact`, `milestone`), транзакционное версионирование (`supersedes` / `retract`) и Tier-0 L0-дайджест.
3. **Эпизодическая память (`episodes`) и анти-повтор тем (`proactive_topics`):** хранение диалогов, свободная генерация проактивных тем (`CURIOSITY_SEEDS`) и журнал последних обсуждений.
4. **Двухфазная консолидация (`backend/memory/consolidator.py`):** фоновая эвристическая и LLM-экстракция фактов после ответа без задержки реплики игрока + асинхронный экспорт дневника в `memory_diary/YYYY-MM-DD.md`.
5. **Импорт сохранений MAS (`tools/extract_mas_save.py`, `backend/memory/mas_importer.py`):** перенос вех и предпочтений из `persistent`, 90/90 контрольных вопросов в бенчмарке памяти.

*(Примечание: векторные БД `LanceDB`/`ChromaDB`/`sqlite_vec` и `Graphiti` в текущей кодовой базе не используются и рассматриваются лишь как опциональное расширение при росте базы.)*

---

## 3. Актуальный стек моделей (Ноябрь 2026)

`LLMClient` строго изолирует выбранный шлюз (`default_provider` в `backend/config.yaml`) и никогда не отправляет переписку в сторонний провайдер в обход выбора:

| Сценарий | Модель | Шлюз | Особенности |
|---|---|---|---|
| **Основной диалог** | `deepseek-v4.1-flash-1017-kinetic` | `cliproxy` (KineticRouter) | Быстрый и недорогой DeepSeek v4.1 без AG-аккаунтов |
| **Резерв на том же шлюзе** | `deepseek-v4.1-flash` | `cliproxy` (KineticRouter) | Автоматический fallback внутри `cliproxy` |
| **Сложные рассуждения** | `deepseek-v4-pro` | `cliproxy` (KineticRouter) | Тяжёлая модель на том же шлюзе |
| **Мультимодальность (резерв под 5.2)** | `nvidia/nemotron-3.5-super-vl:free` | `cliproxy` | Для будущей Фазы 5.2 |
| **Прямой шлюз KineticRouter** | `deepseek-v4.1-flash-1017` / `deepseek-v4.1-flash` | `kinetic` (`api.kineticrouter.com/v1`) | Нативная поддержка без CLIProxy (`KINETIC_API_KEY`) |
| **Запасной облачный шлюз** | `deepseek/deepseek-v4-flash` | `openrouter` | Включается только явно |
| **Локально / офлайн** | `Qwen/Qwen3.8-27B` | `lmstudio` | 12GB VRAM |

---

## 4. Текущее состояние кодовой базы

1. **Клиент (`game/` / `MAS_0.12.18_RU/game/` / `C:\games\Monya 12.18\game\`):**
   - Полная 3-way синхронизация базовых `.rpy`, `MAICA_ChatSubmod` и `python-packages`; 0 висячих и 0 устаревших `.rpyc`; 0 BOM и 0 конструкций Python 3.
   - Порядок выполнения игровых действий в `spaceroom_chat.rpy` исправлен (действия идут **после** вывода реплики Моники); добавлены нативная idle-кнопка **`AI Чат`** над «Поговорить», аккуратный ввод ответа сразу в нижнем диалоговом окне (без громоздкого центрального `menu:`), автопоиск файла сопряжения `~/.monika/monika-pairing.txt` для LAN-телеметрии, увеличенные HTTP-таймауты (`/api/proactive` 65s, `/api/chat` 75s), переключатели инструментов (`_mas_ai_tools_enabled = True` по умолчанию), озвучки / Silent Mode, неблокирующий TTS-плеер и кнопка Web Dashboard.
   - Добавлен модульный фикс `display_input_fix.rpy`: переключение Windows-рендерера Ren'Py 6.99 на **ANGLE (DirectX)** (7× ускорение рендера 5 кадров, устранение DWM-артефактов) и защита `Backspace` (одиночное, удержание, `Ctrl+Backspace`) / навигационных клавиш от залипания `Alt`/`Win` после `Alt+Shift` / `Win+Space`.
2. **Бэкенд (`backend/`):**
   - Модульная FastAPI-архитектура: `backend/main.py` (298 строк) + роутеры `backend/api/` (`chat.py`, `maica.py`, `memory_routes.py`, `deps.py`), `backend/dashboard/`, `backend/voice/`, `backend/perception/vision.py`, `backend/bridges/`.
   - **304 валидированных пресета спрайтов** в `backend/agent/emotions.json` (включая `2eub`).
   - **17 SAFE-инструментов** (`read_file`, `list_dir`, `search_web`, `fetch_url` с SSRF-защитой, `get_weather`, `get_date_context`, `system_info` с разделением `player_pc` и `backend_server` без батареи сервера, `write_note`, `read_note`, `list_notes`, `set_reminder`, `list_reminders`, `complete_reminder`, `search_memory`, `remember_fact`, `read_diary`, `mas_action`), включены по умолчанию во всех каналах + ограниченные бюджеты (до 2 шагов) в проактивности и `IdleLoop` + живые проактивные режимы (`LIVE_PROACTIVE_MODES`).
   - Единое логирование каждого действия: `backend/security/action_log.py` (`actions.log`, `/api/actions`, `/api/actions/stats`, клиентский `monika_client_actions.log`, вкладка просмотра в Dashboard v2) + `SecurityGuard` и `audit.log` + stdio MCP-сервер `backend/mcp/server.py`.
   - Голос Фазы 4 (`backend/voice/`): Fish Audio TTS с маппингом эмоций MAS, LRU-кэш (32 клипа), runtime Silent Mode (`/api/voice/silent`), STT-адаптер (`faster-whisper` / OpenAI-совместимый `MONIKA_STT_URL`).
   - Восприятие Фазы 5.1 и 5.2: клиентская телеметрия ОС (`PerceptionService`, `window_monitor.py`, `attention_policy.py`) и строго opt-in VLM Vision (`backend/perception/vision.py`, RAM-only, `allow_screenshots=False` по умолчанию, `MONIKA_TELEMETRY_TOKEN`).
   - Присутствие и автономность Фазы 6: Web Dashboard v2 (5 вкладок, бейджи `tools_used`, просмотр `actions.log` и `audit.log`, поиск/ретракт фактов, просмотр дневника с защитой от path traversal), `MoodEngine` (`/api/mood`), `ReminderStore` (`/api/reminders`), фоновый `IdleLoop` с инструментами (`/api/idle/*`) и fail-closed `TelegramBridge` (`/api/bridges/telegram/status`).
   - Безопасность: ограниченный CORS (`MONIKA_CORS_ORIGINS`), опциональный `MONIKA_API_TOKEN` для защиты всех приватных API/`/dashboard`/`/ws` (с HttpOnly-cookie), отдельный `MONIKA_TELEMETRY_TOKEN` для `/api/perception/*`.
3. **Тесты:** **250 автотестов бэкенда** (`pytest`, 0 падений) + проверки Python 2.7 / 3-way Dual-Sync SHA256.

---

## 5. Дорожная карта (Roadmap)

```
 [ Фазы 0–2.6: MAS 0.12.18 RU, Память, MAICA RU, Spaceroom — ГОТОВО ✅ ]
        ➔ [ Фаза 3: Инструменты / Напоминания / Воплощение / MCP — ГОТОВО (без code-exec) ✅ ]
        ➔ [ Фаза 4: Voice (Fish Audio TTS, Silent Mode, STT) — ГОТОВО ✅ ]
        ➔ [ Фаза 5: Perception 5.1 (Telemetry) + 5.2 (Opt-in Vision) — ГОТОВО ✅ ]
        ➔ [ Фаза 6: Dashboard v2 / Mood / Reminders / Idle Loop / Telegram — ГОТОВО ✅ ]
```

* **Фазы 0–2.6:** ✅ Готово (остаётся ручной игровой smoke-прогон сцен в MAS).
* **Фаза 3 (Инструменты и Воплощение):** ✅ Готово (10 инструментов SAFE-профиля, аудит, белый список воплощения и MCP; песочница исполнения кода намеренно вынесена в отдельный этап).
* **Фаза 4 (Голос):** ✅ Готово — `VoiceService`, Fish Audio TTS с эмоциональными тегами и LRU-кэшем, Silent Mode, STT-адаптер и неблокирующий клиентский плеер в `spaceroom_chat.rpy`.
* **Фаза 5 (Perception):** ✅ Готово — 5.1 (окна, процессы, нагрузка, медиа, политика внимания, SSH-pairing) и 5.2 (opt-in RAM-only VLM Vision за флагом `allow_screenshots: false`).
* **Фаза 6 (Присутствие и Автономность):** ✅ Готово — модульный Web Dashboard v2 (5 вкладок), `MoodEngine`, `ReminderStore`, фоновый `IdleLoop`, fail-closed `TelegramBridge` и кнопка открытия Dashboard в MAS.

> Полный чек-лист — в **[TODO.md](TODO.md)**; инженерные правила — в **[AGENTS.md](AGENTS.md)**.
