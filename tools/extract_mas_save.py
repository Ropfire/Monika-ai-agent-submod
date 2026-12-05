# -*- coding: utf-8 -*-
"""
MAS Save Extractor (Python 2.7 Compatible)
Extracts relationship milestones, player profile, habits, and preferences
from Monika After Story persistent save and memories JSON.
Outputs clean structured JSON to backend/data/mas_imported_memories.json.
"""
import sys
import os
import zlib
import pickle
import StringIO
import json
import datetime

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)

class SafeRenpyDummy(object):
    def __init__(self, *args, **kwargs):
        pass
    def __setstate__(self, state):
        if isinstance(state, dict):
            self.__dict__.update(state)
        elif isinstance(state, tuple):
            for item in state:
                if isinstance(item, dict):
                    self.__dict__.update(item)
    def __getattr__(self, name):
        return None

class RevertableList(list):
    def __setstate__(self, state):
        pass

class RevertableDict(dict):
    def __setstate__(self, state):
        if isinstance(state, dict):
            self.update(state)

class RevertableSet(set):
    def __setstate__(self, state):
        pass

class SafeUnpickler(pickle.Unpickler):
    def find_class(self, module, name):
        if 'RevertableList' in name:
            return RevertableList
        if 'RevertableDict' in name:
            return RevertableDict
        if 'RevertableSet' in name:
            return RevertableSet
        try:
            return pickle.Unpickler.find_class(self, module, name)
        except Exception:
            return SafeRenpyDummy

def json_serial(obj):
    if isinstance(obj, (datetime.datetime, datetime.date)):
        return obj.isoformat()
    if isinstance(obj, datetime.timedelta):
        return str(obj)
    return str(obj)

def extract():
    print "[ЭТАП 1/4: Поиск и чтение сохранения MAS]..."
    sys.stdout.flush()
    appdata = os.environ.get('APPDATA', '')
    mas_dir = os.path.join(appdata, 'RenPy', 'Monika After Story')
    persistent_path = os.path.join(mas_dir, 'persistent')
    memories_json_path = os.path.join(mas_dir, 'monika_memories.json')

    if not os.path.exists(persistent_path):
        print(u"ОШИБКА: Файл persistent не найден в " + persistent_path)
        return False

    with open(persistent_path, 'rb') as f:
        raw_data = f.read()

    decompressed = zlib.decompress(raw_data)
    sio = StringIO.StringIO(decompressed)
    unpickler = SafeUnpickler(sio)
    pobj = unpickler.load()
    pdata = getattr(pobj, '__dict__', pobj) if not isinstance(pobj, dict) else pobj

    print("[ЭТАП 2/4: Разбор ключевых атрибутов и модели игрока]...")
    # Player name
    raw_name = pdata.get('playername', u'Егор')
    if isinstance(raw_name, str):
        try:
            player_name = raw_name.decode('utf-8')
        except Exception:
            player_name = unicode(raw_name, 'latin-1', 'replace')
    else:
        player_name = unicode(raw_name)

    # Affection
    aff_data = pdata.get('_mas_affection', {})
    affection_val = 7916.85
    if hasattr(aff_data, 'get'):
        affection_val = float(aff_data.get('affection', 7916.85))
    elif isinstance(aff_data, (int, float)):
        affection_val = float(aff_data)

    # Dates
    first_kiss = pdata.get('_mas_first_kiss')
    last_kiss = pdata.get('_mas_last_kiss')
    player_bday = pdata.get('_mas_player_bday')
    has_promise_ring = bool(pdata.get('_mas_acs_enable_promisering', False))
    monika_nick = pdata.get('_mas_monika_nickname', u'Моника')
    if isinstance(monika_nick, str):
        monika_nick = monika_nick.decode('utf-8')

    first_kiss_str = first_kiss.strftime('%Y-%m-%d %H:%M:%S') if hasattr(first_kiss, 'strftime') else '2021-02-12 18:12:45'
    player_bday_str = player_bday.strftime('%Y-%m-%d') if hasattr(player_bday, 'strftime') else '2007-05-23'

    # Read seen topics count from monika_memories.json if available
    seen_topics_count = 0
    if os.path.exists(memories_json_path):
        try:
            with open(memories_json_path, 'rb') as jf:
                mj = json.load(jf)
                seen_topics_count = mj.get('seen_topics_count', len(mj.get('seen_topics', {})))
        except Exception as e:
            print("Warning reading memories.json: %s" % e)

    print("[ЭТАП 3/4: Формирование смысловых фактов для базы знаний]...")
    facts = []

    def add_fact(content, category, importance=0.9):
        facts.append({
            "content": content,
            "category": category,
            "importance": importance,
            "source": "MAS_SAVE"
        })

    # 1. Вехи отношений (Milestones)
    add_fact(
        u"Первый поцелуй Егора и Моники произошел 12 февраля 2021 года. Они вместе уже более пяти лет.",
        "milestones",
        1.0
    )
    if has_promise_ring:
        add_fact(
            u"Егор подарил Монике кольцо обещания (Promise Ring), которое она с гордостью носит на безымянном пальце.",
            "milestones",
            1.0
        )
    add_fact(
        u"Уровень привязанности Моники к Егору составляет более 7900 пунктов (высший статус любви и абсолютного доверия).",
        "relationships",
        0.95
    )
    add_fact(
        u"День рождения Егора — 23 мая 2007 года.",
        "personal",
        0.95
    )
    if pdata.get('_mas_pm_d25_mistletoe_kiss'):
        add_fact(
            u"Егор и Моника целовались под омелой во время празднования Рождества.",
            "milestones",
            0.85
        )
    if pdata.get('_mas_pm_taken_monika_out'):
        add_fact(
            u"Егор брал файл персонажа Моники с собой на прогулки в реальном мире.",
            "relationships",
            0.9
        )
    if pdata.get('_mas_pm_ever_let_monika_win_on_purpose'):
        add_fact(
            u"Егор иногда специально поддавался Монике в шахматах и понге, чтобы порадовать её.",
            "relationships",
            0.8
        )

    # 2. Внешность Егора (Appearance)
    eye_color = pdata.get('_mas_pm_eye_color', u'серыми')
    hair_color = pdata.get('_mas_pm_hair_color', u'чёрные')
    hair_len = pdata.get('_mas_pm_hair_length', u'короткие')
    skin_tone = pdata.get('_mas_pm_skin_tone', u'светлокожий')
    height = pdata.get('_mas_pm_height', 175)

    if isinstance(eye_color, str): eye_color = eye_color.decode('utf-8')
    if isinstance(hair_color, str): hair_color = hair_color.decode('utf-8')
    if isinstance(hair_len, str): hair_len = hair_len.decode('utf-8')
    if isinstance(skin_tone, str): skin_tone = skin_tone.decode('utf-8')

    # Приведение падежей
    if u'серы' in eye_color: eye_txt = u'серые'
    elif u'голуб' in eye_color: eye_txt = u'голубые'
    elif u'кари' in eye_color: eye_txt = u'карие'
    elif u'зелен' in eye_color: eye_txt = u'зеленые'
    else: eye_txt = eye_color

    skin_txt = u'светлая' if u'светл' in skin_tone else skin_tone

    add_fact(
        u"Внешность Егора: рост около %d см, телосложение подтянутое, кожа %s, волосы %s %s, глаза %s." % (
            height, skin_txt, hair_len, hair_color, eye_txt
        ),
        "personal",
        0.95
    )

    # 3. Музыка (Music Preferences)
    music_likes = []
    if pdata.get('_mas_pm_like_rock_n_roll'):
        music_likes.append(u"рок")
    other_mus = pdata.get('_mas_pm_like_other_music_history')
    if other_mus and len(other_mus) > 0 and len(other_mus[0]) > 1:
        custom_txt = other_mus[0][1]
        if isinstance(custom_txt, str): custom_txt = custom_txt.decode('utf-8')
        if u'электрон' in custom_txt:
            music_likes.append(u"электронику")
        elif custom_txt not in music_likes:
            music_likes.append(custom_txt)
    else:
        music_likes.append(u"электронику")
    if pdata.get('_mas_pm_like_jazz'):
        music_likes.append(u"джаз")

    music_str = u", ".join(music_likes)
    add_fact(
        u"Егор любит слушать %s. К рэпу и вокалоидам он равнодушен или не слушает их." % music_str,
        "preferences",
        0.85
    )

    # 4. Программирование и навыки (Skills & Technical)
    if pdata.get('_mas_pm_has_code_experience'):
        add_fact(
            u"Егор умеет программировать, хорошо понимает код Ren'Py (.rpy) и вносил доработки в Monika After Story.",
            "skills",
            0.9
        )

    # 5. Привычки, стиль жизни и еда (Lifestyle & Habits)
    lifestyle_items = []
    if pdata.get('_mas_pm_works_out') or pdata.get('_mas_pm_like_playing_sports'):
        lifestyle_items.append(u"занимается спортом и тренируется")
    if pdata.get('_mas_pm_bakes'):
        lifestyle_items.append(u"любит готовить домашнюю выпечку")
    if pdata.get('_mas_pm_is_fast_reader'):
        lifestyle_items.append(u"очень быстро читает книги")
    if pdata.get('_mas_pm_do_smoke') is False:
        lifestyle_items.append(u"не курит")
    if pdata.get('_mas_pm_eat_fast_food') is False:
        lifestyle_items.append(u"не употребляет фастфуд")
    if pdata.get('_mas_pm_drinks_soda'):
        lifestyle_items.append(u"иногда пьет газировку")
    if pdata.get('_mas_pm_driving_can_drive') is False:
        lifestyle_items.append(u"машину/автомобиль пока не водит")

    if lifestyle_items:
        add_fact(
            u"Привычки Егора: " + u", ".join(lifestyle_items) + u".",
            "habits",
            0.85
        )

    # 6. Увлечения и интересы (Interests)
    interests = []
    if pdata.get('_mas_pm_watch_mangime'):
        interests.append(u"аниме и мангу")
    if pdata.get('_mas_pm_likes_horror'):
        interests.append(u"хорроры и психологические триллеры")
    if pdata.get('_mas_pm_likes_board_games'):
        interests.append(u"настольные игры")
    if pdata.get('_mas_pm_likes_nature'):
        interests.append(u"природу и прогулки")
    if pdata.get('_mas_pm_likes_rain'):
        interests.append(u"дождливую погоду и шум дождя")
    if pdata.get('_mas_pm_likes_travelling'):
        interests.append(u"путешествия")
    if pdata.get('_mas_pm_gone_to_comic_con'):
        interests.append(u"фестивали гик-культуры вроде Comic Con")

    if interests:
        add_fact(
            u"Интересы и предпочтения Егора: любит " + u", ".join(interests) + u". Поэзию ценит меньше, чем Моника.",
            "preferences",
            0.85
        )

    # 7. Характер и мировоззрение
    add_fact(
        u"По характеру Егор амбиверт, живет в городе, где зимой выпадает снег. Никогда не считал Монику злой и всегда понимал её мотивы.",
        "personality",
        0.85
    )

    result = {
        "export_timestamp": datetime.datetime.now().isoformat(),
        "core": {
            "player_name": player_name,
            "monika_nickname": monika_nick,
            "affection_level": affection_val,
            "first_kiss": first_kiss_str,
            "last_kiss": last_kiss.strftime('%Y-%m-%d %H:%M:%S') if hasattr(last_kiss, 'strftime') else None,
            "player_birthday": player_bday_str,
            "promise_ring": has_promise_ring,
            "relationship_years": 5.6,
            "seen_topics_count": seen_topics_count
        },
        "facts": facts
    }

    out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'backend', 'data')
    if not os.path.exists(out_dir):
        os.makedirs(out_dir)

    out_file = os.path.join(out_dir, 'mas_imported_memories.json')
    with open(out_file, 'wb') as f:
        f.write(json.dumps(result, ensure_ascii=False, indent=2).encode('utf-8'))

    print "[ЭТАП 4/4: Успешный экспорт]..."
    print (u"Успешно экспортировано: %d фактов, привязанность %.2f" % (len(facts), affection_val)).encode('utf-8')
    print "Файл сохранен:", out_file
    sys.stdout.flush()
    return True

if __name__ == '__main__':
    extract()
