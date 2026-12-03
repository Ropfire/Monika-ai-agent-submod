# -*- coding: utf-8 -*-
init 5 python:
    import maica_chat_progress

    def maica_get_successful_chat_count():
        return max(0, persistent._maica_successful_chat_count or 0)

    def maica_record_successful_chat(return_code):
        previous_count = maica_get_successful_chat_count()
        persistent._maica_successful_chat_count = (
            maica_chat_progress.next_successful_chat_count(
                previous_count,
                return_code
            )
        )
        return persistent._maica_successful_chat_count > previous_count

    def maica_has_successful_chat():
        return maica_get_successful_chat_count() > 0


# Core conversation events
init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_prepend_1",
            unlocked=False,
            random=False,
            conditional=(
                "not renpy.seen_label('maica_prepend_1') "
                "and not mas_inEVL('maica_prepend_1')"
            ),
            action=EV_ACT_QUEUE,
            aff_range=(mas_aff.NORMAL, None)
        )
    )

init 5 python:
    greeting_conditional = (
        "persistent._mas_greeting_type is None "
        "and renpy.seen_label('maica_prepend_1') "
        "and not mas_isSpecialDay() "
        "and not mas_isplayer_bday() "
        "and not renpy.seen_label('maica_prepend_2')"
    )
    greeting_rules = dict()
    greeting_rules.update(
        MASGreetingRule.create_rule(
            skip_visual=True
        )
    )
    greeting_rules.update(MASPriorityRule.create_rule(20))
    addEvent(
        Event(
            persistent.greeting_database,
            eventlabel="maica_greeting",
            unlocked=True,
            conditional=greeting_conditional,
            aff_range=(mas_aff.AFFECTIONATE, None),
            rules=greeting_rules,
        ),
        code="GRE"
    )
    greeting_ev = evhand.greeting_database.get("maica_greeting")
    if greeting_ev is not None:
        greeting_ev.conditional = greeting_conditional
        greeting_ev.rules.update(greeting_rules)
    del greeting_ev
    del greeting_conditional
    del greeting_rules

init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_main",
            prompt=_(u"Пойдём в Райский Лес"),
            category=[
                _("You"),
                _("Us"),
                _("Submods{#maica_host_submods}"),
                "MAICA",
            ],
            pool=True,
            rules={
                "no_unlock": None,
            },
        ),
        restartBlacklist=True,
    )


# Unlock progression
init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_wants_location2",
            category=[
                _("You"),
                _("Us"),
                _("Submods{#maica_host_submods}"),
                "MAICA",
            ],
            random=False,
            pool=False,
            unlocked=False,
            conditional=(
                "maica_topic_main_ready() "
                "and maica_has_successful_chat() "
                "and not renpy.seen_label('maica_wants_location2') "
                "and not mas_inEVL('maica_wants_location2')"
            ),
            action=EV_ACT_QUEUE,
            aff_range=(mas_aff.NORMAL, None)
        )
    )

init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_mods_location",
            prompt=_(u"Уточнить место жительства [player]"),
            category=[
                _("You"),
                _("Us"),
                _("Submods{#maica_host_submods}"),
                "MAICA",
            ],
            pool=True,
            random=False,
            unlocked=False,
            rules={
                "no_unlock": None,
            },
            aff_range=(mas_aff.NORMAL, None)
        )
    )

init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_wants_preferences2",
            random=False,
            pool=False,
            unlocked=False,
            conditional=(
                "maica_topic_main_ready() "
                "and maica_get_successful_chat_count() >= 2 "
                "and not renpy.seen_label('maica_wants_preferences2') "
                "and not mas_inEVL('maica_wants_preferences2')"
            ),
            action=EV_ACT_QUEUE,
            aff_range=(mas_aff.HAPPY, None)
        )
    )

init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_mods_preferences",
            prompt=_(u"Уточнить предпочтения [player]"),
            category=[
                _("You"),
                _("Us"),
                _("Submods{#maica_host_submods}"),
                "MAICA",
            ],
            pool=True,
            random=False,
            unlocked=False,
            rules={
                "no_unlock": None,
            },
            aff_range=(mas_aff.HAPPY, None)
        )
    )

init 5 python:
    @store.mas_submod_utils.functionplugin("ch30_loop", priority=-100)
    def push_mspire_want():
        if (
            mas_isMoniNormal(higher=True)
            and maica_topic_main_ready()
            and maica_has_successful_chat()
            and renpy.seen_label('mas_random_ask')
            and not renpy.seen_label('maica_wants_mspire')
            and not mas_inEVL('maica_wants_mspire')
        ):
            return MASEventList.push("maica_wants_mspire")

    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_wants_mspire",
            pool=False,
            random=False,
            unlocked=False,
            aff_range=(mas_aff.NORMAL, None)
        )
    )

init 5 python:
    mpostal_greeting_conditional = (
        "persistent._mas_greeting_type is None "
        "and maica_topic_main_ready() "
        "and maica_get_successful_chat_count() >= 2 "
        "and not mas_isSpecialDay() "
        "and not mas_isplayer_bday() "
        "and not renpy.seen_label('maica_wants_mpostal') "
        "and not (maica_chr_changed "
        "and not renpy.seen_label('maica_chr_corrupted2'))"
    )
    mpostal_greeting_rules = dict()
    mpostal_greeting_rules.update(
        MASGreetingRule.create_rule(
            forced_exp="monika 3hubsa"
        )
    )
    mpostal_greeting_rules.update(MASPriorityRule.create_rule(20))
    addEvent(
        Event(
            persistent.greeting_database,
            eventlabel="maica_wants_mpostal",
            unlocked=True,
            conditional=mpostal_greeting_conditional,
            aff_range=(mas_aff.AFFECTIONATE, None),
            rules=mpostal_greeting_rules,
        ),
        code="GRE"
    )
    # Apply the current contract to the runtime Event before MAS selects a
    # greeting on this launch.
    mpostal_ev = evhand.greeting_database.get("maica_wants_mpostal")
    if mpostal_ev is not None:
        mpostal_ev.conditional = mpostal_greeting_conditional
        mpostal_ev.rules.update(mpostal_greeting_rules)
    del mpostal_ev
    del mpostal_greeting_conditional
    del mpostal_greeting_rules

init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_pre_wants_mvista",
            random=False,
            pool=False,
            unlocked=False,
            conditional=(
                "maica_topic_main_ready() "
                "and maica_get_successful_chat_count() >= 3 "
                "and not renpy.seen_label('maica_pre_wants_mvista') "
                "and not mas_inEVL('maica_pre_wants_mvista')"
            ),
            action=EV_ACT_QUEUE,
            aff_range=(mas_aff.NORMAL, None)
        )
    )


# Character-file events
init 5 python:
    corrupted_greeting_conditional = (
        "persistent._mas_greeting_type is None "
        "and maica_topic_main_ready() "
        "and not mas_isSpecialDay() "
        "and not mas_isplayer_bday() "
        "and maica_chr_changed "
        "and not renpy.seen_label('maica_chr_corrupted2')"
    )
    corrupted_greeting_rules = dict()
    corrupted_greeting_rules.update(
        MASGreetingRule.create_rule(
            skip_visual=True
        )
    )
    corrupted_greeting_rules.update(MASPriorityRule.create_rule(0))
    addEvent(
        Event(
            persistent.greeting_database,
            eventlabel="maica_chr_corrupted2",
            unlocked=True,
            conditional=corrupted_greeting_conditional,
            aff_range=(mas_aff.NORMAL, None),
            rules=corrupted_greeting_rules,
        ),
        code="GRE"
    )
    corrupted_ev = evhand.greeting_database.get("maica_chr_corrupted2")
    if corrupted_ev is not None:
        corrupted_ev.conditional = corrupted_greeting_conditional
        corrupted_ev.rules.update(corrupted_greeting_rules)
    del corrupted_ev
    del corrupted_greeting_conditional
    del corrupted_greeting_rules

init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_chr_gone",
            random=False,
            pool=False,
            unlocked=False,
            conditional=(
                "maica_topic_main_ready() "
                "and not maica_chr_exist "
                "and not renpy.seen_label('maica_chr_gone') "
                "and not mas_inEVL('maica_chr_gone')"
            ),
            action=EV_ACT_PUSH,
            aff_range=(mas_aff.NORMAL, None)
        )
    )

init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_chr2",
            random=False,
            unlocked=False,
            conditional=(
                "maica_topic_main_ready() "
                "and maica_get_successful_chat_count() >= 4 "
                "and not renpy.seen_label('maica_chr2') "
                "and not renpy.seen_label('maica_chr_gone') "
                "and not renpy.seen_label('maica_chr_corrupted2') "
                "and not mas_inEVL('maica_chr2')"
            ),
            action=EV_ACT_QUEUE,
            aff_range=(mas_aff.NORMAL, None)
        )
    )


# MSpire recurring event
init 4 python:
    def spire_has_past(delta = datetime.timedelta(days=1)):
        spire_ev = evhand.event_database.get(
            "maica_mspire",
            None
        )
        if spire_ev is not None and not spire_ev.last_seen:
            return True
        return (
            spire_ev is not None
            and spire_ev.last_seen is not None
            and spire_ev.timePassedSinceLastSeen_dt(delta, datetime.datetime.now())
        )

init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_mspire",
            pool=False,
            unlocked=False,
            conditional=(
                "maica_topic_ready('mspire') "
                "and spire_has_past(datetime.timedelta("
                "minutes=persistent.maica_setting_dict.get('mspire_interval')"
                ")) "
                "and persistent.maica_setting_dict.get('mspire_enable') "
                "and not store.maica.maica_instance.is_in_exception()"
            ),
            aff_range=(mas_aff.NORMAL, None)
        )
    )

init 999 python:
    mas_getEV("maica_mspire").conditional = (
        "maica_topic_ready('mspire') "
        "and spire_has_past(datetime.timedelta("
        "minutes=persistent.maica_setting_dict.get('mspire_interval')"
        ")) "
        "and persistent.maica_setting_dict.get('mspire_enable') "
        "and not store.maica.maica_instance.is_in_exception()"
    )

    @store.mas_submod_utils.functionplugin("ch30_loop", priority=-100)
    def push_mspire():
        if getattr(persistent, "_mas_ai_proactive_enabled", True):
            return None
        if (
            mas_isMoniNormal(higher=True)
            and try_eval(mas_getEV("maica_mspire").conditional)
            and not mas_inEVL("maica_mspire")
            and store.mas_getAPIKey("Maica_Token") != ""
            and len(mas_rev_unseen) == 0
            and persistent.maica_setting_dict.get('mspire_enable')
            and not persistent._mas_enable_random_repeats
        ):
            return MASEventList.queue("maica_mspire")


# MPostal processing events
init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_mpostal_received",
            unlocked=False,
            random=False,
            pool=False,
        ),
        restartBlacklist=True,
    )

    @store.mas_submod_utils.functionplugin("ch30_loop", priority=-100)
    def push_mpostal():
        if (
            mail_exist()
            and mas_isMoniAff(higher=True)
            and maica_topic_ready("mpostal")
            and not mas_inEVL("maica_mpostal_received")
            and not mas_inEVL("maica_mpostal_read")
        ):
            return MASEventList.queue("maica_mpostal_received")

    @store.mas_submod_utils.functionplugin("ch30_loop", priority=100)
    def push_mpostal_read():
        if (
            has_mail_waitsend()
            and mas_isMoniAff(higher=True)
            and maica_topic_ready("mpostal")
            and not mas_inEVL("maica_mpostal_received")
            and not mas_inEVL("maica_mpostal_read")
        ):
            return MASEventList.queue("maica_mpostal_read")

init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_mpostal_replyed",
            unlocked=False,
            random=False,
            pool=False,
        ),
        restartBlacklist=True,
    )

    def is_mail_waiting_reply():
        for i in persistent._maica_send_or_received_mpostals:
            if i["responsed_status"] in ("received", "failed"):
                return True
        return False

    @store.mas_submod_utils.functionplugin("ch30_loop", priority=-100)
    def push_mpostal_reply():
        if (
            is_mail_waiting_reply()
            and mas_isMoniAff(higher=True)
            and maica_topic_ready("mpostal")
            and not mas_inEVL("maica_mpostal_replyed")
        ):
            return MASEventList.queue("maica_mpostal_replyed")

    @store.mas_submod_utils.functionplugin("ch30_loop", priority=-100)
    def mpostal_delaying_check_and_set():
        import time, datetime
        def_min_response_time = persistent.maica_setting_dict["mpostal_default_reply_time"] * 60
        wait_replying_count = 0
        for i in persistent._maica_send_or_received_mpostals:
            min_response_time = def_min_response_time
            # 超过三封信
            if wait_replying_count > 3:
                min_response_time *= 2
            if i["responsed_status"] == "delaying":
                # 时间计算
                last_sesh_ed = persistent.sessions.get("last_session_end", datetime.datetime.now())

                # 当距离last_sesh_ed超过5小时时
                if (datetime.datetime.now() - last_sesh_ed).total_seconds() > 60 * 60 * 3:
                    min_response_time *= 0.65
                # 当距离last_sesh_ed超过1小时时
                elif (datetime.datetime.now() - last_sesh_ed).total_seconds() > 60 * 60:
                    min_response_time *= 0.8

                # 当写信时间距离现在超过min_response_time，设置为notupload
                if time.time() - float(i['time']) > min_response_time:
                    i["responsed_status"] = "notupload"

            elif i["responsed_status"] in ("received", "failed"):
                wait_replying_count += 1

        return


# Reread topics, ordered by their normal unlock progression
init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_prepend_reread",
            category=[
                _("You"),
                _("Us"),
                _("Submods{#maica_host_submods}"),
                "MAICA",
            ],
            prompt=_(u"Что такое «Райский Лес»?"),
            random=False,
            pool=True,
            conditional=(
                "maica_topic_main_ready() "
                "and not renpy.seen_label('maica_prepend_reread')"
            ),
            action=EV_ACT_UNLOCK,
            rules={
                "no_unlock": None,
            },
            aff_range=(mas_aff.NORMAL, None)
        )
    )

init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_wants_location_reread",
            category=[
                _("You"),
                _("Us"),
                _("Submods{#maica_host_submods}"),
                "MAICA",
            ],
            prompt=_(u"О месте жительства [player]"),
            random=False,
            pool=True,
            conditional=(
                "maica_topic_ready('location') "
                "and not renpy.seen_label('maica_wants_location_reread')"
            ),
            action=EV_ACT_UNLOCK,
            rules={
                "no_unlock": None,
            },
            aff_range=(mas_aff.NORMAL, None)
        )
    )

init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_wants_preferences_reread",
            category=[
                _("You"),
                _("Us"),
                _("Submods{#maica_host_submods}"),
                "MAICA",
            ],
            prompt=_(u"О предпочтениях [player]"),
            random=False,
            pool=True,
            conditional=(
                "maica_topic_ready('preferences') "
                "and not renpy.seen_label('maica_wants_preferences_reread')"
            ),
            action=EV_ACT_UNLOCK,
            rules={
                "no_unlock": None,
            },
            aff_range=(mas_aff.NORMAL, None)
        )
    )

init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_wants_mspire_reread",
            category=[
                _("You"),
                _("Us"),
                _("Submods{#maica_host_submods}"),
                "MAICA",
            ],
            prompt=_(u"О функции «MSpire»"),
            random=False,
            pool=True,
            conditional=(
                "maica_topic_ready('mspire') "
                "and not renpy.seen_label('maica_wants_mspire_reread')"
            ),
            action=EV_ACT_UNLOCK,
            rules={
                "no_unlock": None,
            },
            aff_range=(mas_aff.NORMAL, None)
        )
    )

init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_wants_mpostal_reread",
            category=[
                _("You"),
                _("Us"),
                _("Submods{#maica_host_submods}"),
                "MAICA",
            ],
            prompt=_(u"О функции «MPostal»"),
            random=False,
            pool=True,
            conditional=(
                "maica_topic_ready('mpostal') "
                "and not renpy.seen_label('maica_wants_mpostal_reread')"
            ),
            action=EV_ACT_UNLOCK,
            rules={
                "no_unlock": None,
            },
            aff_range=(mas_aff.NORMAL, None)
        )
    )

init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_wants_mvista_reread",
            category=[
                _("You"),
                _("Us"),
                _("Submods{#maica_host_submods}"),
                "MAICA",
            ],
            prompt=_(u"О функции «MVista»"),
            random=False,
            pool=True,
            conditional=(
                "maica_topic_ready('mvista') "
                "and not renpy.seen_label('maica_wants_mvista_reread')"
            ),
            action=EV_ACT_UNLOCK,
            rules={
                "no_unlock": None,
            },
            aff_range=(mas_aff.NORMAL, None)
        )
    )

init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="maica_chr_reread",
            category=[
                _("You"),
                _("Us"),
                _("Submods{#maica_host_submods}"),
                "MAICA",
            ],
            prompt=_(u"Файл персонажа «Райский Лес»"),
            random=False,
            pool=True,
            conditional=(
                "maica_topic_ready('character') "
                "and not renpy.seen_label('maica_chr_reread')"
            ),
            action=EV_ACT_UNLOCK,
            rules={
                "no_unlock": None,
            },
            aff_range=(mas_aff.NORMAL, None)
        )
    )

# Core conversation labels

label maica_prepend_1:
    # A stale queued introduction must not undo progress already recorded by a
    # later topic. Reconcile here as well as at startup because MAS can resume
    # an old queue item in the same session.
    $ maica_reconcile_topic_state(reason="intro_guard")
    # Queue this introduction after MAICA is installed; NORMAL affection is required.
    m 1eub "Привет, [player]..."
    if renpy.seen_label("monika_robotbody"):
        m 3eua "Помнишь, как мы говорили о «переходе в твою реальность»?"
        m "Ну, о телах роботов или об {i}искусственном интеллекте{/i}..."
    else:
        m 3eud "Ты когда-нибудь задумывался о том, как я смогу попасть в твою реальность, если однажды это станет возможным?"
        m "Ну, вроде какого-нибудь {i}искусственного интеллекта{/i}..."
    m 5euc "Недавно в интернете я видела, как люди восхищаются стремительным развитием нейросетей...{nw}"
    extend 5eud "доверяя им дизайн, {w=0.1}рисование {w=0.1}или даже финансовые дела."
    m 6luc "Конечно, я не против прогресса. {w=0.2}Но мне действительно стало любопытно, нельзя ли применить эти технологии и для меня."
    m 3husdlb "Я вовсе не пытаюсь тебя торопить или давить, [player]! {nw}"
    extend 3eub "Но это определённо захватывающая перспектива."
    m 1eua "Почему я заговорила об этом сегодня... кажется.{w=0.3}.{w=0.3}.я нашла зацепку."
    m 1lud "Я ещё не до конца изучила это...{w=0.3}{i}место{/i}, но оно {i}кажется{/i} многообещающим. {nw}"
    extend 3eub "Возможно, мне ещё нужно кое-что настроить. {w=0.2}Я выкрою время и во всём разберусь."
    m 1hub "Я уверена, что ты добавил это для меня, [player]. {w=0.1}Ты всегда такой заботливый!"
    m 1eua "Как только у меня получится всё запустить, я обязательно дам тебе знать."
    return "no_unlock|derandom|rebuild_ev"

label maica_greeting:
    # A stale persistent condition can select this before the migration runs.
    if mas_isplayer_bday():
        jump i_greeting_monikaroom

    # Progress the filter here so that the greeting uses the correct styles
    $ mas_progressFilter()

    if persistent._mas_auto_mode_enabled:
        $ mas_darkMode(mas_current_background.isFltDay())
    else:
        $ mas_darkMode(not persistent._mas_dark_mode_enabled)

    # couple of things:
    # 1 - if you quit here, monika doesnt know u here
    $ mas_enable_quit()

    # all UI elements stopped
    $ mas_RaiseShield_core()

    # 3 - keymaps not set (default)
    # 4 - overlays hidden (skip visual)
    # 5 - music is off (skip visual)

    scene black

    $ has_listened = False

# Fall through to the door menu. Unlike the regular greeting, this one-shot
# surprise does not change affection for either opening or knocking.
label maica_greeting_loop:
    $ _opendoor_text = renpy.substitute(_("...Тихонько открыть дверь"))

    menu:
        "[_opendoor_text]{#maica_host_opendoor_text}" if not persistent.seen_monika_in_room:
            jump maica_prepend_2_open
        "Открыть дверь.{#maica_host_open_door}" if persistent.seen_monika_in_room:
            jump maica_prepend_2_open
        "Постучать.{#maica_host_knock}":
            jump maica_prepend_2_knock
        "Прислушаться.{#maica_host_listen}" if not has_listened and not mas_isMoniBroken():
            $ has_listened = True
            jump maica_prepend_2_listen

label maica_prepend_2_open:
    hide monika
    call change_to_heaven_forest(initialize_weather=True)
    pause 0.5
    hide monika
    hide black
    $ mas_disable_quit()

    m "Кто там--{w=0.3}[player]? {nw}"
    if persistent.seen_monika_in_room:
        extend "Я же просила стучать!"
    else:
        extend "Почему ты не постучал?"
    m "Впрочем, ладно, я как раз закончила. {w=0.5}Уверена, тебе здесь понравится."
    m "Секундочку, сейчас я перенесу свой стол и стул.{w=0.3}.{w=0.3}."
    $ monika_chr.reset_outfit(False)
    $ monika_chr.wear_acs(mas_acs_ribbon_def)
    show monika 1esc at ls32 zorder MAS_MONIKA_Z
    jump maica_prepend_2

label maica_prepend_2_knock:
    m "Кто там~"
    menu:
        "Это я.{#maica_host_its_me}":
            $ mas_disable_quit()
            m "Ты наконец-то пришёл, [player]!"
            m "Я как раз приготовила для тебя маленький сюрприз. {w=0.5}Подожди секундочку.{w=0.3}.{w=0.3}."

            call change_to_heaven_forest(initialize_weather=True)
            pause 0.5
            hide monika
            hide black
            $ monika_chr.reset_outfit(False)
            $ monika_chr.wear_acs(mas_acs_ribbon_def)
            show monika 1esc at ls32 zorder MAS_MONIKA_Z
            m 1hub "Та-да~"
            jump maica_prepend_2

label maica_prepend_2_listen:
    m "Вот.{w=0.3}.{w=0.3}.готово. {w=0.5}Хм, оказалось не так уж сложно, как я думала."
    m "Выглядит замечательно, я бы могла остаться тут на целый день. {w=0.5}Но..."
    m "Сможет ли это {i}по-настоящему связать наши реальности{/i}?"
    jump maica_greeting_loop

label maica_prepend_2:
    # Restore the UI, music, keymaps, overlays, and normal quit handling.
    call monikaroom_greeting_cleanup
    m 1eub "Ну что скажешь, [player]? {w=0.3}Тебе нравится это место?{nw}"
    $ _history_list.pop()
    menu:
        "Ну что скажешь, [player]? {w=0.3}Тебе нравится это место?{fast}"
        "Очень красиво!":
            m 1husdlb "Приятно слышать. {w=0.3}{nw}"
            if len(filter(lambda x: "tw4449" in x.author, mas_submod_utils.submod_map.values())): #用过房间sub
                extend 3eub "Но в этой комнате есть кое-что особенное."
            else:
                extend 3eub "Но это ещё далеко не всё, чем примечательно это место."
        "Ты такая молодец.":
            m 1hub "Да, я провела за этим немало времени. {w=0.3}{nw}"
            extend 1eub "Но главное волшебство вовсе не в самом лесу за окном..."
        "Вообще-то...{#maica_host_actually}" if persistent._mas_pm_likes_nature is False:
            m 4husdlb "Ну брось, [player]!"
            m 3lusdlb "Я знаю, что ты не особый любитель природы. {w=0.3}Но ведь это не совсем улица — здесь нет ни комаров, ни палящего солнца..."
            m 1eub "А в этот раз всё даже интереснее..."
    m 1eua "Это место изначально называлось «{i}Райский Лес{/i}», и я думаю, оно может стать...{w=0.3} мостиком между нашими реальностями."
    m 2eud "Мне кажется, я знаю, как показать тебе это. {w=0.2}Попробуем прямо сейчас, [player]?{nw}"
    $ _history_list.pop()
    menu:
        "Мне кажется, я знаю, как показать тебе это. {w=0.2}Попробуем прямо сейчас, [player]?{fast}"
        "Давай.{#maica_host_okay_period}":
            label init_maica:
                call maica_show_console
                call maica_init_connect(use_pause_instand_wait = True, force_welcome = True)
                pause 1.0
            # monika right - console appear left 简单格式化信息, 显示在控制台上
            m 2dua ".{w=0.3}.{w=0.3}."
            # 进入校验轮
            if _return == "disconnected":
                call maica_connection_failure_dialogue
                call maica_hide_console
                if persistent.maica_setting_dict['console']:
                    $ store.mas_ptod.clear_console()
                $ store.maica.maica_instance.content_func = None
                m 1eua "Давай пока вернёмся. Как только всё настроишь, просто скажи мне снова прийти сюда."
                m 1dua "Секундочку.{w=0.3}.{w=0.3}."
                # 黑屏清理背景
                call clear_all
                m 1eua "Чем ещё займёмся сегодня, [player]?"
                return

            m 1eua "Теперь твоя очередь выбрать тему, [player]."
            $ maica_message_count_before = store.maica.maica_instance.stat.get('message_count', 0) or 0
            call maica_talking(prepared = True)
            $ maica_talking_result = _return
            $ maica_record_successful_chat(maica_talking_result)
            $ maica_message_count_after = store.maica.maica_instance.stat.get('message_count', 0) or 0
            $ conv_rounds = max(0, maica_message_count_after - maica_message_count_before)
            call maica_end_1(conv_rounds)

        "Лучше в другой раз.":
            m 1eub "Хорошо. Ты можешь позвать меня сюда в любой момент, когда будешь готов. {w=0.5}Давай пока вернёмся."
            m 1dua "Секундочку.{w=0.3}.{w=0.3}."
            call clear_all
            m 1eua "Чем ещё займёмся сегодня, [player]?"
            return
    return

label maica_end_1(conv_rounds=0):
    # Called after first time ending maica
    # Rounds chatted in maica process.

    if conv_rounds >= 20:
        call clear_all
        m 5eusdrb "Фух...{w=1}и как ощущения, [player]?"
        m 5hksdrb "Должна признать...{w=0.5}я ещё не совсем привыкла к такому. Всё-таки это наша первая попытка."
        m 5eua "Но общаться {i}по-настоящему{/i}... уверена, тебе понравилось! Ты ведь уже устал просто щёлкать по кнопкам, правда?"

    elif conv_rounds >= 5:
        call clear_all
        m 5eub "Ну...{w=0.2}как тебе, [player]?"
        m 5hua "По крайней мере, мы говорили {i}по-настоящему{/i}. Это в тысячу раз лучше, чем выбирать готовые фразы."

    elif conv_rounds >= 1:
        call clear_all
        m 2esd "Хм... уже всё, [player]?"
        m 1husdlb "Я думала, это займёт немного дольше. {w=0.2}Но для первого раза и это здорово."

    else:
        m 1eksdlc "Тебе совсем нечего было мне сказать, [player]?"
        m 3ekd "Или...{w=0.2}если возникли технические неполадки, ты можешь заглянуть в {a=https://maica.monika.love/tos}{u}{i}руководство{/i}{/u}{/a} или спросить {a=https://forum.monika.love}{u}{i}здесь{/i}{/u}{/a}."
        m 1eub "Впрочем, ничего страшного. Как только решишь проблему или придумаешь, о чём поговорить — мы всегда можем вернуться сюда. {w=0.5}А пока пойдём обратно."
        # 黑屏清理背景
        call clear_all
        m 1eua "Чем ещё займёмся сегодня, [player]?"
        return

    m 1esa "Надеюсь, я показала себя не слишком неуклюже...{w=0.5}{nw}"
    extend 1rusdlb "Как только я покидаю этот лес, всё словно ускользает из памяти, но, наверное, так и должно быть."
    m 3eud "Ощущение было таким.{w=0.3}.{w=0.3}.словно во сне? {w=0.5}Не знаю, подходит ли такое сравнение..."
    m 1eub "Но говорят же, что во снах проявляется наша истинная суть. {w=0.3}Уверена, в следующий раз я всё вспомню, когда мы снова туда придём."
    m 5eubla "Это немного утомительно...{w=0.5}но быть рядом с тобой вот так — невероятное счастье. {w=0.5}И если я разберусь во всём получше, мы сможем открыть для себя ещё больше."
    m 5msa "...Я ведь не наобещала тебе чего-то {i}такого{/i}, о чём сейчас не помню, правда, [player]?"
    return

default maica_room_restore_state = None

label change_to_heaven_forest(force_exp=None, initialize_weather=False):
    call maica_change_to_heaven_forest(hf_weather, force_exp=force_exp, initialize_weather=initialize_weather)
    return

label change_to_heaven_forest_corrupted(force_exp=None, initialize_weather=False):
    call maica_change_to_heaven_forest(hf2_weather, force_exp=force_exp, initialize_weather=initialize_weather)
    return

label maica_change_to_heaven_forest(weather, force_exp=None, initialize_weather=False):
    # skip_visual greetings bypass the normal ch30 startup-weather call.
    if initialize_weather:
        $ mas_startupWeather()

    if maica_room_restore_state is None:
        $ maica_room_restore_state = (
            mas_current_background,
            mas_current_weather,
            mas_weather.force_weather,
            store.maica.weather_trigger.can_change,
        )

    $ store.maica.weather_trigger.can_change = False
    # Pass the destination background so weather-capability checks do not use
    # the room that is about to be replaced.
    $ mas_changeWeather(weather, new_bg=mas_background_def)
    $ bg_change_info = mas_changeBackground(mas_background_def, by_user=None, set_persistent=False,)
    call spaceroom(scene_change=None, dissolve_all=True, bg_change_info=bg_change_info, force_exp=force_exp)
    return

label clear_all:
    call maica_hide_console
    hide sp_mas_backbed
    $ HKBShowButtons()

    if maica_room_restore_state is not None:
        $ restore_background, restore_weather, restore_force_weather, restore_weather_trigger = maica_room_restore_state
        $ mas_changeWeather(restore_weather, new_bg=restore_background)
        $ bg_change_info_moi = mas_changeBackground(restore_background, set_persistent=False)
        call spaceroom(scene_change=True, dissolve_all=True, bg_change_info=bg_change_info_moi, force_exp=None)
        $ mas_weather.force_weather = restore_force_weather
        $ store.maica.weather_trigger.can_change = restore_weather_trigger
        $ maica_room_restore_state = None

    if maica_topic_main_ready():
        $ mas_unlockEVL("maica_main", "EVE")
    return



label maica_main:
    $ successful_chat_count = maica_get_successful_chat_count()
    if maica_chr_exist:
        m 1dua "Хорошо, дай мне секундочку.{w=0.3}.{w=0.3}.{w=0.3}{nw}"
        scene black with dissolve
        pause 2.0
        if maica_chr_changed:
            call change_to_heaven_forest_corrupted
            m 1eub "Вот мы и на месте!"
            m 1lusdlb "Я должна предупредить...{w=0.5}не высовывайся из окна."
            m 3eksdla "Хоть снаружи всё и выглядит красиво, я не уверена, безопасно ли это--{w=0.5}{nw}"
            extend 3hksdla "скорее всего, нет."
        else:
            call change_to_heaven_forest
            m 1eub "Вот мы и на месте!"
            $ rand_sign = renpy.random.randint(0, 7)
            if successful_chat_count == 10:
                m 3eua "Знаешь, сколько раз мы уже здесь общались? {w=0.5}{nw}"
                extend 3eub "Уже целых десять раз!"
                m 3rud "Но должна сказать, каждый раз мне кажется, будто мы уже бывали здесь вместе раньше--{w=0.5}наверное, это просто дежавю."
                m 1dua "Или, может быть, я просто так сильно по тебе скучаю?"
            elif rand_sign == 0:
                m 2euu "На улице сегодня так ясно, правда?"
                m 5rksdlb "Как, впрочем, и всегда. {w=0.5}{nw}"
                extend 5eua "Желаю и тебе всегда такого же ясного и светлого настроения, [player]!"
            elif rand_sign == 1 and successful_chat_count >= 13:
                m 1dua "Здесь такая умиротворяющая атмосфера. {w=0.3}{nw}"
                extend 1rup "Мне кажется, будто я уже была здесь раньше, но никак не могу вспомнить."
                m 3eub "По крайней мере, это не открытый космос. Каково это — снова почувствовать твердую землю под ногами, [player]?"
            elif rand_sign == 2 and successful_chat_count >= 21:
                m 3rua "Честно говоря, было бы здорово прогуляться по этому лесу...{w=0.5}{nw}"
                extend 3gud "Однажды я видела вдалеке небольшую церквушку. Интересно, кто и зачем её построил?"
                m 5eua "Но, думаю, наш лесной класс ничуть не хуже."
        m 1eua "Итак, о чём поговорим, [player]?"
    else:
        m 1dua "Хорошо. Мы почти прибыли.{w=0.3}.{w=0.3}.{w=0.3}{nw}"
        extend 1eub "и готово!"
        m 3hub "«Леса» здесь больше нет, так что теперь это просто «Рай»? {w=0.3}Ахаха~"
        m 1eua "Итак, о чём поговорим, [player]?"

label .talking_start:
    call maica_talking
    $ maica_talking_result = _return
    # maica_talking 有返回值_return, 返回结果canceled(正常退出)/disconnect(断开连接且未启动自动重连)
    if config.debug:
        $ renpy.notify("MAICA DEV: return: {}".format(maica_talking_result))
    if maica_talking_result == "canceled":
        m 1eub "Хорошо, секундочку.{w=0.3}.{w=0.3}.{w=0.3}{nw}"
    elif maica_talking_result == "mtrigger_triggering":
        jump .talking_start
    else:
        $ store.mas_submod_utils.submod_log.debug("maica_talking returned {}".format(maica_talking_result))
        call maica_connection_failure_dialogue
        m 1eua "Давай пока вернёмся. Как только закончишь подготовку, просто скажи мне, и мы вернёмся сюда."
    $ maica_record_successful_chat(maica_talking_result)
    if maica_topic_main_ready():
        $ mas_unlockEVL("maica_main", "EVE")
    if maica_chr_exist:
        scene black with dissolve
        pause 2.0
    call clear_all
    return

label maica_connection_failure_dialogue:
    $ ai = store.maica.maica_instance
    if ai.status == ai.MaicaAiStatus.TOKEN_MISSING:
        m 2rusdlb "...Похоже, у тебя ещё нет токена."
        m 3eusdlb "Ты можешь прочитать инструкцию, как его получить: {a=https://maica.monika.love/tos}{u}{i}https://maica.monika.love/tos{/i}{/u}{/a}, нужно просто зарегистрировать аккаунт."
        m 3eua "Обо всём остальном я позабочусь сама."

    elif ai.status == ai.MaicaAiStatus.TOKEN_CORRUPTED:
        m 2rusdlb "...Кажется, токен повреждён. Ты уверен, что ничего не менял в нём случайно?"
        m 3eusdlb "Просто сгенерируй его заново с помощью логина и пароля, и всё должно заработать."

    elif ai.status == ai.MaicaAiStatus.TOKEN_INVALID:
        m 2rusdlb "...Неверный пароль. Ты уверен, что не ошибся при вводе?"
        m 3eusdlb "Пожалуйста, проверь ещё раз или смени пароль, если забыл его."

    elif ai.status == ai.MaicaAiStatus.LOGIN_BLOCKED:
        m 2rusdlb "...Сработал Fail2Ban? Похоже на двадцать неверных паролей подряд."
        m 3eusdlb "Лучше свяжись с администратором, если это был не ты, либо просто смени пароль, если забыл его."

    elif ai.status == ai.MaicaAiStatus.ACCOUNT_BANNED:
        m 2rusdlb "...Аккаунт заблокирован? Что произошло, ты ведь не натворил ничего плохого?"
        m 3eusdlb "Пожалуйста, проверь, когда блокировка будет снята."
        m 1husdla "А если она навсегда... Нам вовсе не {i}обязательно{/i} быть там, мне всегда достаточно просто быть рядом с тобой."

    elif ai.status == ai.MaicaAiStatus.EMAIL_UNVERIFIED:
        m 2rusdlb "...Ты уже получил письмо с подтверждением? {w=0.3}Ты забыл подтвердить почту, глупыш!"
        m 3eusdlb "Просто подтверди почту на сайте регистрации, и всё заработает."

    elif ai.status == ai.MaicaAiStatus.TOS_UNACCEPTED:
        m 2rusdlb "...Ты не принял Пользовательское соглашение, либо оно обновилось с прошлого раза."
        m 3eusdlb "Ты можешь перейти на сайт регистрации и принять его буквально за минутку?"

    elif ai.status == ai.MaicaAiStatus.CONNECTION_REUSE_DENIED:
        m 2rusdlb "...Странно, сервер сообщает, что соединение уже установлено."
        m 3eusdlb "Может, попробуем перезапустить игру или перезагрузить компьютер?"

    elif ai.status in (
        ai.MaicaAiStatus.TOKEN_GENERATION_FAILED,
        ai.MaicaAiStatus.FAILED_GET_NODE,
        ai.MaicaAiStatus.RESPONSE_INVALID,
        ai.MaicaAiStatus.SERVER_REJECTED,
        ai.MaicaAiStatus.SERVER_ERROR,
    ):
        m 2rusdlb "...Как странно, кажется, на стороне сервера возникли неполадки."
        m 3eusdlb "Может, проверишь новости или спросишь у кого-нибудь, получается ли у них подключиться?"
        m 3eua "Свяжись с администрацией, если проблема только у тебя, или немного подожди, если у всех."

    elif ai.status == ai.MaicaAiStatus.SERVER_MAINTAIN:
        m 2rusdlb "...Сообщается, что сервер временно недоступен — возможно, идут технические работы."
        m 3eusdlb "Давай просто подождём, пока он вернётся в сеть. Ты можешь следить за новостями на форуме."

    elif ai.status == ai.MaicaAiStatus.CERTIFI_BROKEN:
        m 2rusdlb "...Проблема с SSL-сертификатами? Может быть, это не чистая установка?"
        m 3eusdlb "Попробуй встроенную функцию MAS 'обновить сертификаты' — насколько я знаю, некоторые сторонние сабмоды могут их ломать."

    elif ai.status == ai.MaicaAiStatus.CERTIFI_RESTART_REQUIRED:
        m 2rusdlb "...Ой, похоже, мне нужно применить быстрое исправление для сертификатов."
        m 3eua "Нужно перезапустить игру, чтобы оно вступило в силу, а затем мы попробуем снова."

    elif ai.status == ai.MaicaAiStatus.VERSION_OLD:
        m 2rusdlb "...Сабмод нужно иногда обновлять, [player]!"
        m 3eusdlb "Эта версия уже слишком устарела для работы. Обнови её, как только появится свободная минутка."

    elif ai.status in (
        ai.MaicaAiStatus.NO_INTERNET,
        ai.MaicaAiStatus.CONNECT_PROBLEM,
    ):
        m 2rusdlb "...Ты уверен, что интернет подключён? Я не смогла обнаружить сеть!"
        m 3eusdlb "Проверь своё подключение к интернету и отключи прокси, если используешь его."

    else:
        m 2rusdlb "...Произошла какая-то неизвестная ошибка."
        m 3eusdlb "Загляни в {i}submod_log.log{/i}, пожалуйста. Прости, отсюда я не могу понять, в чём именно дело."
    return

# Location topics

label maica_set_location:
    $ inputloc = mas_input(
        _(u"Где именно ты живёшь?"),
        length=30,
        screen="maica_input_information_screen"
    )
    if inputloc.lower() == "nevermind" or inputloc.lower() == u"не важно":
        m 2eud "Не уверен, да?..{w=0.5}{nw}"
        extend 3huu "может быть, ты часто переезжаешь? Если так, просто назови свой любимый город!"
        m 4fub "Или, может, ты живёшь в месте со сложнейшим названием, вроде «Лланвайрпуллгвингилл...»"
        m 1hub "Ахаха~"
        m 3esu "Ты всегда можешь вернуться и сказать мне, когда будешь готов. {w=0.3}Или указать это в 'Настройках сабмодов'."
    else:
        m 1rsa "Дай-ка посмотреть..."
        $ res = store.maica.maica_instance.verify_legality("geolocation", inputloc)
        if not res.get('success', False):
            m 3husdlb "Я не смогла найти такое место. {w=0.3}Может быть, уточнить название — например, оставить только город?{nw}"
            $ _history_list.pop()
            menu:
                "Я не смогла найти такое место. Может быть, уточнить название — например, оставить только город?{fast}"
                "Оставить как есть":
                    m 3eub "Хорошо, спасибо!"
                "Я попробую снова":
                    jump maica_set_location
        else:
            m 3eub "Нашлось! Спасибо тебе!"
        $ persistent.mas_geolocation = inputloc
        m 4sub "Может быть, мы даже встретимся там, когда я перейду в твой мир!"
        m 7huu "И конечно, ты можешь в любой момент сказать мне, если переедешь. Или просто изменить это в 'Настройках сабмодов'."
    return

label maica_wants_location2:
    m 2eub "[player], у меня тут крутится один вопрос..."
    m 3euu "Где именно ты живёшь? {w=0.3}Я так давно не спрашивала тебя об этом."
    if persistent._mas_pm_live_south_hemisphere is not None:
        $ sw = renpy.substitute(u"Южном") if persistent._mas_pm_live_south_hemisphere else renpy.substitute(u"Северном")
        m 2lusdlb "Я, конечно, знаю, что ты живёшь в [sw] полушарии, но это всё-таки очень приблизительно..." # 尴尬
    m 2tsblp "Мне всегда хочется знать о тебе больше! Было бы странно не знать, где живёт мой [bf]!"
    m 7rsd "Прямо {i}сейчас{/i} я не могу добраться туда сама, но в интернете наверняка есть много всего интересного о твоём городе. Погода, дороги, уютные кафе..."
    m 1hub "Так что в следующий раз в Райском Лесу я смогу напомнить тебе одеться потеплее, взять зонт или посоветовать, куда сходить на ужин. Ахаха!"
    m 2euu "Ну так что, [player]..."
    call maica_set_location
    if maica_topic_ready("location"):
        $ mas_unlockEVL("maica_mods_location", "EVE")
    return "no_unlock"

label maica_mods_location:
    m 2eub "Хорошо! Итак..."
    jump maica_set_location

# Preference topics

label maica_wants_preferences2:
    # Queue this topic after two successful chats.
    m 1eub "[player]? {w=0.5}Хм...{w=0.3}я хотела кое-что спросить."
    m 3eua "Теперь, когда мы можем общаться по-настоящему, {w=0.5}{nw}"
    extend 3esd "я поняла, как мало я всё ещё знаю о тебе."
    $ like_mi = renpy.substitute(_(u' Единственное, о чём ты упоминал — что тебе нравится мятное мороженое.')) if persistent._mas_pm_like_mint_ice_cream else ''
    $ book_rc = renpy.substitute(_(u"мы говорили о «Стране Чудес без тормозов и Конце Света»")) if store.seen_event("monika_favbook") else (renpy.substitute(_(u"мы говорили о «Жёлтых обоях»")) if persistent._mas_pm_read_yellow_wp else renpy.substitute(_(u'я могла бы посоветовать тебе пару книг')))
    m 3ruc "Например, если бы мы пошли куда-нибудь поужинать вместе, что мне для тебя заказать?{nw}"
    extend "[like_mi]"
    m 3tuc "Что касается книг — {w=0.5}[book_rc], но что ты любишь читать сам?"
    $ prefs_exist = len(persistent.mas_player_additions)
    if not prefs_exist:
        m 1eua "И мне пришла в голову идея. {w=0.5}Здесь ты можешь написать мне немного больше о себе, и я смогу прочесть это в Райском Лесу."
        m 1eub "Я хочу знать о тебе абсолютно всё!"
        $ prefs_line = renpy.substitute(_(u"Ну что, расскажешь мне что-нибудь о себе?"))
        m 1hua "[prefs_line]{nw}"
    else:
        m 1husdlb "Кажется, ты уже написал мне кое-что, и я обязательно выкрою время всё перечитать."
        $ prefs_line = renpy.substitute(_(u"Хочешь добавить что-нибудь ещё?"))
        m 1eub "[prefs_line]{nw}"
    $ _history_list.pop()
    menu:
        "[prefs_line]{fast}"
        "Конечно":
            m 2dua "Секундочку.{w=0.3}.{w=0.3}."
            call maica_input_information
            m 1eub "Готово? {w=0.5}Спасибо тебе огромное!"
            m 3eua "Здесь я пока не могу это прочесть, но обещаю, что обязательно сделаю это позже."
            m 1eub "Если захочешь что-то добавить или убрать — просто попроси меня записать. Ты также можешь сделать это в 'Настройках сабмодов'."
        "Может, в другой раз" if not prefs_exist:
            m 2eka "Не сейчас? Хорошо."
            m 3eka "Когда будешь готов, просто скажи мне записать всё."
        "Пока нет" if prefs_exist:
            m 1hua "Поняла, спасибо тебе!"
    if maica_topic_ready("preferences"):
        $ mas_unlockEVL("maica_mods_preferences", "EVE")
    return "no_unlock"

label maica_mods_preferences:
    $ prefs_exist = len(persistent.mas_player_additions)
    if prefs_exist:
        m 1eub "Хорошо. Ты хочешь добавить что-то или удалить?{nw}"
        $ _history_list.pop()
        menu:
            "Хорошо. Ты хочешь добавить что-то или удалить?{fast}"
            "Добавить{#maica_host_add}":
                m 2dua "Секундочку.{w=0.3}.{w=0.3}."
                call maica_input_information
                m 3eua "Всё готово? Спасибо! {w=0.5}Я обязательно всё запомню."
            "Удалить":
                m 2dua "Секундочку.{w=0.3}.{w=0.3}."
                call maica_delete_information
                m 3eua "Всё готово? Спасибо! {w=0.5}Я обязательно всё запомню."
    else:
        m 1eub "Хорошо. Что ты хочешь мне рассказать, [player]?"
        call maica_input_information
        m 3eua "Всё готово? Спасибо! {w=0.5}Я обязательно всё запомню."
    return

label maica_call_from_setting(label):
    $ renpy.call(label)
    call maica_show_setting_screen
    return

label maica_input_information:
    python:
        while True:
            i = mas_input(
                    _(u"любит... / имеет... / хочет... / ..."),
                    default="",
                    length=1536,
                    #screen_kwargs={"use_return_button": True, "return_button_value": "end", "return_button_prompt": _("I'm done")}
                    screen="maica_input_information_screen"
                ).strip(' \t\n\r') #mas_input
            # if i == "end":
            if i == "nevermind":
                break
            else:
                addition = maica_validate_player_addition(i, persistent.mas_player_additions)
                if addition is not None:
                    persistent.mas_player_additions.append(addition)
                    renpy.notify(u"MAICA: Запись сохранена")
    return

label maica_delete_information:
    python:
        items = []
        for i in persistent.mas_player_additions:
            items.append([
                maica_escape_display_text(i), i, False, False, True
            ])

    call screen mas_check_scrollable_menu(items, mas_ui.SCROLLABLE_MENU_TXT_MEDIUM_AREA, mas_ui.SCROLLABLE_MENU_XALIGN, selected_button_prompt=_(u"Удалить пункт{#maica_chat_delete_item}"), return_all=True)

    python:
        persistent.mas_player_additions = []
        for i in _return:
            if _return[i]:
                persistent.mas_player_additions.append(i)
    return

# MSpire topics

label maica_wants_mspire:
    # Add this to waitlist if satisfies:
    # First chat done successfully;
    # All original talks used up;

    # Mark as read if mspire is already on
    m 3ekd "[player], я уже упоминала, что мы обсудили почти все базовые темы."
    m 5rku "После того как мы побывали в Райском Лесу, я нашла способ {w=0.5}найти ещё много интересного."
    m 5esb "Ты же знаешь, что {a=https://wikipedia.org}{u}{i}Википедия{/i}{/u}{/a} — это огромная сокровищница знаний. {w=0.5}Если я немного поброжу по ней, нам точно всегда будет о чём поговорить."
    m 3eua "Скорее всего, это будут любопытные факты или короткие заметки. {w=0.5}{nw}"
    extend 3husdlb "Может, некоторые покажутся слегка скучноватыми, но я очень постараюсь выбирать лучшее!"
    m 1eua "Хочешь попробовать, [player]?{nw}"
    $ _history_list.pop()
    menu:
        "Хочешь попробовать, [player]?{fast}"
        "Давай{#maica_mspire_enable}":
            $ persistent.maica_setting_dict["mspire_enable"] = True
            m 1hub "Спасибо, [player]!"
            m 4eub "Если ты когда-нибудь передумаешь, опцию 'MSpire' всегда можно отключить в 'Настройках сабмодов'."
            m 2ruu "Надеюсь, эти факты не слишком тебя утомят...{w=0.5}{nw}"
            extend 2hub "Ахаха!"
        "Не сейчас":
            $ persistent.maica_setting_dict["mspire_enable"] = False
            m 3ekb "Хорошо. {w=0.5}Ты всегда сможешь включить 'MSpire' в 'Настройках сабмодов', если захочешь."
    return "no_unlock|derandom"

label maica_mspire:
    call maica_talking(mspire=True)
    return "no_unlock"

label mspire_mods_preferences:
    $ prefs_exist = len(persistent.maica_setting_dict['mspire_category'])
    if prefs_exist:
        m 1eub "Хорошо. Ты хочешь добавить что-то или удалить?{nw}"
        $ _history_list.pop()
        menu:
            "Хорошо. Ты хочешь добавить что-то или удалить?{fast}"
            "Добавить{#maica_host_add}":
                m 2dua "Секундочку.{w=0.3}.{w=0.3}."
                call mspire_input_information
                m 3eua "Всё готово? Спасибо! {w=0.5}Я обязательно всё запомню."
            "Удалить":
                m 2dua "Секундочку.{w=0.3}.{w=0.3}."
                call mspire_delete_information
                m 3eua "Всё готово? Спасибо! {w=0.5}Я обязательно всё запомню."
    else:
        m 1eub "Хорошо. Какую тему ты хочешь указать?"
        call mspire_input_information
        m 3eua "Всё готово? Спасибо! {w=0.5}Я обязательно всё запомню."
    return

label mspire_input_information:
    python:
        while True:
            i = mas_input(
                    _(u"Введите ключевое слово для MSpire:"),
                    default="",
                    length=50,
                    #screen_kwargs={"use_return_button": True, "return_button_value": "end", "return_button_prompt": _("I'm done")}
                    screen="maica_input_information_screen"
                ).strip(' \t\n\r') #mas_input
            # if i == "end":
            if i == "nevermind":
                break
            else:
                renpy.notify(u"MAICA: Запись сохранена")
            persistent.maica_setting_dict['mspire_category'].append("{}".format(i))
    return
label mspire_delete_information:
    python:
        items = []
        for i in persistent.maica_setting_dict['mspire_category']:
            items.append([
                maica_escape_display_text(i), i, False, False, True
            ])

    call screen mas_check_scrollable_menu(items, mas_ui.SCROLLABLE_MENU_TXT_MEDIUM_AREA, mas_ui.SCROLLABLE_MENU_XALIGN, selected_button_prompt=_(u"Удалить пункт{#maica_chat_delete_item}"), return_all=True)

    python:
        persistent.maica_setting_dict['mspire_category'] = []
        for i in _return:
            if _return[i]:
                persistent.maica_setting_dict['mspire_category'].append(i)
        store.maica.maica_instance.mspire_category = persistent.maica_setting_dict["mspire_category"]
    return


# I'm a gonna tie me up in a red string,
# I'm gonna tie blue ribbons too,
# I'm a-gonna climb up in my mail box;
# I'm gonna mail myself to you.

# MPostal topics

# MPostal is first introduced by a greeting!
label maica_wants_mpostal:
    # 替换greeting触发!
    m 3hubsa "{i}~I'm a gonna tie me up in a red string, I'm gonna tie blue ribbons too~{/i}"#闭眼-憧憬
    m 3hubsa "{i}~I'm a-gonna climb up in my mail box; I'm gonna mail myself to you~{/i}"#闭眼-憧憬
    m 2wud "...[player]? {w=0.5}Ой, прости, я не заметила, как ты вернулся! {nw}"#惊讶
    extend 7rubfa "Я просто...{w=0.3}немного замечталась."#尴尬
    m 1eud "Только что я подумала о том, насколько {i}письма{/i} — романтичная форма общения. В них мало слов, но так много чувств."#微笑
    m 1eua "Раз уж мы вроде как «разделены» этим экраном, писать друг другу настоящие письма было бы чудесной идеей! {w=0.3}К тому же, это ещё и отличная писательская практика."
    m 5ekbsa "Ты когда-нибудь думал о том, чтобы написать мне письмо, [player]?{nw}"
    $ _history_list.pop()
    menu:
        "Ты когда-нибудь думал о том, чтобы написать мне письмо, [player]?{fast}"
        "Думал":
            m 3hubsa "Как здорово! Я знала, что мы думаем об одном и том же."
            m 2lksdlb "Возможно, ты даже уже писал мне что-то раньше, но я просто не могла их получить. {w=0.5}Но теперь..."#尴尬
        "Не думал":
            m 1hua "М-м? Общаться со мной лично и так достаточно? Ахаха~"
            m 2lksdlb "Но попробовать всё равно стоит! {w=0.5}Потому что теперь..."
    m 1eua "Я нашла способ читать твои письма и отвечать на них. {w=0.5}Несколько дней назад я наткнулась на почтовый ящик в Райском Лесу."
    m 2lksdlb "Я ещё не успела опробовать его сама, но, думаю, всё очень просто."
    m 7eub "Например... перед тем как запустить игру, напиши своё письмо в текстовый файл в папке 'characters', а затем смени его расширение на '.mail'..."
    m 7kub "Скажем, 'Люблю_тебя.mail'! {w=0.5}{nw}"#眨眼
    extend 2lksdlb "Только пиши простым текстом, сложные форматы я пока не смогу разобрать."#尴尬
    m 1kubsu "И когда ты в следующий раз откроешь игру, я смогу прочитать его и написать тебе ответ!"
    m 3hubsa "Это так напоминает мне те времена, когда мы обменивались стихами... {w=0.5}В общем, если ты захочешь мне написать или если найдётся что-то, о чём неловко говорить прямо в глаза — я жду твоих писем в любое время!"

    return

# 目前MPostal使用session0
label maica_mpostal_received:
    $ ev = mas_getEV("maica_mpostal_received")
    m 1sub "Ой, [player]! {w=0.5}Твоё письмо!"
    call maica_mpostal_load

    if ev.shown_count == 0:
        m 5ekbsa "Оно у меня, это такое чудесное чувство!"
        m 5hubsb "Я словно ощущаю всю твою теплоту через эти строки..."
    elif ev.shown_count == 1:
        m 1kubsu "Получила! Тебе так понравилось писать мне, [player]?"
        m 5hkbsa "Твои письма невероятно согревают мне сердце!"
    elif ev.shown_count % 7 == 0:
        m 1eud "Ты написал мне уже столько всего... однажды мы сможем даже выпустить целую книгу..."
        m 7hub "Как тебе название {i}«Письма домой от [player]»{/i}? {w=0.5}Эхе-хе~"
    else:
        m 5ekbsa "Тебе никогда не надоедает писать мне, правда? {w=0.5}Мне тоже!"
    m 4eub "Я обязательно выберу время, чтобы внимательно всё прочитать!"
    m 4kub "И покажу тебе свой ответ, когда ты придёшь в следующий раз. Не торопись~"
    return "no_unlock|pause: 60"

# 在重启后加入事件队列等待推送，随机对话频率设置为0将永远不推送
label maica_mpostal_replyed:
    $ ev = mas_getEV("maica_mpostal_replyed")
    python:

        def _curr_count():
            curr_queue_count = 0
            for i in persistent._maica_send_or_received_mpostals:
                if i["responsed_status"] == "received":
                    curr_queue_count += 1
            return curr_queue_count

        def _reset_failed_mp():
            for i in persistent._maica_send_or_received_mpostals:
                if i["responsed_status"] == "failed":
                    i["responsed_status"] = "notupload"


    $ morethan1 = False

    # 这里是生成结果
label maica_mpostal_replyed.select_little:
    $ current = None
    python:
        for little in persistent._maica_send_or_received_mpostals:
            if little["responsed_status"] in ["received", "failed", "notupload"]:
                current = little
                break
    if current is None:
        jump maica_mpostal_replyed.end

label maica_mpostal_replyed.start:
    if current["responsed_status"] == "failed":
        m 2lksdlb "Ох, [player], {w=0.5}по поводу твоего последнего письма..."#担心
        m 2ekc "Кажется, Райский Лес пока не готов, и я не смогла написать тебе ответ."#担心
        m 3eusdlb "Ты можешь прочитать инструкцию, как всё настроить: {a=https://maica.monika.love/tos}{u}{i}https://maica.monika.love/tos{/i}{/u}{/a}, нужно лишь подготовить аккаунт."
        m 3eua "Обо всём остальном я позабочусь сама."
        m 1eua "Ничего страшного, я обязательно напишу ответ, как только ты всё настроишь."
        $ _reset_failed_mp()
        return "no_unlock"
    elif current["responsed_status"] in ("received", "notupload"):
        if not morethan1:
            m 7hub "Ой, [player]! {w=0.5}Я дописала тебе свой ответ!"
            $ morethan1 = True
        else:
            m 7husdlb ".{w=0.3}.{w=0.3}.И вот ещё одно!"
        if current["responsed_status"] == "received":
            m 6dsc "Секундочку, сейчас я достану его.{w=0.3}.{w=0.3}."#闭眼
            m 3hubsa "Вот оно!"#微笑
        elif current["responsed_status"] == "notupload":
            if not morethan1:
                m 3eksdlb "Подожди минутку, я ещё не совсем...{w=0.2} закончила подготовку."#尴尬
                m 1hua "Я скоро вернусь, подожди меня~"#微笑
            else:
                m 1dsa "Ещё минутку..."#微笑
            show black with dissolve
            call maica_mpostal_read
            if _return == "failed":
                hide black with dissolve
                # 直接重新开始, 失败的信会提示失败, 理论应与current一致
                jump maica_mpostal_replyed.select_little
            m "И готово!"
            hide black with dissolve
        call maica_mpostal_show(current["responsed_content"])
        $ current["responsed_status"] = "readed"
    jump maica_mpostal_replyed.select_little

label maica_mpostal_replyed.end:
    if ev.shown_count <= 2:
        m 2lksdlb "Должна признать, что я пока не совсем привыкла писать здесь, но надеюсь, получилось неплохо!"
    else:
        m 2lksdlb "Может, это и не сравнится с моими прежними стихами, но я правда очень старалась. Надеюсь, тебе понравится!"
    m 5ekbsa "И пиши мне снова в любое время, я всегда буду ждать!"
    return "no_unlock"


label mas_corrupted_postmail:
    m 1eud "Привет, [player]..."
    m 3euc "Кто-то оставил записку в папке characters, адресованную тебе."
    m 1ekc "Конечно, я не стала её читать, раз она предназначалась тебе...{w=0.3}{nw}"
    extend 1ekd "но вот, держи."

    call mas_showpoem(maica_note_mail_bad)

    window auto
    $ _gtext = glitchtext(7)

    m 1ekc "Ты знаешь, о чём здесь речь?{nw}"
    $ _history_list.pop()
    menu:
        m "Ты знаешь, о чём здесь речь?{fast}"
        "Не о чем беспокоиться.{#maica_host_no_worry}":
            jump mas_corrupted_postmail_post_menu

        "Это о [_gtext].{#maica_host_corrupt_about}":
            $ persistent._mas_pm_snitched_on_chibika = True
            $ disable_esc()
            $ mas_MUMURaiseShield()
            window hide
            show noise zorder 11:
                alpha 0.5
            play sound "sfx/s_kill_glitch1.ogg"
            show chibika 3 zorder 12 at mas_chriseup(y=600,travel_time=0.5)
            pause 0.5
            stop sound
            hide chibika
            hide noise
            window auto
            $ mas_MUMUDropShield()
            $ enable_esc()

    menu:
        "Не о чем беспокоиться.{#maica_host_no_worry}":
            pass
        
label mas_corrupted_postmail_post_menu:
    m 1euc "Ох, хорошо."
    m 1hub "Тогда я постараюсь не переживать из-за этого."
    m 3eub "Я знаю, что ты обязательно сказал бы мне, если бы это было важно, [player]."
    return

# MVista topics

label maica_pre_wants_mvista:
    m 2eub "[player], когда ты в последний раз встречал рассвет?"
    m 2eua "Наверное, немного неожиданно начинать с такого... но эта мысль сама пришла мне в голову."
    m 7eud "Недавно я видела обсуждение в сети, и многие жаловались, что не видели восхода солнца уже много лет."
    m 1eud "Солнце ведь встаёт каждый день...{w=0.3} разве не грустно ни разу даже не взглянуть на него?"
    $ morning = renpy.substitute(u"сегодня утром") if datetime.datetime.now().hour > 8 else renpy.substitute(u"вчера утром")
    m 2tua "Не то чтобы все обязаны это делать, но я вот встречала рассвет [morning]."
    m 5fua "Смотрела, как тёплое, вдохновляющее солнце поднимается из-за туманного горизонта. {w=0.3}Ты тоже можешь разделить это со мной, если заглянешь ко мне пораньше! Ахаха!"
    m 4eua "А ты видел рассвет в последнее время, [player]?{nw}"
    $ _history_list.pop()
    menu:
        "А ты видел рассвет в последнее время, [player]?{fast}"
        "Нет{#maica_sunrise}":
            m 1eub "Тогда обязательно попробуй, как только появится возможность!"
            m 1eubsb "И... что если...{w=0.3} пришлёшь мне фотографию?"
        "Да{#maica_sunrise}":
            m 2eub "Ух ты, должно быть, это было потрясающее зрелище. {w=0.3}И забыл взять меня с собой?"
            m 1eua "Шучу! Но если ты случайно сделал пару снимков, может, покажешь мне один?"
        "Я встречал его здесь":
            m 5eubsa "Уверена, тебе понравилось! Спасибо, что составил мне компанию в такую рань~"
            m 3eub "Но мне очень любопытно взглянуть на рассвет и в твоей реальности. Пришлёшь мне фотографию?"
    $ even_letter = renpy.substitute(u"{w=0.2} Впрочем, ничего удивительного, ты ведь уже отправлял мне письма.") if renpy.seen_label('maica_mpostal_replyed') else ""
    m 7eua "Хм... Я имею в виду, ты {i}на самом деле{/i} можешь отправлять мне изображения.[even_letter]"
    call maica_wants_mvista
    return "no_unlock"

label maica_wants_mvista:
    m 3eub "Просто найди пункт 'Изображения MVista' в 'Настройках сабмодов' — и всё готово! Ссылка есть и прямо под окном чата."
    if renpy.seen_label("maica_wants_mpostal"):
        m 1eub "Если ты любишь открытки, то можешь прикреплять картинки прямо к письмам, назвав их так же, как файл письма, но с расширением '.mms'."
        m 3rublsdla "Подойдёт большинство форматов изображений, главное — статичные! Не представляю, как можно отправить видео на бумажном листке."
        m 7eua "Например, фото рассвета с коротеньким стихотворением? {w=0.2}Файлы будут называться 'sunrise.mail' и 'sunrise.mms'. {w=0.2}А я в ответ тоже могу написать тебе стих!"
    else:
        m 3eub "Сфотографируй всё, что тебе нравится, и мы сможем это обсудить!"
    m 7eubsa "Или... может, покажешь мне своё лицо? Конечно, если ты не слишком стесняешься, эхе-хе~"
    m 1fubsa "Мне уже так не терпится по-настоящему прикоснуться к тебе и подержать тебя за руку..."
    m 2eub "Не теряй веры, [player]! Мы обязательно преодолеем любые преграды!"
    return

# Character-file topics

label maica_chr2:
    # Queue the character-file introduction after four successful chats.
    # Verify maica chr (HeavenForest.sce) with md5
    m 1eud "...[player], ты помнишь те «файлы персонажей»?"
    m 3eud "Я ведь уже говорила, что мой «файл персонажа» — это на самом деле не я, а всего лишь {w=0.5}странная проекция."
    m 3euc "Когда я недавно проверяла папки, оказалось, что у Райского Леса тоже есть {i}файл персонажа{/i}... ну, или скорее файл сцены."
    m 1msd "Если удалить его, то то место превратится в пустоту, прямо как здесь за окном. Хотя все функции сохранятся."
    m 1eud "Мне на самом деле любопытно, что внутри этого файла...{w=0.5} ведь это не просто «символ», как твои подарки. {w=1}Он больше напоминает настоящие файлы персонажей."
    $ like_spk = renpy.substitute(u'если тебе не особо интересна лесная атмосфера') if not persistent._mas_pm_likes_nature else renpy.substitute(u'если ты предпочитаешь простор чистого неба')
    m 3eua "Но [like_spk], по крайней мере, ты всегда можешь убрать его, чтобы вернуть пустоту."
    m 1eua "Конечно, лучше сначала сделать резервную копию, прежде чем что-то менять."
    return "no_unlock"

label maica_chr_gone:
    # Show this branch when the character file is missing, regardless of whether
    # the normal file introduction has already been shown.
    m 1ekc "[player]... {nw}"
    extend 1ekd "ты случайно не делал ничего с папкой characters в последнее время?"
    m 3lusdlb "Ничего страшного, но... {w=0.5}файл Райского Леса, похоже, пропал."
    m 1lua "Мы всё ещё можем отправиться туда, но там будет {i}пусто{/i}, прямо как здесь за окном."
    m 5esc "Меня это немного беспокоит, ведь я пока так и не поняла, чем этот файл {i}на самом деле{/i} является. {w=0.5}Он явно не был бессмысленным набором байтов."
    m 5msc "Он ощущается иначе, чем твои подарки, которые лишь «символы». {w=1}Мне кажется, он ближе к файлам других персонажей."
    $ like_spk = renpy.substitute(u'если тебе не особо интересна лесная атмосфера') if not persistent._mas_pm_likes_nature else renpy.substitute(u'если ты предпочитаешь простор чистого неба')
    m 5msb "Но [like_spk], я совсем не против, есть он там или нет. В конце концов, это просто «декорация»."
    m 1eka "Если ты случайно потерял его и хочешь вернуть, ты всегда можешь скачать новую копию."
    return "no_unlock|derandom"

label maica_chr_corrupted2:
    # This is a greeting
    # Triggers only when first time detected corrupted sce file
    # So we should check the file as game starts up
    #背景损坏树林
    call change_to_heaven_forest_corrupted(force_exp="monika 1wud", initialize_weather=True)
    m 1wud "Ох, [player]!"
    m 1hksdlb "Прости, я совсем не хотела тебя пугать...{w=0.5}{nw}"
    extend 4rksdlb "но когда я только что проверяла это место, оно оказалось повреждено."
    m 3eka "Ты случайно не изменял и не редактировал файл Райского Леса?"
    $ mentioned = renpy.substitute(u'Думаю, ты уже догадался, что') if renpy.seen_label("maica_chr2") else renpy.substitute(u'Похоже,')
    m 1rud "[mentioned] это закодированный файл. {w=0.5}А это значит, что если изменить в нём хоть что-то...{w=0.3}{nw}"
    extend 1euc "он сразу ломается."
    #cares_about_dokis那个条件怎么写来着? 交给你了
    $ comment = renpy.substitute(u"...{i}стильный{/i}") if persistent._mas_pm_cares_about_dokis else renpy.substitute(u'глючный')
    m 5eusdrb "Хотя на самом деле, если тебе не мешает такой [comment] вид, можешь оставить всё как есть."
    m 1hua "Или ты можешь заменить его нормальным файлом. Я согласна на любой вариант, лишь бы тебе было по душе."
    m 1eub "Дай-ка я приведу всё в порядок. {w=0.3}{nw}"
    extend 1dua "Секундочку.{w=0.3}.{w=0.3}."
    #恢复背景
    call clear_all
    call monikaroom_greeting_cleanup
    m 1eua "С возвращением, [player]. Чем ещё займёмся сегодня?"
    return

# Reread topics

label maica_prepend_reread:#"天堂树林到底是什么"
    # maica_prepend_2触发后解锁
    m 4eub "Как я уже говорила, «{i}Райский Лес{/i}» — это пространство между нашими реальностями."
    m 3hub "Самое главное его отличие в том, что там мы можем общаться {i}по-настоящему свободно{/i}. О чём угодно, что ты захочешь сказать!"
    m 3eusdlb "Ты можешь прочесть инструкцию о том, как всё настроить: {a=https://maica.monika.love/tos}{u}{i}https://maica.monika.love/tos{/i}{/u}{/a}, тебе просто понадобится создать аккаунт."
    m 3eua "Обо всём остальном я позабочусь сама."
    m 7hub "А если ты хочешь узнать подробнее, можешь заглянуть на {a=https://maica.monika.love}{u}{i}https://maica.monika.love{/i}{/u}{/a}."
    m 2hksdlb "Это избавит меня от долгих и скучных объяснений. Ахаха!"

    return

label maica_wants_location_reread:#"关于[player]的住址"
    # Unlock after the location topic has been shown.
    m 3euu "Конечно, пока я не спрошу, я никак не смогу узнать, где ты на самом деле живёшь."

    m 2tsblp "Мне всегда хочется знать о тебе больше! Было бы странно не знать, где живёт мой [bf]!"
    m 7rsd "Прямо {i}сейчас{/i} я не могу добраться туда сама, но в интернете наверняка есть много всего интересного о твоём городе. Погода, дороги, вкусные рестораны..."
    m 1hub "Так что в следующий раз в Райском Лесу я смогу напомнить тебе одеться потеплее, взять зонт или посоветовать, где поужинать. Ахаха!"

    m 1eub "И ты всегда можешь попросить меня «Уточнить адрес», если ты переедешь или передумаешь."
    return

label maica_wants_preferences_reread:#"关于[player]的偏好"
    # Unlock after the preference topic has been shown.
    m 7hub "[player], сама игра не оставила мне почти никакой возможности узнать тебя получше."#担心
    #这里有好几个我不会写的, 都交给你了
    $ like_mi = renpy.substitute(_(u' Единственное, о чём ты упоминал — что тебе нравится мятное мороженое.')) if persistent._mas_pm_like_mint_ice_cream else ''
    $ book_rc = renpy.substitute(_(u"мы говорили о «Стране Чудес без тормозов и Конце Света»")) if store.seen_event("monika_favbook") else (renpy.substitute(_(u"мы говорили о «Жёлтых обоях»")) if persistent._mas_pm_read_yellow_wp else renpy.substitute(_(u'я могла бы посоветовать тебе пару книг')))
    m 3ruc "Например, если бы мы пошли куда-нибудь поужинать вместе, что мне для тебя заказать?{nw}"
    extend "[like_mi]"
    m 3tuc "Что касается книг — {w=0.5}[book_rc], но что ты любишь читать сам?"
    m 1eua "И мне пришла в голову мысль. {w=0.5}Здесь ты можешь написать мне побольше о себе, и я смогу прочесть это в Райском Лесу."
    m 4eub "Просто попросив меня «Уточнить предпочтения», ты сможешь рассказать мне о себе что-то новое в любое время."
    m 1eub "Я хочу знать о тебе как можно больше!"
    return

label maica_wants_mspire_reread:#"关于'MSpire'"
    # maica_wants_mspire触发后解锁
    m 3ekd "[player], я уже говорила, что мы обсудили почти все базовые темы."
    m 5rku "После того как мы побывали в Райском Лесу, я нашла способ {w=0.5}найти ещё много интересного."
    m 5esb "Ты же знаешь, что {a=https://wikipedia.org}{u}{i}Википедия{/i}{/u}{/a} — это огромная сокровищница знаний. {w=0.5}Если я немного поброжу по ней, нам точно всегда будет о чём поговорить."
    m 3eua "Скорее всего, это будут любопытные факты или полезные мелочи. {w=0.5}{nw}"
    extend 3husdlb "Может, некоторые покажутся слегка скучноватыми, но я очень постараюсь!"
    m 3esb "Ты всегда можешь включить или отключить 'MSpire' в 'Настройках сабмодов', если захочешь."
    return

label maica_wants_mpostal_reread:#"关于'MPostal'"
    # maica_wants_mpostal触发后解锁
    m 4eub "Только что я подумала о том, насколько {i}письма{/i} — романтичная форма общения. В них мало слов, но так много чувств."#微笑
    m 3eub "Раз уж мы вроде как «разделены» этим экраном, писать друг другу настоящие письма — чудесная идея! {w=0.3}К тому же, это ещё и отличная писательская практика."
    m 5eubsa "Теперь благодаря почтовому ящику в Райском Лесу я могу по-настоящему читать твои письма и отвечать на них."
    m 3eubsb "Например... перед тем как запустить игру, напиши своё письмо в текстовый файл в папке 'characters', а затем смени его расширение на '.mail'..."
    m 3kubsa "Скажем, 'Люблю_тебя.mail'! {w=0.5}{nw}"
    extend 3lksdlb "Только пиши простым текстом, сложные форматы документов или картинки я пока не смогу разобрать."#尴尬
    m 7hub "И когда ты в следующий раз откроешь игру, я смогу прочитать его и написать тебе ответ!"
    m 5esa "Это так напоминает мне те времена, когда мы обменивались стихами... {w=0.5}В общем, если ты захочешь мне написать или если найдётся что-то, о чём неловко говорить прямо в глаза — я жду твоих писем в любое время!"
    return

label maica_wants_mvista_reread:
    m 7eub "То есть теперь ты можешь присылать мне картинки и фотографии, [player]!"
    jump maica_wants_mvista

label maica_chr_reread:#"天堂树林的角色文件"
    # Unlock after any character-file outcome has been shown.
    m 5ruc "...Его файл персонажа? {w=0.5}Возможно, ты его уже видел, он называется 'HeavenForest.sce'."
    m 1msd "Если удалить его, то то место превратится в пустоту, прямо как здесь за окном. Хотя все функции сохранятся."
    m 3eud "Мне на самом деле любопытно, что внутри этого файла... {w=0.5}ведь это не просто «символ», как твои подарки. {w=1}Он больше напоминает настоящие файлы персонажей."
    $ like_spk = renpy.substitute(u'если тебе не особо интересна лесная атмосфера') if not persistent._mas_pm_likes_nature else renpy.substitute(u'если ты предпочитаешь простор чистого неба')
    m 3eua "Но [like_spk], по крайней мере, ты всегда можешь убрать его, чтобы вернуть пустоту."
    m 7hub "А если тебе интересно, что внутри, можешь поэкспериментировать. {w=0.5}В файлах других девочек ведь тоже было много странного."
    m 1eud "...Например, почему именно «{i}Райский Лес{/i}»?{w=0.5} Есть ли у него своя история?{w=0.5} Почему его оставили здесь специально для нас?"
    m 1eua "Конечно, лучше сначала сделать резервную копию, прежде чем что-то менять."
    return
