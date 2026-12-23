from assistant.app_launcher import launch_from_start_menu
from assistant.app_closer import (
    close_app_window,
    is_blocked_process,
    normalize_name as normalize_process_name,
    terminate_windowless_processes,
)
import ast
import ctypes
import math
import os
import re
import subprocess
import threading
import time
import webbrowser

from datetime import datetime
from pathlib import Path
from urllib.parse import quote_plus, urlparse

import psutil
from PIL import ImageGrab

from config import FILE_LOCK, load_tasks, plural, save_tasks


# =========================================================
# ТАЙМЕР
# =========================================================

timer_lock = threading.Lock()
active_timer = None
timer_end_time = None


def speak_timer_finished(label=""):

    from assistant.speech import speak

    label = str(label or "").strip()

    speak(
        f"Время вышло: {label}."
        if label
        else "Время вышло."
    )


def timer_finished(label=""):

    global active_timer
    global timer_end_time

    with timer_lock:
        if active_timer is not threading.current_thread():
            return
        active_timer = None
        timer_end_time = None

    speak_timer_finished(label)


MAX_TIMER_SECONDS = 7 * 24 * 3600


def start_timer(seconds, label=""):

    global active_timer
    global timer_end_time

    if (
        isinstance(seconds, bool)
        or not isinstance(seconds, (int, float))
        or not math.isfinite(seconds)
        or seconds <= 0
        or seconds > MAX_TIMER_SECONDS
    ):

        return False

    with timer_lock:

        if active_timer is not None:

            active_timer.cancel()

        timer_end_time = (
            time.monotonic() + seconds
        )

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

    with timer_lock:

        if active_timer is None:

            return False

        active_timer.cancel()

        active_timer = None
        timer_end_time = None

    return True


def get_timer_remaining():

    with timer_lock:

        if (
            active_timer is None
            or timer_end_time is None
        ):

            return None

        remaining = (
            timer_end_time - time.monotonic()
        )

    if remaining <= 0:

        return 0

    return int(
        remaining + 0.999
    )


def format_duration(seconds):

    seconds = int(seconds)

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

    hour_match = re.search(
        r"(\d+(?:[.,]\d+)?)\s*(?:час|часа|часов)",
        text
    )

    minute_match = re.search(
        r"(\d+(?:[.,]\d+)?)\s*(?:минут|минута|минуты|мин)",
        text
    )

    second_match = re.search(
        r"(\d+(?:[.,]\d+)?)\s*(?:секунд|секунда|секунды|сек)",
        text
    )

    if hour_match:

        hours = float(
            hour_match.group(1).replace(
                ",",
                "."
            )
        )

        total_seconds += int(
            hours * 3600
        )

    if minute_match:

        minutes = float(
            minute_match.group(1).replace(
                ",",
                "."
            )
        )

        total_seconds += int(
            minutes * 60
        )

    if second_match:

        seconds = float(
            second_match.group(1).replace(
                ",",
                "."
            )
        )

        total_seconds += int(
            seconds
        )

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

        return int(
            simple_number.group()
        )

    return None


# =========================================================
# WINDOWS MEDIA KEYS
# =========================================================

VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF

VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_PLAY_PAUSE = 0xB3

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
    ]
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
    ]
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


def _spawn_and_verify(cmd, cwd=None, wait_sec=0.25):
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
        else:
            # Реальный процесс ещё может упасть сразу после старта — короткая пауза и повторная проверка.
            if type(proc).__module__ == "subprocess":
                time.sleep(wait_sec)
                code = poll()
                if isinstance(code, int) and not isinstance(code, bool) and code != 0:
                    print(f"Процесс {cmd} завершился с кодом {code}")
                    return False
    return True


def normalize_text(text):

    return (
        text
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


def launch_app(app_name):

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
            try:
                os.startfile("steam://rungameid/570")
                return True
            except OSError as error:
                print("Ошибка запуска Dota 2 через startfile:", error)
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
                os.startfile(app_path)
                return True
            return False

    except Exception as error:

        print(
            "Ошибка запуска:",
            error
        )

        return False

def launch_unknown_app(app_name):

    # Сначала пробуем старый механизм запуска.
    if launch_app(app_name):
        return "launched", app_name

    # Затем ищем приложение в меню Пуск.
    status, name, alternatives = launch_from_start_menu(
        app_name
    )

    if status == "launched":
        return "launched", name

    if status == "ambiguous":
        return "ambiguous", alternatives

    if status == "error":
        return "error", app_name

    return "not_found", app_name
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
}

_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+(?:/[^\s]*)?$", re.IGNORECASE)


def resolve_website_url(name_or_url):
    """Преобразует название популярного сайта или домен/URL в безопасный https-URL."""
    raw = str(name_or_url or "").strip()
    if not raw:
        return None
    normalized = normalize_text(raw)
    if normalized in KNOWN_SITES:
        return KNOWN_SITES[normalized]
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
    """Открывает http/https URL в браузере и возвращает True только при реальном успехе."""
    parsed = urlparse(str(url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    target = str(url).strip()

    try:
        if webbrowser.open(target):
            return True
    except (OSError, webbrowser.Error) as error:
        print("Ошибка webbrowser.open:", error)

    if hasattr(os, "startfile"):
        try:
            os.startfile(target)
            return True
        except OSError as error:
            print("Ошибка os.startfile для URL:", error)

    for browser_alias in ("яндекс браузер", "хром", "edge", "firefox"):
        browser_exe = find_app(browser_alias)
        if browser_exe and os.path.isabs(browser_exe):
            if _spawn_and_verify([browser_exe, target], cwd=str(Path(browser_exe).parent)):
                return True

    return False


YANDEX_MUSIC_URL = (
    "https://music.yandex.ru/"
)


def open_yandex_music():

    return open_url(
        YANDEX_MUSIC_URL
    )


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

    return press_key(
        VK_VOLUME_UP
    )


def volume_down():

    return press_key(
        VK_VOLUME_DOWN
    )


def volume_mute():

    return press_key(
        VK_VOLUME_MUTE
    )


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
        r"(сколько будет|посчитай|вычисли)\b",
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

    expression = expression.replace(
        " деленное на ",
        " / "
    )

    expression = re.sub(
        r"(\d+(?:\.\d+)?)\s*%\s*(\d+(?:\.\d+)?)",
        r"(\1 / 100) * \2",
        expression
    )

    expression = re.sub(
        r"[^0-9+\-*/().%\s]",
        "",
        expression
    )

    expression = expression.strip()

    if not expression or not re.search(r"[+\-*/%]", expression):

        return None

    return expression


# =========================================================
# ЗАДАЧИ
# =========================================================

MAX_TASKS = 200
MAX_TASK_LEN = 300


def add_task(task_text):

    task_text = str(task_text or "").strip()[:MAX_TASK_LEN]

    if not task_text:

        return "Не понял, какую задачу добавить."

    with FILE_LOCK:

        tasks = load_tasks()

        if len(tasks) >= MAX_TASKS:
            return "Список задач переполнен. Сначала отметьте старые задачи выполненными."

        tasks.append(
            {
                "text": task_text,
                "created": datetime.now().isoformat(
                    timespec="minutes"
                ),
                "done": False
            }
        )

        save_tasks(
            tasks
        )

    return (
        f"Добавил задачу: {task_text}."
    )


def get_today_tasks():

    tasks = load_tasks()

    active = [
        task
        for task in tasks
        if not task.get("done", False)
    ]

    if not active:

        return "На сегодня задач нет."

    result = (
        f"У тебя {len(active)} "
        + plural(
            len(active),
            "активная задача.",
            "активные задачи.",
            "активных задач."
        )
    )

    for index, task in enumerate(
        active[:10],
        start=1
    ):

        result += (
            f" {index}. "
            f"{task['text']}."
        )

    return result


def complete_task(task_text):

    task_text = normalize_text(
        task_text
    )

    if not task_text:

        return "Не понял, какую задачу отметить."

    with FILE_LOCK:

        tasks = load_tasks()

        for task in tasks:

            if task.get("done", False):

                continue

            if task_text in normalize_text(
                task.get("text", "")
            ):

                task["done"] = True

                save_tasks(
                    tasks
                )

                return (
                    f"Отметил выполненной: "
                    f"{task['text']}."
                )

    return (
        "Не нашёл такую активную задачу."
    )


def get_tomorrow_tasks():

    tasks = load_tasks()

    active = [
        task
        for task in tasks
        if not task.get("done", False)
    ]

    if not active:

        return "На завтра задач нет."

    return (
        "На завтра пока нет "
        "отдельно запланированных задач. "
        "Активные задачи: "
        f"{len(active)}."
    )


# =========================================================
# ПОИСК ФАЙЛОВ
# =========================================================

SEARCH_ROOTS = [

    Path.home() / "Documents",

    Path.home() / "Desktop",

    Path.home() / "Downloads",

    Path.home() / "Документы",

    Path.home() / "Рабочий стол",

    Path.home() / "OneDrive" / "Документы",

    Path.home() / "OneDrive" / "Documents",

    Path.home() / "OneDrive" / "Desktop",

    Path.home() / "OneDrive" / "Рабочий стол"
]


SEARCH_SKIP_DIRS = {
    "node_modules",
    ".git",
    "__pycache__"
}

SEARCH_LIMIT = 10


def search_files(query):

    query = normalize_text(
        query
    )

    if not query:

        return []

    results = []

    for root in SEARCH_ROOTS:

        if not root.exists():

            continue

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

            for name in filenames:

                if query in normalize_text(
                    name
                ):

                    results.append(
                        Path(dirpath) / name
                    )

                    if len(results) >= SEARCH_LIMIT:

                        return results

    return results


def format_file_search_results(
    query
):

    results = search_files(
        query
    )

    if not results:

        return (
            f"Не нашёл файлов по запросу "
            f"{query}."
        )

    if len(results) == 1:

        path = results[0]

        return (
            "Нашёл один файл. "
            f"{path.parent.name}, "
            f"{path.name}."
        )

    found_word = plural(len(results), "файл", "файла", "файлов")

    return (
        f"Нашёл {len(results)} {found_word}. "
        f"Самый подходящий: "
        f"{results[0].name}, "
        f"папка {results[0].parent.name}."
    )


# =========================================================
# СКРИНШОТ
# =========================================================

SCREENSHOT_DIR = (
    Path.home()
    / "Pictures"
    / "Friday"
)


def make_screenshot():

    SCREENSHOT_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    timestamp = datetime.now().strftime(
        "%Y-%m-%d_%H-%M-%S"
    )

    filename = (
        f"Screenshot_{timestamp}.png"
    )

    path = (
        SCREENSHOT_DIR
        / filename
    )

    image = ImageGrab.grab()

    image.save(
        path
    )

    return path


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
        "Найди мой проект по Python",
        "Найди пятница",
        "Найди презентацию"
    ],

    "скриншоты": [
        "Сделай скриншот",
        "Сделай скриншот и открой его"
    ],

    "интернет": [
        "Найди Python 3.14",
        "Поищи в Google погоду",
        "Открой YouTube"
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


def open_youtube():

    return open_url(
        "https://www.youtube.com/"
    )


# =========================================================
# ГЛАВНЫЙ ОБРАБОТЧИК
# =========================================================

def handle_command(text):

    text = normalize_text(
        text
    )

    # =====================================================
    # ПОМОЩЬ
    # =====================================================

    if (
        text.startswith("список коман")
        or text.startswith("покажи команд")
        or "какие команды ты знаешь" in text
        or text == "что ты умеешь"
        or (
            "список" in text
            and "команд" in text
        )
    ):

        return (
            "__HELP_TOPICS__"
        )

    # =====================================================
    # ТАЙМЕР
    # =====================================================

    if (
        text in [
            "отмени таймер",
            "отменить таймер",
            "отключи таймер",
            "убери таймер",
            "сбрось таймер"
        ]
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
    ):

        remaining = get_timer_remaining()

        if remaining is None:

            return "Сейчас активного таймера нет."

        return (
            "До конца таймера осталось "
            f"{format_duration(remaining)}."
        )

    timer_seconds = (
        extract_timer_seconds(
            text
        )
        if (
            "таймер" in text
            or "засеки" in text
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
    # МУЗЫКА — ЯНДЕКС MUSIC WEB
    # =====================================================

    if (
        "открой яндекс музыку" in text
        or "открой музыку" in text
        or "открой мой плейлист" in text
    ):

        if open_yandex_music():
            return "Открываю Яндекс Музыку."
        return "Не удалось открыть Яндекс Музыку в браузере."

    if text in [
        "поставь музыку",
        "включи музыку",
        "включи музыку пожалуйста"
    ]:

        # Play/Pause сразу после открытия вкладки не нажимаем: страница ещё
        # не загрузилась, и клавиша достанется другому плееру.
        if open_yandex_music():
            return "Открываю Яндекс Музыку."
        return "Не удалось открыть Яндекс Музыку в браузере."

    if text in [
        "пауза",
        "поставь на паузу",
        "поставь аудио на паузу",
        "поставь музыку на паузу"
    ]:

        if music_play_pause():
            return "Пауза."
        return "Не удалось отправить команду паузы."

    if text in [
        "продолжи",
        "продолжи музыку",
        "продолжи аудио",
        "включи обратно"
    ]:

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

    if text in [
        "громче",
        "сделай громче",
        "прибавь звук",
        "увеличь громкость"
    ]:

        if volume_up():
            return "Делаю громче."
        return "Не удалось изменить громкость."

    if text in [
        "тише",
        "сделай тише",
        "убавь звук",
        "уменьши громкость"
    ]:

        if volume_down():
            return "Делаю тише."
        return "Не удалось изменить громкость."

    if text in [
        "выключи звук",
        "без звука",
        "убери звук",
        "выключи громкость"
    ]:

        if volume_mute():
            return "Выключаю звук."
        return "Не удалось изменить громкость."

    # =====================================================
    # КАЛЬКУЛЯТОР
    # =====================================================

    math_expression = (
        extract_math_expression(
            text
        )
    )

    if math_expression:

        result = safe_calculate(
            math_expression
        )

        if result is not None:

            return str(result)

        # Не выражение (например, «посчитай мне, почему небо голубое»):
        # пусть ответит ИИ.
        return None

    # =====================================================
    # ЗАДАЧИ
    # =====================================================

    if text.startswith(
        "добавь задачу"
    ):

        task = text[
            len("добавь задачу"):
        ].strip()

        if task.startswith(":"):

            task = task[1:].strip()

        return add_task(
            task
        )

    if (
        "что мне сегодня нужно сделать"
        in text
        or "что у меня сегодня" in text
        or "покажи задачи" in text
    ):

        return get_today_tasks()

    if (
        "что у меня завтра" in text
        or "что завтра" in text
    ):

        return get_tomorrow_tasks()

    if (
        text.startswith(
            "отметь "
        )
        and (
            " выполненной" in text
            or " выполнено" in text
        )
    ):

        task = re.sub(
            r"\s+(?:выполненной|выполнено)$",
            "",
            text[len("отметь "):].strip()
        )

        return complete_task(
            task.strip()
        )

    # =====================================================
    # ПОИСК ФАЙЛОВ
    # =====================================================

    if (
        text.startswith(
            "найди мой "
        )
        or text.startswith(
            "найди файл "
        )
        or text.startswith(
            "найди проект "
        )
        or text.startswith(
            "поищи файл "
        )
    ):

        query = text

        for prefix in [
            "найди мой ",
            "найди файл ",
            "найди проект ",
            "поищи файл "
        ]:

            if query.startswith(prefix):
                query = query[len(prefix):]
                break

        return format_file_search_results(
            query
        )

    # =====================================================
    # СКРИНШОТ
    # =====================================================

    if (
        "сделай скриншот и открой его"
        in text
    ):

        try:

            path = make_screenshot()

            os.startfile(
                path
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

    if text in [
        "сделай скриншот",
        "сделай снимок экрана",
        "сфотографируй экран"
    ]:

        try:

            path = make_screenshot()

            return (
                "Скриншот сохранён "
                "в папке "
                f"{SCREENSHOT_DIR.parent.name}\\{SCREENSHOT_DIR.name}. "
                f"Имя файла: {path.name}."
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
    # ОТКРЫТИЕ ПРИЛОЖЕНИЙ
    # =====================================================

    clean_cmd = re.sub(r"^(?:пожалуйста\s+)+", "", text)
    clean_cmd = re.sub(r"(?:\s+пожалуйста)+$", "", clean_cmd).strip()

    if clean_cmd in [
        "открой браузер",
        "открой яндекс",
        "открой яндекс браузер",
        "запусти браузер",
        "запусти яндекс",
        "запусти яндекс браузер",
    ]:

        if launch_app(
            "браузер"
        ):

            return (
                "Открываю Яндекс Браузер."
            )

        if open_url(
            "https://www.google.com/"
        ):

            return (
                "Не нашёл Яндекс Браузер. "
                "Открыл браузер по умолчанию."
            )

        return (
            "Не удалось открыть браузер."
        )

    # =====================================================
    # DOTA 2
    # =====================================================

    if clean_cmd in [
        "дота",
        "дота 2",
        "dota 2",
        "dota2",
        "открой dota 2",
        "запусти dota 2",
        "включи dota 2",
        "открой доту 2",
        "запусти доту 2",
        "включи доту 2",
        "открой доту",
        "запусти доту",
        "включи доту",
    ]:

        if launch_app(
            "дота 2"
        ):

            return (
                "Запускаю Dota 2."
            )

        return (
            "Не смог запустить Dota 2."
        )

    for app_name in [
        "телеграм",
        "telegram",
        "стим",
        "steam",
        "дискорд",
        "discord",
        "вс код",
        "visual studio code",
        "vs code",
    ]:

        if clean_cmd in [
            app_name,
            f"открой {app_name}",
            f"запусти {app_name}",
            f"включи {app_name}",
        ]:

            launched = launch_app(app_name)

            if not launched:
                status, result, alternatives = launch_from_start_menu(app_name)
                launched = status == "launched"

            if launched:
                readable = {
                    "телеграм": "Telegram",
                    "telegram": "Telegram",
                    "стим": "Steam",
                    "steam": "Steam",
                    "дискорд": "Discord",
                    "discord": "Discord",
                    "вс код": "VS Code",
                    "visual studio code": "VS Code",
                    "vs code": "VS Code",
                    "калькулятор": "калькулятор"
                }.get(app_name, app_name)

                return f"Открываю {readable}."

            return f"Не смог открыть {app_name}."

    # =====================================================
    # ЗАКРЫТИЕ ПРИЛОЖЕНИЙ
    # =====================================================

    for app_name in [
        "яндекс браузер",
        "яндекс",
        "браузер",
        "телеграм",
        "telegram",
        "steam",
        "стим",
        "discord",
        "дискорд",
        "vs code",
        "вс код",
        "visual studio code",
        "chrome",
        "хром",
        "edge",
        "эдж",
        "firefox",
        "фаерфокс",
        "файрфокс",
        "блокнот",
        "notepad",
        "калькулятор",
        "calculator",
        "пейнт",
        "paint",
        "дота",
        "дота 2",
        "dota 2",
        "dota2"
    ]:

        if clean_cmd in [
            f"закрой {app_name}",
            f"выключи {app_name}",
        ]:

            if close_app(
                app_name
            ):

                readable = {

                    "яндекс браузер": "Яндекс Браузер",
                    "яндекс": "Яндекс Браузер",
                    "браузер": "браузер",
                    "телеграм": "Telegram",
                    "telegram": "Telegram",
                    "steam": "Steam",
                    "стим": "Steam",
                    "discord": "Discord",
                    "дискорд": "Discord",
                    "vs code": "VS Code",
                    "вс код": "VS Code",
                    "visual studio code": "VS Code",
                    "chrome": "Google Chrome",
                    "хром": "Google Chrome",
                    "edge": "Microsoft Edge",
                    "эдж": "Microsoft Edge",
                    "firefox": "Firefox",
                    "фаерфокс": "Firefox",
                    "файрфокс": "Firefox",
                    "блокнот": "Блокнот",
                    "notepad": "Блокнот",
                    "калькулятор": "Калькулятор",
                    "calculator": "Калькулятор",
                    "пейнт": "Paint",
                    "paint": "Paint",
                    "дота": "Dota 2",
                    "дота 2": "Dota 2",
                    "dota 2": "Dota 2",
                    "dota2": "Dota 2"

                }.get(
                    app_name,
                    app_name
                )

                return (
                    f"Закрываю {readable}."
                )

            readable = {

                "дота": "Dota 2",
                "дота 2": "Dota 2",
                "dota 2": "Dota 2",
                "dota2": "Dota 2"

            }.get(
                app_name,
                app_name
            )

            return (
                f"{readable} сейчас не запущена."
            )

    # =====================================================
    # WINDOWS
    # =====================================================

    if clean_cmd in [
        "заблокируй компьютер",
        "заблокируй виндовс",
    ]:

        if lock_windows():
            return "Блокирую компьютер."
        return "Не удалось заблокировать компьютер."

    # =====================================================
    # ВЫКЛЮЧЕНИЕ
    # =====================================================

    if clean_cmd in [
        "выключи компьютер",
        "выключи пк",
    ]:

        return (
            "__CONFIRM_SHUTDOWN__"
        )

    # =====================================================
    # ПЕРЕЗАГРУЗКА
    # =====================================================

    if clean_cmd in [
        "перезагрузи компьютер",
        "перезагрузи пк",
    ]:

        return (
            "__CONFIRM_RESTART__"
        )

    # =====================================================
    # GOOGLE / ПОИСК В ИНТЕРНЕТЕ / САЙТЫ / YOUTUBE
    # =====================================================

    for yt_prefix in (
        "найди на ютубе ",
        "найди в ютубе ",
        "поищи на ютубе ",
        "поищи в ютубе ",
        "найди на youtube ",
        "поищи на youtube ",
        "включи на ютубе ",
    ):
        if clean_cmd.startswith(yt_prefix):
            query = clean_cmd[len(yt_prefix):].strip()
            if query:
                if youtube_search(query):
                    return f"Ищу {query} на YouTube."
                return "Не удалось открыть YouTube в браузере."

    if clean_cmd.startswith("открой сайт "):
        site = clean_cmd[len("открой сайт "):].strip()
        target_url = resolve_website_url(site)
        if target_url:
            if open_url(target_url):
                return f"Открываю сайт {site}."
            return f"Не удалось открыть сайт {site}."
        if site:
            if google_search(site):
                return f"Ищу сайт {site}."
            return f"Не удалось открыть браузер для поиска {site}."

    for web_prefix in (
        "найди в интернете ",
        "поищи в интернете ",
        "найди в гугле ",
        "поищи в гугле ",
        "найди в google ",
        "поищи в google ",
        "загугли ",
        "погугли ",
    ):
        if clean_cmd.startswith(web_prefix):
            query = clean_cmd[len(web_prefix):].strip()
            if query:
                if google_search(query):
                    return f"Ищу {query}."
                return "Не удалось открыть браузер для поиска."

    if (
        text.startswith(
            "найди "
        )
        and not re.search(
            r"\bмой\b",
            text
        )
    ):

        query = text[
            len("найди "):
        ].strip()

        if query:

            if google_search(
                query
            ):

                return (
                    f"Ищу {query}."
                )

            return "Не удалось открыть браузер для поиска."

    if text.startswith(
        "поищи "
    ):

        query = text[
            len("поищи "):
        ].strip()

        if query:

            if google_search(
                query
            ):

                return (
                    f"Ищу {query}."
                )

            return "Не удалось открыть браузер для поиска."

    # =====================================================
    # YOUTUBE
    # =====================================================

    if clean_cmd in [
        "открой youtube",
        "открой ютуб",
        "запусти youtube",
        "запусти ютуб",
    ]:

        if open_youtube():
            return "Открываю YouTube."
        return "Не удалось открыть YouTube в браузере."

    # =====================================================
    # УНИВЕРСАЛЬНЫЙ ЗАПУСК ПРИЛОЖЕНИЙ И ИЗВЕСТНЫХ САЙТОВ
    # =====================================================


    launch_prefixes = [
        "\u043e\u0442\u043a\u0440\u043e\u0439 ",
        "\u0437\u0430\u043f\u0443\u0441\u0442\u0438 ",
        "\u0432\u043a\u043b\u044e\u0447\u0438 "
    ]

    for prefix in launch_prefixes:
        if clean_cmd.startswith(prefix):
            app_name = clean_cmd[len(prefix):].strip()

            for ending in [
                " \u043f\u043e\u0436\u0430\u043b\u0443\u0439\u0441\u0442\u0430",
                " \u0434\u043b\u044f \u043c\u0435\u043d\u044f",
                " \u043f\u0440\u0438\u043b\u043e\u0436\u0435\u043d\u0438\u0435"
            ]:
                if app_name.endswith(ending):
                    app_name = app_name[:-len(ending)].strip()

            if not app_name:
                return "\u041d\u0435 \u043f\u043e\u043d\u044f\u043b, \u043a\u0430\u043a\u043e\u0435 \u043f\u0440\u0438\u043b\u043e\u0436\u0435\u043d\u0438\u0435 \u043e\u0442\u043a\u0440\u044b\u0442\u044c."

            if launch_app(app_name):
                return f"Открываю {app_name}."

            site_url = resolve_website_url(app_name)
            if site_url and app_name in KNOWN_SITES:
                if open_url(site_url):
                    return f"Открываю {app_name}."
                return f"Не удалось открыть сайт {app_name}."

            status, result, alternatives = launch_from_start_menu(app_name)

            if status == "launched":
                return f"\u041e\u0442\u043a\u0440\u044b\u0432\u0430\u044e {result}."

            if status == "ambiguous":
                return (
                    "\u041d\u0430\u0448\u0451\u043b \u043d\u0435\u0441\u043a\u043e\u043b\u044c\u043a\u043e \u043f\u043e\u0434\u0445\u043e\u0434\u044f\u0449\u0438\u0445 \u043f\u0440\u0438\u043b\u043e\u0436\u0435\u043d\u0438\u0439: "
                    + ", ".join(alternatives)
                    + ". \u0423\u0442\u043e\u0447\u043d\u0438 \u043d\u0430\u0437\u0432\u0430\u043d\u0438\u0435."
                )

            if status == "error":
                return f"\u041d\u0435 \u043f\u043e\u043b\u0443\u0447\u0438\u043b\u043e\u0441\u044c \u0437\u0430\u043f\u0443\u0441\u0442\u0438\u0442\u044c {app_name}."

            # Не нашли такое приложение — передаём фразу ИИ («включи свет», «открой секрет»).
            return None

    return None