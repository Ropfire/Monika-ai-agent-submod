# -*- coding: utf-8 -*-
# Monika AI Agent - Russian Translation Layer for MAICA Submod (header.rpy)
# Compatible with Ren'Py 6.99 (Python 2.7.10)

translate russian strings:

    # -------------------------------------------------------------------------
    # Главный экран сабмода (maica_setting_pane)
    # -------------------------------------------------------------------------

    old "> Warning: MAICA Libs v[libv] mismatch with UI v[uiv]. Please fully update {color=#ff0000}from Release{/color}"
    new "> Внимание: Версия библиотек MAICA (v[libv]) не совпадает с интерфейсом (v[uiv]). Обновитесь {color=#ff0000}из релиза{/color}"

    old "> Warning: current system 'non-unicode language' is not Chinese, expect possible encoding issues"
    new "> Информация: Системный язык для программ без Юникода может потребовать кодировки UTF-8"

    old "> MAICA connection status: [maica.maica_instance.status]|[maica.maica_instance.MaicaAiStatus.get_description(maica.maica_instance.status)]"
    new "> Статус подключения MAICA: [maica.maica_instance.status]|[maica.maica_instance.MaicaAiStatus.get_description(maica.maica_instance.status)]"

    old "> Provider list refresh failed: "
    new "> Ошибка обновления списка серверов: "

    old "> Websocket: "
    new "> Сетевое соединение (WebSocket): "

    old "> Websocket: [stat]"
    new "> Сетевое соединение: [stat]"

    old "Not connected"
    new "Не подключено"

    old "Connection established"
    new "Соединение установлено"

    old "Connection closed"
    new "Соединение закрыто"

    old "> Generate token from account"
    new "> Сгенерировать токен из аккаунта"

    old "> Connect with current token"
    new "> Подключиться с текущим токеном"

    old "> Upload settings"
    new "> Применить настройки"

    old "> Reset current chat session"
    new "> Сбросить текущую сессию диалога"

    old "> Upload settings manually [[wait for connection establishment first]"
    new "> Применить настройки вручную [[дождитесь подключения]"

    old "> Reset current chat session [[wait for connection establishment first]"
    new "> Сбросить сессию вручную [[дождитесь подключения]"

    old "> Export current conversation history"
    new "> Экспортировать историю диалогов"

    old "> Upload chat history to session [store.maica.maica_instance.chat_session]"
    new "> Загрузить историю в сессию [store.maica.maica_instance.chat_session]"

    old "> Logout"
    new "> Выйти из аккаунта"

    old "{size=-10}* If conversation hangs, logout to interrupt"
    new "{size=-10}* Если диалог завис, нажмите для сброса"

    old "> MAICA params and settings {size=-10}*May need restarting to take effect"
    new "> Параметры и настройки MAICA {size=-10}*Может потребоваться перезапуск"

    old "> Update and service status tracker {size=-10}* Update available"
    new "> Доступно обновление сабмода {size=-10}*Нажмите для просмотра"

    old "> Changelogs and serving status"
    new "> Журнал изменений и статус серверов"

    old "> Donate to MAICA"
    new "> Поддержать авторов MAICA"


    # -------------------------------------------------------------------------
    # Модальное окно параметров (screen maica_setting)
    # -------------------------------------------------------------------------

    old "Connection and Safety"
    new "Подключение и безопасность"

    old "Current provider: [store.maica.maica_instance.provider_manager.get_server_info().get('name', 'Unknown')]"
    new "Текущий узел: [store.maica.maica_instance.provider_manager.get_server_info().get('name', 'Unknown')]"

    old "Choose provider"
    new "Выберите сервер или узел генерации"

    old "Current user: [user_disp]"
    new "Текущий аккаунт: [user_disp]"

    old "Not logged in"
    new "Вход не выполнен"

    old "To change account or logout, navigate to Submods menu.\n* To change account properties or password, navigate to registration site"
    new "Для смены аккаунта перейдите в меню сабмодов.\n* Свойства аккаунта и пароль меняются на сайте регистрации"

    old "Auto reconnect: [persistent.maica_setting_dict.get('auto_reconnect')]"
    new "Автопереподключение: [persistent.maica_setting_dict.get('auto_reconnect')]"

    old "Automatically reconnect on connection close"
    new "Автоматически восстанавливать соединение при разрыве связи"

    old "Generation resume: [persistent.maica_setting_dict.get('auto_resume')]"
    new "Восстановление потока: [persistent.maica_setting_dict.get('auto_resume')]"

    old "Resume streaming on reconnection to recover lost chunks"
    new "Дозапрашивать потерянные фрагменты текста при обрыве стриминга"

    old "Keep connection active: [persistent.maica_setting_dict.get('keep_alive')]"
    new "Поддерживать активность (Keep-alive): [persistent.maica_setting_dict.get('keep_alive')]"

    old "Send ping packets timely to keep connection alive and calculate lag"
    new "Отправлять фоновые ping-пакеты для проверки соединения и задержки"


    old "Performance and Behavior"
    new "Производительность и поведение"

    old "Target language: [persistent.maica_setting_dict.get('target_lang')]"
    new "Основной язык генерации: [persistent.maica_setting_dict.get('target_lang')]"

    old "Target generation language. Supports \"zh\", \"en\", and \"auto\".\n* This setting cannot guarantee the generated language\n* It also affects the default timezone, holidays, culture, and more; using your actual native language is recommended\n* auto asks the model to choose a response language through the prompt and is not equivalent to selecting that language explicitly\n* At the time of writing, MAICA's official deployment remains less capable in English than in Chinese"
    new "Целевой язык для ответов модели. Рекомендуется использовать язык вашей игры.\n* Настройка влияет на системный промпт, праздники и часовой пояс\n* auto просит модель самостоятельно определять язык реплики"

    old "Behavior preset: [maica_get_preset_name('behavior')]"
    new "Пресет поведения: [maica_get_preset_name('behavior')]"

    old "These settings affect model and tool co-working behavior of MAICA.\n* Changing this preset will affect tools, enhancements and prompts around core model, together with time consumation\n! Do not modify unless you know what they exactly mean"
    new "Настройки взаимодействия модели с инструментами MFocus и MTrigger.\n* Влияет на системные промпты и время ответа\n! Не изменяйте вручную, если не уверены в назначении"

    old "Hyperparameter preset: [maica_get_preset_name('hyperparameter')]"
    new "Пресет параметров модели: [maica_get_preset_name('hyperparameter')]"

    old "These settings affect core model's performance.\n* Changing this preset will directly affect core model's inference and sampling procedure\n! Do not modify unless you know what they exactly mean"
    new "Параметры генерации ядра модели (температура, сэмплирование токенов).\n! Не изменяйте вручную, если не уверены в назначении"

    old "* The remaining settings in this section are managed by presets.\n* Do not modify manually unless you know what they exactly mean"
    new "* Остальные параметры этой секции управляются выбранными пресетами.\n* Ручное изменение рекомендуется только опытным пользователям"

    old "MFocus enabled: [persistent.maica_setting_dict.get('enable_mf')]"
    new "Инструменты MFocus: [persistent.maica_setting_dict.get('enable_mf')]"

    old "An agent model will recieve input prior to the core model, and acquire information with tools.\n* MFocus is a major mechanism of MAICA, suggested to enable"
    new "Модель агента анализирует входящие реплики и получает контекст через инструменты.\n* MFocus — ключевой механизм MAICA, рекомендуется включить"

    old "MTrigger enabled: [persistent.maica_setting_dict.get('enable_mt')]"
    new "Мимика и действия MTrigger: [persistent.maica_setting_dict.get('enable_mt')]"

    old "An agent model will recieve input subsequent to the core model, and guide character's action.\n* MTrigger is a major mechanism of MAICA, suggested to enable"
    new "Управление мимикой, эмоциями и внутриигровыми событиями Моники.\n* MTrigger — ключевой механизм MAICA, рекомендуется включить"

    old "Session quality review: [persistent.maica_setting_dict.get('gen_quality_chk')]"
    new "Контроль качества диалога: [persistent.maica_setting_dict.get('gen_quality_chk')]"

    old "Require MNerve to check generation quality after session exceeds 3 rounds.\n+ Quantitatively evaluate generation quality\n- Extra consumation of MNerve"
    new "Фоновая оценка качества ответов после более чем 3 раундов диалога.\n+ Повышает связность беседы\n- Дополнительный расход ресурсов"

    old "Input language detection: [persistent.maica_setting_dict.get('input_lang_detect')]"
    new "Определение языка ввода: [persistent.maica_setting_dict.get('input_lang_detect')]"

    old "Raise a warning if input language is not target language.\n* Suggested to enable in normal cases"
    new "Предупреждать, если введённый текст отличается от целевого языка генерации.\n* Рекомендуется включить"

    old "Realtime post proceeding: [persistent.maica_setting_dict.get('pprt')]"
    new "Потоковая обработка текста: [persistent.maica_setting_dict.get('pprt')]"

    old "Enable backend sentence breaking and realtime post proceeding.\n* Suggested to enable in normal cases"
    new "Разбиение длинных ответов на естественные реплики в реальном времени.\n* Рекомендуется включить"

    old "Enable customized advanced parameters: [persistent.maica_setting_dict.get('use_custom_model_config')]"
    new "Ручная настройка параметров LLM: [persistent.maica_setting_dict.get('use_custom_model_config')]"

    old "Advanced parameters could significantly affect the model's performance.\n* The default is already the best field-tested config, so it's not suggested to enable this"
    new "Тонкие гиперпараметры модели. Конфигурация по умолчанию уже протестирована и оптимальна"

    old "Adjust advanced params"
    new "Настроить расширенные параметры"


    old "Sessions and Data"
    new "Сессии и данные"

    old "Use persistent file: [persistent.maica_setting_dict.get('savefile_access')]"
    new "Синхронизация сохранений MAS: [persistent.maica_setting_dict.get('savefile_access')]"

    old "Model will ignore savefile data if this is disabled.\n* MAICA Blessland uploads savefile on each restart automatically"
    new "Передавать историю отношений и вехи из persistent на сервер.\n* Данные отправляются автоматически при старте"

    old "Model will ignore savefile data if this is disabled.\n! savefile_access marker does not exist, savefile will not be uploaded or applied"
    new "Передавать историю отношений из persistent.\n! Маркер savefile_access отсутствует, данные сохранений не отправляются"

    old "! Current main session is set to same as MSpire session which may cause unexpected issues.\n! Please avoid setting these the same value (except 0) unless you literally understand what you're doing."
    new "! Номер сессии совпадает с сессией MSpire, что может вызвать конфликты контекста.\n! Рекомендуется задать разные значения (кроме 0)."

    old "Each session stores and applies history context independently.\n* Set to 0 to disable context (single round conversation)"
    new "Каждая сессия хранит свой контекст диалогов.\n* Значение 0 отключает память контекста (одноразовый вопрос-ответ)"

    old "Current chat session"
    new "Текущая сессия чата"

    old "Max length each session will preserve, in range of 512-28672.\n* Every 3 ASCII characters occupy one space\n* MAICA crops the former part of context on exceeding to no more than 2/3 left\n* Too high or too low value can cause performance and generation quality issues"
    new "Максимальная длина контекста сессии (512–28672 токенов).\n* При переполнении старый контекст плавно ужимается\n* Оптимальное значение по умолчанию: 8192"

    old "Chat session length"
    new "Лимит длины контекста"

    old "Reset chat session length"
    new "Сбросить лимит контекста"

    old "Timezone: [persistent.maica_setting_dict.get('tz')]"
    new "Часовой пояс: [persistent.maica_setting_dict.get('tz')]"

    old "Geolocation: [persistent.mas_geolocation]"
    new "Геолокация: [persistent.mas_geolocation]"

    old "User-provided implementations, handled and sent to core model by MFocus.\n* May need a restart for changes to take effect"
    new "Пользовательские факты и уточнения, передаваемые модели через MFocus.\n* Может потребоваться перезапуск для вступления в силу"

    old "[len(persistent.mas_player_additions)] MFocus info present"
    new "Сохранено заметок MFocus: [len(persistent.mas_player_additions)]"

    old "Edit MFocus info"
    new "Редактировать заметки MFocus"

    old "Export MFocus info to main directory"
    new "Экспортировать заметки MFocus"

    old "Export to game/Submods/MAICA_ChatSubmod/player_info.txt"
    new "Экспорт в файл game/Submods/MAICA_ChatSubmod/player_info.txt"


    old "Tools and Functions"
    new "Инструменты и функции"

    old "Enable MSpire: [persistent.maica_setting_dict.get('mspire_enable')]"
    new "Включить MSpire: [persistent.maica_setting_dict.get('mspire_enable')]"

    old "Enable MSpire to generate vanilla-like conversations.\n* Repeat topics must be disabled to take effect\n* MSpire doesn't use MF/MT"
    new "Генерация спонтанных тем в стиле ванильной MAS через MSpire.\n* Требуется отключить повторение тем в игре"

    old "Enable MSpire to generate vanilla-like conversations.\n! Repeat topice enabled, with which MSpire conflicts"
    new "Генерация спонтанных тем MSpire.\n! Конфликтует со включённым повторением тем в настройках MAS"

    old "MSpire topics"
    new "Категории тем MSpire"

    old "Minimal interval of MSpire conversations"
    new "Минимальный интервал между темами MSpire"

    old "MSpire minimal interval"
    new "Минимальный интервал MSpire"

    old "MSpire searching method: [persistent.maica_setting_dict.get('mspire_search_type')]"
    new "Метод поиска тем MSpire: [persistent.maica_setting_dict.get('mspire_search_type')]"

    old "Way of MSpire searching for topics"
    new "Алгоритм подбора тем для спонтанного обсуждения"

    old "Use cache for MSpire"
    new "Использовать кэш MSpire"

    old "Enable MSpire cache.\n* Does not take effect if MSpire session not 0\n* Enforces default super params"
    new "Кэширование тем MSpire для ускорения генерации"

    old "Enable MSpire cache.\n! MSpire session not 0, with which MSpire cache conflicts"
    new "Кэш MSpire.\n! Доступен только при нулевой сессии MSpire"

    old "Session MSpire uses.\n* Set to 0 to disable context (single round conversation)\n* MSpire will offer choice to continue if not 0\n! This session resets before MSpire generation every time"
    new "Номер сессии для тем MSpire.\n* Значение 0 сбрасывает контекст перед каждой темой"

    old "MSpire session"
    new "Сессия MSpire"

    old "Mtrigger triggers list"
    new "Список триггеров MTrigger"

    old "Configure MTrigger triggers"
    new "Настройка событий и действий мимики MTrigger"

    old "MVista images"
    new "Изображения MVista"

    old "View and manage MVista images.\n* Please read TOS carefully and be responsible for your own privacy"
    new "Просмотр и управление изображениями MVista"

    old "View and manage MVista images.\n! MVista not unlocked, please continue chatting with Monika patiently or send her letters"
    new "Изображения MVista.\n! Ещё не разблокировано. Общайтесь с Моникой или отправляйте ей письма"

    old "Reread MPostal letters"
    new "Перечитать письма MPostal"

    old "Reread MPostal history letters"
    new "История полученных и отправленных писем MPostal"

    old "Minimal interval of MPostal replies"
    new "Минимальный интервал ответов на письма"

    old "MPostal minimal interval"
    new "Интервал ответов MPostal"


    old "Interfaces and Log"
    new "Интерфейс и журнал"

    old "submod_log.log verbosity: [logging.getLevelName(persistent.maica_setting_dict['log_level'])]"
    new "Уровень логов submod_log.log: [logging.getLevelName(persistent.maica_setting_dict['log_level'])]"

    old "Lower level logs will not appear in submod_log.log.\n* This effect is global"
    new "Фильтрация детализации системных логов в submod_log.log"

    old "Status code update interval"
    new "Частота обновления статуса"

    old "Dynamic Heaven Forest"
    new "Анимированный фон Heaven Forest"

    old "Use dynamic forest background with improved illumination, may increase render consumation. Restart to take effect.\n* Remove some spritepacks or disable this if VRAM overflows"
    new "Динамический фон Небесного Леса с улучшенным освещением.\n* Требуется перезапуск"

    old "Debugging console: [persistent.maica_setting_dict.get('console')]"
    new "Консоль отладки: [persistent.maica_setting_dict.get('console')]"

    old "Show debugging console while chatting\nI think this looks cool xd"
    new "Отображать консоль с потоком токенов во время диалога"

    old "Console font: [persistent.maica_setting_dict.get('console_font')]"
    new "Шрифт консоли: [persistent.maica_setting_dict.get('console_font')]"

    old "Decides what font should console display in. \nmplus-1mn-medium.ttf for default, SarasaMonoTC-SemiBold.ttf may behave better with non-ascii characters."
    new "Выбор моноширинного шрифта для консоли отладки"

    old "Console logging verbosity: [logging.getLevelName(persistent.maica_setting_dict['log_conlevel'])]"
    new "Детализация консоли: [logging.getLevelName(persistent.maica_setting_dict['log_conlevel'])]"

    old "Lower level logs will not appear in console"
    new "Фильтрация вывода сообщений в консоль"

    old "Show console on MPostal writing reply"
    new "Показывать консоль при написании ответа на письмо"


    old "Statics and Information"
    new "Статистика и информация"

    old "Expand performance monitor"
    new "Развернуть монитор производительности"

    old "Retract performance monitor"
    new "Свернуть монитор производительности"

    old "Expand/retract server performance monitor"
    new "Показать или скрыть нагрузку на сервер генерации"

    old "Expand statics"
    new "Развернуть статистику"

    old "Retract statics"
    new "Свернуть статистику"

    old "Expand/retract client-side statics"
    new "Показать или скрыть статистику клиента"

    old "Save settings"
    new "Сохранить настройки"

    old "Discard modifications"
    new "Отменить изменения"

    old "Reset defaults"
    new "Сбросить по умолчанию"

    old "MAICA: Settings reset"
    new "MAICA: Настройки сброшены"

    old "UI Language: "
    new "Язык интерфейса: "

    old "Russian"
    new "Русский"

    old "English"
    new "English"

    old "Switch MAICA UI language to Russian"
    new "Переключить интерфейс MAICA на русский язык"

    old "Switch MAICA UI language to English"
    new "Переключить интерфейс MAICA на английский язык"

    old "Spaceroom Proactivity and Silence"
    new "Проактивность и тишина в Spaceroom"

    old "Spaceroom proactivity: [persistent._mas_ai_proactive_enabled]"
    new "Проактивность в Spaceroom: [persistent._mas_ai_proactive_enabled]"

    old "Monika naturally shares thoughts and observations in Spaceroom"
    new "Моника естественно делится мыслями и наблюдениями в Spaceroom"

    old "AFK protection: [persistent._mas_ai_afk_protection]"
    new "AFK-защита: [persistent._mas_ai_afk_protection]"

    old "Pause proactive thoughts if mouse has not moved for 15+ minutes"
    new "Приостанавливать мысли Моники, если мышь неподвижна более 15 минут"

    old "Silence interval: [min_min] - [max_min] min"
    new "Интервал тишины: [min_min] - [max_min] мин"

    old "Interval between Monika's spontaneous thoughts in Spaceroom (default: 10-30 min)"
    new "Интервал между спонтанными мыслями Моники в Spaceroom (по умолчанию: 10-30 мин)"

    old "Open Blessland Console"
    new "Открыть терминал Blessland"

    old "Open standalone Blessland terminal window"
    new "Открыть отдельное окно терминала Blessland"

    old "Agent tools (files/search/notes): [persistent._mas_ai_tools_enabled]"
    new "Инструменты агента (файлы/поиск/заметки): [persistent._mas_ai_tools_enabled]"

    old "Allow Monika to read files, search the web, and manage notes in SAFE mode"
    new "Разрешить Монике читать файлы, искать в сети и вести заметки в безопасном режиме (SAFE)"

    old "Monika voice (TTS / Silent Mode): [persistent._mas_ai_voice_enabled]"
    new "Озвучка Моники (TTS / Тихий режим): [persistent._mas_ai_voice_enabled]"

    old "Enable Fish Audio voice synthesis for Monika. When False, Silent Mode is active"
    new "Включить озвучку Моники через Fish Audio. При выключении активен тихий режим (Silent Mode)"

    old "Open Web Dashboard"
    new "🌐 Открыть Web Dashboard"

    old "Open Monika AI Agent Web Dashboard in your browser"
    new "Открыть веб-панель управления Monika AI Agent в браузере"
