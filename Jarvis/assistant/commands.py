from assistant import intent
from assistant.app_launcher import _startfile, launch_from_start_menu, run_detached
from assistant.app_closer import (
    close_app_window,
    is_blocked_process,
    normalize_name as normalize_process_name,
    terminate_windowless_processes,
)
import ast
import ctypes
import math
import ntpath
import os
import re
import subprocess
import threading
import time
import webbrowser

from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import quote_plus, urlparse

import psutil
from assistant.lazy import LazyModule

ImageGrab = LazyModule('PIL.ImageGrab')


def _pil_imagegrab():
    """Статический импорт PIL.ImageGrab.

    Нужен именно обычный import: при lazy-импорте PyInstaller не включал модуль в
    frozen-сборку, и снимок экрана в Jarvis.exe не работал. Сам импорт ленивый —
    на скорость запуска приложения не влияет.
    """
    from PIL import ImageGrab as _imagegrab

    return _imagegrab

from config import FILE_LOCK, load_tasks, plural, save_tasks
from assistant import day_tasks, file_ops
from assistant.reply import Reply
from assistant.ru_time import combine, day_label, describe_date, format_time, parse_date_ru, parse_time_ru


# =========================================================
# ТАЙМЕР
# =========================================================

timer_lock = threading.RLock()
active_timer = None
timer_end_time = None
timer_label = ""
timer_paused_remaining = None


def speak_timer_finished(label=""):

    from assistant.speech import speak, timer_alarm

    label = str(label or "").strip()

    timer_alarm()
    speak(
        f"Время вышло: {label}."
        if label
        else "Время вышло."
    )


def timer_finished(label=""):

    global active_timer
    global timer_end_time
    global timer_label
    global timer_paused_remaining

    with timer_lock:
        if active_timer is not threading.current_thread():
            return
        active_timer = None
        timer_end_time = None
        timer_label = ""
        timer_paused_remaining = None

    speak_timer_finished(label)


MAX_TIMER_SECONDS = 7 * 24 * 3600


def start_timer(seconds, label=""):

    global active_timer
    global timer_end_time
    global timer_label
    global timer_paused_remaining

    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        return False
    try:
        if not math.isfinite(seconds) or seconds <= 0 or seconds > MAX_TIMER_SECONDS:
            return False
    except (OverflowError, ValueError):
        return False

    with timer_lock:

        if active_timer is not None:

            active_timer.cancel()

        timer_paused_remaining = None
        timer_end_time = (
            time.monotonic() + seconds
        )
        timer_label = str(label or "").strip()

        active_timer = threading.Timer(
            seconds,
            timer_finished,
            args=(label,)
        )

        active_timer.daemon = True

        active_timer.start()

    return True


def cancel_timer():

    global active_timer
    global timer_end_time
    global timer_label
    global timer_paused_remaining

    with timer_lock:

        if active_timer is None and timer_paused_remaining is None:

            return False

        if active_timer is not None:
            active_timer.cancel()

        active_timer = None
        timer_end_time = None
        timer_label = ""
        timer_paused_remaining = None

    return True


def get_timer_label():

    with timer_lock:

        return timer_label


def get_timer_remaining():

    with timer_lock:
        if timer_paused_remaining is not None:
            return int(timer_paused_remaining + 0.999)
        if active_timer is None or timer_end_time is None:
            return None
        remaining = timer_end_time - time.monotonic()

    return max(0, int(remaining + 0.999))


def _timer_remaining_exact():
    if timer_paused_remaining is not None:
        return timer_paused_remaining
    if active_timer is not None and timer_end_time is not None:
        return max(0, timer_end_time - time.monotonic())
    return None


def timer_paused():
    with timer_lock:
        return timer_paused_remaining is not None


def pause_timer():
    global active_timer, timer_end_time, timer_paused_remaining
    with timer_lock:
        if timer_paused_remaining is not None:
            return 'Таймер уже на паузе.'
        remaining = _timer_remaining_exact()
        if remaining is None:
            return 'Сейчас активного таймера нет.'
        if active_timer is not None:
            active_timer.cancel()
        active_timer = None
        timer_end_time = None
        timer_paused_remaining = remaining
    return f'Таймер на паузе. Осталось {format_duration(remaining)}.'


def resume_timer():
    global timer_paused_remaining
    with timer_lock:
        if timer_paused_remaining is None:
            return 'Таймер уже идёт.' if active_timer is not None else 'Сейчас активного таймера нет.'
        remaining, label = timer_paused_remaining, timer_label
        start_timer(remaining, label)
    return f'Таймер продолжен. Осталось {format_duration(remaining)}.'


def adjust_timer(delta):
    """Изменяет текущий таймер, сохраняя метку и паузу; никогда не создаёт новый при отсутствии."""
    global active_timer, timer_end_time, timer_label, timer_paused_remaining
    if isinstance(delta, bool) or not isinstance(delta, (int, float)) or not math.isfinite(delta) or not delta:
        return 'Уточните, на сколько изменить время таймера.'
    with timer_lock:
        remaining = _timer_remaining_exact()
        if remaining is None:
            return 'Сейчас активного таймера нет. Сначала поставьте таймер.'
        new_remaining = remaining + delta
        if new_remaining > MAX_TIMER_SECONDS:
            return 'Таймер не должен превышать 7 суток.'
        label, paused = timer_label, timer_paused_remaining is not None
        if new_remaining <= 0:
            if active_timer is not None:
                active_timer.cancel()
            active_timer = None
            timer_end_time = None
            timer_label = ''
            timer_paused_remaining = None
        elif paused:
            timer_paused_remaining = new_remaining
        else:
            start_timer(new_remaining, label)
    if new_remaining <= 0:
        speak_timer_finished(label)
        return 'Таймер завершён: время вышло.'
    suffix = ' Таймер на паузе.' if paused else ''
    return f'Время таймера изменено. Осталось {format_duration(new_remaining)}.{suffix}'


def format_duration(seconds):

    seconds = int(math.ceil(seconds))

    hours = seconds // 3600
    minutes = (
        seconds % 3600
    ) // 60
    seconds_left = (
        seconds % 60
    )

    parts = []

    if hours:

        parts.append(
            f"{hours} "
            + plural(hours, "час", "часа", "часов")
        )

    if minutes:

        parts.append(
            f"{minutes} "
            + plural(minutes, "минуту", "минуты", "минут")
        )

    if seconds_left:

        parts.append(
            f"{seconds_left} "
            + plural(seconds_left, "секунду", "секунды", "секунд")
        )

    if not parts:

        return "0 секунд"

    return " ".join(parts)


NUMBER_WORDS = {

    "ноль": 0,
    "один": 1,
    "одна": 1,
    "одну": 1,
    "две": 2,
    "два": 2,
    "три": 3,
    "четыре": 4,
    "пять": 5,
    "шесть": 6,
    "семь": 7,
    "восемь": 8,
    "девять": 9,
    "десять": 10,
    "одиннадцать": 11,
    "двенадцать": 12,
    "тринадцать": 13,
    "четырнадцать": 14,
    "пятнадцать": 15,
    "шестнадцать": 16,
    "семнадцать": 17,
    "восемнадцать": 18,
    "девятнадцать": 19,
    "двадцать": 20,
    "тридцать": 30,
    "сорок": 40,
    "пятьдесят": 50,
    "шестьдесят": 60,
    "семьдесят": 70,
    "восемьдесят": 80,
    "девяносто": 90,
    "сто": 100,
    "двести": 200,
    "триста": 300,
    "четыреста": 400,
    "пятьсот": 500,
    "шестьсот": 600,
    "семьсот": 700,
    "восемьсот": 800,
    "девятьсот": 900
}


def _number_rank(value):

    # Составное число пишется по убыванию разрядов: сотни, десятки, единицы.
    if value >= 100:
        return 3

    if value >= 10:
        return 2

    return 1


def replace_number_words(text):

    """«двадцать пять минут» -> «25 минут», «сто двадцать секунд» -> «120 секунд»."""

    result = []

    # Текущее составное число и разряд, который можно добавить следующим.
    total = None
    next_rank = 0

    for word in text.split():

        value = NUMBER_WORDS.get(
            word
        )

        if value is None or value == 0:

            if total is not None:

                result.append(
                    str(total)
                )

                total = None

            result.append(
                word if value is None else "0"
            )

            continue

        rank = _number_rank(value)

        if total is not None and rank < next_rank:

            total += value

        else:

            if total is not None:

                result.append(
                    str(total)
                )

            total = value

        # После 10-19 единицы не добавляются: «пятнадцать пять» — два числа.
        next_rank = (
            0 if 10 <= value < 20
            else rank
        )

    if total is not None:

        result.append(
            str(total)
        )

    return " ".join(result)


_TIMER_QUESTION_START_RE = re.compile(r"(?:сколько|через сколько)\b")
_TIMER_QUESTION_WORDS_RE = re.compile(r"таймер|осталось|остается|остаётся|до конца|до окончания")
_TIMER_NOT_QUESTION_RE = re.compile(r"\bбудет\b|поставь|поставить|включи|засеки|запусти|заведи")


def _is_timer_question(text):
    """«сколько до конца таймера», «сколько времени до конца», «сколько осталось таймеру» — вопрос об остатке.

    Такие фразы отвечаем сами по состоянию таймера, а не через ИИ (он выдумывал время).
    """

    text = normalize_text(text).rstrip("?!. ")

    return bool(
        _TIMER_QUESTION_START_RE.match(text)
        and _TIMER_QUESTION_WORDS_RE.search(text)
        and not _TIMER_NOT_QUESTION_RE.search(text)
    )


# =========================================================
# ТОЧНОЕ ВРЕМЯ И ДАТА
# =========================================================

# «сколько времени», «какой сейчас час», «время» — точный местный ответ вместо
# рассуждений ИИ про время работы системы.
_TIME_QUESTION_RE = re.compile(
    r"^(?:"
    r"сколько\s+(?:времени|время)"
    r"|какое\s+время"
    r"|какой\s+(?:сейчас\s+)?час"
    r"|который\s+час"
    r"|что\s+сейчас\s+(?:по\s+времени|время|час)"
    r"|время\s+сейчас"
    r"|время"
    r"|скажи\s+время"
    r"|время\s+по\s+моему"
    r")$"
)

_DATE_QUESTION_RE = re.compile(
    r"^(?:"
    r"какое\s+сегодня\s+число"
    r"|какой\s+сегодня\s+день"
    r"|какой\s+сегодня\s+день\s+недели"
    r"|какая\s+сегодня\s+дата"
    r"|какой\s+день\s+недели"
    r"|какая\s+дата"
    r"|какое\s+число"
    r"|какая\s+сегодня\s+неделя"
    r")$"
)

_WEEKDAYS_RU = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")
_MONTHS_RU = ("января", "февраля", "марта", "апреля", "мая", "июня",
              "июля", "августа", "сентября", "октября", "ноября", "декабря")


def current_time_reply(text):
    """Точное время и дата по часам компьютера. None — это не вопрос про время."""
    phrase = normalize_text(text).rstrip("?!. ")
    if not phrase:
        return None
    now = datetime.now()
    from assistant.speech import clock_in_words, date_in_words

    if _DATE_QUESTION_RE.match(phrase):
        day_text = (
            f"Сегодня {_WEEKDAYS_RU[now.weekday()]}, "
            f"{now.day} {_MONTHS_RU[now.month - 1]} {now.year} года."
        )
        spoken = (
            f"Сегодня {_WEEKDAYS_RU[now.weekday()]}, "
            f"{date_in_words(now.day, _MONTHS_RU[now.month - 1], now.year)}."
        )
        return Reply(day_text, spoken=spoken)

    if not _TIME_QUESTION_RE.match(phrase):
        return None

    clock = f"{now.hour:02d}:{now.minute:02d}"
    return Reply(
        f"Сейчас {clock}.",
        spoken=f"Сейчас {clock_in_words(now.hour, now.minute)}.",
    )



def _timer_value(raw, multiplier):
    """Безопасно переводит число из команды таймера в секунды."""
    try:
        value = float(raw.replace(",", ".")) * multiplier
    except (ValueError, OverflowError):
        return None
    if not math.isfinite(value) or value < 0 or value > MAX_TIMER_SECONDS:
        return None
    return int(value)


def extract_timer_seconds(text):

    text = normalize_text(
        text
    )

    text = replace_number_words(
        text
    )

    total_seconds = 0

    if "полчаса" in text:
        total_seconds += 30 * 60

    if "полторы минуты" in text:
        total_seconds += 90

    if "полтора часа" in text:
        total_seconds += 90 * 60

    if "полминуты" in text:
        total_seconds += 30

    # Число должно быть отдельным токеном: не вычленяем «5» из «-5»,
    # «2.3» из «1.2.3» или «9999» из «1e9999». Unit может быть без пробела.
    number = r"(?<![\w.,+-])(\d+(?:[.,]\d+)?)(?![\d.,])"
    hour_match = re.search(
        number + r"\s*(?:часа|часов|часу|час)\b",
        text
    )

    minute_match = re.search(
        number + r"\s*(?:минуты|минуту|минут|минута|мин)\b",
        text
    )

    second_match = re.search(
        number + r"\s*(?:секунды|секунду|секунд|секунда|сек)\b",
        text
    )

    if hour_match:
        value = _timer_value(hour_match.group(1), 3600)
        if value is None:
            return None
        total_seconds += value

    if minute_match:
        value = _timer_value(minute_match.group(1), 60)
        if value is None:
            return None
        total_seconds += value

    if second_match:
        value = _timer_value(second_match.group(1), 1)
        if value is None:
            return None
        total_seconds += value

    if not hour_match and re.search(r"\bна час\b", text):

        total_seconds += 3600

    if not minute_match and re.search(r"\bна минуту\b", text):

        total_seconds += 60

    if total_seconds > 0:

        return total_seconds

    simple_number = re.fullmatch(
        r"\d+",
        text.strip()
    )

    if simple_number:
        try:
            return int(simple_number.group())
        except (ValueError, OverflowError):
            return None

    return None


_TIMER_MODIFY_RE = re.compile(
    r'^(?:(?:пожалуйста|мне|сейчас|давай)\s+)*(?P<verb>укороти(?:ть)?|сократи(?:ть)?|уменьши(?:ть)?|'
    r'убавь|убавить|убери|убрать|отними|отнять|вычти|вычесть|сними|снять|увеличь|увеличить|'
    r'продли(?:ть)?|добавь|добавить|прибавь|прибавить|накинь|накинуть)\b', re.I,
)
_TIMER_MINUS = {'укороти', 'укоротить', 'сократи', 'сократить', 'уменьши', 'уменьшить', 'убавь', 'убавить',
               'убери', 'убрать', 'отними', 'отнять', 'вычти', 'вычесть', 'сними', 'снять'}
_TIMER_PAUSE_RE = re.compile(r'^(?:(?:пожалуйста|мне|сейчас)\s+)*(?:(?:поставь|поставить|включи|включить)\s+(?:(?:этот|текущий|мой|активный)?\s*таймер\s+)?(?:на\s+)?паузу|пауза|приостанови(?:ть)?)(?:\s+(?:этот|текущий|мой|активный)?\s*таймер(?:а|у)?)?[.!?]*$')
_TIMER_RESUME_RE = re.compile(r'^(?:(?:пожалуйста|мне|сейчас)\s+)*(?:продолжи(?:ть)?|возобнови(?:ть)?|сними(?:те)?\s+(?:(?:этот|текущий|мой|активный)?\s*таймер\s+)?с\s+паузы|снять\s+с\s+паузы)(?:\s+(?:этот|текущий|мой|активный)?\s*таймер)?[.!?]*$')


def timer_action(text):
    """Локальное намерение изменения текущего таймера, не создание нового."""
    phrase = intent.clean_phrase(text).strip(' .!?')
    if not phrase:
        return None
    explicit = bool(re.search(r'\bтаймер\w*\b', phrase))
    if _TIMER_PAUSE_RE.fullmatch(phrase):
        if explicit or get_timer_remaining() is not None:
            return pause_timer()
    if _TIMER_RESUME_RE.fullmatch(phrase):
        if explicit or timer_paused():
            return resume_timer()
    match = _TIMER_MODIFY_RE.match(phrase)
    if not match and explicit:
        relative = re.search(r'\b(?:короче|меньше|длиннее|больше)\b', phrase)
        if relative and re.search(r'\b(?:сделай|поставь|измени)\b', phrase):
            seconds = extract_timer_seconds(phrase)
            if seconds is None:
                return 'Уточните, на сколько минут или секунд изменить таймер.'
            return adjust_timer(-seconds if relative.group() in ('короче', 'меньше') else seconds)
    if not match or not (explicit or get_timer_remaining() is not None):
        return None
    if not explicit and re.search(r'\b(?:задач|задани|дело|файл|папк|музык|звук|громкост)', phrase):
        return None
    seconds = extract_timer_seconds(phrase)
    if seconds is None:
        if re.fullmatch(r'(?:убери|убрать|сними|снять)\s+(?:(?:этот|текущий|мой|активный)\s+)?таймер', phrase):
            return None  # «убери таймер» — прежняя команда отмены, не изменения длительности
        return 'Уточните, на сколько минут или секунд изменить таймер.' if explicit else None
    return adjust_timer(-seconds if match.group('verb').lower() in _TIMER_MINUS else seconds)


# =========================================================
# WINDOWS MEDIA KEYS
# =========================================================

VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF

VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_PLAY_PAUSE = 0xB3

# Что именно можно поставить на паузу: трек, песня, аудио, видео, музыка, плеер.
_MEDIA_OBJECT = (
    r"(?:трек\w*|песн\w*|аудио|видео|музык\w*|плеер\w*|звук|"
    r"воспроизведени\w*|композици\w*|запис\w*)"
)

# «поставь паузу на трек», «поставь на паузу трек», «пауза на треке», «трек на паузу».
_MEDIA_PAUSE_RE = re.compile(
    r"^(?:поставь|поставить|поставьте|включи|взведи|дай)?\s*"
    r"(?:"
    r"(?:паузу|пауза)\s+(?:на|с)\s+(?P<obj1>" + _MEDIA_OBJECT + r")"
    r"|на\s+паузу\s+(?P<obj2>" + _MEDIA_OBJECT + r")"
    r"|(?P<obj3>" + _MEDIA_OBJECT + r")\s+на\s+паузу"
    r")$"
)

# «продолжи трек», «возобнови песню», «верни музыку».
_MEDIA_RESUME_RE = re.compile(
    r"^(?:продолжи|продолжить|продолжите|возобнови|возобновить|включи\s+обратно|"
    r"верни|восстанови)\s+(?P<obj>" + _MEDIA_OBJECT + r")$"
)

KEYEVENTF_KEYUP = 0x0002


def press_key(key):
    """Нажимает виртуальную клавишу Windows. Возвращает True при реальном вызове."""
    try:
        ctypes.windll.user32.keybd_event(
            key,
            0,
            0,
            0
        )

        ctypes.windll.user32.keybd_event(
            key,
            0,
            KEYEVENTF_KEYUP,
            0
        )
        return True
    except (AttributeError, OSError) as error:
        print("Ошибка отправки клавиши:", error)
        return False


# =========================================================
# ПРИЛОЖЕНИЯ
# =========================================================

APP_ALIASES = {

    "яндекс": [
        "yandex",
        "yandex browser",
        "browser"
    ],

    "яндекс браузер": [
        "yandex",
        "yandex browser",
        "browser"
    ],

    "браузер": [
        "yandex",
        "yandex browser",
        "browser"
    ],

    "хром": [
        "chrome"
    ],

    "гугл хром": [
        "chrome"
    ],

    "edge": [
        "msedge"
    ],

    "эдж": [
        "msedge"
    ],

    "firefox": [
        "firefox"
    ],

    "фаерфокс": [
        "firefox"
    ],

    "телеграм": [
        "telegram"
    ],

    "telegram": [
        "telegram"
    ],

    "стим": [
        "steam"
    ],

    "steam": [
        "steam"
    ],

    "дискорд": [
        "discord"
    ],

    "discord": [
        "discord"
    ],

    "вс код": [
        "code"
    ],

    "visual studio code": [
        "code"
    ],

    "vs code": [
        "code"
    ],

    "калькулятор": [
        "calculator"
    ],

    "дота": [
        "dota2"
    ],

    "дота 2": [
        "dota2"
    ],

    "dota 2": [
        "dota2"
    ],

    "dota2": [
        "dota2"
    ],
    "яндекс музыка": ["yandexmusic"],
    "yandex music": ["yandexmusic"],
    "roblox": ["roblox"],
    "роблокс": ["roblox"],
    "xbox": ["xbox"],
}


# Общие названия браузера: закрывается один браузер, а не все сразу.
GENERIC_BROWSER_NAMES = {
    "браузер",
}


KNOWN_PROCESSES = {

    "яндекс браузер": [
        "browser.exe"
    ],

    "яндекс": [
        "browser.exe"
    ],

    "браузер": [
        "browser.exe",
        "chrome.exe",
        "msedge.exe",
        "firefox.exe"
    ],

    "телеграм": [
        "telegram.exe",
        "telegramdesktop.exe"
    ],

    "steam": [
        "steam.exe"
    ],

    "стим": [
        "steam.exe"
    ],

    "discord": [
        "discord.exe"
    ],

    "дискорд": [
        "discord.exe"
    ],

    "vs code": [
        "code.exe"
    ],

    "вс код": [
        "code.exe"
    ],

    "visual studio code": [
        "code.exe"
    ],

    "хром": [
        "chrome.exe"
    ],

    "гугл хром": [
        "chrome.exe"
    ],

    "edge": [
        "msedge.exe"
    ],

    "эдж": [
        "msedge.exe"
    ],

    "firefox": [
        "firefox.exe"
    ],

    "фаерфокс": [
        "firefox.exe"
    ],

    "файрфокс": [
        "firefox.exe"
    ],

    "блокнот": [
        "notepad.exe"
    ],

    "notepad": [
        "notepad.exe"
    ],

    "калькулятор": [
        "calculatorapp.exe",
        "calc.exe"
    ],

    "calculator": [
        "calculatorapp.exe",
        "calc.exe"
    ],

    "пейнт": [
        "mspaint.exe"
    ],

    "paint": [
        "mspaint.exe"
    ],

    "дота": [
        "dota2.exe"
    ],

    "дота 2": [
        "dota2.exe"
    ],

    "dota 2": [
        "dota2.exe"
    ],

    "dota2": [
        "dota2.exe"
    ],
    "яндекс музыка": ["Яндекс Музыка.exe", "YandexMusic.exe", "Yandex.Music.exe"],
    "yandex music": ["Яндекс Музыка.exe", "YandexMusic.exe", "Yandex.Music.exe"],
    "roblox": ["RobloxPlayerBeta.exe", "RobloxPlayer.exe", "Roblox.exe", "RobloxPlayerLauncher.exe"],
    "роблокс": ["RobloxPlayerBeta.exe", "RobloxPlayer.exe", "Roblox.exe", "RobloxPlayerLauncher.exe"],
    "xbox": ["GamingApp.exe", "XboxApp.exe", "XboxPcApp.exe"],
}


_YANDEX_BROWSER_PATHS = [
    os.path.expandvars(r"%LOCALAPPDATA%\Yandex\YandexBrowser\Application\browser.exe"),
    r"C:\Program Files\Yandex\YandexBrowser\Application\browser.exe",
    r"C:\Program Files (x86)\Yandex\YandexBrowser\Application\browser.exe",
]

_CHROME_PATHS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
]

_EDGE_PATHS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

_FIREFOX_PATHS = [
    r"C:\Program Files\Mozilla Firefox\firefox.exe",
    r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
]

_TELEGRAM_PATHS = [
    os.path.expandvars(r"%APPDATA%\Telegram Desktop\Telegram.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\Telegram Desktop\Telegram.exe"),
]

_YANDEX_MUSIC_PATHS = [
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\YandexMusic\Яндекс Музыка.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\YandexMusic\YandexMusic.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\YandexMusic\Yandex.Music.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\Yandex\YandexMusic\Яндекс Музыка.exe"),
    r"C:\Program Files\YandexMusic\Яндекс Музыка.exe",
]

_VSCODE_PATHS = [
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe"),
    r"C:\Program Files\Microsoft VS Code\Code.exe",
    r"C:\Program Files (x86)\Microsoft VS Code\Code.exe",
]

COMMON_PATHS = {
    "yandex": _YANDEX_BROWSER_PATHS,
    "yandex browser": _YANDEX_BROWSER_PATHS,
    "browser": _YANDEX_BROWSER_PATHS,
    "яндекс": _YANDEX_BROWSER_PATHS,
    "яндекс браузер": _YANDEX_BROWSER_PATHS,
    "браузер": _YANDEX_BROWSER_PATHS,
    "яндекс музыка": _YANDEX_MUSIC_PATHS,
    "yandex music": _YANDEX_MUSIC_PATHS,
    "yandexmusic": _YANDEX_MUSIC_PATHS,
    "chrome": _CHROME_PATHS,
    "хром": _CHROME_PATHS,
    "msedge": _EDGE_PATHS,
    "edge": _EDGE_PATHS,
    "firefox": _FIREFOX_PATHS,
    "steam": [
        r"C:\Program Files (x86)\Steam\steam.exe",
        r"C:\Program Files\Steam\steam.exe",
    ],
    "telegram": _TELEGRAM_PATHS,
    "телеграм": _TELEGRAM_PATHS,
    "discord": [
        os.path.expandvars(r"%LOCALAPPDATA%\Discord\Update.exe"),
    ],
    "vs code": _VSCODE_PATHS,
    "вс код": _VSCODE_PATHS,
    "visual studio code": _VSCODE_PATHS,
    "code": _VSCODE_PATHS,
    "калькулятор": ["calc.exe"],
    "calc": ["calc.exe"],
    "блокнот": ["notepad.exe"],
    "notepad": ["notepad.exe"],
    "проводник": ["explorer.exe"],
    "explorer": ["explorer.exe"],
}

_APP_PATHS_REGISTRY_NAMES = {
    "yandex": ["browser.exe"],
    "yandex browser": ["browser.exe"],
    "browser": ["browser.exe"],
    "chrome": ["chrome.exe"],
    "msedge": ["msedge.exe"],
    "firefox": ["firefox.exe"],
    "telegram": ["Telegram.exe"],
    "steam": ["steam.exe"],
    "code": ["Code.exe"],
    "vs code": ["Code.exe"],
    "notepad": ["notepad.exe"],
    "calc": ["calc.exe"],
    "explorer": ["explorer.exe"],
}

_SYSTEM_EXES = {"calc.exe", "notepad.exe", "explorer.exe"}


def _find_in_app_paths(exe_name):
    """Ищет приложение в реестре Windows App Paths (HKCU/HKLM)."""
    if os.name != "nt" or not exe_name:
        return None
    try:
        import winreg
    except ImportError:
        return None
    subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, subkey) as key:
                value, _ = winreg.QueryValueEx(key, None)
                candidate = os.path.expandvars(str(value or "").strip().strip('"'))
                if candidate and os.path.exists(candidate):
                    return candidate
        except OSError:
            continue
    return None


def _protocol_registered(scheme):
    """Проверяет, зарегистрирован ли URI-протокол (например, steam://) в Windows."""
    if os.name != "nt" or not scheme:
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, scheme):
            return True
    except (ImportError, OSError):
        return False


def _spawn_and_verify(cmd, cwd=None):
    """Запускает процесс и проверяет, что он не завершился сразу с ошибкой."""
    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": os.name != "nt",
    }
    if cwd and os.path.isdir(cwd):
        kwargs["cwd"] = cwd
    try:
        proc = subprocess.Popen(cmd, **kwargs)
    except OSError as error:
        print(f"Ошибка запуска процесса {cmd}: {error}")
        return False

    poll = getattr(proc, "poll", None)
    if callable(poll):
        try:
            code = poll()
        except Exception:
            code = None
        if isinstance(code, int) and not isinstance(code, bool):
            if code != 0:
                print(f"Процесс {cmd} завершился с кодом {code}")
                return False
    return True


def normalize_text(text):

    return (
        str(text or "")
        .lower()
        .strip()
        .replace("ё", "е")
    )


def find_app(app_name):

    normalized = normalize_text(
        app_name
    )

    aliases = APP_ALIASES.get(
        normalized,
        [normalized]
    )

    for alias in aliases:

        paths = COMMON_PATHS.get(
            alias,
            []
        )

        for path in paths:

            if path in _SYSTEM_EXES:

                return path

            if os.path.exists(path):

                return path

        for reg_name in _APP_PATHS_REGISTRY_NAMES.get(alias, []):

            reg_path = _find_in_app_paths(reg_name)

            if reg_path:

                return reg_path

        executable = shutil_which(
            alias
        )

        if executable:

            return executable

    return None


def shutil_which(name):

    try:

        import shutil

        return shutil.which(name)

    except Exception:

        return None


def _shell_open(target):
    """Открывает ms-settings:, shell:… или файл через ShellExecute. True только без ошибки."""
    if not hasattr(os, "startfile"):
        return False
    scheme = target.split(":", 1)[0]
    # Для незарегистрированного протокола Windows показывает окно «Найти приложение» без ошибки.
    if len(scheme) > 1 and scheme != "shell" and ":" in target and not _protocol_registered(scheme):
        return False
    # Для shell:AppsFolder ошибка «нет такой программы» приходит чуть позже, чем для остальных.
    return _startfile(target, wait=1.0 if scheme == "shell" else 0.3)


def _local_executable(app):
    if app.key == 'яндекс музыка':
        return next((path for path in _YANDEX_MUSIC_PATHS if os.path.isfile(path)), None)
    if app.key == 'roblox':
        local = os.environ.get('LOCALAPPDATA')
        if local:
            root = Path(local) / 'Roblox' / 'Versions'
            try:
                candidates = [p for p in root.glob('*/RobloxPlayerBeta.exe') if p.is_file()]
                if not candidates:
                    candidates = [p for p in root.glob('*/RobloxPlayer.exe') if p.is_file()]
                if candidates:
                    return str(max(candidates, key=lambda path: path.stat().st_mtime))
            except OSError:
                pass
        return None
    return None


def _executable_parent(path):
    return ntpath.dirname(path) if '\\' in str(path) else str(Path(path).parent)


def _launch_known_app(app):
    """Запускает приложение из каталога intent.APPS: команда Windows, затем протокол."""
    if app.key in ('яндекс музыка', 'roblox', 'xbox'):
        from assistant import app_launcher
        if app.key == 'roblox':
            local = _local_executable(app)
            if local and (_spawn_and_verify([local], cwd=_executable_parent(local)) or _shell_open(local)):
                return True
        # Для Store AUMID узнаём у Windows: Roblox имеет несколько разных package ID.
        if app.key in ('roblox', 'xbox') and os.name == 'nt':
            app_launcher.get_start_apps(wait=True)
        if app.key in ('roblox', 'xbox'):
            for title in app.shortcuts:
                for candidate in app_launcher.find_app_shortcuts(title, min_score=80):
                    if isinstance(candidate, app_launcher.StoreApp) and _shell_open(str(candidate)):
                        return True
        if app.key == 'яндекс музыка':
            # У некоторых установщиков exe лежит в папке, но ярлыка в «Пуск» нет.
            local = _local_executable(app)
            if local and (_spawn_and_verify([local], cwd=_executable_parent(local)) or _shell_open(local)):
                return True
            for title in app.shortcuts:
                for candidate in app_launcher.find_app_shortcuts(title, min_score=80):
                    if isinstance(candidate, Path) and candidate.exists() and _startfile(str(candidate)):
                        return True
    for exe in app.exes:
        path = shutil_which(exe) or _find_in_app_paths(exe if exe.lower().endswith('.exe') else exe + '.exe')
        # taskmgr и подобные требуют повышения прав: CreateProcess отказывает, ShellExecute — нет.
        if path and (_spawn_and_verify([path]) or _shell_open(path)):
            return True
    if app.key in ('roblox', 'xbox'):
        for uri in app.uris:
            if _shell_open(uri):
                return True
        return False
    return any(_shell_open(uri) for uri in app.uris)


def launch_app(app_name):

    known = intent.resolve_app(app_name)
    if known is not None:
        if _launch_known_app(known):
            return True
        if known.key in ('roblox', 'xbox'):
            return False
        app_name = known.key

    normalized = normalize_text(
        app_name
    )

    # Dota 2 запускаем через Steam App ID 570 (только если Steam реально установлен).
    if normalized in [
        "дота",
        "дота 2",
        "dota 2",
        "dota2"
    ]:

        steam_exe = find_app("steam")
        if hasattr(os, "startfile") and (_protocol_registered("steam") or steam_exe):
            if _startfile("steam://rungameid/570"):
                return True
        if steam_exe:
            return _spawn_and_verify(
                [steam_exe, "steam://rungameid/570"],
                cwd=str(Path(steam_exe).parent),
            )
        print("Не удалось запустить Dota 2: Steam не найден.")
        return False

    app_path = find_app(
        app_name
    )

    if not app_path:

        return False

    try:

        if app_path in _SYSTEM_EXES:

            return _spawn_and_verify([app_path])

        elif (
            app_path.lower().endswith("update.exe")
            and "discord" in app_path.lower()
        ):

            return _spawn_and_verify(
                [app_path, "--processStart", "Discord.exe"],
                cwd=str(Path(app_path).parent),
            )

        else:

            cwd = str(Path(app_path).parent) if os.path.isabs(app_path) else None
            if _spawn_and_verify([app_path], cwd=cwd):
                return True
            if hasattr(os, "startfile") and os.path.exists(app_path):
                return _startfile(app_path)
            return False

    except Exception as error:

        print(
            "Ошибка запуска:",
            error
        )

        return False



_last_app = None
_app_context_lock = threading.Lock()
_APP_PRONOUNS = {'его', 'ее', 'её', 'это', 'эту', 'этот', 'приложение', 'программу', 'программа', 'окно',
                 'последнее приложение', 'последнюю программу', 'текущую программу', 'это приложение', 'эту программу'}


def remember_app(name):
    global _last_app
    if not name:
        return
    known = intent.resolve_app(name)
    with _app_context_lock:
        _last_app = (known.key if known else str(name), known.name if known else str(name))


def last_app():
    with _app_context_lock:
        return _last_app


def resolve_app_reference(name):
    phrase = intent.clean_phrase(name)
    if phrase not in _APP_PRONOUNS:
        return name
    current = last_app()
    return current[0] if current else ''


def open_application(app_name):
    """
    Общий путь запуска для голосовых команд и инструментов ИИ.
    Возвращает (статус, название, варианты): launched / ambiguous / error / not_found.
    """
    known = intent.resolve_app(app_name)
    if launch_app(app_name):
        remember_app(known.key if known else app_name)
        return "launched", known.name if known else app_name, []
    if known is None:
        status, name, alternatives = launch_from_start_menu(intent.clean_target(app_name) or app_name)
        if status == 'launched':
            remember_app(name or app_name)
        return status, name, alternatives
    # Для известного приложения подходит только точное название: «параметры» не должны
    # открыть случайный ярлык «Языковые параметры».
    for title in known.shortcuts or (known.key,):
        status, _, _ = launch_from_start_menu(title, min_score=80)
        if status in ("launched", "error"):
            if status == 'launched':
                remember_app(known.key)
            return status, known.name, []
    return "not_found", known.name, []


# =========================================================
# WINDOWS ОКНА
# =========================================================

def _configure_user32_windows(user32):
    """Задаёт argtypes/restype для корректной работы с 64-битными HWND."""
    hwnd_t = ctypes.c_void_p
    try:
        user32.IsWindowVisible.argtypes = [hwnd_t]
        user32.IsWindowVisible.restype = ctypes.c_bool
        user32.GetWindowTextLengthW.argtypes = [hwnd_t]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [hwnd_t, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowThreadProcessId.argtypes = [hwnd_t, ctypes.POINTER(ctypes.c_ulong)]
        user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
    except (AttributeError, TypeError):
        pass


def get_window_titles():

    user32 = ctypes.windll.user32
    _configure_user32_windows(user32)

    EnumWindows = user32.EnumWindows
    EnumWindowsProc = ctypes.WINFUNCTYPE(
        ctypes.c_bool,
        ctypes.c_void_p,
        ctypes.c_void_p
    )

    GetWindowTextLengthW = (
        user32.GetWindowTextLengthW
    )

    GetWindowTextW = (
        user32.GetWindowTextW
    )

    IsWindowVisible = (
        user32.IsWindowVisible
    )

    windows = []

    def callback(hwnd, _):

        if not IsWindowVisible(hwnd):

            return True

        length = GetWindowTextLengthW(
            hwnd
        )

        if length == 0:

            return True

        buffer = ctypes.create_unicode_buffer(
            length + 1
        )

        GetWindowTextW(
            hwnd,
            buffer,
            length + 1
        )

        title = buffer.value.strip()

        if title:

            windows.append(
                (hwnd, title)
            )

        return True

    EnumWindows(
        EnumWindowsProc(callback),
        0
    )

    return windows


def get_process_name_from_window(
    hwnd
):

    user32 = ctypes.windll.user32
    _configure_user32_windows(user32)

    process_id = ctypes.c_ulong()

    user32.GetWindowThreadProcessId(
        hwnd,
        ctypes.byref(process_id)
    )

    try:

        process = psutil.Process(
            process_id.value
        )

        return (
            process.name()
            .lower()
        )

    except Exception:

        return ""


def get_open_apps():

    found = set()

    windows = get_window_titles()

    for hwnd, title in windows:

        process_name = (
            get_process_name_from_window(
                hwnd
            )
        )

        if process_name == "browser.exe":

            found.add(
                "Яндекс Браузер"
            )

        elif process_name in [
            "telegram.exe",
            "telegramdesktop.exe"
        ]:

            found.add(
                "Telegram"
            )

        elif process_name == "steam.exe":

            found.add(
                "Steam"
            )

        elif process_name == "code.exe":

            found.add(
                "VS Code"
            )

        elif process_name == "discord.exe":

            found.add(
                "Discord"
            )

        elif process_name == "chrome.exe":

            found.add(
                "Google Chrome"
            )

        elif process_name == "msedge.exe":

            found.add(
                "Microsoft Edge"
            )

        elif process_name == "firefox.exe":

            found.add(
                "Firefox"
            )

        elif process_name == "dota2.exe":

            found.add(
                "Dota 2"
            )

    return sorted(found)


# =========================================================
# МУЗЫКА
# =========================================================

KNOWN_SITES = {
    "youtube": "https://www.youtube.com/",
    "ютуб": "https://www.youtube.com/",
    "ютюб": "https://www.youtube.com/",
    "google": "https://www.google.com/",
    "гугл": "https://www.google.com/",
    "яндекс": "https://ya.ru/",
    "yandex": "https://ya.ru/",
    "вк": "https://vk.com/",
    "vk": "https://vk.com/",
    "вконтакте": "https://vk.com/",
    "википедия": "https://ru.wikipedia.org/",
    "википедию": "https://ru.wikipedia.org/",
    "вики": "https://ru.wikipedia.org/",
    "wikipedia": "https://ru.wikipedia.org/",
    "гитхаб": "https://github.com/",
    "github": "https://github.com/",
    "почта": "https://mail.yandex.ru/",
    "яндекс почта": "https://mail.yandex.ru/",
    "яндекс почту": "https://mail.yandex.ru/",
    "mail": "https://mail.ru/",
    "мейл": "https://mail.ru/",
    "озон": "https://www.ozon.ru/",
    "ozon": "https://www.ozon.ru/",
    "вайлдберриз": "https://www.wildberries.ru/",
    "вб": "https://www.wildberries.ru/",
    "wildberries": "https://www.wildberries.ru/",
    "авито": "https://www.avito.ru/",
    "avito": "https://www.avito.ru/",
    "телеграм веб": "https://web.telegram.org/",
    "яндекс музыка": "https://music.yandex.ru/",
    "яндекс музыку": "https://music.yandex.ru/",
    "ютьюб": "https://www.youtube.com/",
    "вайлдберис": "https://www.wildberries.ru/",
    "валдберис": "https://www.wildberries.ru/",
    "яндекс карты": "https://yandex.ru/maps/",
    "гугл карты": "https://www.google.com/maps",
    "гугл переводчик": "https://translate.google.com/",
    "яндекс переводчик": "https://translate.yandex.ru/",
    "переводчик": "https://translate.yandex.ru/",
    "яндекс маркет": "https://market.yandex.ru/",
    "яндекс диск": "https://disk.yandex.ru/",
    "гмейл": "https://mail.google.com/",
    "gmail": "https://mail.google.com/",
    "гмаил": "https://mail.google.com/",
    "гмейл": "https://mail.google.com/",
    "джимейл": "https://mail.google.com/",
    "твич": "https://www.twitch.tv/",
    "twitch": "https://www.twitch.tv/",
    "кинопоиск": "https://www.kinopoisk.ru/",
    "рутуб": "https://rutube.ru/",
    "rutube": "https://rutube.ru/",
    "госуслуги": "https://www.gosuslugi.ru/",
    "хабр": "https://habr.com/",
    "habr": "https://habr.com/",
    "реддит": "https://www.reddit.com/",
    "reddit": "https://www.reddit.com/",
    "чат гпт": "https://chatgpt.com/",
    "chatgpt": "https://chatgpt.com/",
}

_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+(?:/[^\s]*)?$", re.IGNORECASE)


_SITE_STEMS = {intent.site_stem(name): url for name, url in KNOWN_SITES.items()}


def known_site(name):
    """Адрес популярного сайта по названию в любом падеже: «википедия», «википедию», «на википедии»."""
    name = normalize_text(name)
    return KNOWN_SITES.get(name) or _SITE_STEMS.get(intent.site_stem(name))


def resolve_website_url(name_or_url):
    """Преобразует название популярного сайта или домен/URL в безопасный https-URL."""
    raw = str(name_or_url or "").strip()
    if not raw:
        return None
    normalized = normalize_text(raw)
    known = known_site(normalized)
    if known:
        return known
    candidate = raw
    if "://" not in candidate:
        if not _DOMAIN_RE.match(candidate):
            return None
        candidate = "https://" + candidate
    parsed = urlparse(candidate)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return candidate


def open_url(url):
    """Открывает http/https URL в браузере. False — если Windows сразу сообщила об ошибке.

    Не ждёт, пока браузер запустится: на холодном старте это занимало несколько секунд.
    """
    parsed = urlparse(str(url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    target = str(url).strip()
    return run_detached(lambda: _open_in_browser(target), wait=0.5)


def _open_in_browser(target):
    try:
        if webbrowser.open(target):
            remember_app('браузер')
            return True
    except (OSError, webbrowser.Error) as error:
        print("Ошибка webbrowser.open:", error)

    if hasattr(os, "startfile"):
        try:
            os.startfile(target)
            remember_app('браузер')
            return True
        except OSError as error:
            print("Ошибка os.startfile для URL:", error)

    for browser_alias in ("яндекс браузер", "хром", "edge", "firefox"):
        browser_exe = find_app(browser_alias)
        if browser_exe and os.path.isabs(browser_exe):
            if _spawn_and_verify([browser_exe, target], cwd=str(Path(browser_exe).parent)):
                remember_app(browser_alias)
                return True

    return False


YANDEX_MUSIC_URL = (
    "https://music.yandex.ru/"
)


def open_yandex_music():

    status, _, _ = open_application('яндекс музыка')
    return status == 'launched'


def music_play_pause():

    return press_key(
        VK_MEDIA_PLAY_PAUSE
    )


def music_next():

    return press_key(
        VK_MEDIA_NEXT_TRACK
    )


def music_previous():

    return press_key(
        VK_MEDIA_PREV_TRACK
    )


def volume_up():

    """Один шаг громче. Сначала точный API, при неудаче — клавиша Windows."""

    from assistant import audio_volume

    if audio_volume.step_volume(True):
        return True
    return press_key(
        VK_VOLUME_UP
    )


def volume_down():

    """Один шаг тише. Сначала точный API, при неудаче — клавиша Windows."""

    from assistant import audio_volume

    if audio_volume.step_volume(False):
        return True
    return press_key(
        VK_VOLUME_DOWN
    )


def volume_mute():

    """Заглушает звук. Сначала точный API, при неудаче — клавиша Windows."""

    from assistant import audio_volume

    if audio_volume.set_muted(True):
        return True
    return press_key(
        VK_VOLUME_MUTE
    )


def volume_unmute():

    """Снимает заглушение: в Windows клавиша «громче» включает звук, если он был выключен."""

    from assistant import audio_volume

    if audio_volume.set_muted(False):
        return True
    return press_key(
        VK_VOLUME_UP
    )


# =========================================================
# ГРОМКОСТЬ: понимаем формулировки целиком, а не по точному совпадению
# =========================================================

_VOLUME_NOUN = r"(?:громкост\w*|звук\w*|динамик\w*|наушник\w*)"
# «на компьютере» — уточнение места, а не часть команды.
_VOLUME_PLACE_RE = re.compile(
    r"\s+на\s+(?:компьютере|компе|пк|ноутбуке|ноуте|системе|устройстве|колонках|наушниках)"
)
_VOLUME_UP_RE = re.compile(
    rf"^(?:сделай\s+|сделайте\s+)?(?:"
    rf"(?:по)?громче"
    rf"|(?:увелич\w*|прибав\w*|добав\w*|подним\w*|повысь\w*)\s+{_VOLUME_NOUN}"
    rf"|{_VOLUME_NOUN}\s+(?:погромче|громче|больше|выше|повыше)"
    rf")$"
)
_VOLUME_DOWN_RE = re.compile(
    rf"^(?:сделай\s+|сделайте\s+)?(?:"
    rf"(?:по)?тише"
    rf"|(?:убав\w*|уменьш\w*|сниз\w*)\s+{_VOLUME_NOUN}"
    rf"|{_VOLUME_NOUN}\s+(?:потише|тише|меньше|ниже)"
    rf")$"
)
_VOLUME_MUTE_RE = re.compile(
    rf"^(?:"
    rf"(?:выключ\w*|отключ\w*|заглуш\w*|убер\w*|переключ\w*)\s+{_VOLUME_NOUN}"
    rf"|(?:без\s+звука|звук\s+выключ\w*|выключи\s+звук|muted|на\s+mute)"
    rf")$"
)
_VOLUME_UNMUTE_RE = re.compile(
    rf"^(?:"
    rf"(?:включ\w*|верн\w*|разблокир\w*)\s+{_VOLUME_NOUN}"
    rf"|(?:звук\s+включ\w*|включи\s+звук|unmute|с\s+mute|со\s+звука)"
    rf")$"
)

# Проценты: «поставь громкость до значения 39%», «прибавь громкость на 20%».
_VOLUME_VALUE = r"(?P<value>\d{1,3})"
_VOLUME_PERCENT = r"\s*(?:%|процент\w*|процентами?)"
_VOLUME_SET_RE = re.compile(
    rf"^(?:поставь|поставить|установи|установить|выставь|выставить|задай|задать|"
    rf"сделай|сделать)\s+{_VOLUME_NOUN}\s*(?:до\s+значения|до|на|в|равную|равно)?\s*"
    rf"{_VOLUME_VALUE}{_VOLUME_PERCENT}?$"
)
_VOLUME_SET_BARE_RE = re.compile(
    rf"^{_VOLUME_NOUN}\s*(?:до\s+значения|=|:|равна)?\s*{_VOLUME_VALUE}{_VOLUME_PERCENT}?$"
)
_VOLUME_MAX_RE = re.compile(
    rf"^(?:(?:поставь|установи|выставь|сделай)\s+)?{_VOLUME_NOUN}\s*(?:на\s+)?"
    rf"(?:максимум|максимальн\w*|100\s*%)$"
)
_VOLUME_MIN_RE = re.compile(
    rf"^(?:(?:поставь|установи|выставь|сделай)\s+)?{_VOLUME_NOUN}\s*(?:на\s+|в\s+|до\s+)?"
    rf"(?:ноль|нуль|минимум|минимальн\w*|0\s*%)$"
)
# «какая сейчас громкость?» — вопрос про текущий уровень.
_VOLUME_GET_RE = re.compile(
    rf"^(?:какая\s+|какой\s+|сколько\s+)(?:текущий\s+|сейчас\s+)?(?:уровень\s+)?"
    rf"{_VOLUME_NOUN}\s*(?:сейчас\s+)?(?:на\s+компьютере\s*)?$"
)
_VOLUME_ADD_RE = re.compile(
    rf"^(?:"
    rf"(?:прибавь|прибавить|добавь|добавить|увеличь|увеличить)\s+(?:{_VOLUME_NOUN}\s*)?"
    rf"(?:на|к|до)?\s*"
    rf"|(?:сделай|поставь)\s+{_VOLUME_NOUN}\s+больше\s+на\s+"
    rf")"
    rf"{_VOLUME_VALUE}{_VOLUME_PERCENT}?"
    rf"(?:\s+(?:к\s+)?{_VOLUME_NOUN})?$"
)
_VOLUME_SUB_RE = re.compile(
    rf"^(?:"
    rf"(?:убавь|убавить|уменьши|уменьшить|снизь|снизить|вычти|вычесть|отними)\s+"
    rf"(?:{_VOLUME_NOUN}\s*)?(?:на|к|до)?\s*"
    rf"|(?:сделай|поставь)\s+{_VOLUME_NOUN}\s+меньше\s+на\s+"
    rf")"
    rf"{_VOLUME_VALUE}{_VOLUME_PERCENT}?"
    rf"(?:\s+(?:из\s+)?{_VOLUME_NOUN})?$"
)


def volume_command(text):
    """Разбор команды громкости: (действие, проценты) или None.

    Действия: 'set' (поставить уровень), 'add' (прибавить), 'sub' (убавить),
    'up', 'down', 'mute', 'unmute'. Проценты равны 0, если их не назвали.
    """
    phrase = " ".join(str(text or "").lower().replace("ё", "е").split())
    if not phrase:
        return None
    phrase = _VOLUME_PLACE_RE.sub(" ", phrase).strip()

    for pattern, action in ((_VOLUME_MUTE_RE, "mute"), (_VOLUME_UNMUTE_RE, "unmute")):
        if pattern.match(phrase):
            return action, 0

    for pattern, action in ((_VOLUME_SET_RE, "set"), (_VOLUME_SET_BARE_RE, "set")):
        match = pattern.match(phrase)
        if match:
            return action, _percent_of(match)

    if _VOLUME_MAX_RE.match(phrase):
        return "set", 100
    if _VOLUME_MIN_RE.match(phrase):
        return "set", 0
    if _VOLUME_GET_RE.match(phrase):
        return "get", 0

    match = _VOLUME_ADD_RE.match(phrase)
    if match:
        return "add", _percent_of(match)
    match = _VOLUME_SUB_RE.match(phrase)
    if match:
        return "sub", _percent_of(match)

    if _VOLUME_UP_RE.match(phrase):
        return "up", 0
    if _VOLUME_DOWN_RE.match(phrase):
        return "down", 0
    return None


def _percent_of(match):
    """Проценты из совпадения команды (0, если число не названо)."""
    try:
        return max(0, min(100, int(match.group("value"))))
    except (TypeError, ValueError, IndexError):
        return 0


def volume_action(text):
    """Действие с громкостью без процентов: 'up', 'down', 'mute', 'unmute' или None.

    Понимает и «сделай громче», и «увеличь громкость на компьютере», и «включи звук».
    """
    request = volume_command(text)
    if not request:
        return None
    action, _ = request
    return action if action in ("up", "down", "mute", "unmute") else None


def volume_level():
    """Текущий уровень громкости в процентах (None — недоступно)."""
    from assistant import audio_volume

    return audio_volume.get_volume_percent()


def volume_reason():
    """Короткая причина, почему громкость не изменилась (пусто — если всё хорошо)."""
    from assistant import audio_volume

    return (audio_volume.last_error() or "").strip()


def volume_error():
    """Понятная причина, почему громкость не изменилась."""
    reason = volume_reason()
    if not reason:
        return "Не удалось изменить громкость."
    if "нет устройства вывода" in reason or "не найдено" in reason:
        return "Не удалось изменить громкость: на компьютере не найдено устройство вывода звука."
    if "COM" in reason and "не инициализирован" in reason:
        return "Не удалось изменить громкость: система звука недоступна, Windows не смогла подключиться к ней."
    return f"Не удалось изменить громкость: {reason}."


def volume_set(percent):
    """Ставит громкость в процентах. Возвращает (получилось, фактический уровень)."""
    from assistant import audio_volume

    percent = max(0, min(100, int(percent)))
    actual = audio_volume.apply_volume(percent)
    if actual is None:
        return False, None
    return True, actual


def volume_change(delta):
    """Меняет громкость на N процентов.

    Возвращает (получилось, фактический уровень, реально сдвинутое число пунктов).
    Реальный сдвиг может отличаться от запрошенного: у 100% больше некуда расти.
    """
    from assistant import audio_volume

    current = audio_volume.get_volume_percent()
    if current is None:
        return False, None, 0
    target = max(0, min(100, current + int(delta)))
    actual = audio_volume.apply_volume(target)
    if actual is None:
        return False, None, 0
    return True, actual, actual - current


# =========================================================
# КАЛЬКУЛЯТОР
# =========================================================

def safe_calculate(expression):

    expression = (
        expression
        .replace(",", ".")
        .replace("×", "*")
        .replace("х", "*")
        .replace("÷", "/")
        .replace("^", "**")
    )

    allowed_nodes = (
        ast.Expression,
        ast.BinOp,
        ast.UnaryOp,
        ast.Add,
        ast.Sub,
        ast.Mult,
        ast.Div,
        ast.Mod,
        ast.Pow,
        ast.USub,
        ast.UAdd,
        ast.Constant
    )

    try:

        tree = ast.parse(
            expression,
            mode="eval"
        )

    except Exception:

        return None

    exponent_budget = 1

    for node in ast.walk(tree):

        if not isinstance(
            node,
            allowed_nodes
        ):

            return None

        # «9 ** 9 ** 9 ** 9» иначе зависает на вычислении гигантского числа:
        # показатель должен быть числом, а произведение всех показателей — не больше 1000.
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):

            exponent = node.right

            if isinstance(exponent, ast.UnaryOp):

                exponent = exponent.operand

            if (
                not isinstance(exponent, ast.Constant)
                or isinstance(exponent.value, bool)
                or not isinstance(exponent.value, (int, float))
                or not math.isfinite(exponent.value)
            ):

                return None

            base = node.left
            if isinstance(base, ast.UnaryOp):
                base = base.operand
            if (
                isinstance(base, ast.Constant)
                and not isinstance(base.value, bool)
                and isinstance(base.value, (int, float))
                and abs(base.value) > 10 ** 18
                and abs(exponent.value) > 2
            ):
                return None

            exponent_budget *= max(abs(exponent.value), 1)

            if exponent_budget > 1000:

                return None

        if isinstance(
            node,
            ast.Constant
        ):

            if (
                isinstance(node.value, bool)
                or not isinstance(node.value, (int, float))
                or not math.isfinite(node.value)
            ):

                return None

    try:

        result = eval(
            compile(
                tree,
                "<calculator>",
                "eval"
            ),
            {
                "__builtins__": {}
            },
            {}
        )

        if (
            isinstance(result, bool)
            or not isinstance(result, (int, float))
        ):

            return None

        if isinstance(
            result,
            float
        ):

            if not math.isfinite(result):

                return None

            if result.is_integer():

                return int(result)

            return round(
                result,
                8
            )

        return result

    except Exception:

        return None


def extract_math_expression(text):

    text = normalize_text(
        text
    )

    # Только в начале фразы: «сколько осталось» или «сколько времени»
    # не должны превращаться в вычисление.
    trigger = re.match(
        r"(сколько будет|сколько(?= \d+(?:[.,]\d+)? ?(?:%|процент))|посчитай|вычисли)\b",
        text
    )

    if not trigger:

        return None

    expression = text[
        trigger.end():
    ]

    expression = re.sub(
        r"\bпроцент(?:а|ов)?\s+от\b",
        " % ",
        expression
    )

    expression = re.sub(
        r"%\s*от\s+",
        " % ",
        expression
    )

    expression = replace_number_words(
        expression
    )

    expression = expression.replace(
        " плюс ",
        " + "
    )

    expression = expression.replace(
        " минус ",
        " - "
    )

    expression = expression.replace(
        " умножить на ",
        " * "
    )

    expression = expression.replace(
        " разделить на ",
        " / "
    )

    expression = re.sub(r"\b(?:раз|по)?делить на\b", " / ", expression)

    expression = expression.replace(
        " деленное на ",
        " / "
    )

    expression = re.sub(
        r"(\d+(?:\.\d+)?)\s*%\s*(\d+(?:\.\d+)?)",
        r"(\1 / 100) * \2",
        expression
    )

    expression = _expand_power_and_root_words(expression)

    # Посторонние слова значат, что это вопрос, а не пример:
    # «сколько будет стоить айфон 15-16» не должно превращаться в «-1».
    if re.search(r"[a-zа-я]{2,}", re.sub(r"\b(?:сколько|будет|мне|это|рублей|рубля|и)\b", "", expression)):
        return None

    expression = re.sub(
        r"[^0-9+\-*/().%^\s]",
        "",
        expression
    )

    expression = expression.strip()

    if not expression or not re.search(r"[+\-*/%^]", expression):

        return None

    return expression


def _expand_power_and_root_words(text):
    """«корень из 144», «2 в степени 10», «9 в квадрате», «3 x 4» -> операторы калькулятора."""

    text = re.sub(r"(?<=\d)\s*[xXхХ]\s*(?=\d)", " * ", text)
    text = re.sub(
        r"(квадратный\s+|кубический\s+)?корень\s+из\s+(\d+(?:[.,]\d+)?)",
        lambda m: (
            f"({m.group(2)}) ** (1/3)" if (m.group(1) or "").startswith("куб")
            else f"({m.group(2)}) ** 0.5"
        ),
        text,
    )
    text = re.sub(r"(\d+(?:[.,]\d+)?)\s*в\s+квадрате", r"(\1) ** 2", text)
    text = re.sub(r"(\d+(?:[.,]\d+)?)\s*в\s+кубе", r"(\1) ** 3", text)
    text = re.sub(r"(\d+(?:[.,]\d+)?)\s*в\s+степени\s+(-?\d+(?:[.,]\d+)?)", r"(\1) ** (\2)", text)
    return text


_BARE_MATH_RE = re.compile(r"[0-9+\-*/^().×÷x\s]+")


def extract_bare_math(text):
    """Голое выражение без слова-триггера: «15*15-200», «(2+3)*4», «2^10». Иначе None.

    Одиночный минус между числами («15-16», телефоны, даты) выражением не считаем.
    """

    phrase = normalize_text(intent.fix_keyboard_layout(text)).rstrip("?!. ")

    if not phrase or not re.search(r"\d", phrase):

        return None

    if not _BARE_MATH_RE.fullmatch(phrase):

        return None

    # Даты и телефоны: «12.05.2026», «8-900-123-45-67» — не пример.
    if re.search(r"\d+[./]\d+[./]\d+", phrase):

        return None

    if re.search(r"\d+-\d+-\d+", phrase) and not re.search(r"[*/^×÷()+]", phrase):

        return None

    operators = re.findall(r"[+\-*/^×÷]", phrase)

    if not operators:

        return None

    if not (
        any(op in "*/^×÷" for op in operators)
        or "+" in operators
        or "(" in phrase
        or len(operators) >= 2
    ):

        return None

    return phrase


def _is_division_by_zero(expression):

    return bool(
        re.search(r"/\s*\(?\s*0(?:[.,]0*)?\s*\)?(?![\d.,])", expression)
    )


# =========================================================
# ЗАДАЧИ
# =========================================================

MAX_TASKS = 200
MAX_TASK_LEN = 300

# Вопрос «во сколько напомнить?» после добавления задания.
_pending_reminder = None
_pending_reminder_time = 0.0
REMINDER_ASK_SECONDS = 180
_NO_REMINDER_RE = re.compile(
    r"нет|не надо|не нужно|не нужна|не напоминай\w*|без напоминания|ничего|не стоит"
)


def _today():
    return datetime.now().date()


def _day_reply_text(text, day):
    """«Добавил задачу: X на завтра.» — фраза о дне берётся из ru_time."""
    phrase = describe_date(day, _today())
    return f"Добавил задачу: {text} {phrase}."


def add_task(task_text, day=None):
    """Добавляет задание. День — из фразы («на завтра», «в пятницу»), иначе сегодня."""
    global _pending_reminder, _pending_reminder_time

    raw = str(task_text or "").strip()[:MAX_TASK_LEN]

    if not raw:

        return "Не понял, какую задачу добавить."

    found_day, rest = parse_date_ru(raw, _today())

    if found_day is not None and rest:
        raw = rest
        day = found_day

    if day is None:
        day = _today()

    with FILE_LOCK:

        tasks = load_tasks()

        if len(tasks) >= MAX_TASKS:
            return "Список задач переполнен. Сначала отметьте старые задачи выполненными."

        task = day_tasks.new_task(raw, day)
        tasks.append(task)
        save_tasks(tasks)

    _pending_reminder = {"id": task["id"]}
    _pending_reminder_time = time.monotonic()

    text = _day_reply_text(raw, day) + " Во сколько напомнить? Скажите время или «без напоминания»."
    return Reply(text)


def _answer_pending_reminder(text):
    """Ответ на вопрос «во сколько напомнить». None — фраза не про напоминание."""
    global _pending_reminder

    if _pending_reminder is None:
        return None

    if time.monotonic() - _pending_reminder_time > REMINDER_ASK_SECONDS:
        _pending_reminder = None
        return None

    phrase = normalize_text(text).strip(" .!?,")
    task_id = _pending_reminder["id"]

    if _NO_REMINDER_RE.fullmatch(phrase):
        _pending_reminder = None
        return Reply("Хорошо, без напоминания.")

    parsed = parse_time_ru(phrase)

    if parsed is None:
        # Неправильное время не должно молча превращаться в «без напоминания».
        # Повторный вопрос остаётся открытым; посторонняя команда его отменяет.
        if re.search(r"\d|час|минут|утр|дн|вечер|ноч|половин", phrase):
            return Reply(
                "Не поняла время. Скажите, например: «в 15:30», «в 3 вечера» "
                "или «без напоминания»."
            )
        _pending_reminder = None
        return None

    hour, minute = parsed
    now = datetime.now()

    with FILE_LOCK:

        tasks = load_tasks()
        task = day_tasks.find_by_id(tasks, task_id)

        if task is None or not day_tasks.is_active(task):
            _pending_reminder = None
            return Reply("Это задание уже выполнено или удалено, напоминание не нужно.")

        when = combine(day_tasks.task_day(task, now.date()), hour, minute)
        task["remind_at"] = when.isoformat(timespec="minutes")
        save_tasks(tasks)

    _pending_reminder = None

    when_text = f"в {format_time(hour, minute)}"
    if when.date() != now.date():
        when_text = f"{describe_date(when.date(), now.date())} {when_text}"

    if when <= now:
        return Reply(f"Время уже прошло, напомню сразу. Задание: {task['text']}.")

    return Reply(f"Хорошо, напомню {when_text}.")


def _task_lines(tasks):
    lines = []
    for index, task in enumerate(tasks[:10], start=1):
        when = day_tasks.reminder_of(task)
        suffix = f" (напомню в {when.strftime('%H:%M')})" if when else ""
        lines.append(f"{index}. {task['text']}{suffix}.")
    return lines


def _day_tasks_reply(day, title_empty, title_count):
    tasks = day_tasks.active_on(load_tasks(), day, _today())

    if not tasks:
        return title_empty

    result = title_count(len(tasks)) + " "

    for line in _task_lines(tasks):
        result += " " + line

    return result


def get_today_tasks():

    return _day_tasks_reply(
        _today(),
        "На сегодня задач нет.",
        lambda n: f"У тебя {n} " + plural(n, "активная задача.", "активные задачи.", "активных задач.")
    )


def get_tomorrow_tasks():

    tomorrow = _today() + timedelta(days=1)

    return _day_tasks_reply(
        tomorrow,
        "На завтра задач нет.",
        lambda n: f"На завтра у тебя {n} " + plural(n, "задача.", "задачи.", "задач.")
    )


def _task_done_reply(task):
    return Reply(f"Задание {task['text']} выполнено.")


_TASK_STOP = {'на', 'в', 'по', 'для', 'и', 'а', 'мне', 'мой', 'моя', 'мое', 'сегодня', 'завтра', 'задание', 'задачу', 'задача', 'дело'}
_TASK_SYNONYMS = {'промпт': 'промт', 'промпта': 'промт', 'промта': 'промт', 'prompt': 'промт',
                  'написать': 'написать', 'написал': 'написать', 'написала': 'написать', 'составить': 'написать',
                  'составил': 'написать', 'составила': 'написать', 'подготовить': 'написать', 'подготовил': 'написать',
                  'покупка': 'купить', 'купил': 'купить', 'купила': 'купить'}


def _task_key(text):
    words = re.findall(r'[a-zа-я0-9]+', normalize_text(text))
    result = []
    for word in words:
        if word in _TASK_STOP:
            continue
        word = _TASK_SYNONYMS.get(word, word)
        if len(word) > 5:
            word = re.sub(r'(?:ами|ями|ами|ах|ях|ов|ев|ей|ой|ом|ем|ым|ие|ые|ий|ый|[аяуюеыиоьй])$', '', word)
        result.append(word)
    return ' '.join(result)


def _task_score(query, title):
    query, title = _task_key(query), _task_key(title)
    if not query or not title:
        return 0
    if query == title:
        return 100
    if f' {query} ' in f' {title} ':
        return 90
    qwords, twords = query.split(), title.split()
    overlap = sum(word in twords for word in qwords)
    if overlap == len(qwords) and len(qwords) >= 2:
        return 85
    if len(qwords) == 1 and qwords[0] in twords:
        return 80
    ratio = SequenceMatcher(None, query, title).ratio()
    if ratio >= 0.78:
        return int(ratio * 80)
    if len(qwords) > 1 and overlap / len(qwords) >= 0.65:
        return int(55 + overlap / len(qwords) * 15)
    return 0


def _find_task(tasks, query):
    """Точное/похожее совпадение; неоднозначность не приводит к изменению чужого задания."""
    active = [task for task in tasks if day_tasks.is_active(task)]
    scored = sorted(((_task_score(query, task.get('text', '')), task) for task in active),
                    key=lambda pair: pair[0], reverse=True)
    if not scored or scored[0][0] < 60:
        return None, []
    best = scored[0][0]
    tied = [task for score, task in scored if score == best]
    if len(tied) > 1:
        return None, tied
    if best >= 75:
        return scored[0][1], []
    # При слабом совпадении ИИ получает кандидатов; если она не уверена, уточняем.
    if len(scored) > 1 and scored[1][0] >= best - 5:
        return None, [task for score, task in scored if score >= best - 5]
    return None, []


def _task_not_found(query, ambiguous=()):
    if ambiguous:
        names = ', '.join(str(task.get('text', '')) for task in ambiguous[:5])
        return f'Нашла несколько похожих заданий: {names}. Уточните, какое именно.'
    return f'Не нашла активное задание «{query}». Уточните название или попросите добавить новое.'


def _task_to_change(task_text, action):
    from assistant import planner
    from config import load_settings
    query = normalize_text(task_text)
    query = re.sub(r'^(?:задачу|задание|задача|задачи|дело)\s+', '', query).strip()
    if not query or query in ('задачу', 'задание', 'задача', 'дело'):
        return None, [], f'Не понял, какую задачу {action}.'
    tasks = load_tasks()
    task, ambiguous = _find_task(tasks, query)
    if task is not None and not task.get('id'):
        if day_tasks.ensure_ids(tasks):
            save_tasks(tasks)
    if task is None and not ambiguous and len(_task_key(query).split()) >= 2:
        active = [item for item in tasks if day_tasks.is_active(item)]
        if active:
            changed = day_tasks.ensure_ids(tasks)
            if changed:
                save_tasks(tasks)
            selected = planner.task_match(query, active, load_settings())
            if selected:
                task = day_tasks.find_by_id(tasks, selected)
    return task, ambiguous, '' if task is not None else _task_not_found(query, ambiguous)


def complete_task(task_text):
    with FILE_LOCK:
        task, _, message = _task_to_change(task_text, 'отметить')
        if task is None:
            return message
        tasks = load_tasks()
        day_tasks.ensure_ids(tasks)
        current = day_tasks.find_by_id(tasks, task.get('id')) if task.get('id') else task
        if current is None or not day_tasks.is_active(current):
            return _task_not_found(task_text)
        day_tasks.complete(current)
        save_tasks(tasks)
        return _task_done_reply(current)


def delete_task(task_text):
    """Удаляет существующее задание, не файл и не новую задачу."""
    with FILE_LOCK:
        task, _, message = _task_to_change(task_text, 'удалить')
        if task is None:
            return message
        tasks = load_tasks()
        target = day_tasks.find_by_id(tasks, task.get('id')) if task.get('id') else task
        if target is None or not day_tasks.is_active(target):
            return _task_not_found(task_text)
        tasks.remove(target)
        save_tasks(tasks)
        return Reply(f'Задание {target["text"]} удалено.')


def complete_task_by_id(task_id):
    """Отметка чекбоксом в окне. Возвращает Reply или None, если задания уже нет среди активных."""
    with FILE_LOCK:

        tasks = load_tasks()
        day_tasks.ensure_ids(tasks)
        task = day_tasks.find_by_id(tasks, task_id)

        if task is None or not day_tasks.is_active(task):
            return None

        day_tasks.complete(task)
        save_tasks(tasks)

    return _task_done_reply(task)


def add_task_from_panel(task_text, day_iso, time_text=""):
    """Добавление из окна «Задания»: день и время приходят готовыми."""
    text = str(task_text or "").strip()[:MAX_TASK_LEN]

    if not text:
        return {"ok": False, "message": "Напишите текст задания."}

    try:
        day = date.fromisoformat(str(day_iso or ""))
    except ValueError:
        day = _today()

    remind_at = None
    time_text = str(time_text or "").strip()

    if time_text:
        # HTML time всегда использует 24-часовой формат, даже «03:00».
        literal_24h = bool(re.fullmatch(r"\d{1,2}:\d{2}", time_text))
        parsed = parse_time_ru(time_text, literal_24h=literal_24h)
        if parsed is None:
            return {"ok": False, "message": "Не поняла время напоминания."}
        remind_at = combine(day, parsed[0], parsed[1])

    with FILE_LOCK:

        tasks = load_tasks()

        if len(tasks) >= MAX_TASKS:
            return {"ok": False, "message": "Список задач переполнен."}

        tasks.append(day_tasks.new_task(text, day, remind_at))
        save_tasks(tasks)

    return {"ok": True, "message": "Задание добавлено."}


def list_day_tasks(offset=0):
    """Задания на день (0 — сегодня, 1 — завтра, …) для окна.

    GUI показывает не более 30 дней вперёд. Некорректный или слишком большой
    offset не должен ронять API или возвращать day/offset из разных дней.
    """
    today = _today()
    try:
        if isinstance(offset, bool):
            raise ValueError("boolean is not a day offset")
        if isinstance(offset, float) and not offset.is_integer():
            raise ValueError("fractional day offset")
        offset = max(0, min(30, int(offset or 0)))
        day = today + timedelta(days=offset)
    except (TypeError, ValueError, OverflowError):
        offset = 0
        day = today

    with FILE_LOCK:

        tasks = load_tasks()
        if day_tasks.ensure_ids(tasks):
            save_tasks(tasks)

    active_today = len(day_tasks.active_on(tasks, today, today))
    items = []

    for task in day_tasks.active_on(tasks, day, today):
        when = day_tasks.reminder_of(task)
        items.append({
            "id": task.get("id", ""),
            "text": task.get("text", ""),
            "time": when.strftime("%H:%M") if when else "",
        })

    return {
        "day": day.isoformat(),
        "label": day_label(day, today),
        "offset": offset,
        "active_today": active_today,
        "tasks": items,
    }


def pop_due_reminders(now=None):
    """Напоминания, время которых наступило. Расписание очищается, задание остаётся активным."""
    now = now or datetime.now()

    with FILE_LOCK:

        tasks = load_tasks()
        # У старых заданий может не быть id. Выдаём его до clear_fired,
        # иначе несколько задач без id воспримутся как одна и сотрут чужое расписание.
        ids_changed = day_tasks.ensure_ids(tasks)
        due = day_tasks.due_reminders(tasks, now)

        if not due:
            if ids_changed:
                save_tasks(tasks)
            return []

        fired = [dict(task) for task in due]
        day_tasks.clear_fired(tasks, {task.get("id") for task in due})
        save_tasks(tasks)

    return fired


def reminder_message(task):
    return Reply(f"Напоминаю: {task.get('text', '')}.")


# =========================================================
# ПОИСК ФАЙЛОВ
# =========================================================

# Известные папки пользователя: (названия, идентификатор в Windows, запасные имена в профиле).
# Идентификатор нужен, потому что «Документы» и «Рабочий стол» часто переехали в OneDrive
# или на другой диск, а имя зависит от языка системы.
_KNOWN_FOLDERS = (
    (("рабочий стол", "desktop"),
     "B4BFCC3A-DB2C-424C-B029-7FE99A87C641", ("Desktop", "Рабочий стол")),
    (("документы", "мои документы", "documents"),
     "FDD39AD0-238F-46AF-ADB4-6C85480369C7", ("Documents", "Документы")),
    (("загрузки", "downloads", "скачанное", "скачанные файлы", "мои загрузки"),
     "374DE290-123F-4565-9164-39C4925E467B", ("Downloads", "Загрузки")),
    (("изображения", "картинки", "фотографии", "фото", "мои рисунки", "pictures", "images"),
     "33E28130-4E1E-4676-835A-98395C3BC3BB", ("Pictures", "Изображения")),
    (("музыка", "моя музыка", "music"),
     "4BD8D571-6D19-48D3-BE97-422220080E43", ("Music", "Музыка")),
    (("видео", "видеозаписи", "мои видеозаписи", "videos"),
     "18989B1D-99B5-49FC-B5E4-9B09B2F5E3E8", ("Videos", "Видео")),
    (("onedrive", "ван драйв", "ондрайв"), None, ("OneDrive",)),
    (("домашняя", "домашняя папка", "папка пользователя", "пользователь", "user", "home"), None, ()),
)


def _shell_known_folder(folder_id):
    """Путь к папке пользователя по идентификатору Windows (с учётом переноса в OneDrive)."""
    if not folder_id or not hasattr(ctypes, "windll"):
        return None
    try:
        import uuid
        from ctypes import wintypes

        guid = uuid.UUID(folder_id)
        data4 = (ctypes.c_ubyte * 8).from_buffer_copy(guid.bytes[8:])
        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        folder_guid = GUID(guid.time_low, guid.time_mid, guid.time_hi_version, data4)
        buffer = ctypes.c_wchar_p()
        shell32 = ctypes.windll.shell32
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        if shell32.SHGetKnownFolderPath(ctypes.byref(folder_guid), 0, None, ctypes.byref(buffer)) != 0:
            return None
        path = buffer.value
        ctypes.windll.ole32.CoTaskMemFree(buffer)
        return path
    except Exception:
        return None


def _profile_bases():
    """Где искать папки пользователя: профиль и все варианты OneDrive."""
    home = Path.home()
    bases = [home]
    for variable in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        value = os.environ.get(variable)
        if value:
            bases.append(Path(value))
    bases.append(home / "OneDrive")
    return bases


def _unique_paths(paths):
    seen, result = set(), []
    for path in paths:
        key = os.path.normcase(str(path))
        if key not in seen:
            seen.add(key)
            result.append(Path(path))
    return result


def _onedrive_paths():
    """Корни OneDrive: переменные профиля и стандартный каталог внутри home."""
    candidates = []
    for variable in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        value = os.environ.get(variable)
        if value:
            candidates.append(Path(value))
    candidates.append(Path.home() / "OneDrive")
    return _unique_paths(candidates)


def known_folder_paths(index):
    """Все существующие варианты расположения одной из папок _KNOWN_FOLDERS."""
    _, folder_id, fallbacks = _KNOWN_FOLDERS[index]
    candidates = []
    shell_path = _shell_known_folder(folder_id)
    if shell_path:
        candidates.append(Path(shell_path))
    if index == 6:
        # OneDrive — это корень облачной папки, а не вложенная «OneDrive/OneDrive».
        candidates.extend(_onedrive_paths())
    else:
        for base in _profile_bases():
            candidates.extend(base / name for name in fallbacks)
        if not folder_id and not fallbacks:
            candidates.append(Path.home())
    return [path for path in _unique_paths(candidates) if path.is_dir()]


def _stem_words(text):
    """«музыку», «Музыка» -> «музык»: падежные окончания не мешают сравнению."""
    words = re.sub(r"[^a-zа-я0-9]+", " ", normalize_text(str(text or ""))).split()
    words = [word for word in words if word not in ("мой", "мою", "мое", "мои", "моя")]
    return " ".join(
        re.sub(r"(?:ами|ях|ах|ов|ей|ой|ом|ем|ым|ие|ые|ий|ый|[аяуюеыиоьй])$", "", word)
        if len(word) > 3 else word
        for word in words
    )


def find_known_folder(name):
    """Стандартная папка пользователя по названию («документы», «загрузки», «рабочий стол»)."""
    query = _stem_words(name)
    if not query:
        return None
    for index, (aliases, _, _) in enumerate(_KNOWN_FOLDERS):
        if any(_stem_words(alias) == query for alias in aliases):
            paths = known_folder_paths(index)
            if paths:
                return paths[0]
    if query in (_stem_words("скриншоты"), _stem_words("скриншот")) and SCREENSHOT_DIR.is_dir():
        return SCREENSHOT_DIR
    return None


def _default_search_roots():
    roots = []
    for index in range(7):  # Рабочий стол … Видео и корень OneDrive
        roots.extend(known_folder_paths(index))
    home = Path.home()
    roots.extend(
        base / name
        for base in (home, home / "OneDrive")
        for name in ("Documents", "Desktop", "Downloads", "Pictures", "Music", "Videos",
                     "Документы", "Рабочий стол", "Загрузки", "Изображения", "Музыка", "Видео")
    )
    return _unique_paths(roots)


SEARCH_ROOTS = _default_search_roots()


SEARCH_SKIP_DIRS = {
    "node_modules",
    ".git",
    "__pycache__"
}

SEARCH_LIMIT = 10

# Поиск папок не должен зависать на огромных деревьях.
FOLDER_SEARCH_MAX_DEPTH = 6
FOLDER_SEARCH_SECONDS = 8.0


# =========================================================
# ПАМЯТЬ О ПОСЛЕДНЕМ НАЙДЕННОМ ФАЙЛЕ / ПАПКЕ
# «Найди файл X» -> «открой его», «открой последний», «удали его».
# =========================================================

_last_found = None
_last_found_time = 0.0

# Сколько времени «его» относится к последнему найденному объекту.
_RECENT_FOUND_SECONDS = 1800

# Удаление выполняется только после подтверждения «да».
_pending_delete = None
_pending_delete_time = 0.0
_DELETE_CONFIRM_SECONDS = 60

_OPEN_VERBS_RE = r"(?:открой|открыть|покажи|показать|запусти|запустить|посмотри|посмотреть)"
_FOUND_NOUN = r"(?:файл\w*|папк\w*|документ\w*|каталог\w*|директори\w*|результат\w*|объект\w*)"
_FOUND_ADJ = (
    r"(?:его|ее|это|этот|эту|тот|ту|последний|последнюю|последнее|"
    r"найденный|найденную|найденное|первый|первую|нужный|нужную)"
)
_FOUND_TAIL = (
    r"(?:\s+(?:который|которую|что)\s+(?:ты\s+)?(?:только что\s+)?"
    r"(?:нашла|нашел|нашли|искала|искал)"
    r"|\s+(?:только что|сейчас|оттуда|снова|еще раз|заново))?"
)
_FOUND_REF = (
    r"(?:" + _FOUND_ADJ + r"(?:\s+" + _FOUND_ADJ + r")*(?:\s+" + _FOUND_NOUN + r")?"
    r"|(?:" + _FOUND_ADJ + r"\s+)*" + _FOUND_NOUN + r")"
)
_OPEN_FOUND_RE = re.compile(
    r"(?:(?:а\s+)?(?:теперь|тогда)\s+)?"
    + _OPEN_VERBS_RE
    + r"(?:\s+мне)?\s+"
    + _FOUND_REF
    + _FOUND_TAIL
)
_OPEN_FOUND_FOLDER_RE = re.compile(
    r"(?:(?:а\s+)?(?:теперь|тогда)\s+)?"
    + _OPEN_VERBS_RE
    + r"(?:\s+мне)?\s+(?:папку|каталог|директорию)\s+(?:с|где лежит|где находится)\s+"
    r"(?:ним|ней|ними|этим файлом|этим|файлом|найденным файлом)"
)
_DELETE_FOUND_RE = re.compile(
    r"(?:(?:а\s+)?(?:теперь|тогда)\s+)?"
    r"(?:удали|удалить|сотри|стереть|выброси|выбросить|убери|убрать)(?:\s+мне)?\s+"
    + _FOUND_REF
    + _FOUND_TAIL
)
_YES_RE = re.compile(
    r"(?:да|ага|угу|давай|подтверждаю|подтверди|согласна|согласен|конечно|точно|"
    r"да удали|да удаляй|удаляй|удали|да пожалуйста)"
)
_NO_RE = re.compile(r"(?:нет|не надо|не нужно|отмена|отмени|не удаляй|не стоит|стоп|ладно нет)")


def _remember_found(path):
    """Запоминает последний найденный / открытый файл или папку."""

    global _last_found, _last_found_time, _pending_delete

    if path is None:

        return

    _last_found = Path(
        path
    )

    _last_found_time = time.time()

    _pending_delete = None


def get_last_found():
    """Последний найденный объект, если он ещё существует и найден недавно."""

    if (
        _last_found is None
        or time.time() - _last_found_time > _RECENT_FOUND_SECONDS
    ):

        return None

    try:

        return _last_found if _last_found.exists() else None

    except OSError:

        return None


def _found_kind(path):

    return "папку" if path.is_dir() else "файл"


def _no_found_reply():

    return (
        "Я пока ничего не находила. "
        "Скажите, например: «найди файл отчёт»."
    )


def open_last_found_reply(parent=False):
    """«Открой его»: открывает последний найденный файл/папку (parent — папку, где он лежит)."""

    path = get_last_found()

    if path is None:

        return _no_found_reply()

    if (
        not parent
        and _last_screenshot is not None
        and path == _last_screenshot
    ):

        return open_last_screenshot_reply()

    target = path.parent if parent else path

    if not parent and target.suffix.lower() in IMAGE_EXTENSIONS:
        opened = open_image_file(target)
    else:
        opened = _startfile(str(target.resolve()))

    if opened:

        if parent:

            return f"Открываю папку {_folder_title(target)}."

        return f"Открываю {_found_kind(path)} {path.name}."

    return f"Не получилось открыть {_found_kind(target)} {target.name or target}."


def _move_to_recycle_bin(path):
    """Отправляет файл или папку в корзину Windows (не удаляет насовсем)."""

    method = "DeleteDirectory" if path.is_dir() else "DeleteFile"

    script = (
        "Add-Type -AssemblyName Microsoft.VisualBasic; "
        f"[Microsoft.VisualBasic.FileIO.FileSystem]::{method}"
        "($env:JARVIS_DELETE_PATH, "
        "'OnlyErrorDialogs', 'SendToRecycleBin')"
    )

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:

        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            env={**os.environ, "JARVIS_DELETE_PATH": str(path.resolve())},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            timeout=60
        )

    except (OSError, subprocess.SubprocessError) as error:

        print("Ошибка удаления:", error)

        return False

    return result.returncode == 0 and not path.exists()


def delete_last_found_reply():
    """«Удали его»: спрашивает подтверждение для последнего найденного объекта."""

    global _pending_delete, _pending_delete_time

    path = get_last_found()

    if path is None:

        return (
            _no_found_reply()
            if _last_found is None
            else "Найденного файла уже нет на месте."
        )

    _pending_delete = path

    _pending_delete_time = time.time()

    return (
        f"Удалить {_found_kind(path)} {path.name} в корзину? "
        "Скажите «да» или «нет»."
    )


def _answer_pending_delete(text):
    """Ответ на вопрос об удалении. None — фраза не про удаление, обработка идёт дальше."""

    global _pending_delete

    path = _pending_delete

    if path is None:

        return None

    if time.time() - _pending_delete_time > _DELETE_CONFIRM_SECONDS:

        _pending_delete = None

        return None

    phrase = intent.clean_phrase(
        text
    )

    if _NO_RE.fullmatch(phrase):

        _pending_delete = None

        return "Хорошо, не удаляю."

    if _YES_RE.fullmatch(phrase):

        _pending_delete = None

        if not path.exists():

            return "Этого файла уже нет на месте."

        kind = _found_kind(path)

        if _move_to_recycle_bin(path):

            return (
                f"Готово. Файл {path.name} перемещён в корзину."
                if kind == "файл"
                else f"Готово. Папка {path.name} перемещена в корзину."
            )

        return f"Не получилось удалить {kind} {path.name}."

    _pending_delete = None

    return None


def search_files(query):
    """Ищет по имени файлы и папки (включая сами папки из SEARCH_ROOTS)."""

    query = normalize_text(
        query
    )

    if not query:

        return []

    results = []

    for root in SEARCH_ROOTS:

        if not root.exists():

            continue

        if query in normalize_text(root.name) and root not in results:

            results.append(root)

            if len(results) >= SEARCH_LIMIT:

                return results

        # onerror: недоступные папки пропускаются, а не обрывают весь поиск.
        for dirpath, dirnames, filenames in os.walk(
            root,
            onerror=lambda error: None
        ):

            dirnames[:] = [
                name
                for name in dirnames
                if name not in SEARCH_SKIP_DIRS
            ]

            for name in [*dirnames, *filenames]:

                if query in normalize_text(
                    name
                ):

                    path = Path(dirpath) / name

                    if path in results:

                        continue

                    results.append(path)

                    if len(results) >= SEARCH_LIMIT:

                        return results

    return results


def _folder_score(query_words, query_stem, name):
    """Насколько название папки подходит запросу: 100 точно, 80 начало, 60 слово, 40 часть."""
    plain = normalize_text(name)
    stem = _stem_words(name)
    if not stem:
        return 0
    if plain == query_words or stem == query_stem:
        return 100
    if plain.startswith(query_words) or stem.startswith(query_stem):
        return 80
    if query_stem in stem.split() or query_words in plain.split():
        return 60
    if len(query_stem) >= 3 and query_stem in stem:
        return 40
    return 0


def _top_level_candidates():
    """Папки верхнего уровня профиля и дисков: сюда обычно кладут проекты и игры."""
    parents = [Path.home()]
    try:
        for partition in psutil.disk_partitions(all=False):
            if partition.mountpoint and "cdrom" not in (partition.opts or ""):
                parents.append(Path(partition.mountpoint))
    except Exception:
        pass
    for parent in _unique_paths(parents):
        try:
            for entry in os.scandir(parent):
                if (
                    entry.is_dir(follow_symlinks=False)
                    and not entry.name.startswith((".", "$"))
                    and entry.name.lower() not in ("appdata", "windows", "program files",
                                                   "program files (x86)", "programdata")
                ):
                    yield Path(entry.path)
        except OSError:
            continue


def find_folders(name, limit=5):
    """Ищет папки по имени. Возвращает пути, лучшие совпадения первыми."""

    query_words = normalize_text(name)
    query_stem = _stem_words(name)

    if not query_stem:

        return []

    scored = {}

    def consider(path, depth):

        score = _folder_score(query_words, query_stem, path.name)

        if score:

            key = os.path.normcase(str(path))

            if key not in scored or scored[key][0] < (score, -depth):

                scored[key] = ((score, -depth), path)

    known = find_known_folder(name)

    if known is not None:

        scored[os.path.normcase(str(known))] = ((101, 0), known)

    for path in _top_level_candidates():

        consider(path, 1)

    deadline = time.monotonic() + FOLDER_SEARCH_SECONDS

    for root in SEARCH_ROOTS:

        if not root.is_dir():

            continue

        consider(root, 0)

        root_depth = len(root.parts)

        for dirpath, dirnames, _ in os.walk(
            root,
            onerror=lambda error: None
        ):

            depth = len(Path(dirpath).parts) - root_depth + 1

            dirnames[:] = [
                dirname
                for dirname in dirnames
                if dirname not in SEARCH_SKIP_DIRS
                and not dirname.startswith(".")
            ] if depth < FOLDER_SEARCH_MAX_DEPTH and time.monotonic() < deadline else []

            for dirname in dirnames:

                consider(Path(dirpath) / dirname, depth)

    ranked = sorted(
        scored.values(),
        key=lambda item: (item[0], -len(item[1].parts)),
        reverse=True
    )

    return [path for _, path in ranked[:limit]]


def open_folder(name, strict=False):
    """
    Находит папку по названию и открывает её в Проводнике.
    strict=True — брать только точное совпадение или начало названия.
    Возвращает (статус, путь, другие варианты): opened / error / not_found.
    """

    folders = find_folders(name)

    if strict:

        query_words = normalize_text(name)
        query_stem = _stem_words(name)

        folders = [
            folder
            for folder in folders
            if _folder_score(query_words, query_stem, folder.name) >= 80
        ]

    if not folders:

        return "not_found", None, []

    if _startfile(
        str(folders[0])
    ):

        _remember_found(
            folders[0]
        )

        return "opened", folders[0], folders[1:]

    return "error", folders[0], folders[1:]


def _folder_title(path):

    return path.name or str(path)


def open_folder_reply(name):
    """Ответ ассистента на «открой папку X»: находит и открывает папку."""

    status, path, others = open_folder(name)

    if status == "not_found":

        return f"Не нашла папку {name}."

    if status == "error":

        return f"Не получилось открыть папку {_folder_title(path)}."

    reply = f"Открываю папку {_folder_title(path)}."

    similar = [
        _folder_title(folder)
        for folder in others
        if normalize_text(folder.name) == normalize_text(path.name)
    ]

    if similar:

        reply += " Есть ещё папки с таким названием."

    return reply


def format_file_search_results(
    query, *, include_wide=False
):

    results = (
        _search_everywhere(query, "все")
        if include_wide else search_files(query)
    )

    if not results:

        return (
            f"Не нашёл файлов и папок по запросу "
            f"{query}."
        )

    folders = [path for path in results if path.is_dir()]

    # «Открой его» после поиска относится к самому подходящему результату.
    _remember_found(
        results[0]
    )

    if len(results) == 1:

        path = results[0]

        if folders:

            return f"Нашёл одну папку. {path.name}."

        return (
            "Нашёл один файл. "
            f"{path.parent.name}, "
            f"{path.name}."
        )

    if len(results) > 1:
        _remember_list(results)
        if folders and len(folders) == len(results):
            kind = "папка"
        elif not folders:
            kind = "файл"
        else:
            kind = "все"
        return _list_reply(results, kind, query)


# =========================================================
# ФАЙЛЫ: НАЙДИ / ВЫБЕРИ ПО НОМЕРУ / УДАЛИ / ПЕРЕИМЕНУЙ
# =========================================================

_last_list = []
_last_list_time = 0.0

# «Переименуй вторую» без нового имени: ждём название и не теряем выбранный пункт.
_pending_rename = None
_pending_rename_time = 0.0
_RENAME_ANSWER_SECONDS = 60

_FILE_KIND_WORDS = {"папку": "папка", "папки": "папка", "папка": "папка",
                    "файл": "файл", "файлы": "файл", "файла": "файл"}


def _remember_list(paths):
    global _last_list, _last_list_time

    _last_list = list(paths)
    _last_list_time = time.time()


def _current_list():
    """Последний нумерованный список, если он ещё свежий."""
    if not _last_list or time.time() - _last_list_time > file_ops.LIST_TTL_SECONDS:
        return None
    return _last_list


def _search_everywhere(query, kind):
    """Ищет во всех стандартных местах и во всём диске/домашней папке.

    Стандартные корни дают быстрый результат, но не должны скрывать такое же
    имя вне них: список должен содержать все найденные совпадения. Повторные
    корни пропускаем, а общий список снова сортируем и ограничиваем MAX_MATCHES.
    """
    standard_roots = _unique_paths(SEARCH_ROOTS)
    matches = file_ops.find_by_name(query, standard_roots, kind=kind)

    standard_keys = {os.path.normcase(str(root)) for root in standard_roots}
    wide_roots = [
        Path(root) for root in file_ops.wide_search_roots()
        if os.path.normcase(str(root)) not in standard_keys
    ]
    wide_matches = file_ops.find_by_name(
        query,
        wide_roots,
        kind=kind,
        deadline=time.monotonic() + file_ops.WIDE_SEARCH_SECONDS,
    )

    return file_ops.merge_matches((matches, wide_matches), query)


def _list_reply(matches, kind, query, hint=None, *, full_paths=False):
    """Нумерованный список: в окне — с родительской папкой, голосом — только названия.

    При прямом запросе пути в тексте показываются полные пути. Обычный список
    по-прежнему не раскрывает их ни в тексте, ни в голосе.
    """
    noun = kind if kind != "все" else "объект"
    header = f"Нашла {file_ops.count_phrase(len(matches), noun)} с именем {query}."
    if hint is None:
        hint = "Скажите, например: «открой вторую», «удали первую» или «переименуй первую в …»."
    if full_paths:
        lines = [f"{number}. {path}" for number, path in enumerate(matches, start=1)]
    else:
        lines = file_ops.numbered_lines(matches)
    text = header + "\n" + "\n".join(lines) + "\n" + hint
    spoken = header + " " + file_ops.spoken_list(matches) + " " + hint
    return Reply(text, spoken=spoken)


def _find_reply(kind_word, query, *, explicit_all=False):
    """«найди папку X», «найди файл X», «найди все X»."""
    kind = _FILE_KIND_WORDS.get(kind_word, "все") if kind_word else "все"
    matches = _search_everywhere(query, kind)

    if not matches:
        if kind == "все":
            return f"Ничего не нашла по запросу {query}."
        return f"Не нашла {'папку' if kind == 'папка' else 'файл'} {query}."

    if len(matches) == 1:
        path = matches[0]
        _remember_found(path)

        if path.is_dir():
            if _startfile(str(path)):
                return f"Открываю папку {path.name}."
            return f"Не получилось открыть папку {path.name}."

        return f"Нашёл один файл. {path.parent.name}, {path.name}."

    _remember_found(matches[0])
    _remember_list(matches)
    return _list_reply(matches, kind, query)


def _selection_reply(action, index, new_name):
    """Действие над пунктом списка. None — списка нет, фраза обрабатывается дальше."""
    items = _current_list()

    if items is None:
        return None

    if index > len(items):
        return f"В списке всего {len(items)}. Назовите номер от 1 до {len(items)}."

    path = items[index - 1]

    if not path.exists():
        return "Этого файла или папки уже нет на месте."

    if action == "open":
        _remember_found(path)
        if path.is_dir():
            ok = _startfile(str(path))
            if ok:
                return f"Открываю папку {path.name}."
            return f"Не получилось открыть папку {path.name}."
        if path.suffix.lower() in IMAGE_EXTENSIONS:
            opened = open_image_file(path)
        else:
            opened = _startfile(str(path))
        return f"Открываю файл {path.name}." if opened else f"Не получилось открыть файл {path.name}."

    if action == "delete":
        _remember_found(path)
        return delete_last_found_reply()

    if action == "rename" and new_name is None:
        global _pending_rename, _pending_rename_time
        _pending_rename = {"path": path, "index": index}
        _pending_rename_time = time.monotonic()
        _remember_found(path)
        return Reply(
            f"Какое новое имя должно быть у {path.name}? "
            "Скажите «в [новое имя]» или «отмена»."
        )

    ok, target, message = file_ops.rename_path(path, new_name)
    if ok:
        items[index - 1] = target
        _remember_found(target)
    return message


def _answer_pending_rename(text):
    """Ответ на вопрос о новом имени после выбора пункта списка."""
    global _pending_rename, _pending_rename_time

    if _pending_rename is None:
        return None
    if time.monotonic() - _pending_rename_time > _RENAME_ANSWER_SECONDS:
        _pending_rename = None
        return None

    raw = str(text or "").strip()
    phrase = normalize_text(raw).strip(" .!?,")
    if re.fullmatch(r"(?:нет|отмена|отмени|не надо|не нужно)", phrase):
        _pending_rename = None
        return "Хорошо, не переименовываю."

    # Не превращаем следующую команду в название файла.
    command_like = re.match(
        r"^(?:открой|открыть|удали|удалить|переименуй|переименовать|"
        r"найди|найти|добавь|отметь|покажи|скажи)\b",
        phrase,
    ) or intent.parse(phrase) is not None
    # Ответ после этого вопроса всегда трактуем как новое имя: в нём могут
    # быть цифры («Отчёт 15»), а не только как время.
    if command_like:
        _pending_rename = None
        return None

    if re.match(r"^в\s+", raw, flags=re.IGNORECASE):
        new_name = file_ops.clean_name(re.sub(r"^в\s+", "", raw, flags=re.IGNORECASE))
    else:
        new_name = file_ops.clean_name(raw)
    if not new_name:
        return "Назовите новое имя или скажите «отмена»."

    path = _pending_rename["path"]
    if not path.exists():
        _pending_rename = None
        return "Этого файла или папки уже нет на месте."

    ok, target, message = file_ops.rename_path(path, new_name)
    if ok:
        for index, item in enumerate(_last_list):
            if item == path:
                _last_list[index] = target
        _remember_found(target)
        _pending_rename = None
    return message


def _delete_by_name_reply(kind_word, name):
    kind = _FILE_KIND_WORDS.get(kind_word, "все")
    matches = _search_everywhere(name, kind)

    if not matches:
        return f"Не нашла {'папку' if kind == 'папка' else 'файл' if kind == 'файл' else 'объект'} {name}."

    if len(matches) == 1:
        _remember_found(matches[0])
        return delete_last_found_reply()

    _remember_found(matches[0])
    _remember_list(matches)
    return _list_reply(matches, kind, name)


def _rename_by_name_reply(old, new):
    matches = _search_everywhere(old, "все")

    if not matches:
        return f"Не нашла {old}."

    if len(matches) > 1:
        _remember_found(matches[0])
        _remember_list(matches)
        return _list_reply(matches, "все", old, hint=f"Скажите номер, например: «переименуй первую в {new}».")

    ok, target, message = file_ops.rename_path(matches[0], new)
    if ok:
        _remember_found(target)
    return message


def _path_reply(name):
    matches = _search_everywhere(name, "все")

    if not matches:
        return f"Не нашла {name}."

    if len(matches) == 1:
        path = matches[0]
        _remember_found(path)
        return Reply(f"Путь: {path}", spoken=f"Путь к {path.name}: {path}")

    _remember_found(matches[0])
    _remember_list(matches)
    return _list_reply(matches, "все", name, full_paths=True)


def _file_command_reply(text):
    """Голосовые команды с файлами и папками. text — фраза с исходным регистром. None — это не они."""
    selection = file_ops.parse_selection(text)
    if selection is not None:
        reply = _selection_reply(*selection)
        if reply is not None:
            return reply

    found = file_ops.parse_find(text)
    if found is not None:
        kind_word, name, explicit_all = found
        name = re.sub(_FOLDER_PLACE_TAIL_RE.pattern, "", name, flags=re.IGNORECASE).strip()
        if name:
            return _find_reply(kind_word, name, explicit_all=explicit_all)

    deleted = file_ops.parse_delete(text)
    if deleted is not None:
        kind_word, name = deleted
        if name:
            return _delete_by_name_reply(kind_word, name)

    renamed = file_ops.parse_rename(text)
    if renamed is not None:
        return _rename_by_name_reply(*renamed)

    name = file_ops.parse_path_request(text)
    if name:
        return _path_reply(name)

    return None


# =========================================================
# СКРИНШОТ
# =========================================================

# Общая папка скриншотов Windows (Win+PrtScr): Изображения\Screenshots, в русской Windows — «Снимки экрана».
# FOLDERID_Screenshots = {b7bede81-df94-4682-a7d8-57a52620b86f} (см. документацию Microsoft).
_SCREENSHOTS_FOLDER_ID = "B7BEDE81-DF94-4682-A7D8-57A52620B86F"


def _resolve_screenshot_dir():
    """Папка скриншотов Windows: общая «Screenshots», при невозможности — «Документы\\Screenshots»."""
    shell_path = _shell_known_folder(_SCREENSHOTS_FOLDER_ID)
    if shell_path:
        return Path(shell_path)
    pictures = Path.home() / "Pictures"
    candidates = [pictures / "Screenshots", pictures / "Снимки экрана"]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    documents = Path.home() / "Documents"
    candidates.extend([documents / "Screenshots", documents / "Снимки экрана"])
    for candidate in candidates:
        if candidate.is_dir() and os.access(candidate, os.W_OK):
            return candidate
    return candidates[0]


SCREENSHOT_DIR = _resolve_screenshot_dir()

_PHOTOS_APP_ID = "Microsoft.Windows.Photos_8wekyb3d8bbwe!App"
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp")


def _photos_app_installed():
    """Есть ли приложение «Фотографии» (регистрирует протокол ms-photos)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "ms-photos"):
            return True
    except Exception:
        return False


def open_image_file(path):
    """Открывает картинку в программе просмотра изображений, а не в браузере (как обычный файл).

    Порядок: штатный обработчик изображений Windows («Фотографии»), затем «Фотографии»
    из списка приложений, затем классическое средство просмотра.
    """
    target = str(Path(path).resolve())
    # Обработчик .png в Windows — «Фотографии»: открывается именно нужный файл, а не пустая галерея.
    if _startfile(target):
        return True
    if _photos_app_installed():
        try:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{_PHOTOS_APP_ID}", target])
            return True
        except OSError as error:
            print(f"Не удалось открыть Фотографии: {error}")
    try:
        subprocess.Popen(["rundll32.exe", "shimgvw.dll,ImageView_Fullscreen", target])
        return True
    except OSError as error:
        print(f"Не удалось открыть средство просмотра: {error}")
    return False


def _make_screenshot_powershell(path) -> bool:
    """Запасной захват экрана средствами Windows (PIL иногда не снимает экран).

    Путь передаётся через переменную окружения: у строкового `powershell -Command`
    лишний аргумент не попадает в `$args`, и снимок сохранялся не туда.
    """
    script = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
        "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;"
        "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
        "$g=[System.Drawing.Graphics]::FromImage($bmp);"
        "$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size);"
        "$bmp.Save($env:JARVIS_SCREENSHOT_PATH,[System.Drawing.Imaging.ImageFormat]::Png);"
        "$g.Dispose();$bmp.Dispose();"
    )
    env = dict(os.environ)
    env["JARVIS_SCREENSHOT_PATH"] = str(path)
    for shell in ("powershell", "pwsh"):
        try:
            result = subprocess.run(
                [shell, "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True,
                timeout=30,
                env=env,
            )
        except (OSError, subprocess.SubprocessError) as error:
            print(f"Запасной снимок экрана не удался ({shell}):", error)
            continue
        ok = result.returncode == 0 and path.exists() and path.stat().st_size > 0
        if ok:
            return True
        print(f"Запасной снимок экрана вернул ошибку ({shell}):", (result.stderr or b"")[:200])
    return False


def make_screenshot():
    """Делает настоящий снимок экрана и сохраняет его в общую папку скриншотов."""

    directory = SCREENSHOT_DIR

    try:
        directory.mkdir(
            parents=True,
            exist_ok=True
        )
    except OSError as error:
        print("Не удалось создать папку скриншотов:", error)
        directory = Path.home() / "Pictures" / "Screenshots"
        directory.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime(
        "%Y-%m-%d_%H-%M-%S"
    )

    filename = (
        f"Screenshot_{timestamp}.png"
    )

    path = (
        directory
        / filename
    )

    saved = False

    try:
        # Статический импорт: без него PyInstaller не включал PIL.ImageGrab в сборку,
        # и снимок экрана в Jarvis.exe не работал.
        _pil_imagegrab()
    except Exception:
        pass

    try:

        image = ImageGrab.grab()

        image.save(
            path
        )

        saved = bool(path.exists() and path.stat().st_size > 0)

    except Exception as error:

        print(
            "Ошибка захвата экрана:",
            error
        )

    if not saved:
        # PIL не справился: снимаем средствами Windows.
        try:
            if path.exists():
                path.unlink()
        except OSError:
            pass
        if not _make_screenshot_powershell(path):
            raise RuntimeError("Не удалось получить снимок экрана")

    _remember_screenshot(
        path
    )

    return path


# Последний сделанный скриншот: по нему работает «открой скриншот».
_last_screenshot = None
_last_screenshot_time = 0.0

_SHOT_NOUN = r"(?:скриншот\w*|скрин\w*|снимок экрана|снимок)"
# Что именно снимают: «сделай скриншот экрана», «сделай скриншот окна».
_SHOT_TARGET = r"(?:экрана|экран|окна|окно|монитора|монитор|всего\s+экрана|всей\s+экрана)"

_OPEN_SCREENSHOT_RE = re.compile(
    r"(?:открой|открыть|открин|открывай|открывайте|покажи|показать|запусти|запустить|посмотреть)\s+"
    r"(?:(?:мне|еще|ещё|последний|последнюю|этот|тот|мой|новый|свежий|"
    r"только что сделанный|только что|сделанный|сохраненный)\s+)*"
    + _SHOT_NOUN
    + r"(?:\s+(?:который|что)\s+.+|\s+(?:только что|недавно|сейчас)\b.*)?"
)

_OPEN_SHOT_DIR_RE = re.compile(
    r"(?:открой|открыть|открин|открывай|открывайте|покажи|показать)\s+папку\s+(?:со\s+|с\s+)?"
    + _SHOT_NOUN
)

# «сделай скриншот», «сделай снимок экрана», «сфотографируй экран», «скриншот сделай»,
# «сделай скриншот экрана», «сделай скриншот окна», «скриншот».
_MAKE_SCREENSHOT_RE = re.compile(
    r"^(?:"
    r"(?:сделай|сделать|делай|делать|возьми|возьмите|займи|займите|"
    r"сфотографируй|сфоткай|заскриншоть|заскриншоти)\s+"
    r"(?:весь\s+|всю\s+|всё\s+)?"
    r"(?:" + _SHOT_NOUN + r"(?:\s+" + _SHOT_TARGET + r")?|" + _SHOT_TARGET + r")"
    r"|(?:весь\s+|всю\s+|всё\s+)?" + _SHOT_NOUN + r"(?:\s+" + _SHOT_TARGET + r")?"
    r"\s+(?:сделай|сделать|сделайте|давай|давайте)"
    r"|(?:" + _SHOT_NOUN + r")"
    r")$",
    re.IGNORECASE,
)

# «сделай скриншот и открой его».
_MAKE_AND_OPEN_SCREENSHOT_RE = re.compile(
    r"^(?:сделай|сделать)\s+(?:" + _SHOT_NOUN + r")\s+и\s+открой\s+его$"
)


# «Открой папку документы», «найди папку проекты на компьютере».
_FOLDER_REQUEST_RE = re.compile(
    r"(?:открой|открыть|покажи|показать|найди|найти|запусти|запустить|"
    r"зайди в|зайти в|перейди в|перейти в|открой мне|покажи мне|найди мне)\s+"
    r"(?:мне\s+)?(?:папк\w*|директори\w*|каталог\w*)\s+(?P<name>.+)"
)
_FOLDER_PLACE_TAIL_RE = re.compile(
    r"\s+(?:на|в)\s+(?:компьютере|компе|пк|ноутбуке|диске|моих файлах|"
    r"документах|загрузках|рабочем столе|изображениях|музыке|видео|"
    r"onedrive|one drive|ван драйве|ондрайве|домашней папке)$",
    re.IGNORECASE,
)


def _remember_screenshot(path):

    global _last_screenshot, _last_screenshot_time

    _last_screenshot = Path(
        path
    )

    _last_screenshot_time = time.time()

    _remember_found(
        path
    )


def is_screenshot_name(name):
    """True, если фраза — просьба открыть скриншот («скриншот», «последний скриншот»)."""

    phrase = intent.clean_phrase(
        name
    )

    return bool(
        re.fullmatch(
            r"(?:(?:последний|последнюю|этот|мой|новый|свежий|сделанный)\s+)*"
            + _SHOT_NOUN,
            phrase
        )
    )


def find_last_screenshot():
    """Последний сделанный скриншот: из памяти, иначе самый свежий файл в папке."""

    if (
        _last_screenshot is not None
        and _last_screenshot.is_file()
    ):
        return _last_screenshot

    try:

        files = [
            file
            for file in SCREENSHOT_DIR.glob(
                "Screenshot_*.png"
            )
            if file.is_file()
        ]

    except OSError:

        return None

    if not files:

        return None

    return max(
        files,
        key=lambda file: (
            file.stat().st_mtime,
            file.name
        )
    )


def open_last_screenshot():
    """Открывает последний скриншот. Возвращает (статус, путь): opened / none / error."""

    path = find_last_screenshot()

    if path is None:

        return "none", None

    if open_image_file(
        path
    ):

        return "opened", path

    return "error", path


def open_screenshot_folder():

    SCREENSHOT_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    return _startfile(
        str(SCREENSHOT_DIR)
    )


def open_last_screenshot_reply():

    status, path = open_last_screenshot()

    if status == "opened":

        return "Открываю последний скриншот."

    if status == "error":

        return "Не получилось открыть скриншот."

    return (
        "Скриншотов пока нет. "
        "Скажите «сделай скриншот»."
    )


# =========================================================
# ПОМОЩЬ
# =========================================================

HELP_TOPICS = {

    "музыка": [
        "Поставь музыку",
        "Пауза",
        "Продолжи",
        "Следующий трек",
        "Предыдущий трек",
        "Громче",
        "Тише",
        "Выключи звук",
        "Открой мой плейлист"
    ],

    "приложения": [
        "Открой настройки",
        "Открой настройки звука",
        "Открой пеинт",
        "Открой Яндекс Браузер",
        "Открой Telegram",
        "Открой Steam",
        "Открой Discord",
        "Открой VS Code",
        "Открой Dota 2",
        "Дота 2",
        "Закрой Telegram",
        "Закрой Steam",
        "Закрой Discord",
        "Закрой VS Code",
        "Закрой Dota 2"
    ],

    "система": [
        "Что у меня сейчас открыто",
        "Который час",
        "Громче",
        "Тише",
        "Выключи звук",
        "Заблокируй компьютер",
        "Выключи компьютер",
        "Перезагрузи компьютер"
    ],

    "калькулятор": [
        "Сколько будет 318 минус 124",
        "Сколько 15 процентов от 2400",
        "Посчитай 25 плюс 17",
        "Посчитай 12 умножить на 8",
        "Сколько будет 100 разделить на 4"
    ],

    "задачи": [
        "Добавь задачу: сделать физику",
        "Что мне сегодня нужно сделать",
        "Что у меня завтра",
        "Отметь физику выполненной"
    ],

    "таймер": [
        "Поставь таймер на 30 секунд",
        "Поставь таймер на 5 минут",
        "Засеки 1 час",
        "Сколько осталось",
        "Отмени таймер"
    ],

    "файлы": [
        "Найди мой проект",
        "Найди файл презентация",
        "Найди отчёт на компьютере"
    ],

    "скриншоты": [
        "Сделай скриншот",
        "Сделай скриншот и открой его"
    ],

    "интернет": [
        "Найди в браузере рецепт борща",
        "Открой википедию",
        "Найди на ютубе уроки Python"
    ]
}


def get_help_topics_text():

    return (
        "Доступны темы: музыка, приложения, "
        "система, калькулятор, задачи, "
        "таймер, файлы, скриншоты и интернет."
    )


def get_help_for_topic(topic):

    topic = normalize_text(
        topic
    )

    if not topic:

        return get_help_topics_text()

    selected = None

    for key in HELP_TOPICS:

        if (
            key in topic
            or topic in key
        ):

            selected = key
            break

    if not selected:

        return (
            "Не понял тему. "
            "Можно выбрать музыку, приложения, "
            "систему, калькулятор, задачи, "
            "таймер, файлы, скриншоты или интернет."
        )

    commands = HELP_TOPICS[
        selected
    ]

    return (
        f"Команды по теме {selected}: "
        + "; ".join(commands)
        + "."
    )

# =========================================================
# ПРОЦЕССЫ ПРИЛОЖЕНИЙ И ЗАКРЫТИЕ
# =========================================================

def get_process_names_for_app(
    app_name
):

    normalized = normalize_text(
        app_name
    )

    if normalized in KNOWN_PROCESSES:

        return KNOWN_PROCESSES[
            normalized
        ]

    known = intent.resolve_app(app_name)

    if known is not None and known.processes:

        return list(KNOWN_PROCESSES.get(known.key, known.processes))

    aliases = APP_ALIASES.get(
        normalized,
        [normalized]
    )

    processes = []

    for alias in aliases:

        if alias.endswith(
            ".exe"
        ):

            processes.append(
                alias
            )

        else:

            processes.append(
                alias + ".exe"
            )

    return processes


def _running_process_stems():
    """Нормализованные имена запущенных процессов (без .exe)."""

    running = set()

    for process in psutil.process_iter(
        ["pid", "name"]
    ):

        try:

            running.add(
                normalize_process_name(
                    process.info["name"]
                    or ""
                )
            )

        except (
            psutil.NoSuchProcess,
            psutil.AccessDenied
        ):

            continue

    return running


def _close_targets(app_name):
    """
    Имена процессов, которые нужно закрыть, без дублей и без .exe.
    Для «браузер» (несколько разных браузеров) выбирается один:
    первый из запущенных в порядке KNOWN_PROCESSES.
    """

    targets = []

    for name in get_process_names_for_app(
        app_name
    ):

        stem = normalize_process_name(
            name
        )

        if stem and stem not in targets:

            targets.append(
                stem
            )

    if (
        normalize_text(app_name) in GENERIC_BROWSER_NAMES
        and len(targets) > 1
    ):

        running = _running_process_stems()

        for stem in targets:

            if stem in running:

                return [stem]

        return []

    return targets


def close_app(app_name):
    """
    Мягко закрывает приложение: WM_CLOSE окнам через app_closer.close_app_window.
    Системные процессы, Jarvis и python не трогает никогда.
    Принудительное завершение — только для процессов без видимых окон.
    Возвращает True, если что-то было закрыто.
    """
    global _last_app
    app_name = resolve_app_reference(app_name)
    if not app_name:
        return False

    targets = _close_targets(
        app_name
    )

    if not targets:

        return False

    if any(
        is_blocked_process(stem)
        for stem in targets
    ):

        return False

    closed = False

    try:

        for stem in targets:

            status, _ = close_app_window(
                stem
            )

            if status == "closed":

                closed = True

            elif status == "no_window":

                if terminate_windowless_processes(
                    stem
                ):

                    closed = True

    except (
        AttributeError,
        OSError
    ) as error:

        # Нет Windows API (ctypes.windll) или доступ запрещён.
        print(
            "Ошибка закрытия приложения:",
            error
        )

        return False

    if closed and last_app() and last_app()[0] == app_name:
        with _app_context_lock:
            _last_app = None
    return closed


def lock_windows():

    try:
        return bool(ctypes.windll.user32.LockWorkStation())
    except (AttributeError, OSError) as error:
        print("Ошибка блокировки Windows:", error)
        return False


def shutdown_windows():

    try:
        subprocess.Popen(
            [
                "shutdown",
                "/s",
                "/t",
                "5"
            ]
        )
        return True
    except OSError as error:
        print("Ошибка выключения Windows:", error)
        return False


def restart_windows():

    try:
        subprocess.Popen(
            [
                "shutdown",
                "/r",
                "/t",
                "5"
            ]
        )
        return True
    except OSError as error:
        print("Ошибка перезагрузки Windows:", error)
        return False


# =========================================================
# GOOGLE / YOUTUBE
# =========================================================

def google_search(query):

    url = (
        "https://www.google.com/search?q="
        + quote_plus(
            query
        )
    )

    return open_url(
        url
    )


def youtube_search(query):

    url = (
        "https://www.youtube.com/results?search_query="
        + quote_plus(
            query
        )
    )

    return open_url(
        url
    )


SEARCH_URLS = {
    "yandex": "https://yandex.ru/search/?text=",
    "wikipedia": "https://ru.wikipedia.org/w/index.php?search=",
}


def web_search(query, place=""):
    """Поиск в названном сервисе; если он не назван — в Google."""
    if place == "youtube":
        return youtube_search(query)
    if place in SEARCH_URLS:
        return open_url(SEARCH_URLS[place] + quote_plus(query))
    return google_search(query)


def open_youtube():

    return open_url(
        "https://www.youtube.com/"
    )


# =========================================================
# ГЛАВНЫЙ ОБРАБОТЧИК
# =========================================================

_COMPUTER = r"(?:компьютер|комп|пк|ноутбук|ноут|виндовс|виндоус|винду|windows|систему)"
_LOCK_RE = re.compile(rf"(?:заблокируй|заблокировать|блокируй)\s+(?:{_COMPUTER}|экран)")
_SHUTDOWN_RE = re.compile(rf"(?:выключи|выключить|отключи)\s+{_COMPUTER}")
_RESTART_RE = re.compile(rf"(?:перезагрузи|перезагрузить|перезапусти)\s+{_COMPUTER}")

_YOUTUBE_HOME = "https://www.youtube.com/"
# «найди main.py» — это файл, а не сайт: в поиске доменом считаются только обычные зоны.
_SEARCH_DOMAIN_RE = re.compile(r"[a-z0-9.-]+\.(?:ru|com|org|net|io|dev|su|info|tv|ai|app|by|kz|me)", re.I)


def _open_known_site(name, reply):

    """Открывает известный сайт или домен. None — такого сайта в списке нет."""

    url = known_site(name) or resolve_website_url(name)

    if not url:

        return None

    if open_youtube() if url == _YOUTUBE_HOME else open_url(url):

        return reply

    return f"Не удалось открыть {name} в браузере."


def _handle_search(command):

    query = command.target
    place = command.place

    if not query:

        if place in ("", "web"):
            # «открой что-нибудь для поиска в интернете»: открываем браузер сразу.
            return _open_browser()

        site = {"youtube": "youtube", "wikipedia": "википедия", "google": "google", "yandex": "яндекс"}.get(place)

        return _open_known_site(site, f"Открываю сайт {site}.") if site else "Что именно найти?"

    if place == "files":

        return format_file_search_results(query, include_wide=True)

    if place in ("", "web", "google", "yandex"):

        name = re.sub(r"^сайт\s+", "", query)

        if known_site(name) or _SEARCH_DOMAIN_RE.fullmatch(name):

            spoken = re.sub(r"ию$", "ия", name)  # «сайт википедия», а не «сайт википедию»
            return _open_known_site(name, f"Открываю сайт {spoken}.")

    if not web_search(query, place):

        return (
            "Не удалось открыть YouTube в браузере."
            if place == "youtube"
            else "Не удалось открыть браузер для поиска."
        )

    where = {"youtube": " на YouTube", "wikipedia": " в Википедии", "yandex": " в Яндексе"}.get(place, "")

    return f"Ищу {query}{where}."


def _open_browser():

    if launch_app("браузер"):
        remember_app('яндекс браузер')
        return "Открываю Яндекс Браузер."

    if open_url("https://www.google.com/"):
        remember_app('браузер')
        return "Открываю браузер по умолчанию."

    return "Не удалось открыть браузер."


def _handle_open(command):

    target = command.target

    if not target:

        if command.place in ("web", "google", "yandex"):

            return _open_browser()

        if command.place:

            return _handle_search(command)

        return "Не поняла, что открыть. Назовите приложение или сайт."

    # «открой википедию в браузере», «включи котиков на ютубе».
    if command.place:

        return _handle_search(command)

    if target.startswith("сайт "):

        site = target[len("сайт "):].strip()
        opened = _open_known_site(site, f"Открываю сайт {site}.")

        if opened:

            return opened

        if google_search(site):

            return f"Ищу сайт {site}."

        return f"Не удалось открыть браузер для поиска {site}."

    app = intent.resolve_app(target)

    if app is intent.JARVIS_SETTINGS:

        return "Настройки Jarvis открываются шестерёнкой в правом верхнем углу моего окна."

    if app is not None and app.key == "браузер":

        return _open_browser()

    if app is None or known_site(target) and normalize_text(target) not in (app.key, *app.aliases):

        opened = _open_known_site(target, f"Открываю {target}.")

        if opened:

            return opened

    status, name, alternatives = open_application(target)

    if status == "launched":

        if app is not None and app.key == "дота 2":
            return f"Запускаю {name}."
        if app is not None and app.key == "яндекс музыка":
            return "Открываю Яндекс Музыку."
        return f"Открываю {name}."

    if status == "ambiguous":

        return (
            "Нашла несколько подходящих приложений: "
            + ", ".join(alternatives)
            + ". Уточните название."
        )

    if status == "error":

        return f"Не удалось запустить {name or target}."

    if app is not None:

        return f"Не удалось открыть {app.name}: не нашла на этом компьютере."

    # «Открой проекты»: это может быть папка на компьютере (точное название или его начало).
    if len(target) >= 3:

        folder_status, folder, _ = open_folder(target, strict=True)

        if folder_status == "opened":

            return f"Открываю папку {_folder_title(folder)}."

        if folder_status == "error":

            return f"Не получилось открыть папку {_folder_title(folder)}."

    # Незнакомое название: пусть разберётся ИИ («включи свет», «открой ту программу для рисования»).
    return None


def _handle_close(command):
    global _last_app

    target = resolve_app_reference(command.target)
    if not target:
        return 'Не знаю, какое приложение вы открывали последним. Назовите его.'
    app = intent.resolve_app(target)

    if app is None or not app.processes:
        if app is None and last_app() and target == last_app()[0]:
            title = last_app()[1]
            if close_app(target):
                return f'Закрываю {title}.'
            return f'Приложение {title} сейчас не запущено.'
        return None

    if any(is_blocked_process(name) for name in app.processes):

        return f"Не могу закрыть {app.name}: это системный процесс Windows."

    if close_app(app.key):

        if last_app() and last_app()[0] == app.key:
            with _app_context_lock:
                _last_app = None
        return f"Закрываю {app.name}."

    return f"Приложение {app.name} сейчас не запущено."


def handle_command(text):

    raw_text = " ".join(str(text or "").split())  # с исходным регистром: имена файлов

    from assistant.planner import split_commands
    parts = split_commands(raw_text)
    if len(parts) > 1:
        from assistant.brain import get_response
        replies = []
        for part in parts:
            answer = handle_command(part)
            if answer is None:
                answer = get_response(part, save_history=False)
            if answer in ('__HELP_TOPICS__', '__CONFIRM_SHUTDOWN__', '__CONFIRM_RESTART__'):
                return answer  # опасное действие не выполняется без отдельного подтверждения
            replies.append(str(answer) if answer else f'Не поняла действие «{part}». Уточните, что сделать.')
        return ' '.join(replies)

    text = normalize_text(
        intent.fix_keyboard_layout(text)
    )

    # =====================================================
    # ОТВЕТ «да» / «нет» НА ВОПРОС ОБ УДАЛЕНИИ
    # =====================================================

    delete_answer = _answer_pending_delete(
        text
    )

    if delete_answer is not None:

        return delete_answer

    reminder_answer = _answer_pending_reminder(text)

    if reminder_answer is not None:

        return reminder_answer

    rename_answer = _answer_pending_rename(raw_text)

    if rename_answer is not None:

        return rename_answer

    # =====================================================
    # ФАЙЛЫ И ПАПКИ ПО ИМЕНИ
    # =====================================================

    files_answer = _file_command_reply(raw_text)

    if files_answer is not None:

        return files_answer

    # =====================================================
    # ПОМОЩЬ
    # =====================================================

    if (
        text.startswith("список коман")
        or text.startswith("покажи команд")
        or "какие команды ты знаешь" in text
        or text == "что ты умеешь"
        or re.search(r"\bсписок (?:твоих |всех |голосовых |доступных )*команд$", text)
    ):

        return (
            "__HELP_TOPICS__"
        )

    # =====================================================
    # ТАЙМЕР
    # =====================================================

    timer_change = timer_action(text)
    if timer_change is not None:
        return timer_change

    if (
        text in [
            "отмени таймер",
            "отменить таймер",
            "отключи таймер",
            "убери таймер",
            "сбрось таймер"
        ]
        or re.fullmatch(
            r"(?:пожалуйста )?(?:удали|удалить|останови|остановить|"
            r"выключи|выключить|отключи|отключить|отмени|отменить|"
            r"убери|убрать|сбрось|сбросить|прекрати|сними)"
            r"(?: этот| текущий| активный| мой)* таймер(?: пожалуйста)?",
            text
        )
    ):

        if cancel_timer():

            return "Таймер отменён."

        return "Сейчас активного таймера нет."

    if (
        text in [
            "сколько осталось",
            "сколько осталось до конца таймера",
            "сколько времени осталось",
            "сколько осталось таймеру",
            "сколько осталось на таймере"
        ]
        or _is_timer_question(text)
    ):

        remaining = get_timer_remaining()

        if remaining is None:

            return "Сейчас активного таймера нет."

        return (
            "До конца таймера осталось "
            f"{format_duration(remaining)}."
            + (" Таймер на паузе." if timer_paused() else "")
        )

    # =====================================================
    # ТОЧНОЕ ВРЕМЯ И ДАТА
    # =====================================================

    time_reply = current_time_reply(text)

    if time_reply is not None:

        return time_reply

    timer_seconds = (
        extract_timer_seconds(
            text
        )
        if (
            ("таймер" in text or "засеки" in text)
            and not intent.is_question(text)
        )
        else None
    )

    if timer_seconds is not None:

        if start_timer(
            timer_seconds
        ):

            return (
                "Таймер поставлен на "
                f"{format_duration(timer_seconds)}."
            )

        return "Не удалось поставить таймер: проверьте длительность."

    # =====================================================
    # ЧТО ОТКРЫТО
    # =====================================================

    if (
        "что у меня сейчас открыто" in text
        or "что сейчас открыто" in text
        or "какие программы открыты" in text
        or "что у меня открыто" in text
    ):

        apps = get_open_apps()

        if not apps:

            return (
                "Сейчас я не вижу открытых "
                "поддерживаемых приложений."
            )

        if len(apps) == 1:

            return (
                f"Сейчас запущено приложение: {apps[0]}."
            )

        return (
            "Сейчас открыты "
            + ", ".join(apps[:-1])
            + " и "
            + apps[-1]
            + "."
        )

    # =====================================================
    # МУЗЫКА — установленное приложение, без автоматического перехода на сайт
    # =====================================================

    if (
        "открой яндекс музыку" in text
        or "открой музыку" in text
        or "открой мой плейлист" in text
    ):

        if open_yandex_music():
            remember_app('яндекс музыка')
            return "Открываю Яндекс Музыку."
        return "Не удалось открыть Яндекс Музыку: приложение не найдено на компьютере."

    if text in [
        "поставь музыку",
        "включи музыку",
        "включи музыку пожалуйста"
    ]:

        if open_yandex_music():
            remember_app('яндекс музыка')
            return "Открываю Яндекс Музыку."
        return "Не удалось открыть Яндекс Музыку: приложение не найдено на компьютере."

    if text in [
        "пауза",
        "поставь на паузу",
        "поставь аудио на паузу",
        "поставь музыку на паузу"
    ] or _MEDIA_PAUSE_RE.match(text):

        if music_play_pause():
            return "Пауза."
        return "Не удалось отправить команду паузы."

    if text in [
        "продолжи",
        "продолжи музыку",
        "продолжи аудио",
        "включи обратно"
    ] or _MEDIA_RESUME_RE.match(text):

        if music_play_pause():
            return "Продолжаю воспроизведение."
        return "Не удалось отправить команду воспроизведения."

    if (
        "следующий трек" in text
        or "следующая песня" in text
        or "следующее аудио" in text
    ):

        if music_next():
            return "Переключаю на следующий трек."
        return "Не удалось переключить трек."

    if (
        "предыдущий трек" in text
        or "предыдущая песня" in text
        or "предыдущее аудио" in text
    ):

        if music_previous():
            return "Переключаю на предыдущий трек."
        return "Не удалось переключить трек."

    volume_request = volume_command(text)

    if volume_request:

        action, percent = volume_request

        if action == "set":

            done, level = volume_set(percent)

            if done:
                return f"Громкость {level}%."

            return volume_error()

        if action == "add":

            done, level, moved = volume_change(percent)

            if done:
                return f"Громкость увеличена на {abs(moved)}% — теперь {level}%."

            return volume_error()

        if action == "sub":

            done, level, moved = volume_change(-percent)

            if done:
                return f"Громкость уменьшена на {abs(moved)}% — теперь {level}%."

            return volume_error()

        if action == "get":

            level = volume_level()

            if level is None:
                return volume_error()

            return f"Громкость {level}%."

        if action == "up":

            if volume_up():
                return "Делаю громче."
            return volume_error()

        if action == "down":

            if volume_down():
                return "Делаю тише."
            return volume_error()

        if action == "mute":

            if volume_mute():
                return "Выключаю звук."
            return volume_error()

        if action == "unmute":

            if volume_unmute():
                return "Включаю звук."
            return volume_error()

    # =====================================================
    # КАЛЬКУЛЯТОР
    # =====================================================

    math_expression = (
        extract_math_expression(
            text
        )
        or extract_bare_math(
            text
        )
    )

    if math_expression:

        if _is_division_by_zero(math_expression):

            return "На ноль делить нельзя."

        result = safe_calculate(
            math_expression
        )

        if result is not None:

            # Голосом произносится выбранным диктором: «Результат: четыре», а не цифра.
            from assistant.speech import number_to_words_ru

            return Reply(
                str(result),
                spoken=f"Результат: {number_to_words_ru(result)}",
            )

        # Не выражение (например, «посчитай мне, почему небо голубое»):
        # пусть ответит ИИ.
        return None

    # =====================================================
    # ЗАДАЧИ
    # =====================================================

    from assistant.planner import task_action
    task_intent = task_action(raw_text)
    if task_intent:
        action, target = task_intent
        if action == 'add':
            # Регистры имён сохраняем: «Позвонить Ивану», а не «позвонить ивану».
            target = re.sub(r'^(?:(?:пожалуйста|мне|нам|сейчас)\s+)*(?:добавь|добавить|создай|создать|запиши|записать|поставь|поставить)\s+(?:(?:новую|новое|мою|мое)\s+)?(?:задачу|задание|дело)\s*:?\s*', '',
                            intent.fix_keyboard_layout(raw_text), count=1, flags=re.I).strip()
            return add_task(target)
        if action == 'complete':
            if text == 'отметь задачу выполненной':
                return complete_task('задачу')  # совместимость: уточнение, а не добавление
            return complete_task(target)
        if action == 'delete':
            return delete_task(target)
        if action == 'list_today':
            return get_today_tasks()
        if action == 'list_tomorrow':
            return get_tomorrow_tasks()

    if (
        "что мне сегодня нужно сделать"
        in text
        or "что у меня сегодня" in text
        or "покажи задачи" in text
    ):

        return get_today_tasks()

    if (
        re.fullmatch(
            r"(?:что|какие (?:дела|задачи|планы))(?: у меня)?(?: на)? завтра"
            r"(?: по плану| запланировано| нужно сделать| делать)?",
            text.rstrip("?")
        )
    ):

        return get_tomorrow_tasks()

    # =====================================================
    # СКРИНШОТ
    # =====================================================

    phrase = intent.clean_phrase(text)

    if _OPEN_SHOT_DIR_RE.fullmatch(phrase):

        if open_screenshot_folder():

            return "Открываю папку со скриншотами."

        return "Не получилось открыть папку со скриншотами."

    if _OPEN_SCREENSHOT_RE.fullmatch(phrase):

        return open_last_screenshot_reply()

    # =====================================================
    # «ОТКРОЙ ЕГО», «ОТКРОЙ ПОСЛЕДНИЙ», «УДАЛИ ЕГО» —
    # последний найденный файл или папка
    # =====================================================

    if _OPEN_FOUND_FOLDER_RE.fullmatch(phrase):

        return open_last_found_reply(parent=True)

    if _OPEN_FOUND_RE.fullmatch(phrase):

        if _last_found is None:
            # Ничего не искали: пусть поймёт ИИ по истории диалога.
            return None

        return open_last_found_reply()

    if _DELETE_FOUND_RE.fullmatch(phrase):

        return delete_last_found_reply()

    if _MAKE_AND_OPEN_SCREENSHOT_RE.fullmatch(phrase):

        try:

            path = make_screenshot()

            if not open_image_file(
                path
            ):

                return (
                    "Скриншот сделан, но "
                    "открыть его не получилось."
                )

            return (
                "Готово. Сделал скриншот "
                "и открыл его."
            )

        except Exception as error:

            print(
                "Ошибка скриншота:",
                error
            )

            return (
                "Не получилось сделать скриншот."
            )

    if _MAKE_SCREENSHOT_RE.fullmatch(phrase):

        try:

            path = make_screenshot()

            folder = path.parent.name or SCREENSHOT_DIR.name

            return Reply(
                "Скриншот сохранён "
                f"в папке {folder}. "
                "Скажите «открой скриншот», "
                "чтобы посмотреть его.",
                spoken=(
                    "Скриншот сохранён "
                    f"в папке {folder}. "
                    "Скажите «открой скриншот», "
                    "чтобы посмотреть его."
                ),
            )

        except Exception as error:

            print(
                "Ошибка скриншота:",
                error
            )

            return (
                "Не получилось сделать скриншот."
            )

    # =====================================================
    # ПИТАНИЕ (точное совпадение: «не выключай компьютер» — не команда)
    # =====================================================

    phrase = intent.clean_phrase(text)

    if _LOCK_RE.fullmatch(phrase):

        if lock_windows():

            return "Блокирую компьютер."

        return "Не удалось заблокировать компьютер."

    if _SHUTDOWN_RE.fullmatch(phrase):

        return "__CONFIRM_SHUTDOWN__"

    if _RESTART_RE.fullmatch(phrase):

        return "__CONFIRM_RESTART__"

    # =====================================================
    # ПАПКИ
    # =====================================================

    folder_request = _FOLDER_REQUEST_RE.fullmatch(phrase)

    if folder_request:

        folder_name = _FOLDER_PLACE_TAIL_RE.sub(
            "",
            folder_request.group("name")
        ).strip()

        if folder_name:

            return open_folder_reply(folder_name)

    # =====================================================
    # ОТКРЫТЬ / ЗАКРЫТЬ / НАЙТИ
    # =====================================================

    command = intent.parse(text)

    if command is None:
        # Не команда — ответит ИИ.
        return None

    if command.kind == 'close' and not command.target:
        return 'Какое приложение закрыть?'

    return {
        "open": _handle_open,
        "close": _handle_close,
        "search": _handle_search,
    }[command.kind](command)
