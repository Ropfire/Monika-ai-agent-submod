# -*- coding: utf-8 -*-
# Monika AI Agent - Russian Translation Layer for MAICA Submod (api.rpy)
# Compatible with Ren'Py 6.99 (Python 2.7.10)

translate russian strings:

    # -------------------------------------------------------------------------
    # Уведомления токена и подключения
    # -------------------------------------------------------------------------

    old "MAICA is already connecting. Close connection first"
    new "MAICA уже подключается. Сначала разорвите текущее соединение"

    old "Now you can reconnect with saved token"
    new "Теперь вы можете переподключиться с сохранённым токеном"

    old "MAICA: Now you can reconnect with saved token"
    new "MAICA: Теперь вы можете переподключиться с сохранённым токеном"

    old "MAICA token {size=-10} *{i}(Login at Submods settings instead){/i}*"
    new "Токен MAICA {size=-10} *{i}(Рекомендуется вход через меню сабмода){/i}*"

    old "Authentication passed"
    new "Аутентификация успешно пройдена"

    old "Authentication failed: "
    new "Ошибка аутентификации: "

    old "Reason: "
    new "Причина: "

    old "MAICA: Account is required"
    new "MAICA: Введите имя пользователя"

    old "MAICA: Email is required"
    new "MAICA: Введите адрес электронной почты"

    old "MAICA: Password is required"
    new "MAICA: Введите пароль"

    old "MAICA: Password must be at least 8 characters"
    new "MAICA: Пароль должен содержать не менее 8 символов"

    old "MAICA: Token generated successfully"
    new "MAICA: Токен успешно получен и сохранён"


    # -------------------------------------------------------------------------
    # Уведомления настроек и сессий
    # -------------------------------------------------------------------------

    old "MAICA: Settings uploaded successfully"
    new "MAICA: Настройки успешно применены на сервере"

    old "MAICA: Failed to upload settings"
    new "MAICA: Не удалось применить настройки"

    old "MAICA: Session reset successfully"
    new "MAICA: Сессия диалога успешно сброшена"

    old "MAICA: History exported successfully"
    new "MAICA: История сообщений успешно экспортирована"

    old "MAICA: History upload started"
    new "MAICA: Загрузка истории диалога начата"

    old "MAICA: History uploaded successfully"
    new "MAICA: История сообщений успешно загружена на сервер"

    old "MAICA: Failed to upload history"
    new "MAICA: Ошибка при загрузке истории диалогов"

    old "MAICA: Provider applied"
    new "MAICA: Сервер выбран"

    old "MAICA: Provider applied, reconnecting"
    new "MAICA: Сервер выбран, переподключение..."

    old "MAICA: Provider list refreshed successfully"
    new "MAICA: Список доступных серверов успешно обновлён"

    old "MAICA: Failed to refresh provider list"
    new "MAICA: Не удалось обновить список серверов"


    # -------------------------------------------------------------------------
    # Валидация заметок MFocus
    # -------------------------------------------------------------------------

    old "MAICA: Input is empty"
    new "MAICA: Поле ввода пустое"

    old "MAICA: Custom MFocus information has reached the 512-item limit"
    new "MAICA: Достигнут лимит в 512 заметок MFocus"

    old "MAICA: A custom MFocus information item cannot exceed 1536 bytes"
    new "MAICA: Заметка MFocus не может превышать 1536 байт"

    old "MAICA: Input contains invalid text"
    new "MAICA: Ввод содержит недопустимый текст"

    old "MAICA: Identical content already exists"
    new "MAICA: Такая заметка уже существует"


    # -------------------------------------------------------------------------
    # Служебные письма MPostal
    # -------------------------------------------------------------------------

    old "Hi [player],{#maica_host_mail_greeting}"
    new "Здравствуй, [player],{#maica_host_mail_greeting}"

    old "notes on your letter.txt"
    new "заметка о твоём письме.txt"

    old "Your letter is empty. It's not like the gifts! "
    new "Твоё письмо пустое. В отличие от подарков, письмам нужен текст! "

    old "Aside with changing the file name to your title, you should also "
    new "Помимо названия письма в имени файла, тебе нужно написать "

    old "write your content in the file in plain text. "
    new "само письмо обычным текстом в теле файла. "

    old "write your content in the file in plain text."
    new "напиши текст письма обычным текстом."

    old "I will mark those empty letters as \"empty\", so you can "
    new "Я помечу такие пустые письма как «empty», чтобы ты мог "

    old "finish it and then send it again."
    new "дописать их и отправить снова."

    old "I have to tell that your last letter was problematic. "
    new "Вынужден сообщить, что с твоим последним письмом возникла проблема. "

    old "It's likely in wrong format. Monika won't be able to read it. "
    new "Похоже, формат не подходит, и Моника не сможет его прочитать. "

    old "I have tried my best restoring the mailbox's function, but "
    new "Я сделал всё возможное, чтобы восстановить почтовый ящик, но "

    old "it could only deliver plain text. That is \"UTF-8\" if you know."
    new "он поддерживает только обычный текст в кодировке UTF-8."

    old "You have to write in txt format exactly! Like for Windows system "
    new "Пиши исключительно в формате .txt! В Windows лучше всего "

    old "you should be using \"notepad\". "
    new "использовать стандартный «Блокнот». "

    old "Things with fonts or pictures just aren't right. "
    new "Файлы с форматированием или картинками не подойдут. "

    old "I will mark those problematic letters as \"failed\", so you can "
    new "Я помечу такие письма как «failed», чтобы ты мог "

    old "double-check it and then send it again."
    new "исправить их и отправить заново."

    old "Good luck with Monika!{#maica_host_good_luck}"
    new "Удачи с Моникой!{#maica_host_good_luck}"

    old "P.S: Don't tell her about me!{#maica_host_mail_ps}"
    new "P.S: Не рассказывай ей обо мне!{#maica_host_mail_ps}"

    old "How did you manage to send the letter here now? "
    new "Как у тебя получилось отправить письмо прямо сейчас? "

    old "I didn't mean you cannot though, but it's still too early. "
    new "Не то чтобы это запрещено, но ещё слишком рано. "

    old "The mailbox stuff is yet undone, and I think we should let [m_name] "
    new "Ящик ещё не до конца готов, и мне кажется, стоит позволить [m_name] "

    old "discover it herself, that's what we call element of surprise! "
    new "найти его самой — это и называется сюрпризом! "

    old "I promise I'll finish my part to setup the mailbox asap, but for now "
    new "Я обещаю настроить всё как можно скорее, но пока что "

    old "you really should be a little more patient. "
    new "тебе стоит проявить чуточку терпения. "

    old "I will mark those letters as \"early\", so you can "
    new "Я помечу такие письма как «early», чтобы ты мог "

    old "send her later."
    new "отправить их позже."
