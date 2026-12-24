"""Разбор русского времени и дат для заданий и напоминаний.

Чистые функции без Windows-зависимостей, поэтому полностью покрыты тестами.
Правила для времени без уточнения («в 3», «в половине четвёртого»):
  1–6 без слова «утра/ночи» — это вторая половина дня (3 → 15:00);
  7–11 — утро; 12 — полдень; 0 — полночь.
«утра», «дня», «вечера», «ночи» переопределяют правило.
"""

import re
from datetime import date, datetime, timedelta

_CARDINALS = {
    "ноль": 0, "нуль": 0, "один": 1, "одна": 1, "одну": 1, "два": 2, "две": 2, "три": 3, "четыре": 4,
    "пять": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "одиннадцать": 11,
    "двенадцать": 12, "тринадцать": 13, "четырнадцать": 14, "пятнадцать": 15, "шестнадцать": 16,
    "семнадцать": 17, "восемнадцать": 18, "девятнадцать": 19,
}
_TENS = {"двадцать": 20, "тридцать": 30, "сорок": 40, "пятьдесят": 50}

# Порядковые числительные в родительном падеже: «половине четвёртого» -> 4.
_ORDINAL_GENITIVE = {
    "первого": 1, "второго": 2, "третьего": 3, "четвертого": 4, "пятого": 5, "шестого": 6,
    "седьмого": 7, "восьмого": 8, "девятого": 9, "десятого": 10, "одиннадцатого": 11,
    "двенадцатого": 12,
}

_UTRA = r"\b(?:утра|утром|утре)\b"
_DNYA = r"\b(?:дня|днем|днём|днех)\b"
_VECHERA = r"\b(?:вечера|вечером|вечере)\b"
_NOCHI = r"\b(?:ночи|ночью)\b"

_WEEKDAYS = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")
# Винительный падеж с предлогом «в»: «в пятницу», «во вторник».
_WEEKDAY_ACC = ("в понедельник", "во вторник", "в среду", "в четверг", "в пятницу", "в субботу",
                "в воскресенье")
_WEEKDAY_RE = {
    "понедельник": 0, "понедельнику": 0, "вторник": 1, "вторнику": 1, "среду": 2, "среда": 2,
    "среды": 2, "четверг": 3, "четверга": 3, "четвергу": 3, "четверге": 3, "пятницу": 4, "пятница": 4,
    "пятницы": 4, "субботу": 5, "суббота": 5, "субботы": 5, "воскресенье": 6, "воскресенья": 6,
    "воскресенью": 6,
}
_MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
           "октября", "ноября", "декабря")


def _norm(text):
    return " ".join(str(text or "").lower().replace("ё", "е").replace(",", " ").split())


def _words_to_digits(text):
    """«пятнадцать ноль ноль» -> «15 0 0», «двадцать три» -> «23»."""
    tokens = text.split()
    out = []
    i = 0
    while i < len(tokens):
        word = tokens[i]
        if word in _TENS:
            value = _TENS[word]
            if i + 1 < len(tokens) and tokens[i + 1] in _CARDINALS and _CARDINALS[tokens[i + 1]] < 10:
                value += _CARDINALS[tokens[i + 1]]
                i += 1
            out.append(str(value))
        elif word in _CARDINALS:
            out.append(str(_CARDINALS[word]))
        else:
            out.append(word)
        i += 1
    return " ".join(out)


def _apply_period(hour, text):
    """Переводит час на 12-часовых шкалах в 24-часовой с учётом «утра/дня/вечера/ночи»."""
    if hour > 23:
        return None
    if re.search(_UTRA, text):
        return 0 if hour == 12 else hour
    if re.search(_DNYA, text):
        return hour + 12 if 1 <= hour < 12 else hour
    if re.search(_VECHERA, text):
        return hour + 12 if 1 <= hour < 12 else hour
    if re.search(_NOCHI, text):
        if hour == 12:
            return 0
        return hour + 12 if 5 <= hour <= 11 else hour
    # Без уточнения: 1–6 — вторая половина дня, 7–11 — утро, 12 — полдень, 0 — полночь.
    if 1 <= hour <= 6:
        return hour + 12
    return hour


def parse_time_ru(text):
    """Разбирает время: «в 3 вечера» -> (15, 0), «в 15:30» -> (15, 30), «в половине четвёртого» -> (15, 30).

    Возвращает (часы, минуты) или None, если времени в фразе нет.
    """
    t = _norm(text)
    if not t:
        return None
    if "полночь" in t:
        return (0, 0)
    if "полдень" in t or "полудень" in t:
        return (12, 0)

    half = re.search(r"половин[аеуы]\s+([а-я]+)", t)
    if half and half.group(1) in _ORDINAL_GENITIVE:
        hour = _apply_period(_ORDINAL_GENITIVE[half.group(1)] - 1, t)
        if hour is None:
            return None
        return (hour, 30)

    # «в 3 часа дня» -> «в 3 дня»; «в час дня» -> «в 1 дня»
    t = re.sub(r"\bв час\b", "в 1", t)
    t = re.sub(r"\bчас(?:а|ов)?\b", " ", t)
    # Если есть «в», время — то, что после последнего «в» (чтобы не путать с датой «25 декабря в 15»).
    tokens = t.split()
    if "в" in tokens:
        last = len(tokens) - 1 - tokens[::-1].index("в")
        tokens = tokens[last + 1:]
    t = " ".join(tokens)

    t = _words_to_digits(t)
    t = re.sub(r"(\d)\s*[:.]\s*(\d)", r"\1 \2", t)
    numbers = [int(n) for n in re.findall(r"\d+", t)]
    if not numbers:
        return None

    if len(numbers) >= 2 and numbers[0] <= 23 and numbers[1] <= 59:
        hour, minute = numbers[0], numbers[1]
    elif numbers[0] <= 23:
        hour, minute = numbers[0], 0
    else:
        return None

    hour = _apply_period(hour, t)
    if hour is None:
        return None
    return (hour, minute)


def _next_weekday(today, weekday):
    days = (weekday - today.weekday()) % 7
    return today + timedelta(days=days or 7)


def parse_date_ru(text, today):
    """Ищет дату во фразе: «на завтра», «в пятницу», «на 25 декабря», «25.12.2027».

    Возвращает (дата или None, фраза без даты, с исходным написанием). Прошедшая дата без года
    переносится на следующий год.
    """
    original = str(text or "")
    t = original.lower()  # та же длина, что у original: по индексам режем исходную строку
    rules = [
        (r"\bна\s+послезавтра\b|\bпослезавтра\b", lambda: today + timedelta(days=2)),
        (r"\bна\s+завтра\b|\bзавтра\b", lambda: today + timedelta(days=1)),
        (r"\bна\s+сегодня\b|\bсегодня\b", lambda: today),
    ]
    for pattern, make in rules:
        match = re.search(pattern, t)
        if match:
            return make(), _strip_fragment(original, match)

    match = re.search(r"\b(?:в|на|во)?\s*(понедельник|вторник|среду|среда|четверг|пятницу|пятница|"
                      r"субботу|суббота|воскресенье)\b", t)
    if match and match.group(1) in _WEEKDAY_RE:
        return _next_weekday(today, _WEEKDAY_RE[match.group(1)]), _strip_fragment(original, match)

    match = re.search(r"\b(?:на\s+)?(\d{1,2})[.](\d{1,2})(?:[.](\d{4}|\d{2}))?\b", t)
    if match:
        found = _make_date(today, int(match.group(1)), int(match.group(2)), match.group(3))
        if found:
            return found, _strip_fragment(original, match)

    month_re = "|".join(_MONTHS)
    match = re.search(rf"\b(?:на\s+)?(\d{{1,2}})\s+({month_re})(?:\s+(\d{{4}}))?\b", t)
    if match:
        month = _MONTHS.index(match.group(2)) + 1
        found = _make_date(today, int(match.group(1)), month, match.group(3))
        if found:
            return found, _strip_fragment(original, match)

    return None, " ".join(original.split())


def _make_date(today, day, month, year_text):
    year = int(year_text) if year_text else today.year
    if year_text and len(year_text) == 2:
        year += 2000
    try:
        found = date(year, month, day)
    except ValueError:
        return None
    if not year_text and found < today:
        try:
            found = date(year + 1, month, day)
        except ValueError:
            return None
    return found


def _strip_fragment(text, match):
    """Убирает найденную дату из исходной фразы (text), сохраняя регистр оставшегося текста."""
    rest = text[:match.start()] + " " + text[match.end():]
    return " ".join(rest.split())


def describe_date(day, today):
    """Фраза о дне для голоса и текста: «на сегодня», «на завтра», «в среду», «на 3 января»."""
    delta = (day - today).days
    if delta == 0:
        return "на сегодня"
    if delta == 1:
        return "на завтра"
    if delta == 2:
        return "на послезавтра"
    if 2 < delta < 7:
        return _WEEKDAY_ACC[day.weekday()]
    return f"на {day.day} {_MONTHS[day.month - 1]}"


def day_label(day, today):
    """Подпись дня для вкладки окна: «Сегодня», «Завтра», «среда, 30 декабря»."""
    delta = (day - today).days
    if delta == 0:
        return "Сегодня"
    if delta == 1:
        return "Завтра"
    if delta == 2:
        return "Послезавтра"
    return f"{_WEEKDAYS[day.weekday()]}, {day.day} {_MONTHS[day.month - 1]}"


def format_time(hour, minute):
    return f"{hour:02d}:{minute:02d}"


def combine(day, hour, minute):
    return datetime(day.year, day.month, day.day, hour, minute)
