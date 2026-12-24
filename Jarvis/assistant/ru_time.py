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


def _time_fragment(text):
    """Выделяет фразу времени, не захватывая следующую дату.

    Обычно время стоит после «в» («на завтра в 3 вечера»). Не каждый «в»
    является предлогом времени: «в 15:30 в пятницу» нужно разбирать по первому.
    """
    tokens = text.split()
    starts = []
    for index, token in enumerate(tokens):
        if token not in ("в", "во") or index + 1 >= len(tokens):
            continue
        suffix = tokens[index + 1:]
        if any(
            re.search(r"\d", word) or word in _CARDINALS or word in _TENS
            for word in suffix
        ):
            starts.append(index)

    if starts:
        fragment = " ".join(tokens[starts[-1] + 1:])
    else:
        # Панель передаёт просто «15:30», без предлога «в».
        fragment = text

    # Дата после времени не является его минутами: «в 15 на 25 декабря».
    fragment = re.split(r"\s+(?:на|в|во)\s+", fragment, maxsplit=1)[0]
    months = "|".join(_MONTHS)
    fragment = re.split(
        rf"\s+(?=\d{{1,2}}\s+(?:{months})\b)", fragment, maxsplit=1
    )[0]
    fragment = re.split(
        r"\s+(?=\d{1,2}[.]\d{1,2}(?:[.]\d{2,4})?\b)",
        fragment,
        maxsplit=1,
    )[0]
    return fragment.strip(" .!?,")


def parse_time_ru(text, *, literal_24h=False):
    """Разбирает время: «в 3 вечера» -> (15, 0), «в 15:30» -> (15, 30), «в половине четвёртого» -> (15, 30).

    Числовой формат без предлога «в» («03:00», «3:00») воспринимается как
    24-часовой. Разговорное правило «в 3» -> 15:00 сохраняется; ``literal_24h``
    дополнительно отключает его для поля ``type=time`` в окне.

    Возвращает (часы, минуты) или None, если времени в фразе нет или поля времени
    заполнены некорректно. В формате с двоеточием/точкой минуты должны быть ровно
    две цифры: «15:5», «15:005» и «15:75» не превращаются в «15:00».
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
        base_hour = _ORDINAL_GENITIVE[half.group(1)] - 1
        if base_hour == 0:
            # «половина первого» — 12:30 по умолчанию, как и «первого дня/вечера»;
            # «утра/ночи» однозначно означают 00:30.
            if re.search(_UTRA, t) or re.search(_NOCHI, t):
                hour = 0
            else:
                hour = 12
        else:
            hour = _apply_period(base_hour, t)
        if hour is None:
            return None
        return (hour, 30)

    # «в 3 часа дня» -> «в 3 дня»; «в час дня» -> «в 1 дня»
    t = re.sub(r"\bв час\b", "в 1", t)
    t = re.sub(r"\bчас(?:а|ов)?\b", " ", t)
    # Без предлога «в» числовое время — уже 24-часовой формат. Например,
    # «03:00» означает 3 часа ночи, а не разговорное «в 3» -> 15:00.
    bare_numeric_clock = bool(
        re.search(r"(?<!\w)\d{1,2}\s*[:.]\s*\d{2}(?!\d)", t)
        and not re.search(r"(?:^|\s)(?:в|во)\s+(?=\d)", t)
    )

    fragment = _time_fragment(t)
    fragment = _words_to_digits(fragment)
    numbers = [int(n) for n in re.findall(r"\d+", fragment)]
    if not numbers:
        return None

    first = re.search(r"\d+", fragment)
    if first.start() and (fragment[first.start() - 1].isalnum() or fragment[first.start() - 1] == "_"):
        # Не вытаскиваем время из «abc15:30»: цифры должны быть отдельным токеном.
        return None
    hour_text = first.group(0)
    if len(hour_text) > 2:
        return None
    hour = int(hour_text)
    if hour > 23:
        return None

    tail = fragment[first.end():]
    separated = re.match(r"\s*([:.])\s*(\d+)", tail)
    if separated:
        # Не принимаем «15:5», «15:005», «15:75» и «15:30:45» как 15:00/15:30.
        minute_text = separated.group(2)
        if len(minute_text) != 2:
            return None
        minute = int(minute_text)
        if minute > 59:
            return None
        rest = tail[separated.end():]
        if re.match(r"\s*[:.]", rest):
            return None
        if rest and not rest[0].isspace() and rest[0] not in "?!,;":
            return None
    elif re.match(r"\s*[:.]", tail):
        # Двоеточие/точка есть, но минуты не читаются: «15:-1», «15:abc».
        return None
    else:
        if tail and not tail[0].isspace() and tail[0] not in "?!,;":
            return None
        # «в три двадцать» и «в пятнадцать ноль ноль» тоже поддерживаются.
        minute = numbers[1] if len(numbers) >= 2 else 0
        if minute > 59:
            return None
        if len(numbers) > 2 and any(numbers[2:]):
            return None

    has_period = any(
        re.search(pattern, fragment)
        for pattern in (_UTRA, _DNYA, _VECHERA, _NOCHI)
    )
    if has_period or (not literal_24h and not bare_numeric_clock):
        hour = _apply_period(hour, fragment)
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
