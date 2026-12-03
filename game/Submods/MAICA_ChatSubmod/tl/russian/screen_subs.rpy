# -*- coding: utf-8 -*-
# Monika AI Agent - Russian Translation Layer for MAICA Submod (screen_subs.rpy)
# Compatible with Ren'Py 6.99 (Python 2.7.10)

translate russian strings:

    # -------------------------------------------------------------------------
    # Экран авторизации (screen maica_login / maica_login_input)
    # -------------------------------------------------------------------------

    old "Enter DCC account email"
    new "Введите Email аккаунта DCC"

    old "Enter DCC account email{#maica_login_prompt}"
    new "Введите Email аккаунта DCC"

    old "Enter DCC account username"
    new "Введите имя пользователя DCC"

    old "Enter DCC account username{#maica_login_prompt}"
    new "Введите имя пользователя DCC"

    old "> Use username instead"
    new "> Войти по имени пользователя"

    old "> Use email instead"
    new "> Войти по адресу Email"

    old "Enter password"
    new "Введите пароль"

    old "Enter password{#maica_login_prompt}"
    new "Введите пароль"

    old "Generate token online"
    new "Получить токен онлайн"

    old "Cancel"
    new "Отмена"

    old "※ By using MAICA Blessland, you agree to "
    new "※ Используя сервис MAICA, вы соглашаетесь с "

    old "{u}MAICA ToS{/u}"
    new "{u}Правилами использования MAICA{/u}"

    old "※ No DCC account yet? "
    new "※ Ещё нет учётной записи? "

    old "{u}Register now{/u}"
    new "{u}Зарегистрироваться{/u}"


    # -------------------------------------------------------------------------
    # Экран выбора узлов и серверов (screen maica_node_setting)
    # -------------------------------------------------------------------------

    old "Intro: "
    new "Описание: "

    old "Device not provided"
    new "Сервер не предоставил описание"

    old "Model: "
    new "Модель: "

    old "No model provided"
    new "Модель не указана"

    old "Use this server"
    new "Выбрать этот сервер"

    old "> Go to portal page"
    new "> Открыть панель управления"

    old " <Official>"
    new " <Официальный>"

    old "Refresh servers list"
    new "Обновить список серверов"

    old "Close{#maica_host_close}"
    new "Закрыть"

    old "Test current node avaliability"
    new "Проверить доступность узла"


    # -------------------------------------------------------------------------
    # Экран выбора целевого языка генерации (screen maica_select_language)
    # -------------------------------------------------------------------------

    old "Game language default"
    new "По умолчанию из настроек игры"

    old "zh | Chinese simplified"
    new "zh | Китайский (упрощённый)"

    old "en | English"
    new "en | Английский"

    old "auto | Auto"
    new "auto | Автоопределение"


    # -------------------------------------------------------------------------
    # Экран выбора пресетов (screen maica_select_preset)
    # -------------------------------------------------------------------------

    old "Behavior preset"
    new "Пресет поведения"

    old "Hyperparameter preset"
    new "Пресет гиперпараметров"


    # -------------------------------------------------------------------------
    # Экран заметок игрока MFocus (screen maica_addition_setting)
    # -------------------------------------------------------------------------

    old "Add item"
    new "Добавить заметку"

    old "Edit item"
    new "Редактировать"

    old "Delete item"
    new "Удалить"

    old "Delete"
    new "Удалить"

    old "Enter MFocus info"
    new "Введите информацию для MFocus"

    old "MAICA: Input saved"
    new "MAICA: Заметка сохранена"


    # -------------------------------------------------------------------------
    # Экран тем MSpire (screen maica_mspire_setting / category)
    # -------------------------------------------------------------------------

    old "Enter MSpire topic"
    new "Введите тему для обсуждения MSpire"

    old "Select one random from multiple related categories, then recursively search pages and subcategories. Relatively slow.\n"
    new "Случайный выбор из связанных категорий с рекурсивным поиском (медленно).\n"

    old "Select one random from multiple related pages. Relatively fast since no recursive search performed.\n"
    new "Случайный выбор из страниц без рекурсии (быстро).\n"

    old "Select related pages, categories and subcategories recursively. Relatively slow.\n"
    new "Рекурсивный поиск страниц и категорий (медленно).\n"

    old "Select the single most related category, then recursively search pages and subcategories. Relatively slow.\n"
    new "Выбор наиболее релевантной категории с рекурсией.\n"

    old "Select the single most related page, ignoring sample range. Relatively fast since no recursive search performed.\n"
    new "Выбор наиболее релевантной страницы (быстро).\n"


    # -------------------------------------------------------------------------
    # Экран расширенных параметров модели (screen maica_advance_setting)
    # -------------------------------------------------------------------------

    old "Advanced settings"
    new "Расширенные параметры LLM"

    old "Super params"
    new "Гиперпараметры"

    old "{size=-10}Caution: only checked params will take effect, others will remain server default"
    new "{size=-10}Внимание: применяются только отмеченные параметры, остальные берутся с сервера"

    old "{size=-10}You have not enabled advanced parameters, thus settings on this page will not take effect!"
    new "{size=-10}Пользовательские параметры выключены в настройках сабмода и не будут действовать!"

    old "Generation seed. Normally a minor and random factor"
    new "Семя генерации (Seed). Задаёт случайность ответа"

    old "The randomness tokens are chosen. Higher this value, larger the offset between model performance and generally best performance"
    new "Температура (Temperature). Чем выше, тем более креативны и непредсказуемы ответы"

    old "Token frequency penalty. Higher this value, less likely repeatedly appeared tokens continue appearing, usually resulting in shorter and more expanding generation"
    new "Штраф за частоту токенов (Frequency penalty). Предотвращает повторение одних и тех же слов"

    old "Token presence penalty. Higher this value, less likely appeared tokens appear again, usually resulting in more jumping generation"
    new "Штраф за присутствие токенов (Presence penalty). Стимулирует обсуждение новых тем"

    old "The limit of tokens model can generate one round. Normally don't affect performance, but stops generating on hitting the limit"
    new "Максимальное количество токенов в одном ответе"

    old "Token weight filter percentage. Seriously do not touch this"
    new "Фильтр весов токенов (Top-P). Не рекомендуется изменять без необходимости"

    old "Ask the model to treat toxic content tolerantly and positively.\n+ Surprisingly improves model behavior in most situations, even without toxic content\n- May cause unexpected issues, although none have been observed so far"
    new "Указание модели отвечать позитивно и толерантно на сложные темы.\n+ Улучшает дружелюбие Моники"

    old "Disable MFocus sequential toolchain to save time.\n+ Saves time for most toolcalls, lowers TTFT\n- Risk of missing information\n- Will neutralize mf_llm_concl"
    new "Отключение последовательной цепочки вызовов инструментов MFocus для ускорения ответа."

    old "Disable the MTrigger toolchain loop to save time.\n+ Saves time for most trigger calls\n- May miss calls"
    new "Отключение цикла инструментов MTrigger для снижения задержки."

    old "Provide history context for MTrigger, in range of 0-5 rounds.\n+ Improves MTrigger's understanding to serial conversation\n- Risk of breaking MTrigger reply pattern"
    new "Количество раундов контекста истории для модуля мимики MTrigger (0–5)."

    old "Provide extra context for analysis when MFocus intervenes. Range: 0-5.\n+ Improves MFocus's understanding of coherent conversations\n- Increases the risk of disrupting MFocus's response pattern"
    new "Дополнительный контекст для анализа инструментов MFocus (0–5)."

    old "Require MFocus to reorganize Internet search results.\n+ Higher information density and more stable behavior in most cases\n+ Force enabled if backend using responses SERP implementation\n- Slower generation when Internet search is involved\n- May mislead the core model's response style"
    new "Форматирование результатов поиска в интернете через MFocus перед передачей в диалог."

    old "For detailed explainations of these params, refer to "
    new "Подробное описание параметров доступно в "

    old "{u}MAICA official documents{/u}"
    new "{u}официальной документации MAICA{/u}"

    old "{u}OpenAI documents{/u}"
    new "{u}документации OpenAI{/u}"

    old "Discard changes"
    new "Отменить изменения"

    old "Reset defaults"
    new "Сбросить по умолчанию"

    old "MAICA: Advanced settings saved"
    new "MAICA: Расширенные параметры сохранены"

    old "MAICA: Advanced setting changes discarded"
    new "MAICA: Изменения расширенных параметров отменены"

    old "MAICA: Advanced settings reset"
    new "MAICA: Расширенные параметры сброшены"


    # -------------------------------------------------------------------------
    # Геолокация и часовой пояс (maica_location_input / maica_tz_setting)
    # -------------------------------------------------------------------------

    old "Please input your geolocation"
    new "Введите вашу геолокацию (город или координаты)"

    old "{size=-10}If your timezone is not listed here, decide by your local UTC timezone."
    new "{size=-10}Если вашего пояса нет в списке, выберите эквивалент по смещению UTC."

    old "Coordinates unavailable"
    new "Координаты недоступны"

    old "Language default"
    new "По умолчанию из языка"

    old "System default"
    new "Системный по умолчанию"


    # -------------------------------------------------------------------------
    # Экран писем MPostal и статистика
    # -------------------------------------------------------------------------

    old "MPostal status:"
    new "Статус MPostal:"

    old "Read [m_name]'s reply"
    new "Прочитать ответ [m_name]"

    old "Read [player]'s letter"
    new "Прочитать письмо [player]"

    old "Resend mail"
    new "Отправить повторно"

    old "Total conversation rounds: [store.maica.maica_instance.stat.get('message_count')]"
    new "Всего раундов общения: [store.maica.maica_instance.stat.get('message_count')]"

    old "Total chunks received: [store.maica.maica_instance.stat.get('received_token')]"
    new "Всего получено фрагментов: [store.maica.maica_instance.stat.get('received_token')]"

    old "Total MSpire rounds: [store.maica.maica_instance.stat.get('mspire_count')]"
    new "Всего раундов MSpire: [store.maica.maica_instance.stat.get('mspire_count')]"

    old "MPostal sent count: [store.maica.maica_instance.stat.get('mpostal_count')]"
    new "Отправлено писем MPostal: [store.maica.maica_instance.stat.get('mpostal_count')]"

    old "Overall chunks received: [store.maica.maica_instance.stat.get('received_token_by_session')]"
    new "Получено токенов в текущей сессии: [store.maica.maica_instance.stat.get('received_token_by_session')]"

    old "Analytics refresh"
    new "Обновить статистику"

    old "Reset session"
    new "Сбросить сессию"

    old "Reset statistics"
    new "Сбросить статистику"


    # -------------------------------------------------------------------------
    # Предупреждения о языке и качестве
    # -------------------------------------------------------------------------

    old "Input language warning"
    new "Предупреждение о языке ввода"

    old "Your input language seemingly differs from target language."
    new "Похоже, язык вашего ввода отличается от целевого языка генерации."

    old "Your current MAICA target language is '[current_lang]'. Please adjust your setting to chat in another language."
    new "Текущий целевой язык MAICA: '[current_lang]'. Вы можете изменить его в настройках сабмода."

    old "Language mismatch could impact performance or lead to unexpected issues, please avoid mismatched input or session context.\nIf you want to force proceed, please disable 'Input language detection' in settings."
    new "Несовпадение языка может ухудшить качество ответа. Если хотите отключить предупреждение, деактивируйте «Определение языка ввода» в настройках."

    old "Ignore{#maica_host_ignore}"
    new "Игнорировать"

    old "Generation quality warning"
    new "Предупреждение о качестве диалога"

    old "MAICA: Please reset session if quality decreases notably"
    new "MAICA: Если ответы становятся странными, рекомендуется сбросить сессию"

    old "Reality here is not stable. Resetting session may allow her to rethink a bit."
    new "Кажется, нить разговора запуталась. Сброс сессии поможет Монике собраться с мыслями."

    old "Confidence: {color=#ff6666}[prob:.0%]{/color}"
    new "Уверенность: {color=#ff6666}[prob:.0%]{/color}"

    old "Dismissing in [countdown] seconds..."
    new "Закрытие через [countdown] сек..."
