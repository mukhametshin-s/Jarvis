import array
import math
import os
import re
import threading
import time
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from assistant.lazy import LazyModule

winsound = LazyModule('winsound')
pyaudio = LazyModule('pyaudio')
pythoncom = LazyModule('pythoncom')
pyttsx3 = LazyModule('pyttsx3')
win32com = LazyModule('win32com')

from config import load_settings

_ONECORE_PAVEL_TOKEN = (
    r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens\MSTTS_V110_ruRU_PavelM"
)
_ONECORE_IRINA_TOKEN = (
    r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens\MSTTS_V110_ruRU_IrinaM"
)

# Пять разных голосов, пять Silero-speaker ID; SAPI fallback различается тембром/скоростью.
VOICE_PROFILES = {
    'jarvis': {'label': 'Пятница — спокойный (Silero Baya)', 'speaker': 'baya', 'token': _ONECORE_PAVEL_TOKEN,
               'pitch': -4, 'rate': 0, 'effect': True},
    'kseniya': {'label': 'Ксения — тёплый женский (Silero Kseniya)', 'speaker': 'kseniya', 'token': _ONECORE_IRINA_TOKEN,
                'pitch': 0, 'rate': 0, 'effect': False},
    'xenia': {'label': 'Ксения 2 — мягкий женский (Silero Xenia)', 'speaker': 'xenia', 'token': _ONECORE_IRINA_TOKEN,
              'pitch': 2, 'rate': -10, 'effect': False},
    'aidar': {'label': 'Айдар — уверенный мужской (Silero Aidar)', 'speaker': 'aidar', 'token': _ONECORE_PAVEL_TOKEN,
              'pitch': -2, 'rate': 8, 'effect': False},
    'eugene': {'label': 'Евгений — глубокий мужской (Silero Eugene)', 'speaker': 'eugene', 'token': _ONECORE_PAVEL_TOKEN,
               'pitch': -6, 'rate': -12, 'effect': False},
    'pavel': {'label': 'Павел — системный голос (совместимость)', 'speaker': 'eugene', 'token': _ONECORE_PAVEL_TOKEN,
              'pitch': 0, 'rate': 0, 'effect': False},
    'default': {'label': 'Системный голос (совместимость)', 'speaker': 'baya', 'token': _ONECORE_PAVEL_TOKEN,
                'pitch': 0, 'rate': 0, 'effect': False},
}
SELECTABLE_VOICES = ('jarvis', 'kseniya', 'xenia', 'aidar', 'eugene')


def voice_profile(value):
    return VOICE_PROFILES.get(str(value or '').lower().strip(), VOICE_PROFILES['jarvis'])


_LATIN_RE = re.compile(r"[A-Za-z]")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
_WORDCHAR_RE = re.compile(r"\w", re.UNICODE)


def split_by_language(text: str):
    """Делит текст на последовательные фрагменты [(lang, text), ...], lang: 'ru' или 'en'.

    Латинские буквы -> 'en', кириллица -> 'ru'. Цифры, пробелы и знаки препинания
    остаются в языке соседнего слова, поэтому фразы не дробятся без нужды.
    """
    text = str(text or "")
    langs = []
    for ch in text:
        if _LATIN_RE.match(ch):
            langs.append("en")
        elif _CYRILLIC_RE.match(ch):
            langs.append("ru")
        else:
            langs.append(None)

    # Нейтральные символы наследуют язык предыдущей буквы (в начале - следующей).
    last = None
    for i, lang in enumerate(langs):
        if lang is None:
            langs[i] = last
        else:
            last = lang
    nxt = None
    for i in range(len(langs) - 1, -1, -1):
        if langs[i] is None:
            langs[i] = nxt
        else:
            nxt = langs[i]

    segments = []
    for ch, lang in zip(text, langs):
        lang = lang or "ru"
        if segments and segments[-1][0] == lang:
            segments[-1][1].append(ch)
        else:
            segments.append((lang, [ch]))
    return [(lang, "".join(chars)) for lang, chars in segments if "".join(chars).strip()]


def has_english(text: str) -> bool:
    return bool(_LATIN_RE.search(str(text or "")))


# TTS всегда использует один русский голос. Латинские термины заменяются
# фонетическим написанием, чтобы SAPI не переключался на другой диктор.
_LATIN_WORD_RE = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)*")
_TTS_TERMS = {
    "chrome": "Хром", "chromium": "Хром", "telegram": "Телеграм",
    "whatsapp": "Ватсап", "minecraft": "Майнкрафт", "wikipedia": "Википедия",
    "youtube": "Ютуб", "google": "Гугл", "yandex": "Яндекс", "python": "Пайтон",
    "jarvis": "Джарвис", "friday": "Фрайдей", "vs": "Ви-эс", "vscode": "Ви-эс код",
    "code": "Код", "api": "ей-пи-ай", "tts": "ти-ти-эс", "pc": "пи-си",
    "ok": "окей", "hello": "Хеллоу", "world": "Ворлд", "browser": "Браузер",
    "steam": "Стим", "discord": "Дискорд", "spotify": "Спотифай", "vlc": "Ви-эл-си",
    "word": "Ворд", "excel": "Эксел", "powerpoint": "Пауэрпойнт", "notepad": "Блокнот",
    "calc": "Калькулятор", "calculator": "Калькулятор", "i": "Ай",
    "how": "Хау", "are": "Ар", "you": "Ю", "the": "Зэ", "and": "Энд",
    "open": "Опен", "play": "Плей", "music": "Мьюзик", "song": "Сонг",
    "time": "Тайм", "what": "Уот", "is": "Из", "my": "Май", "me": "Ми",
    "please": "Плиз", "thanks": "Тхэнкс", "don't": "Донт", "can't": "Кант",
    "won't": "Вонт", "i'm": "Ай м", "it's": "Итс", "that's": "Зетс", "what's": "Уотс",
}
_ACRONYM_LETTERS = {
    "a": "эй", "b": "би", "c": "си", "d": "ди", "e": "и", "f": "эф",
    "g": "джи", "h": "эйч", "i": "ай", "j": "джей", "k": "кей", "l": "эл",
    "m": "эм", "n": "эн", "o": "оу", "p": "пи", "q": "кью", "r": "ар",
    "s": "эс", "t": "ти", "u": "ю", "v": "ви", "w": "дабл-ю", "x": "экс",
    "y": "вай", "z": "зед",
}
_ACRONYM_WORDS = {
    "api", "tts", "pc", "vlc", "cpu", "gpu", "ram", "ssd", "http", "https",
    "url", "ip", "wifi", "usb", "pdf", "html", "css", "js", "ai",
}
_ENG_SOUND = {
    "a": "а", "b": "б", "c": "к", "d": "д", "e": "э", "f": "ф", "g": "г",
    "h": "х", "i": "и", "j": "дж", "k": "к", "l": "л", "m": "м", "n": "н",
    "o": "о", "p": "п", "q": "к", "r": "р", "s": "с", "t": "т", "u": "у",
    "v": "в", "w": "в", "x": "кс", "y": "и", "z": "з",
}
_ENG_DIGRAPHS = (
    ("tion", "шн"), ("sion", "шн"), ("tch", "ч"), ("igh", "ай"),
    ("ch", "ч"), ("sh", "ш"), ("ph", "ф"), ("th", "с"), ("wh", "в"),
    ("ck", "к"), ("qu", "кв"), ("ng", "нг"), ("ee", "и"), ("ea", "и"),
    ("oo", "у"), ("ou", "ау"), ("ow", "ау"), ("ai", "эй"), ("ay", "эй"),
    ("ey", "эй"), ("ie", "и"), ("er", "эр"), ("or", "ор"), ("ar", "ар"),
)


def _transliterate_english_word(word: str) -> str:
    lower = word.lower().replace("’", "'")
    if lower in _TTS_TERMS:
        return _TTS_TERMS[lower]
    # Известные аббревиатуры читаем по буквам в любом регистре. Обычное
    # uppercase-слово не превращаем в набор букв без необходимости.
    if lower in _ACRONYM_WORDS:
        return "-".join(_ACRONYM_LETTERS.get(ch, ch) for ch in lower)
    lower = lower.replace("'", "")
    result = []
    index = 0
    while index < len(lower):
        for source, target in _ENG_DIGRAPHS:
            if lower.startswith(source, index):
                result.append(target)
                index += len(source)
                break
        else:
            char = lower[index]
            result.append(_ENG_SOUND.get(char, char))
            index += 1
    return "".join(result)


def prepare_tts_text(text: str) -> str:
    """Возвращает текст для единого русского TTS без переключения языка голоса.

    Годы читаются словами с учётом падежа: «1899 года» -> «тысяча восемьсот
    девяносто девятого года», чтобы голос не читал цифры поразрядно.
    """
    prepared = _substitute_years(str(text or ""))
    return _LATIN_WORD_RE.sub(lambda match: _transliterate_english_word(match.group(0)), prepared)


# =========================================================
# ЧИСЛА СЛОВАМИ (для Silero: русская модель читает «2024» как «двадцать ноль двадцать четыре»)
# =========================================================

_NUM_UNITS = ("ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять")
_NUM_TEENS = ("десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать", "пятнадцать",
              "шестнадцать", "семнадцать", "восемнадцать", "девятнадцать")
_NUM_TENS = ("", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят",
             "восемьдесят", "девяносто")
_NUM_HUNDREDS = ("", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот",
                 "восемьсот", "девятьсот")
_NUM_THOUSAND = ("тысяча", "тысячи", "тысяч")
_NUM_MILLION = ("миллион", "миллиона", "миллионов")
_NUM_BILLION = ("миллиард", "миллиарда", "миллиардов")
_NUM_FORMS = (("тысяча", "тысячи", "тысяч"), ("миллион", "миллиона", "миллионов"),
              ("миллиард", "миллиарда", "миллиардов"))


def _plural_form(number: int, forms) -> str:
    """Выбирает форму числительного: 1 тысяча, 2 тысячи, 5 тысяч."""
    tail = number % 100
    if 11 <= tail <= 14:
        return forms[2]
    tail %= 10
    if tail == 1:
        return forms[0]
    if 2 <= tail <= 4:
        return forms[1]
    return forms[2]


def _triplet_to_words(number: int) -> str:
    """Число от 0 до 999 словами."""
    if number < 0:
        return "минус " + _triplet_to_words(-number)
    if number < 20:
        return _NUM_TEENS[number - 10] if number >= 10 else _NUM_UNITS[number]
    if number < 100:
        tens, unit = divmod(number, 10)
        return (_NUM_TENS[tens] + " " + _NUM_UNITS[unit]).strip()
    hundreds, rest = divmod(number, 100)
    if not rest:
        return _NUM_HUNDREDS[hundreds]
    return (_NUM_HUNDREDS[hundreds] + " " + _triplet_to_words(rest)).strip()


_FEMININE_UNITS = {"один": "одна", "два": "две"}
_MASCULINE_UNITS = {"одна": "один", "две": "два"}


def _with_gender(words: str, number: int, feminine: bool) -> str:
    """«один час» / «одна минута»: числительное подстраивается под род существительного."""
    tail = number % 100
    if 11 <= tail <= 14:
        return words
    if tail % 10 not in (1, 2):
        return words
    parts = words.split()
    if not parts:
        return words
    table = _FEMININE_UNITS if feminine else _MASCULINE_UNITS
    parts[-1] = table.get(parts[-1], parts[-1])
    return " ".join(parts)


def number_to_words_ru(value) -> str:
    """Число словами по-русски: 2024 -> «две тысячи двадцать четыре», 3.5 -> «три целых пять десятых»."""
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
        if not value.is_integer():
            text = f"{abs(value):.6f}".rstrip("0")
            whole_text, _, fraction = text.partition(".")
            scale = {1: "десятых", 2: "сотых", 3: "тысячных"}.get(len(fraction), "стотысячных")
            sign = "минус " if value < 0 else ""
            return f"{sign}{number_to_words_ru(int(whole_text))} целых {number_to_words_ru(int(fraction))} {scale}"
        value = int(value)
    try:
        number = int(value)
    except (TypeError, ValueError):
        return str(value or "")
    if number == 0:
        return _NUM_UNITS[0]
    sign = ""
    if number < 0:
        sign = "минус "
        number = -number
    parts = []
    scales = ((10 ** 9, _NUM_BILLION), (10 ** 6, _NUM_MILLION), (10 ** 3, _NUM_THOUSAND))
    for value_scale, forms in scales:
        count, number = divmod(number, value_scale)
        if not count:
            continue
        words = _triplet_to_words(count)
        if value_scale == 10 ** 3:
            words = _with_gender(words, count, feminine=True)  # «одна тысяча», «две тысячи»
        parts.append(f"{words} {_plural_form(count, forms)}")
    if number:
        parts.append(_triplet_to_words(number))
    return sign + " ".join(parts)


# Порядковые числительные для дат: «25 декабря» -> «двадцать пятого декабря».
_ORDINAL_MASC = (
    "первый", "второй", "третий", "четвёртый", "пятый", "шестой", "седьмой", "восьмой",
    "девятый", "десятый", "одиннадцатый", "двенадцатый", "тринадцатый", "четырнадцатый",
    "пятнадцатый", "шестнадцатый", "семнадцатый", "восемнадцатый", "девятнадцатый",
)
_ORDINAL_MASC_GEN = (
    "первого", "второго", "третьего", "четвёртого", "пятого", "шестого", "седьмого",
    "восьмого", "девятого", "десятого", "одиннадцатого", "двенадцатого", "тринадцатого",
    "четырнадцатого", "пятнадцатого", "шестнадцатого", "семнадцатого", "восемнадцатого",
    "девятнадцатого",
)
_ORDINAL_NEUT = (
    "первое", "второе", "третье", "четвёртое", "пятое", "шестое", "седьмое", "восьмое",
    "девятое", "десятое", "одиннадцатое", "двенадцатое", "тринадцатое", "четырнадцатое",
    "пятнадцатое", "шестнадцатое", "семнадцатое", "восемнадцатое", "девятнадцатое",
)
_ORDINAL_NEUT_GEN = (
    "первого", "второго", "третьего", "четвёртого", "пятого", "шестого", "седьмого",
    "восьмого", "девятого", "десятого", "одиннадцатого", "двенадцатого", "тринадцатого",
    "четырнадцатого", "пятнадцатого", "шестнадцатого", "семнадцатого", "восемнадцатого",
    "девятнадцатого",
)
_ORDINAL_TENS_MASC = ("", "", "двадцатый", "тридцатый", "сороковой", "пятидесятый",
                       "шестидесятый", "семидесятый", "восьмидесятый", "девяностый")
_ORDINAL_TENS_MASC_GEN = ("", "", "двадцатого", "тридцатого", "сорокового", "пятидесятого",
                           "шестидесятого", "семидесятого", "восьмидесятого", "девяностого")
_ORDINAL_TENS_NEUT = ("", "", "двадцатое", "тридцатое", "сороковое", "пятидесятое",
                       "шестидесятое", "семидесятое", "восьмидесятое", "девяностое")
_ORDINAL_TENS_NEUT_GEN = ("", "", "двадцатого", "тридцатого", "сорокового", "пятидесятого",
                           "шестидесятого", "семидесятого", "восьмидесятого", "девяностого")

# Падежи для календарного года: «в тысяча восемьсот девяносто девятом году».
_ORDINAL_MASC_DAT = (
    "первому", "второму", "третьему", "четвёртому", "пятому", "шестому", "седьмому",
    "восьмому", "девятому", "десятому", "одиннадцатому", "двенадцатому", "тринадцатому",
    "четырнадцатому", "пятнадцатому", "шестнадцатому", "семнадцатому", "восемнадцатому",
    "девятнадцатому",
)
_ORDINAL_MASC_INS = (
    "первым", "вторым", "третьим", "четвёртым", "пятым", "шестым", "седьмым",
    "восьмым", "девятым", "десятым", "одиннадцатым", "двенадцатым", "тринадцатым",
    "четырнадцатым", "пятнадцатым", "шестнадцатым", "семнадцатым", "восемнадцатым",
    "девятнадцатым",
)
_ORDINAL_MASC_PREP = (
    "первом", "втором", "третьем", "четвёртом", "пятом", "шестом", "седьмом",
    "восьмом", "девятом", "десятом", "одиннадцатом", "двенадцатом", "тринадцатом",
    "четырнадцатом", "пятнадцатом", "шестнадцатом", "семнадцатом", "восемнадцатом",
    "девятнадцатом",
)
_ORDINAL_TENS_MASC_DAT = ("", "", "двадцатому", "тридцатому", "сороковому", "пятидесятому",
                           "шестидесятому", "семидесятому", "восьмидесятому", "девяностому")
_ORDINAL_TENS_MASC_INS = ("", "", "двадцатым", "тридцатым", "сороковым", "пятидесятым",
                           "шестидесятым", "семидесятым", "восьмидесятым", "девяностым")
_ORDINAL_TENS_MASC_PREP = ("", "", "двадцатом", "тридцатом", "сороковом", "пятидесятом",
                           "шестидесятом", "семидесятом", "восьмидесятом", "девяностом")


def ordinal_ru(number: int, feminine: bool = False, genitive: bool = False) -> str:
    """Порядковое числительное: 25 -> «двадцать пятое» (средний род), «двадцать пятый» (мужской).

    genitive=True даёт родительный падеж: «двадцать пятого».
    """
    number = int(number)
    if number < 20:
        index = number - 1
        if feminine:
            return (_ORDINAL_NEUT_GEN if genitive else _ORDINAL_NEUT)[index]
        return (_ORDINAL_MASC_GEN if genitive else _ORDINAL_MASC)[index]
    tens, unit = divmod(number, 10)
    if feminine:
        tens_word = (_ORDINAL_TENS_NEUT_GEN if genitive else _ORDINAL_TENS_NEUT)[tens]
        unit_word = (_ORDINAL_NEUT_GEN if genitive else _ORDINAL_NEUT)[unit - 1]
    else:
        tens_word = (_ORDINAL_TENS_MASC_GEN if genitive else _ORDINAL_TENS_MASC)[tens]
        unit_word = (_ORDINAL_MASC_GEN if genitive else _ORDINAL_MASC)[unit - 1]
    if not unit:
        return tens_word
    return f"{_NUM_TENS[tens]} {unit_word}"


_ORDINAL_CASES = ("nominative", "genitive", "dative", "instrumental", "prepositional")

_ORDINAL_UNIT_BY_CASE = {
    "nominative": _ORDINAL_MASC,
    "genitive": _ORDINAL_MASC_GEN,
    "dative": _ORDINAL_MASC_DAT,
    "instrumental": _ORDINAL_MASC_INS,
    "prepositional": _ORDINAL_MASC_PREP,
}
_ORDINAL_TENS_BY_CASE = {
    "nominative": _ORDINAL_TENS_MASC,
    "genitive": _ORDINAL_TENS_MASC_GEN,
    "dative": _ORDINAL_TENS_MASC_DAT,
    "instrumental": _ORDINAL_TENS_MASC_INS,
    "prepositional": _ORDINAL_TENS_MASC_PREP,
}


def ordinal_ru_case(number: int, case: str = "nominative") -> str:
    """Порядковое числительное мужского рода в нужном падеже.

    99 -> «девяносто девятый» / «девяносто девятого» / «девяносто девятому» /
    «девяносто девятым» / «девяносто девятом».
    """
    number = int(number)
    if case not in _ORDINAL_CASES:
        case = "nominative"
    if number < 20:
        return _ORDINAL_UNIT_BY_CASE[case][number - 1]
    tens, unit = divmod(number, 10)
    tens_word = _ORDINAL_TENS_BY_CASE[case][tens]
    if not unit:
        return tens_word
    return f"{_NUM_TENS[tens]} {_ORDINAL_UNIT_BY_CASE[case][unit - 1]}"


# Склонение «тысяч» в составе круглого года: «две тысячи» -> «двух тысяч».
_THOUSANDS_DECLINED = {
    1: {
        "genitive": "одной тысячи",
        "dative": "одной тысяче",
        "instrumental": "одной тысячей",
        "prepositional": "одной тысяче",
    },
    2: {
        "genitive": "двух тысяч",
        "dative": "двум тысячам",
        "instrumental": "двумя тысячами",
        "prepositional": "двух тысячах",
    },
}
_THOUSANDS_LAST = {
    "genitive": "тысяч",
    "dative": "тысячам",
    "instrumental": "тысячами",
    "prepositional": "тысячах",
}
_NUM_OBLIQUE = {
    3: {"genitive": "трёх", "dative": "трём", "instrumental": "тремя", "prepositional": "трёх"},
    4: {"genitive": "четырёх", "dative": "четырём", "instrumental": "четырьмя",
        "prepositional": "четырёх"},
    5: {"genitive": "пяти", "dative": "пяти", "instrumental": "пятью", "prepositional": "пяти"},
    6: {"genitive": "шести", "dative": "шести", "instrumental": "шестью", "prepositional": "шести"},
    7: {"genitive": "семи", "dative": "семи", "instrumental": "семью", "prepositional": "семи"},
    8: {"genitive": "восьми", "dative": "восьми", "instrumental": "восемью",
        "prepositional": "восьми"},
    9: {"genitive": "девяти", "dative": "девяти", "instrumental": "девятью",
        "prepositional": "девяти"},
}

# Склонение сотен в составе круглого года: «девятьсот» -> «девятисот(ом)».
_HUNDREDS_DECLINED = {
    100: {"genitive": "ста", "dative": "стам", "instrumental": "стом", "prepositional": "стом"},
    200: {"genitive": "двухсот", "dative": "двумстам", "instrumental": "двухсотом",
          "prepositional": "двухсотом"},
    300: {"genitive": "трёхсот", "dative": "трёмстам", "instrumental": "трёхсотом",
          "prepositional": "трёхсотом"},
    400: {"genitive": "четырёхсот", "dative": "четырёмстам", "instrumental": "четырёхсотом",
          "prepositional": "четырёхсотом"},
    500: {"genitive": "пятисот", "dative": "пятистам", "instrumental": "пятисотом",
          "prepositional": "пятисотом"},
    600: {"genitive": "шестисот", "dative": "шестистам", "instrumental": "шестисотом",
          "prepositional": "шестисотом"},
    700: {"genitive": "семисот", "dative": "семистам", "instrumental": "семисотом",
          "prepositional": "семисотом"},
    800: {"genitive": "восьмисот", "dative": "восьмистам", "instrumental": "восьмисотом",
          "prepositional": "восьмисотом"},
    900: {"genitive": "девятисот", "dative": "девятистам", "instrumental": "девятисотом",
          "prepositional": "девятисотом"},
}


def _round_year_in_words(year: int, case: str) -> str:
    """Круглый год (1900, 2000): склоняется только последнее слово составного числительного."""
    if case == "nominative":
        return number_to_words_ru(year)
    thousands, hundreds = divmod(year, 1000)
    if hundreds == 0:
        if thousands in _THOUSANDS_DECLINED:
            return _THOUSANDS_DECLINED[thousands][case]
        oblique = _NUM_OBLIQUE.get(thousands)
        if not oblique:
            return number_to_words_ru(year)
        return f"{oblique[case]} {_THOUSANDS_LAST[case]}"
    # «одна тысяча девятьсот» -> «одна тысяча девятисот(ом)»: склоняется только сотня.
    prefix = ""
    if thousands:
        prefix = number_to_words_ru(thousands * 1000) + " "
    declined = _HUNDREDS_DECLINED.get(hundreds, {}).get(case)
    if not declined:
        declined = _NUM_HUNDREDS[hundreds]
    return prefix + declined


def year_in_words(year: int, case: str = "genitive") -> str:
    """Год словами с учётом падежа.

    2026 -> «две тысячи двадцать шестой» (именительный),
    «две тысячи двадцать шестого» (родительный), «две тысячи двадцать шестому» (дательный),
    «две тысячи двадцать шестым» (творительный), «две тысячи двадцать шестом» (предложный).

    Склоняется только последняя часть составного числительного: «в две тысячи
    двадцать шестом году», «в тысяча восемьсот девяносто девятом году».
    """
    year = int(year)
    if case not in _ORDINAL_CASES:
        case = "genitive"
    tail = year % 100
    head = year - tail
    if not tail:
        return _round_year_in_words(year, case)
    prefix = ""
    if head:
        prefix = number_to_words_ru(head) + " "
    return prefix + ordinal_ru_case(tail, case)


# Падеж, который задаёт слово «год»/«года»/«году» после числа.
_YEAR_CASE_BY_WORD = {
    "год": "nominative",
    "года": "genitive",
    "году": "prepositional",
    "годом": "instrumental",
    "годе": "prepositional",
    "годы": "nominative",
    "годах": "prepositional",
    "годами": "instrumental",
    "г.": "genitive",
}
_YEAR_ADJ_CASE = {
    "го": "genitive",
    "а": "genitive",
    "ы": "genitive",
    "ей": "genitive",
    "ый": "nominative",
    "ой": "nominative",
    "й": "nominative",
    "му": "dative",
    "м": "prepositional",
    "ом": "instrumental",
}
# Предлог перед годом задаёт падеж: «к 2025 году» -> дательный, «с 1953 года» -> родительный.
_YEAR_PREP_CASE = {
    "в": "prepositional",
    "о": "prepositional",
    "с": "genitive",
    "от": "genitive",
    "до": "genitive",
    "к": "dative",
    "по": "dative",
}
_YEAR_RE = re.compile(
    r"(?P<prep>\b(?:в|о|с|от|до|к|по)\s+)?"
    r"(?P<year>\d{4})"
    r"(?P<adj>[-–—]?(?:го|му|м|ом|а|ы|ей|ый|ой|й))?"
    r"(?P<space>\s*)"
    r"(?P<case>годами|годах|годам|годом|годе|года|году|годы|год|г\.)?"
    r"(?![а-яёa-z])",
    re.IGNORECASE,
)


def _substitute_years(text: str) -> str:
    """Заменяет цифровые годы словами с учётом контекста.

    «1899 года» -> «тысяча восемьсот девяносто девятого года»,
    «в 1899 году» -> «в тысяча восемьсот девяносто девятом году»,
    «2024» -> «две тысячи двадцать четыре» (чтобы голос не читал цифры поразрядно).
    """

    def repl(match):
        year = int(match.group("year"))
        if not 1000 <= year <= 2999:
            return match.group(0)
        prefix = match.group("prep") or ""
        adj_raw = match.group("adj") or ""
        space = match.group("space") or ""
        word = match.group("case") or ""
        adj = adj_raw.lower().lstrip("-–—")
        prep = prefix.strip().lower()
        has_dash = adj_raw[:1] in ("-", "–", "—")
        case = None
        if adj and (word or has_dash):
            case = _YEAR_ADJ_CASE.get(adj)
        if not case:
            if word == "году":
                case = "dative" if prep in ("к", "по") else "prepositional"
            elif word == "г.":
                case = "prepositional" if prep in ("в", "о") else "genitive"
            elif word:
                case = _YEAR_CASE_BY_WORD.get(word)
            elif prep and not adj:
                case = _YEAR_PREP_CASE.get(prep)
        if not case:
            # Контекста года нет: читаем число кардинально, но суффиксы не трогаем.
            if adj_raw:
                return match.group(0)
            return f"{prefix}{number_to_words_ru(year)}{space}{word}"
        tail = f"{space or ' '}{word}" if word else ""
        return f"{prefix}{year_in_words(year, case)}{tail}"

    return _YEAR_RE.sub(repl, text)


def date_in_words(day: int, month_name: str, year: int) -> str:
    """«25 декабря 2026» -> «двадцать пятого декабря две тысячи двадцать шестого»."""
    return f"{ordinal_ru(day, feminine=True, genitive=True)} {month_name} {year_in_words(year)}"


_HOUR_FORMS = ("час", "часа", "часов")
_MINUTE_FORMS = ("минута", "минуты", "минут")
_SECOND_FORMS = ("секунда", "секунды", "секунд")
_CLOCK_RE = re.compile(r"\b(\d{1,2}):(\d{2})(?::(\d{2}))?\b")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")


def _count_with_form(number: int, forms, feminine: bool = False) -> str:
    """«2 минуты», «21 минута»: числительное и существительное согласованы."""
    words = _with_gender(number_to_words_ru(number), number, feminine)
    return f"{words} {_plural_form(number, forms)}"


def _clock_to_words(match) -> str:
    """«14:32» -> «четырнадцать часов тридцать две минуты»."""
    hours = int(match.group(1))
    minutes = int(match.group(2))
    seconds = int(match.group(3)) if match.group(3) else None
    parts = [_count_with_form(hours, _HOUR_FORMS)]
    if minutes:
        parts.append(_count_with_form(minutes, _MINUTE_FORMS, feminine=True))
    elif seconds is not None:
        parts.append("ровно")
    if seconds:
        parts.append(_count_with_form(seconds, _SECOND_FORMS, feminine=True))
    return " ".join(parts)


def _number_to_words(match) -> str:
    raw = match.group(0)
    if "." in raw or "," in raw:
        whole, _, fraction = raw.replace(",", ".").partition(".")
        return f"{number_to_words_ru(int(whole))}, {number_to_words_ru(int(fraction))}"
    return number_to_words_ru(int(raw))


def prepare_silero_text(text: str) -> str:
    """Текст для русской модели Silero: латиница транслитерируется, цифры читаются словами.

    Модель Silero ru не умеет читать латинские слова и путает цифры («2024» -> «двадцать ноль
    двадцать четыре»), поэтому голос получает уже готовый русский текст.
    """
    prepared = prepare_tts_text(text)
    prepared = _CLOCK_RE.sub(_clock_to_words, prepared)
    return _NUMBER_RE.sub(_number_to_words, prepared)


def clock_in_words(hour: int, minute: int) -> str:
    """«14:32» -> «14 часов 32 минуты» словами: так время читается вслух."""
    hour = int(hour)
    minute = int(minute)
    if not minute and hour in (0, 12):
        return "полночь" if hour == 0 else "полдень"
    parts = [_count_with_form(hour, _HOUR_FORMS)]
    if minute:
        parts.append(_count_with_form(minute, _MINUTE_FORMS, feminine=True))
    return " ".join(parts)


def _is_speakable(text: str) -> bool:
    return bool(_WORDCHAR_RE.search(text))


def _resample_mono16(pcm_bytes: bytes, src_rate: int, dst_rate: int) -> bytes:
    """Линейная передискретизация 16-бит моно PCM (нужна, если частоты голосов различаются)."""
    if src_rate == dst_rate or not pcm_bytes or len(pcm_bytes) % 2 != 0:
        return pcm_bytes
    src = array.array("h")
    src.frombytes(pcm_bytes)
    n_src = len(src)
    n_dst = max(1, int(n_src * dst_rate / src_rate))
    out = array.array("h", [0]) * n_dst
    ratio = src_rate / dst_rate
    for i in range(n_dst):
        pos = i * ratio
        idx = int(pos)
        frac = pos - idx
        a = src[min(idx, n_src - 1)]
        b = src[min(idx + 1, n_src - 1)]
        out[i] = int(a + (b - a) * frac)
    return out.tobytes()


def _downmix_to_mono(pcm_bytes: bytes, channels: int) -> bytes:
    """Сводит многоканальный 16-бит PCM к моно (среднее каналов), чтобы фрагмент
    с другим числом каналов не терялся при склейке голосов."""
    if channels <= 1 or len(pcm_bytes) % 2 != 0:
        return pcm_bytes
    samples = array.array("h")
    samples.frombytes(pcm_bytes)
    usable = len(samples) - len(samples) % channels
    out = array.array("h", [0]) * (usable // channels)
    for i in range(usable // channels):
        out[i] = sum(samples[i * channels:(i + 1) * channels]) // channels
    return out.tobytes()


def _apply_jarvis_effect(pcm_bytes: bytes, sample_rate: int = 22050, channels: int = 1) -> bytes:
    """Добавляет лёгкий студийный/AI-резонанс в стиле J.A.R.V.I.S. (глубина + чёткость)."""
    if not pcm_bytes or len(pcm_bytes) % 2 != 0:
        return pcm_bytes
    channels = max(1, int(channels or 1))
    samples = array.array("h")
    samples.frombytes(pcm_bytes)
    n = len(samples)
    if n == 0:
        return pcm_bytes

    delay = max(1, int(sample_rate * 0.013)) * channels  # ~13 мс микро-отражение
    out = array.array("h", [0]) * n
    prev = [0] * channels
    for i in range(n):
        ch = i % channels
        x = samples[i]
        echo = samples[i - delay] if i >= delay else 0
        # 86% основной сигнал + 16% микро-резонанс + 8% чёткость высоких частот
        val = int(x * 0.86 + echo * 0.16 + (x - prev[ch]) * 0.08)
        prev[ch] = x
        if val > 32767:
            val = 32767
        elif val < -32768:
            val = -32768
        out[i] = val
    return out.tobytes()


class VoiceManager:
    def __init__(self):
        self._engine = None
        self._pa = None
        self._thread = None
        self._is_speaking = False
        self._stop_event = threading.Event()
        self._lock = threading.RLock()
        self.current_text = ""

    def _setup_pyttsx3_engine(self):
        engine = pyttsx3.init()
        settings = load_settings()

        voices = engine.getProperty("voices")
        selected_voice = (settings.get("voice_name") or "").strip().lower()
        profile = str(settings.get('voice_profile', 'jarvis')).lower()
        if profile in ('kseniya', 'xenia') and not selected_voice:
            selected_voice = 'irina'
        if profile in ('jarvis', 'pavel', 'aidar', 'eugene') and not selected_voice:
            selected_voice = 'pavel'

        voice_chosen = False
        if selected_voice:
            for voice in voices:
                if selected_voice in (voice.name or "").lower():
                    engine.setProperty("voice", voice.id)
                    voice_chosen = True
                    break

        if not voice_chosen:
            for voice in voices:
                v_name = (voice.name or "").lower()
                v_lang = str(getattr(voice, "languages", "")).lower()
                if "irina" in v_name or "russian" in v_name or "ru-ru" in v_lang:
                    engine.setProperty("voice", voice.id)
                    voice_chosen = True
                    break

        engine.setProperty("rate", settings.get("speech_rate", 210))
        engine.setProperty("volume", 1.0)
        return engine

    @staticmethod
    def _pick_pyttsx3_voice_id(engine, settings=None):
        """Сохраняет предпочтение профиля; если его нет, выбирает любой русский голос."""
        try:
            voices = engine.getProperty("voices")
        except Exception:
            return None
        settings = settings or {}
        selected = str(settings.get('voice_name') or '').strip().lower()
        profile = str(settings.get('voice_profile') or 'jarvis').lower().strip()
        if not selected:
            if profile in ('kseniya', 'xenia'):
                selected = 'irina'
            elif profile in ('jarvis', 'pavel', 'aidar', 'eugene'):
                selected = 'pavel'
        if selected:
            for voice in voices:
                name = str(getattr(voice, 'name', '') or '').lower()
                vid = str(getattr(voice, 'id', '') or '').lower()
                if (selected in name or selected in vid
                        or selected == 'irina' and 'ирина' in name
                        or selected == 'pavel' and 'павел' in name):
                    return voice.id
        for voice in voices:
            name = str(getattr(voice, 'name', '') or '').lower()
            langs = str(getattr(voice, 'languages', '')).lower()
            vid = str(getattr(voice, 'id', '')).lower()
            if ('russian' in name or 'irina' in name or 'pavel' in name or 'ирина' in name or 'павел' in name
                    or 'ru-ru' in langs or 'ru_ru' in vid or 'ru_ru' in name):
                return voice.id
        return None

    def _synthesize_segment_pcm(self, text: str, token_id: str, settings: dict):
        """Синтезирует текст выбранным токеном SAPI без смены диктора."""
        client = win32com.client
        voice = client.Dispatch("SAPI.SpVoice")
        token = client.Dispatch("SAPI.SpObjectToken")
        try:
            token.SetId(token_id)
            voice.Voice = token
        except Exception:
            if token_id == _ONECORE_IRINA_TOKEN:
                token.SetId(_ONECORE_PAVEL_TOKEN)
                voice.Voice = token
            else:
                raise

        profile = voice_profile(settings.get('voice_profile', 'jarvis'))
        speech_rate = int(settings.get("speech_rate", 210)) + profile['rate']
        sapi_rate = max(-10, min(10, round((speech_rate - 185) / 20)))
        voice.Rate = sapi_rate
        voice.Volume = 100

        mem = client.Dispatch("SAPI.SpMemoryStream")
        try:
            mem.Format.Type = 22  # SPSF_22kHz16BitMono: единый формат для всех голосов
        except Exception:
            pass
        voice.AudioOutputStream = mem

        safe_text = xml_escape(text)
        # Понижаем тембр для спокойного баритона в стиле Д.Ж.А.Р.В.И.С.
        # Не добавляем <lang>: он может заставить SAPI выбрать другой голос.
        pitch = profile['pitch']
        ssml = f"<pitch absmiddle='{pitch}'>{safe_text}</pitch>"
        voice.Speak(ssml, 8)  # 8 = SVSFIsXML

        pcm_bytes = bytes(mem.GetData())
        fmt = mem.Format.GetWaveFormatEx()
        return pcm_bytes, int(fmt.SamplesPerSec), int(fmt.Channels)

    def _synthesize_jarvis_pcm(self, text: str, settings: dict, with_effect: bool = True):
        """Синтезирует всю фразу одним русским голосом Pavel.

        Латинские слова заранее транслитерируются. Это убирает резкую смену
        тембра и не даёт SAPI самостоятельно переключаться на английский голос.
        """
        prepared = prepare_tts_text(text)
        if not _is_speakable(prepared):
            return b"", 22050, 1

        token = voice_profile(settings.get('voice_profile', 'jarvis'))['token']
        pcm_bytes, sample_rate, channels = self._synthesize_segment_pcm(
            prepared, token, settings
        )
        if not pcm_bytes:
            return b"", sample_rate, 1

        # Даже если драйвер вернул стерео, воспроизведение остаётся моно,
        # как и при едином русском профиле голоса.
        pcm_bytes = _downmix_to_mono(pcm_bytes, channels)
        channels = 1
        if with_effect:
            pcm_bytes = _apply_jarvis_effect(pcm_bytes, sample_rate, channels=channels)
        return pcm_bytes, sample_rate, channels

    def _get_pyaudio(self):
        with self._lock:
            if self._pa is None:
                self._pa = pyaudio.PyAudio()
            return self._pa

    def _reset_pyaudio(self):
        with self._lock:
            pa = self._pa
            self._pa = None
        if pa is not None:
            try:
                pa.terminate()
            except Exception:
                pass

    def _play_pcm(self, pcm_bytes: bytes, sample_rate: int, channels: int, stopped):
        stream = None
        try:
            pa = self._get_pyaudio()
            stream = pa.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=sample_rate,
                output=True,
            )
            chunk_bytes = 2048 * channels
            for offset in range(0, len(pcm_bytes), chunk_bytes):
                if stopped.is_set():
                    break
                stream.write(pcm_bytes[offset : offset + chunk_bytes])
        except Exception:
            self._reset_pyaudio()
            raise
        finally:
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass

    def speak(self, text: str, block: bool = True):
        text = str(text or "").strip()
        if not text:
            return

        print("🤖 Ассистент:", text)

        settings = load_settings()
        if not settings.get("voice_responses", True):
            # Озвучка выключена: уже идущая речь тоже должна замолчать.
            self.stop()
            return

        self.stop()
        with self._lock:
            self._stop_event.set()
            stopped = self._stop_event = threading.Event()
            self.current_text = text
            self._is_speaking = True
            worker = self._thread = threading.Thread(
                target=self._run_speech,
                args=(text, settings, stopped),
                daemon=True,
            )
            worker.start()

        if block:
            stopped.wait()

    def _run_speech(self, text: str, settings: dict, stopped):
        initialized = False
        profile = str(settings.get("voice_profile", "jarvis")).lower().strip()
        try:
            if os.name == 'nt':
                pythoncom.CoInitialize()
                initialized = True
            if profile in SELECTABLE_VOICES and settings.get('offline_tts', False):
                # Silero ru читает только русский текст: латиница транслитерируется,
                # цифры переводятся в слова. Без этого «YouTube» и «2024» звучали неверно.
                prepared = prepare_silero_text(text)
                plain = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", prepared)).strip()
                simple = re.sub(r"\s+", " ", re.sub(r"[^0-9A-Za-zА-Яа-яЁё\s,.!?-]", " ", prepared)).strip()
                candidates = []
                for extra in (prepared, plain, simple, text):
                    if extra and extra not in candidates:
                        candidates.append(extra)
                for payload in candidates:
                    try:
                        from assistant import silero
                        pcm, rate, channels = silero.synthesize(payload, voice_profile(profile)['speaker'])
                    except Exception as e:
                        print(f'⚠️ Silero недоступен, использую SAPI: {e}')
                        continue
                    if pcm:
                        if not stopped.is_set():
                            self._play_pcm(pcm, rate, channels, stopped)
                        return
            if profile in SELECTABLE_VOICES or profile == 'pavel':
                try:
                    pcm, rate, channels = self._synthesize_jarvis_pcm(
                        text, settings, with_effect=voice_profile(profile)['effect']
                    )
                    if pcm:
                        if not stopped.is_set():
                            self._play_pcm(pcm, rate, channels, stopped)
                        return
                except Exception as e:
                    print(f"⚠️ Ошибка голоса Jarvis ({e}), переключаюсь на стандартный TTS.")

            with self._lock:
                if stopped.is_set():
                    return
                engine = self._engine = self._setup_pyttsx3_engine()

            def _on_word(name, location, length):
                if stopped.is_set():
                    try:
                        engine.stop()
                    except Exception:
                        pass

            try:
                engine.connect("started-word", _on_word)
            except Exception:
                pass
            if not stopped.is_set():
                # Выбираем русский голос один раз и озвучиваем всю фразу им же.
                # Английский фрагмент больше не переключает pyttsx3 на en-US.
                ru_id = self._pick_pyttsx3_voice_id(engine, settings)
                if ru_id:
                    engine.setProperty("voice", ru_id)
                engine.say(prepare_tts_text(text))
                engine.runAndWait()
        except Exception as exc:
            print("Ошибка синтеза речи:", exc)
        finally:
            with self._lock:
                if self._stop_event is stopped:
                    self._is_speaking = False
                    self._engine = None
            stopped.set()
            if initialized:
                pythoncom.CoUninitialize()

    def stop(self):
        """Мгновенно прерывает воспроизведение речи."""
        with self._lock:
            self._stop_event.set()
            thread = self._thread
            self._is_speaking = False

        if thread and thread.is_alive() and thread != threading.current_thread():
            thread.join(timeout=0.3)

    @property
    def is_speaking(self) -> bool:
        return self._is_speaking


voice_manager = VoiceManager()


def speak(text, block: bool = True):
    voice_manager.speak(text, block=block)


def stop_speaking():
    voice_manager.stop()


def is_speaking() -> bool:
    return voice_manager.is_speaking


def _beep(frequency: int, duration: int):
    """winsound.Beep бросает RuntimeError, если нет звукового устройства: звук не критичен."""
    try:
        winsound.Beep(frequency, duration)
    except (RuntimeError, OSError, ImportError) as exc:
        print(f"⚠️ Не удалось воспроизвести сигнал: {exc}")


ALARM_MELODIES = {
    'gentle': ((523, .32), (659, .32), (784, .48), (659, .32), (523, .48)),
    'chime': ((659, .30), (784, .30), (988, .45), (784, .30), (659, .45)),
    'dawn': ((440, .32), (554, .32), (659, .36), (880, .55), (659, .40)),
}


def _play_alarm_tone(frequency, duration):
    """Мягкий синус с затуханием; стандартный Beep — fallback при отсутствии PyAudio."""
    if os.name != 'nt':
        return False
    sample_rate = 22050
    count = int(sample_rate * duration)
    envelope = max(1, int(sample_rate * .06))
    pcm = array.array('h')
    for i in range(count):
        fade = min(1, i / envelope, (count - i) / envelope)
        pcm.append(int(9000 * fade * math.sin(2 * math.pi * frequency * i / sample_rate)))
    try:
        pa = pyaudio.PyAudio()
        stream = pa.open(format=pyaudio.paInt16, channels=1, rate=sample_rate, output=True)
        try:
            stream.write(pcm.tobytes())
        finally:
            stream.stop_stream()
            stream.close()
            pa.terminate()
        return True
    except Exception:
        return False


def timer_alarm():
    """Долгий, приятный сигнал таймера/будильника; не прерывает озвучку, только после него."""
    settings = load_settings()
    if not settings.get('alarm_sound', True):
        return
    name = str(settings.get('alarm_sound_profile', 'gentle')).lower()
    melody = ALARM_MELODIES.get(name, ALARM_MELODIES['gentle'])
    for _ in range(2):
        for frequency, duration in melody:
            if not _play_alarm_tone(frequency, duration):
                _beep(frequency, int(duration * 1000))
            time.sleep(.07)
        time.sleep(.25)


def beep():
    settings = load_settings()
    if settings.get("command_sound", True):
        _beep(1000, 100)


def activation_sound():
    settings = load_settings()
    if settings.get("startup_sound", True):
        _beep(1200, 80)
        _beep(1500, 100)


def error_sound():
    settings = load_settings()
    if settings.get("error_sound", True):
        _beep(500, 150)


def shutdown_sound():
    settings = load_settings()
    if settings.get("shutdown_sound", True):
        _beep(800, 100)
        _beep(600, 120)


def standby_sound():
    """Три нисходящие ноты: Пятница закончила работу и вернулась в режим ожидания."""
    settings = load_settings()
    if settings.get("standby_sound", True):
        _beep(1500, 70)
        _beep(1100, 70)
        _beep(750, 140)


def unrecognized_sound():
    """Низкий «вопросительный» сигнал: Пятница не расслышала или не распознала речь."""
    settings = load_settings()
    if settings.get("unrecognized_sound", True):
        _beep(650, 80)
        _beep(450, 80)
        _beep(550, 160)
