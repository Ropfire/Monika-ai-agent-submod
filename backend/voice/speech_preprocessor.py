"""Speech text preprocessor for Russian TTS (inspired by moeru-ai/airi toSpeechText)."""
from __future__ import annotations

import re
from typing import Dict

_RENPY_TAG_RE = re.compile(r"\{[^}]*\}")
_MARKDOWN_EMPH_RE = re.compile(r"(\*\*|\*|__|~~|`)")
_TEMP_RE = re.compile(r"(?P<sign>[+-−])?\s*(?P<num>\d{1,3})\s*°\s*[cсCС]?")
_PERCENT_RE = re.compile(r"(?P<num>\d{1,3})\s*%")
_TIME_RE = re.compile(r"\b(?P<h>[01]?\d|2[0-3]):(?P<m>[0-5]\d)\b")

_TECH_PRONUNCIATION: Dict[str, str] = {
    "python": "Пайтон",
    "github": "Гитхаб",
    "docker": "Докер",
    "fastapi": "Фаст АПИ",
    "api": "АПИ",
    "vram": "видеопамять",
    "fps": "эф пэ эс",
    "tts": "озвучка",
    "stt": "распознавание речи",
    "ren'py": "Ренпай",
    "renpy": "Ренпай",
    "spaceroom": "Спейсрум",
    "telegram": "Телеграм",
    "discord": "Дискорд",
    "youtube": "Ютуб",
    "vs code": "Ви Эс Код",
    "vscode": "Ви Эс Код",
    "home assistant": "Хоум Ассистент",
}

_UNITS = (
    "ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять",
    "десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать", "пятнадцать",
    "шестнадцать", "семнадцать", "восемнадцать", "девятнадцать",
)
_TENS = (
    "", "", "двадцать", "тридцать", "сорок", "пятьдесят",
    "шестьдесят", "семьдесят", "восемьдесят", "девяносто",
)
_HUNDREDS = (
    "", "сто", "двести", "триста", "четыреста", "пятьсот",
    "шестьсот", "семьсот", "восемьсот", "девятьсот",
)


def _int_to_ru(n: int) -> str:
    if n < 0:
        return "минус " + _int_to_ru(-n)
    if n < 20:
        return _UNITS[n]
    if n < 100:
        t, u = divmod(n, 10)
        return _TENS[t] if u == 0 else f"{_TENS[t]} {_UNITS[u]}"
    if n < 1000:
        h, rem = divmod(n, 100)
        return _HUNDREDS[h] if rem == 0 else f"{_HUNDREDS[h]} {_int_to_ru(rem)}"
    return str(n)


def _plural_ru(n: int, form1: str, form2: str, form5: str) -> str:
    n = abs(n) % 100
    if 11 <= n <= 19:
        return form5
    rem = n % 10
    if rem == 1:
        return form1
    if 2 <= rem <= 4:
        return form2
    return form5


def to_speech_text(text: str) -> str:
    """
    Преобразует текст реплики в естественно произносимую форму для Qwen3-TTS / Fish Audio:
    - снимает Ren'Py-теги ({i}, {w=0.5}, {b}) и markdown-звёздочки;
    - заменяет тильду `~` на мягкую интонацию без артефактов;
    - разворачивает температуру (-12°C), проценты (85%), время (19:30) и частые IT-термины.
    """
    if not text:
        return ""

    out = _RENPY_TAG_RE.sub("", text)
    out = _MARKDOWN_EMPH_RE.sub("", out)
    out = out.replace("~", "...")

    def _repl_temp(m: re.Match) -> str:
        sign = m.group("sign") or ""
        num = int(m.group("num"))
        prefix = "минус " if sign in ("-", "−") else ("плюс " if sign == "+" else "")
        unit = _plural_ru(num, "градус", "градуса", "градусов")
        return f"{prefix}{_int_to_ru(num)} {unit}"

    out = _TEMP_RE.sub(_repl_temp, out)

    def _repl_percent(m: re.Match) -> str:
        num = int(m.group("num"))
        unit = _plural_ru(num, "процент", "процента", "процентов")
        return f"{_int_to_ru(num)} {unit}"

    out = _PERCENT_RE.sub(_repl_percent, out)

    def _repl_time(m: re.Match) -> str:
        h = int(m.group("h"))
        mins = int(m.group("m"))
        if mins == 0:
            return f"{_int_to_ru(h)} {_plural_ru(h, 'час', 'часа', 'часов')}"
        m_words = f"ноль {_int_to_ru(mins)}" if mins < 10 else _int_to_ru(mins)
        return f"{_int_to_ru(h)} {m_words}"

    out = _TIME_RE.sub(_repl_time, out)

    # Частые IT-термины -> русское произношение
    for eng, ru in _TECH_PRONUNCIATION.items():
        out = re.sub(rf"\b{re.escape(eng)}\b", ru, out, flags=re.IGNORECASE)

    out = re.sub(r"\s+", " ", out).strip()
    return out
