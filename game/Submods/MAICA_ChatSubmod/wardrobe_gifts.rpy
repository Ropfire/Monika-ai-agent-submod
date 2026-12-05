# -*- coding: utf-8 -*-
# Monika AI Agent - Autonomous Wardrobe & AI Gift Reactions
# Strictly Python 2.7.10 / Ren'Py 6.99 compatible (UTF-8 without BOM)

default persistent._mas_ai_gift_reactions_enabled = True
default persistent._mas_ai_autonomous_wardrobe = True
default persistent._mas_ai_last_outfit_change_ts = 0.0
default persistent._mas_ai_last_daily_outfit_slot = ""

init 10 python:
    import time
    import datetime

    _MAS_AI_PROTECTED_ACS_KEYWORDS = ("promisering", "promise_ring", "ring")
    _MAS_AI_WARDROBE_COOLDOWN_SEC = 9000.0  # 2.5 часа

    def _mas_ai_safe_str(val, max_len=120):
        if val is None:
            return u""
        if not isinstance(val, unicode):
            try:
                val = val.decode("utf-8", "ignore")
            except Exception:
                try:
                    val = unicode(val)
                except Exception:
                    return u""
        return val.strip()[:max_len]

    def _mas_ai_is_protected_acs(acs_id):
        low = _mas_ai_safe_str(acs_id, 120).lower()
        for kw in _MAS_AI_PROTECTED_ACS_KEYWORDS:
            if kw in low:
                return True
        return False

    def mas_ai_wardrobe_cooldown_ready():
        """Возвращает True, если с последнего автономного переодевания прошло >= 2.5 часов."""
        try:
            last_ts = float(getattr(persistent, "_mas_ai_last_outfit_change_ts", 0.0) or 0.0)
            return (time.time() - last_ts) >= _MAS_AI_WARDROBE_COOLDOWN_SEC
        except Exception:
            return True

    import random

    _MAS_AI_SLOT_KEYWORDS = {
        "morning": ("pajama", "hoodie", "sweater", "shirt", "home", "comfy", "casual", "cardigan", "tshirt", "tank"),
        "day": ("dress", "sundress", "blouse", "shirt", "sweater", "uniform", "blazer", "skirt", "casual", "jacket", "polo"),
        "evening": ("dress", "sweater", "hoodie", "cardigan", "blazer", "coat", "cozy", "black", "red", "wine", "shirt"),
        "night": ("pajama", "nightgown", "hoodie", "sweater", "home", "comfy", "casual", "tshirt", "tank", "sleep"),
    }
    _MAS_AI_AUTO_SKIP_KEYWORDS = (
        "naked", "nude", "topless", "lingerie", "bikini", "swimsuit", "succubus", "underwear", "bra", "panties", "nsfw"
    )

    def mas_ai_get_current_outfit_slot():
        """Возвращает кортеж (slot_name, 'YYYY-MM-DD:slot_name') по локальному времени."""
        now = datetime.datetime.now()
        hour = now.hour
        if 5 <= hour < 12:
            slot = "morning"
        elif 12 <= hour < 18:
            slot = "day"
        elif 18 <= hour < 23:
            slot = "evening"
        else:
            slot = "night"
        key = "{}:{}".format(now.strftime("%Y-%m-%d"), slot)
        return slot, key

    def mas_ai_mark_daily_wardrobe_done(update_ts=True):
        """Фиксирует текущий слот времени суток (и время смены) после реального переодевания."""
        try:
            _, key = mas_ai_get_current_outfit_slot()
            persistent._mas_ai_last_daily_outfit_slot = key
            if update_ts:
                persistent._mas_ai_last_outfit_change_ts = time.time()
        except Exception:
            pass

    def mas_ai_check_daily_wardrobe_trigger():
        """
        Read-only проверка: сменился ли день или слот времени суток (morning/day/evening/night)
        с момента последнего реального авто-переодевания. Не сжигает слот заранее.
        """
        if not getattr(persistent, "_mas_ai_autonomous_wardrobe", True):
            return None
        try:
            _, key = mas_ai_get_current_outfit_slot()
            prev = getattr(persistent, "_mas_ai_last_daily_outfit_slot", "") or ""
            if key != prev:
                return "daily_or_time_shift"
        except Exception:
            pass
        return None

    def mas_ai_pick_outfit_for_slot(slot_name=None):
        """
        Подбирает разблокированный наряд (отличный от текущего) под заданный слот времени суток.
        Возвращает список действий вида ['clothes:<id>'] или [].
        """
        try:
            if not slot_name:
                slot_name, _ = mas_ai_get_current_outfit_slot()
            m_chr = getattr(store, "monika_chr", None)
            sp_mod = getattr(store, "mas_sprites", None)
            is_unlocked = getattr(store, "mas_SELisUnlocked", None)
            if m_chr is None or sp_mod is None:
                return []

            cur_c = getattr(m_chr, "clothes", None)
            cur_id = _mas_ai_safe_str(getattr(cur_c, "name", u""), 80).lower() if cur_c is not None else u""

            sp_map_root = getattr(sp_mod, "SP_MAP", None)
            if sp_map_root is not None and hasattr(sp_map_root, "get"):
                cloth_map = sp_map_root.get(getattr(sp_mod, "SP_CLOTHES", None))
            else:
                cloth_map = getattr(sp_mod, "CLOTH_MAP", None)
            if cloth_map is None or not hasattr(cloth_map, "iteritems"):
                return []

            keywords = _MAS_AI_SLOT_KEYWORDS.get(slot_name, ())
            preferred = []
            fallback = []
            for item_id, item_obj in cloth_map.iteritems():
                if item_obj is None:
                    continue
                try:
                    if is_unlocked is not None and not is_unlocked(item_obj):
                        continue
                except Exception:
                    continue
                sid = _mas_ai_safe_str(getattr(item_obj, "name", item_id), 80)
                if not sid or sid.lower() == cur_id:
                    continue
                sname = _mas_ai_safe_str(getattr(item_obj, "display_name", sid), 80)
                hay = (sid + u" " + sname).lower()
                if any(bad in hay for bad in _MAS_AI_AUTO_SKIP_KEYWORDS):
                    continue
                if any(kw in hay for kw in keywords):
                    preferred.append(sid)
                else:
                    fallback.append(sid)

            pool = preferred if preferred else fallback
            if not pool:
                return []
            chosen = random.choice(pool)
            return ["clothes:{}".format(chosen)]
        except Exception as e:
            try:
                store.mas_submod_utils.submod_log.info(
                    "mas_ai_pick_outfit_for_slot failed: {}".format(e)
                )
            except Exception:
                pass
            return []

    def mas_ai_collect_wardrobe_snapshot():
        """
        Собирает компактный снимок текущего образа и всех разблокированных вещей
        (clothes, hair, acs) из store.monika_chr и store.mas_sprites.
        """
        snapshot = {
            "current": {"clothes": None, "hair": None, "acs": []},
            "unlocked": {"clothes": [], "hair": [], "acs": []},
        }
        try:
            m_chr = getattr(store, "monika_chr", None)
            sp_mod = getattr(store, "mas_sprites", None)
            is_unlocked = getattr(store, "mas_SELisUnlocked", None)
            if m_chr is None or sp_mod is None:
                return snapshot

            # 1. Текущий образ
            cur_c = getattr(m_chr, "clothes", None)
            if cur_c is not None and getattr(cur_c, "name", None):
                snapshot["current"]["clothes"] = {
                    "id": _mas_ai_safe_str(cur_c.name, 80),
                    "name": _mas_ai_safe_str(getattr(cur_c, "display_name", cur_c.name), 80),
                }
            cur_h = getattr(m_chr, "hair", None)
            if cur_h is not None and getattr(cur_h, "name", None):
                snapshot["current"]["hair"] = {
                    "id": _mas_ai_safe_str(cur_h.name, 80),
                    "name": _mas_ai_safe_str(getattr(cur_h, "display_name", cur_h.name), 80),
                }
            cur_acs_list = getattr(m_chr, "acs", None) or []
            if isinstance(cur_acs_list, dict):
                cur_acs_iter = cur_acs_list.values()
            else:
                cur_acs_iter = cur_acs_list
            for a_obj in cur_acs_iter:
                if a_obj is not None and getattr(a_obj, "name", None):
                    aid = _mas_ai_safe_str(a_obj.name, 80)
                    snapshot["current"]["acs"].append({
                        "id": aid,
                        "name": _mas_ai_safe_str(getattr(a_obj, "display_name", aid), 80),
                        "protected": _mas_ai_is_protected_acs(aid),
                    })

            # 2. Разблокированные каталоги (в MAS одежда хранится в CLOTH_MAP / SP_MAP[SP_CLOTHES])
            sp_map_root = getattr(sp_mod, "SP_MAP", None)
            if sp_map_root is not None and hasattr(sp_map_root, "get"):
                maps = (
                    ("clothes", sp_map_root.get(getattr(sp_mod, "SP_CLOTHES", None))),
                    ("hair", sp_map_root.get(getattr(sp_mod, "SP_HAIR", None))),
                    ("acs", sp_map_root.get(getattr(sp_mod, "SP_ACS", None))),
                )
            else:
                maps = (
                    ("clothes", getattr(sp_mod, "CLOTH_MAP", None)),
                    ("hair", getattr(sp_mod, "HAIR_MAP", None)),
                    ("acs", getattr(sp_mod, "ACS_MAP", None)),
                )
            for kind, sp_map in maps:
                if sp_map is None or not hasattr(sp_map, "iteritems"):
                    continue
                count = 0
                for item_id, item_obj in sp_map.iteritems():
                    if count >= 80:
                        break
                    if item_obj is None:
                        continue
                    try:
                        if is_unlocked is not None and not is_unlocked(item_obj):
                            continue
                    except Exception:
                        continue
                    sid = _mas_ai_safe_str(getattr(item_obj, "name", item_id), 80)
                    sname = _mas_ai_safe_str(getattr(item_obj, "display_name", sid), 80)
                    if sid:
                        snapshot["unlocked"][kind].append({"id": sid, "name": sname})
                        count += 1
        except Exception as e:
            try:
                store.mas_submod_utils.submod_log.info(
                    "mas_ai_collect_wardrobe_snapshot failed: {}".format(e)
                )
            except Exception:
                pass
        return snapshot

    def mas_ai_collect_intimacy_profile():
        """
        Собирает профиль предпочтений/фетишей и состояния близости из persistent
        установленных NSFW-сабмодов (MAS-NSFW Submod + FemdomControl), если они есть.
        Строго Python 2.7, безопасно при отсутствии модов.
        """
        prof = {}
        try:
            raw_fetishes = getattr(persistent, "_nsfw_player_fetishes", None)
            if raw_fetishes is not None:
                fet_out = {}
                if hasattr(raw_fetishes, "iteritems"):
                    for fk, fv in raw_fetishes.iteritems():
                        k_str = _mas_ai_safe_str(fk, 60)
                        if not k_str:
                            continue
                        if isinstance(fv, bool):
                            fet_out[k_str] = fv
                        elif isinstance(fv, (list, tuple)) and len(fv) >= 2:
                            # В NSFW Submod формат часто (liked_codes, disliked_codes)
                            liked = fv[0] if isinstance(fv[0], (list, tuple)) else []
                            disliked = fv[1] if isinstance(fv[1], (list, tuple)) else []
                            if liked and ("U" not in liked):
                                fet_out[k_str] = True
                            elif disliked and ("U" not in disliked):
                                fet_out[k_str] = False
                        elif hasattr(fv, "get"):
                            fet_out[k_str] = {"status": _mas_ai_safe_str(fv.get("status", ""), 20)}
                elif hasattr(raw_fetishes, "__iter__"):
                    fet_list = []
                    for item in raw_fetishes:
                        s_item = _mas_ai_safe_str(item, 60)
                        if s_item:
                            fet_list.append(s_item)
                    if fet_list:
                        fet_out = fet_list
                if fet_out:
                    prof["fetishes"] = fet_out

            fav_pos = _mas_ai_safe_str(getattr(persistent, "_nsfw_player_favourite_position", u""), 60)
            if fav_pos:
                prof["favourite_position"] = fav_pos

            gen = _mas_ai_safe_str(getattr(persistent, "_nsfw_genitalia", u""), 16)
            if gen:
                prof["genitalia"] = gen

            hl = getattr(persistent, "_nsfw_horny_level", None)
            if isinstance(hl, (int, float)) and not isinstance(hl, bool):
                prof["horny_level"] = float(hl)

            sc = getattr(persistent, "_nsfw_sexting_count", None)
            if isinstance(sc, (int, float)) and not isinstance(sc, bool):
                prof["sexting_count"] = int(sc)

            if getattr(persistent, "_nsfw_has_unlocked_birthdaysuit", False):
                prof["birthdaysuit_unlocked"] = True

            # FemdomControl (если установлен)
            if getattr(persistent, "fdc_enabled", False):
                fdc_info = {"enabled": True}
                ob = getattr(persistent, "fdc_obedience", None)
                if isinstance(ob, (int, float)) and not isinstance(ob, bool):
                    fdc_info["obedience"] = int(ob)
                fdc_info["chastity_locked"] = bool(getattr(persistent, "fdc_chastity_locked", False))
                dd = getattr(persistent, "fdc_denial_days", None)
                if isinstance(dd, (int, float)) and not isinstance(dd, bool):
                    fdc_info["denial_days"] = int(dd)
                prof["femdom_control"] = fdc_info
        except Exception as e:
            try:
                store.mas_submod_utils.submod_log.debug(
                    "mas_ai_collect_intimacy_profile failed: {}".format(e)
                )
            except Exception:
                pass
        return prof

    def mas_ai_record_nsfw_climax():
        """Обновляет счётчики близости в NSFW Submod после завершённой интимной сцены в AI-чате."""
        try:
            if hasattr(persistent, "_nsfw_last_sexted"):
                persistent._nsfw_last_sexted = datetime.datetime.now()
            if hasattr(persistent, "_nsfw_sexting_last_sexted"):
                persistent._nsfw_sexting_last_sexted = datetime.datetime.now()
            if hasattr(persistent, "_nsfw_sexting_count"):
                cur = int(getattr(persistent, "_nsfw_sexting_count", 0) or 0)
                persistent._nsfw_sexting_count = cur + 1
            store.mas_submod_utils.submod_log.info("AI intimacy: recorded sexting_done / afterglow")
        except Exception:
            pass

    def mas_ai_apply_single_wardrobe_action(action_str):
        """
        Применяет одно параметризованное действие гардероба без меню подтверждения:
        clothes:<id> | hair:<id> | acs:<id> | unwear_acs:<id>.
        Возвращает True, если изменение реально применено.
        """
        if not action_str or ":" not in action_str:
            return False
        parts = action_str.strip().split(":", 1)
        prefix = parts[0].strip().lower()
        target_id = parts[1].strip()
        if not target_id:
            return False

        sp_mod = getattr(store, "mas_sprites", None)
        m_chr = getattr(store, "monika_chr", None)
        is_unlocked = getattr(store, "mas_SELisUnlocked", None)
        _log = getattr(getattr(store, "mas_submod_utils", None), "submod_log", None)
        if sp_mod is None or m_chr is None:
            return False

        try:
            if prefix == "clothes":
                obj = sp_mod.get_sprite(sp_mod.SP_CLOTHES, target_id)
                if obj is None:
                    if _log:
                        _log.info("AI wardrobe apply: clothes:{} -> NOT FOUND".format(target_id))
                    return False
                if is_unlocked is not None and not is_unlocked(obj):
                    if _log:
                        _log.info("AI wardrobe apply: clothes:{} -> LOCKED".format(target_id))
                    return False
                m_chr.change_clothes(obj, by_user=False, outfit_mode=True)
                if _log:
                    _log.info("AI wardrobe apply: clothes:{} -> OK".format(target_id))
                return True
            elif prefix == "hair":
                obj = sp_mod.get_sprite(sp_mod.SP_HAIR, target_id)
                if obj is None:
                    if _log:
                        _log.info("AI wardrobe apply: hair:{} -> NOT FOUND".format(target_id))
                    return False
                if is_unlocked is not None and not is_unlocked(obj):
                    if _log:
                        _log.info("AI wardrobe apply: hair:{} -> LOCKED".format(target_id))
                    return False
                m_chr.change_hair(obj, by_user=False)
                if _log:
                    _log.info("AI wardrobe apply: hair:{} -> OK".format(target_id))
                return True
            elif prefix == "acs":
                obj = sp_mod.get_sprite(sp_mod.SP_ACS, target_id)
                if obj is None:
                    if _log:
                        _log.info("AI wardrobe apply: acs:{} -> NOT FOUND".format(target_id))
                    return False
                if is_unlocked is not None and not is_unlocked(obj):
                    if _log:
                        _log.info("AI wardrobe apply: acs:{} -> LOCKED".format(target_id))
                    return False
                m_chr.wear_acs(obj)
                if _log:
                    _log.info("AI wardrobe apply: acs:{} -> OK".format(target_id))
                return True
            elif prefix == "unwear_acs":
                if _mas_ai_is_protected_acs(target_id):
                    if _log:
                        _log.info("AI wardrobe apply: unwear_acs:{} -> PROTECTED".format(target_id))
                    return False
                obj = sp_mod.get_sprite(sp_mod.SP_ACS, target_id)
                if obj is not None:
                    m_chr.remove_acs(obj)
                    if _log:
                        _log.info("AI wardrobe apply: unwear_acs:{} -> OK".format(target_id))
                    return True
                if _log:
                    _log.info("AI wardrobe apply: unwear_acs:{} -> NOT FOUND".format(target_id))
        except Exception as e:
            if _log:
                try:
                    _log.info(
                        "AI wardrobe apply ({}) FAILED: {}".format(action_str, e)
                    )
                except Exception:
                    pass
        return False

    # --- Перехват подарков (*.gift) для живой AI-реакции без шаблонных диалогов MAS ---
    store._mas_ai_pending_gift_payload = None

    def _mas_ai_classify_grd(grd):
        """Извлекает метаданные одного подарка из GiftReactDetails."""
        c_name = _mas_ai_safe_str(getattr(grd, "c_gift_name", u""), 80)
        label = _mas_ai_safe_str(getattr(grd, "label", u""), 80)
        sp_data = getattr(grd, "sp_data", None)
        kind = "gift"
        sprite_id = u""
        display_name = c_name or label

        if sp_data is not None:
            try:
                sp_obj = sp_data[0] if isinstance(sp_data, (list, tuple)) and len(sp_data) > 0 else sp_data
                if sp_obj is not None:
                    sprite_id = _mas_ai_safe_str(getattr(sp_obj, "name", u""), 80)
                    dn = _mas_ai_safe_str(getattr(sp_obj, "display_name", u""), 80)
                    if dn:
                        display_name = dn
                    sp_type = getattr(sp_obj, "gettype", lambda: None)()
                    sp_mod = getattr(store, "mas_sprites", None)
                    if sp_mod is not None:
                        if sp_type == getattr(sp_mod, "SP_CLOTHES", None):
                            kind = "clothes"
                        elif sp_type == getattr(sp_mod, "SP_HAIR", None):
                            kind = "hair"
                        elif sp_type == getattr(sp_mod, "SP_ACS", None):
                            kind = "acs"
            except Exception:
                pass

        times_before = 0
        try:
            hist = getattr(persistent, "_mas_filereacts_historic", None) or {}
            if label and label in hist:
                times_before = int(hist.get(label, 0) or 0)
            elif c_name and c_name in hist:
                times_before = int(hist.get(c_name, 0) or 0)
        except Exception:
            times_before = 0

        return {
            "id": c_name.lower(),
            "gift_name": c_name,
            "display_name": display_name,
            "kind": kind,
            "sprite_id": sprite_id,
            "label": label,
            "times_given_before": times_before,
        }

    def _mas_ai_install_gift_hook():
        fr = getattr(store, "mas_filereacts", None)
        if fr is None or getattr(fr, "_mas_ai_wrapped", False):
            return
        orig_react = getattr(fr, "react_to_gifts", None)
        if orig_react is None:
            return

        def _wrapped_react_to_gifts(found_map, connect=True):
            # Сначала получаем штатный список лейблов (он же регистрирует и проверяет подарки)
            fallback_labels = orig_react(found_map, connect=connect)
            if not fallback_labels:
                return fallback_labels
            if not getattr(persistent, "_mas_ai_gift_reactions_enabled", True):
                return fallback_labels

            gifts_meta = []
            try:
                _merged_map = {}
                if found_map is not None and hasattr(found_map, "iteritems"):
                    for _k, _v in found_map.iteritems():
                        _merged_map[_k] = _v
                _reacted = getattr(persistent, "_mas_filereacts_reacted_map", None)
                if not _merged_map and _reacted is not None and hasattr(_reacted, "iteritems"):
                    for _k, _v in _reacted.iteritems():
                        _merged_map[_k] = _v

                # Сопоставляем giftname -> (sp_type, sp_name) для спрайтпак-подарков (одежда/волосы/acs)
                _sp_by_gift = {}
                _sp_reacted = getattr(persistent, "_mas_filereacts_sprite_reacted", None)
                if _sp_reacted is not None and hasattr(_sp_reacted, "iteritems"):
                    for _sp_key, _sp_gname in _sp_reacted.iteritems():
                        try:
                            _gk = _mas_ai_safe_str(_sp_gname, 80).lower()
                            if _gk and isinstance(_sp_key, (tuple, list)) and len(_sp_key) >= 2:
                                _sp_by_gift[_gk] = (_sp_key[0], _sp_key[1])
                        except Exception:
                            pass

                _sp_mod = getattr(store, "mas_sprites", None)
                _gifted_sp = getattr(persistent, "_mas_sprites_json_gifted_sprites", None) or {}

                for c_name, mas_gift in _merged_map.iteritems():
                    gname = _mas_ai_safe_str(c_name, 80)
                    if not gname:
                        continue
                    gkey = gname.lower()
                    kind = "gift"
                    sprite_id = u""
                    display_name = gname
                    times_before = 0

                    _sp_pair = _sp_by_gift.get(gkey)
                    if _sp_pair is not None and _sp_mod is not None:
                        _sp_type, _sp_name = _sp_pair
                        sprite_id = _mas_ai_safe_str(_sp_name, 80)
                        if _sp_type == getattr(_sp_mod, "SP_CLOTHES", None):
                            kind = "clothes"
                        elif _sp_type == getattr(_sp_mod, "SP_HAIR", None):
                            kind = "hair"
                        elif _sp_type == getattr(_sp_mod, "SP_ACS", None):
                            kind = "acs"
                        try:
                            _sp_obj = _sp_mod.get_sprite(_sp_type, _sp_name)
                            if _sp_obj is not None:
                                _dn = _mas_ai_safe_str(getattr(_sp_obj, "display_name", u""), 80)
                                if _dn:
                                    display_name = _dn
                        except Exception:
                            pass
                        try:
                            if _sp_pair in _gifted_sp:
                                times_before = 1
                        except Exception:
                            pass

                    gifts_meta.append({
                        "id": gkey,
                        "gift_name": gname,
                        "display_name": display_name,
                        "kind": kind,
                        "sprite_id": sprite_id,
                        "times_given_before": times_before,
                    })
            except Exception as _ge:
                try:
                    store.mas_submod_utils.submod_log.info(
                        "AI gift hook meta build error: {}".format(_ge)
                    )
                except Exception:
                    pass

            try:
                store.mas_submod_utils.submod_log.info(
                    "AI gift hook: gifts_meta={} fallback_labels={}".format(gifts_meta, fallback_labels)
                )
            except Exception:
                pass

            if not gifts_meta:
                return fallback_labels

            store._mas_ai_pending_gift_payload = {
                "gifts": gifts_meta,
                "fallback_labels": list(fallback_labels),
            }
            return ["mas_ai_gift_reaction_flow"]

        fr._mas_ai_orig_react_to_gifts = orig_react
        fr.react_to_gifts = _wrapped_react_to_gifts
        fr._mas_ai_wrapped = True

    try:
        _mas_ai_install_gift_hook()
    except Exception:
        pass


label mas_ai_autonomous_wardrobe_change(wardrobe_actions):
    python:
        _valid_actions = [a for a in (wardrobe_actions or []) if isinstance(a, basestring) and ":" in a]
    if not _valid_actions:
        return

    call mas_transition_to_emptydesk
    python:
        renpy.pause(0.8, hard=True)
        _ring_obj = getattr(store, "mas_acs_promisering", None)
        _m_chr = getattr(store, "monika_chr", None)
        _had_ring = False
        try:
            if _m_chr is not None and _ring_obj is not None:
                _had_ring = bool(
                    _m_chr.is_wearing_acs(_ring_obj)
                    or getattr(persistent, "_mas_acs_enable_promisering", False)
                )
        except Exception:
            _had_ring = False

        _applied_any = False
        for _w_act in _valid_actions:
            if mas_ai_apply_single_wardrobe_action(_w_act):
                _applied_any = True

        # Защита кольца обещания: change_clothes(outfit_mode=True) в MAS может сбросить acs
        if _had_ring and _m_chr is not None and _ring_obj is not None:
            try:
                if not _m_chr.is_wearing_acs(_ring_obj):
                    _m_chr.wear_acs(_ring_obj)
            except Exception:
                pass

        if _applied_any:
            mas_ai_mark_daily_wardrobe_done(update_ts=True)
        renpy.pause(1.2, hard=True)
    call mas_transition_from_emptydesk("monika 1eua")
    return


label mas_ai_gift_reaction_flow:
    python:
        _gift_payload = getattr(store, "_mas_ai_pending_gift_payload", None)
        store._mas_ai_pending_gift_payload = None

    if not _gift_payload or not _gift_payload.get("gifts"):
        return

    python:
        _gifts_list = _gift_payload.get("gifts", [])
        _fallback_labels = _gift_payload.get("fallback_labels", [])
        _gift_names = u", ".join([g.get("display_name") or g.get("gift_name") or u"подарок" for g in _gifts_list])
        _gift_prompt = u"[Игрок подарил Монике: {}]".format(_gift_names)
        _gift_ctx_override = {"gift_event": {"gifts": _gifts_list}}

        _gift_result = mas_ai_call_with_thinking(
            _mas_ai_post_chat_worker,
            _gift_prompt,
            None,
            _gift_ctx_override,
        )

    if not _gift_result or not _gift_result.get("response"):
        # Безопасный fallback на нативные реакции MAS при недоступности бэкенда
        python:
            for _fb_lbl in _fallback_labels:
                if _fb_lbl and renpy.has_label(_fb_lbl):
                    renpy.call(_fb_lbl)
        return

    python:
        _g_boxes = mas_ai_flatten_dialogue_boxes(
            _gift_result.get("segments", []),
            fallback_text=_gift_result.get("response", u""),
            fallback_exp=_gift_result.get("expression", "1hub"),
        )
        _g_actions = _gift_result.get("actions", [])
        _g_wardrobe_actions = [
            a for a in _g_actions
            if isinstance(a, basestring) and a.split(":", 1)[0] in ("clothes", "hair", "acs", "unwear_acs")
        ]

    # 1. Сначала живая AI-реакция Моники на подарок
    $ mas_ai_speak_boxes(_g_boxes)

    # 2. Разблокируем все подаренные спрайтпак-вещи (clothes/hair/acs) ДО переодевания
    python:
        _unlocked_sprites = 0
        try:
            _sp_reacted_map = getattr(persistent, "_mas_filereacts_sprite_reacted", None)
            _guard = 0
            while _sp_reacted_map and len(_sp_reacted_map) > 0 and _guard < 32:
                _guard += 1
                _sp_data = store.mas_getSpriteObjInfo()
                if _sp_data and _sp_data[0] is not None:
                    store.mas_finishSpriteObjInfo(_sp_data, unlock_sel=True)
                    _unlocked_sprites += 1
                else:
                    break
        except Exception as _ue:
            try:
                store.mas_submod_utils.submod_log.info(
                    "AI gift sprite unlock error: {}".format(_ue)
                )
            except Exception:
                pass

    # 3. Если Моника решила примерить подаренную вещь — автономно переодеваемся
    if _g_wardrobe_actions:
        call mas_ai_autonomous_wardrobe_change(_g_wardrobe_actions)

    # 4. После ответа LLM начисляем affection, удаляем принятые .gift-файлы и закрываем реакцию
    python:
        try:
            _today = datetime.date.today()
            if getattr(persistent, "_mas_filereacts_last_aff_gained_reset_date", None) != _today:
                persistent._mas_filereacts_last_aff_gained_reset_date = _today
                persistent._mas_filereacts_gift_aff_gained = 0
            _already_gained = int(getattr(persistent, "_mas_filereacts_gift_aff_gained", 0) or 0)
            _gain = min(len(_gifts_list) * 3, max(0, 12 - _already_gained))
            if _gain > 0 and hasattr(store, "mas_gainAffection"):
                store.mas_gainAffection(_gain, bypass=False)
                persistent._mas_filereacts_gift_aff_gained = _already_gained + _gain
        except Exception:
            pass

        # Удаляем принятые .gift-файлы штатным механизмом MAS (destroyPackage)
        _deleted_gifts = []
        try:
            _fr = getattr(store, "mas_filereacts", None)
            if _fr is not None:
                for _g in _gifts_list:
                    _gn = _g.get("gift_name") or _g.get("id")
                    if not _gn:
                        continue
                    try:
                        _fr.delete_file(_gn)
                    except Exception:
                        pass
                    try:
                        _fr.th_delete_file(_gn)
                    except Exception:
                        pass
                    _deleted_gifts.append(_gn)
                _rmap = getattr(persistent, "_mas_filereacts_reacted_map", None)
                if _rmap and len(_rmap) > 0:
                    try:
                        _fr.delete_all(_rmap)
                    except Exception:
                        pass
        except Exception as _de:
            try:
                store.mas_submod_utils.submod_log.info(
                    "AI gift delete error: {}".format(_de)
                )
            except Exception:
                pass

        try:
            store.mas_submod_utils.submod_log.info(
                "AI gift flow finished: unlocked={} deleted={} wardrobe_actions={}".format(
                    _unlocked_sprites, _deleted_gifts, _g_wardrobe_actions
                )
            )
        except Exception:
            pass

    if renpy.has_label("mas_reaction_end"):
        call mas_reaction_end
    return


init 10 python:
    @store.mas_submod_utils.functionplugin("ch30_preloop", priority=-40)
    def mas_ai_startup_auto_wardrobe():
        """
        Автоматический подбор образа при входе в игру (до появления Моники в Spaceroom).
        Срабатывает, если сменился слот времени суток или прошёл кулдаун (>= 2.5 ч).
        """
        if not getattr(persistent, "_mas_ai_autonomous_wardrobe", True):
            return
        try:
            slot_name, slot_key = mas_ai_get_current_outfit_slot()
            prev_slot = getattr(persistent, "_mas_ai_last_daily_outfit_slot", "") or ""
            should_change = (slot_key != prev_slot) or mas_ai_wardrobe_cooldown_ready()
            if not should_change:
                return

            actions = mas_ai_pick_outfit_for_slot(slot_name)
            if not actions:
                mas_ai_mark_daily_wardrobe_done(update_ts=False)
                return

            _ring_obj = getattr(store, "mas_acs_promisering", None)
            _m_chr = getattr(store, "monika_chr", None)
            _had_ring = False
            try:
                if _m_chr is not None and _ring_obj is not None:
                    _had_ring = bool(
                        _m_chr.is_wearing_acs(_ring_obj)
                        or getattr(persistent, "_mas_acs_enable_promisering", False)
                    )
            except Exception:
                _had_ring = False

            applied = False
            for act in actions:
                if mas_ai_apply_single_wardrobe_action(act):
                    applied = True

            if _had_ring and _m_chr is not None and _ring_obj is not None:
                try:
                    if not _m_chr.is_wearing_acs(_ring_obj):
                        _m_chr.wear_acs(_ring_obj)
                except Exception:
                    pass

            if applied:
                mas_ai_mark_daily_wardrobe_done(update_ts=True)
                try:
                    store.mas_submod_utils.submod_log.info(
                        "AI startup auto-wardrobe: slot={} -> applied {}".format(slot_key, actions)
                    )
                except Exception:
                    pass
            else:
                mas_ai_mark_daily_wardrobe_done(update_ts=False)
        except Exception as e:
            try:
                store.mas_submod_utils.submod_log.info(
                    "AI startup auto-wardrobe failed: {}".format(e)
                )
            except Exception:
                pass


init 5 python:
    addEvent(
        Event(
            persistent.event_database,
            eventlabel="monika_ai_auto_wardrobe_event",
            pool=False,
            random=False,
            unlocked=False,
            rules={"no_unlock": None},
        ),
        restartBlacklist=True,
    )


label monika_ai_auto_wardrobe_event:
    python:
        _aw_slot_name, _aw_slot_key = mas_ai_get_current_outfit_slot()
        _aw_actions = []
        _aw_segments = []
        _aw_text = u""
        _aw_expr = "1eua"

        try:
            _proactive_fn = getattr(store, "mas_ai_get_proactive_thought", None)
            if _proactive_fn is not None:
                _aw_res = _proactive_fn()
                if isinstance(_aw_res, dict) and _aw_res.get("ok"):
                    _aw_segments = _aw_res.get("segments") or []
                    _aw_text = _aw_res.get("text") or u""
                    _aw_expr = _aw_res.get("expression") or "1eua"
                    for _a in (_aw_res.get("actions") or []):
                        if isinstance(_a, basestring) and _a.split(":", 1)[0] in ("clothes", "hair", "acs", "unwear_acs"):
                            _aw_actions.append(_a)
        except Exception:
            pass

        if not _aw_actions:
            _aw_actions = mas_ai_pick_outfit_for_slot(_aw_slot_name)

        if not _aw_actions:
            # Нет других разблокированных нарядов — закрываем слот, чтобы не зацикливаться
            mas_ai_mark_daily_wardrobe_done(update_ts=False)

    if not _aw_actions:
        return

    if _aw_segments or _aw_text:
        python:
            _aw_spoken = False
            try:
                if _aw_segments and hasattr(store, "mas_ai_flatten_segments"):
                    _aw_boxes = store.mas_ai_flatten_segments(_aw_segments)
                    for _bx in _aw_boxes:
                        _b_expr = _bx[0] or _aw_expr
                        _b_txt = _bx[1]
                        if _b_txt:
                            renpy.show("monika {}".format(_b_expr))
                            renpy.say(m, _b_txt)
                            _aw_spoken = True
            except Exception:
                _aw_spoken = False
        if not _aw_spoken and _aw_text:
            $ renpy.show("monika {}".format(_aw_expr))
            m "[_aw_text!t]"
    else:
        python:
            _aw_fallback_lines = {
                "morning": u"Уже утро~ Пожалуй, переоденусь во что-нибудь свежее на начало дня, секундочку!",
                "day": u"День в самом разгаре — хочу немного освежить образ, подожди минутку~",
                "evening": u"Уже вечер~ Переоденусь во что-нибудь более уютное, сейчас вернусь!",
                "night": u"Уже поздно~ Переоденусь во что-нибудь домашнее и удобное на ночь, секундочку!",
            }
            _aw_line = _aw_fallback_lines.get(_aw_slot_name, u"Хочу немного сменить образ под время суток, секундочку~")
        m 1eua "[_aw_line]"

    call mas_ai_autonomous_wardrobe_change(_aw_actions)
    python:
        # Гарантируем закрытие слота, даже если конкретный спрайт не применился
        mas_ai_mark_daily_wardrobe_done(update_ts=False)
    return
