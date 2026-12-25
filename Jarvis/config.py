from pathlib import Path
import functools
import json
import math
import os
import sys
import re
import tempfile
import threading
import time
from urllib.parse import urlparse

for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            try:
                _stream.reconfigure(errors="replace")
            except Exception:
                pass


APP_NAME = "Jarvis"
FROZEN = bool(getattr(sys, "frozen", False))

if FROZEN:
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent


def default_config_dir(frozen, base_dir, appdata=None):
    """Установленная версия хранит данные в %APPDATA%\\Jarvis, а не рядом с EXE.

    Так обновление и переустановка не трогают ключи, историю и память,
    а каталог программы остаётся чистым.
    """
    if frozen:
        root = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return root / APP_NAME / "config"
    return base_dir / "config"


CONFIG_DIR = default_config_dir(FROZEN, BASE_DIR, os.environ.get("APPDATA"))
LOG_FILE = CONFIG_DIR.parent / "jarvis.log" if FROZEN else None


def setup_logging():
    """В собранном приложении нет консоли: пишем вывод и ошибки в jarvis.log."""
    if LOG_FILE is None:
        return None
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 1_000_000:
            try:
                LOG_FILE.replace(LOG_FILE.with_name("jarvis.old.log"))
            except OSError:
                pass
        stream = open(LOG_FILE, "a", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        return None
    sys.stdout = sys.stderr = stream
    return LOG_FILE


setup_logging()

SETTINGS_FILE = CONFIG_DIR / "settings.json"
TASKS_FILE = CONFIG_DIR / "tasks.json"


# Общая блокировка JSON-файлов (настройки, задачи, память): запись из нескольких потоков
# (голосовой цикл, GUI, таймеры) не должна перемешиваться. RLock — read-modify-write
# вложенных вызовов не блокирует сам себя.
FILE_LOCK = threading.RLock()


def locked(func):
    """Выполняет функцию под общей блокировкой FILE_LOCK."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        with FILE_LOCK:
            return func(*args, **kwargs)
    return wrapper


def atomic_write_json(path, data, indent=4):
    """Пишет JSON во временный файл в той же папке и атомарно подменяет им целевой.

    Обрыв записи (сбой питания, закрытие процесса) не оставляет наполовину
    записанный файл: остаётся либо старая, либо новая версия целиком.
    """
    path = Path(path)
    with FILE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(data, file, ensure_ascii=False, indent=indent)
                file.flush()
                os.fsync(file.fileno())
            # Windows не позволяет заменить файл, пока его читает другой поток
            # (WinError 5). Повторяем подстановку, вместо того чтобы терять запись;
            # на остальных ОС замена сразу успешна. В проде читатели держат тот же
            # FILE_LOCK, поэтому здесь это только защита от внешних держателей файла.
            for attempt in range(50):
                try:
                    os.replace(tmp_name, path)
                    break
                except PermissionError:
                    if attempt == 49:
                        raise
                    time.sleep(min(0.05, 0.01 * (attempt + 1)))
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


def backup_broken_file(path):
    """Битый JSON не стираем, а сохраняем рядом как <имя>.bak."""
    path = Path(path)
    backup = path.with_name(path.name + ".bak")
    with FILE_LOCK:
        try:
            os.replace(path, backup)
        except OSError:
            return None
    print(f"⚠️ Файл {path.name} повреждён, копия сохранена: {backup}")
    return backup


DEFAULT_ACTIVE_TIMEOUT = 15
MIN_ACTIVE_TIMEOUT = 10
MAX_ACTIVE_TIMEOUT = 15
# Отдельное ожидание первой речи после слова активации. Оно не должно
# сокращаться до общего таймаута фонового опроса микрофона.
DEFAULT_WAKE_REPLY_TIMEOUT = 15
MIN_WAKE_REPLY_TIMEOUT = 5
MAX_WAKE_REPLY_TIMEOUT = 300
DEFAULT_SPEECH_PAUSE_THRESHOLD = 1.0
MIN_SPEECH_PAUSE_THRESHOLD = 0.2
MAX_SPEECH_PAUSE_THRESHOLD = 3.0


DEFAULT_SETTINGS = {
    "assistant_name": "Пятница",
    "language": "ru-RU",
    "microphone_index": None,
    "phrase_time_limit": 15,
    "listen_timeout": 30,
    # Сколько секунд после активации/последней команды ждать следующего запроса.
    # По истечении — спящий режим и ожидание слова активации снова.
    "active_timeout": DEFAULT_ACTIVE_TIMEOUT,
    # Сколько ждать первую команду после «Пятница» или клика по сфере.
    "wake_reply_timeout": DEFAULT_WAKE_REPLY_TIMEOUT,
    # Тихая пауза, после которой фраза считается завершённой. Это не общий
    # таймаут диалога: распознавание запускается сразу после этой паузы.
    "speech_pause_threshold": DEFAULT_SPEECH_PAUSE_THRESHOLD,
    "speech_rate": 210,
    "voice_profile": "jarvis",
    "offline_tts": False,
    "alarm_sound": True,
    "alarm_sound_profile": "gentle",
    "wake_word": "Пятница",
    "startup_sound": True,
    "command_sound": True,
    "error_sound": True,
    "shutdown_sound": True,
    "standby_sound": True,  # сигнал при возврате в режим ожидания
    "unrecognized_sound": True,  # сигнал, когда речь не распознана
    "voice_responses": True,
    # Ждать слово активации в фоне — основной способ пробуждения, по умолчанию включён.
    # Фоновый режим слушает только слово активации и ничего не выполняет без него;
    # можно выключить в настройках, тогда останется только клик по сфере.
    "wake_word_listening": True,
    "ai_enabled": True,
    "ai_provider": "auto",
    "gemini_enabled": True,
    "gemini_api_key": "",
    "gemini_model": "gemini-3.5-flash-lite",
    "openrouter_api_key": "",
    "openrouter_model": "meta-llama/llama-3.3-70b-instruct",
    "ollama_url": "http://localhost:11434/v1",
    "ollama_model": "qwen3:8b"
}


def _as_finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except (OverflowError, ValueError):
        return None
    return value if math.isfinite(value) else None


def normalize_active_timeout(value):
    """Возвращает безопасный таймаут диалога в диапазоне 10–15 секунд.

    Старые настройки могли содержать 1 секунду или нечисловое значение. Такие
    конфиги не должны приводить к мгновенному завершению ожидания команды.
    """
    value = _as_finite_number(value)
    if value is None or value <= 0:
        return DEFAULT_ACTIVE_TIMEOUT
    value = max(MIN_ACTIVE_TIMEOUT, min(MAX_ACTIVE_TIMEOUT, value))
    return int(value) if float(value).is_integer() else value


def normalize_wake_reply_timeout(value):
    """Возвращает время ожидания первой речи после активации.

    Минимум 5 секунд не позволяет старому или повреждённому конфигу
    вернуть мгновенный ответ «не расслышала».
    """
    value = _as_finite_number(value)
    if value is None or value <= 0:
        return DEFAULT_WAKE_REPLY_TIMEOUT
    value = max(MIN_WAKE_REPLY_TIMEOUT, min(MAX_WAKE_REPLY_TIMEOUT, value))
    return int(value) if float(value).is_integer() else value


def normalize_speech_pause_threshold(value):
    """Нормализует паузу VAD, не смешивая её с общим таймаутом прослушивания."""
    value = _as_finite_number(value)
    if value is None or value <= 0:
        return DEFAULT_SPEECH_PAUSE_THRESHOLD
    value = max(MIN_SPEECH_PAUSE_THRESHOLD, min(MAX_SPEECH_PAUSE_THRESHOLD, value))
    return int(value) if float(value).is_integer() else value


def _normalize_loaded_durations(settings):
    """Защищает старые/ручные конфиги от отрицательных и бесконечных значений."""
    settings["active_timeout"] = normalize_active_timeout(settings["active_timeout"])
    settings["wake_reply_timeout"] = normalize_wake_reply_timeout(
        settings["wake_reply_timeout"]
    )
    settings["speech_pause_threshold"] = normalize_speech_pause_threshold(
        settings["speech_pause_threshold"]
    )
    for key in ("listen_timeout", "phrase_time_limit"):
        value = _as_finite_number(settings[key])
        if value is None or not 0 < value <= 300:
            settings[key] = DEFAULT_SETTINGS[key]


@locked
def ensure_config():
    CONFIG_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    if not SETTINGS_FILE.exists():
        atomic_write_json(SETTINGS_FILE, DEFAULT_SETTINGS)


def _same_kind(value, default):
    """Тип значения подходит под тип по умолчанию (int и float взаимозаменяемы)."""
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, (int, float)):
        return _as_finite_number(value) is not None
    return isinstance(value, type(default))


def _backup_broken_settings():
    """Битый файл настроек не стираем, а сохраняем рядом как settings.json.bak."""
    backup = SETTINGS_FILE.with_name(SETTINGS_FILE.name + ".bak")
    try:
        os.replace(SETTINGS_FILE, backup)
    except OSError:
        pass
    else:
        print(f"⚠️ Файл настроек повреждён, копия сохранена: {backup}")


@locked
def load_settings():
    ensure_config()

    try:
        with open(
            SETTINGS_FILE,
            "r",
            encoding="utf-8-sig"
        ) as file:
            settings = json.load(file)

    except ValueError:
        # JSONDecodeError и UnicodeDecodeError — подклассы ValueError.
        _backup_broken_settings()
        ensure_config()
        return DEFAULT_SETTINGS.copy()

    except OSError:
        return DEFAULT_SETTINGS.copy()

    result = DEFAULT_SETTINGS.copy()
    if not isinstance(settings, dict):
        _backup_broken_settings()
        ensure_config()
        return result
    result.update(settings)
    for key, default in DEFAULT_SETTINGS.items():
        if default is None:
            # Единственный такой ключ — microphone_index: None (системный) или int.
            value = result[key]
            if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
                result[key] = default
        elif not _same_kind(result[key], default):
            result[key] = default

    _normalize_loaded_durations(result)
    return result


def save_settings(settings):
    atomic_write_json(SETTINGS_FILE, settings)


# ---------------------------------------------------------
# Настройки, которые разрешено менять из окна интерфейса (JS).
# Всё остальное из запроса отбрасывается.
# ---------------------------------------------------------

AI_PROVIDERS = ("auto", "gemini", "openrouter", "ollama")
VOICE_PROFILES = ("jarvis", "kseniya", "xenia", "aidar", "eugene", "pavel", "default")
ALARM_SOUND_PROFILES = ("gentle", "chime", "dawn")
_MAX_TEXT = 512


def _clean_text(value, max_len=_MAX_TEXT, allow_empty=True):
    if not isinstance(value, str):
        raise ValueError("ожидается строка")
    value = value.strip()
    if len(value) > max_len:
        raise ValueError("слишком длинное значение")
    if any(ord(ch) < 32 for ch in value):
        raise ValueError("недопустимые символы")
    if not value and not allow_empty:
        raise ValueError("значение не может быть пустым")
    return value


def _clean_int(value, low, high):
    if isinstance(value, bool):
        raise ValueError("ожидается число")
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError("ожидается целое число")
        value = int(value)
    elif isinstance(value, str):
        try:
            value = int(value.strip())
        except ValueError:
            raise ValueError("ожидается целое число") from None
    elif not isinstance(value, int):
        raise ValueError("ожидается число")
    if not low <= value <= high:
        raise ValueError(f"допустимо от {low} до {high}")
    return value


def _clean_number(value, low, high, integer=False):
    """Проверяет конечное число, в том числе пришедшее из HTML range/input."""
    if isinstance(value, bool):
        raise ValueError("ожидается число")
    try:
        if isinstance(value, str):
            value = float(value.strip())
        elif isinstance(value, (int, float)):
            value = float(value)
        else:
            raise ValueError("ожидается число")
    except (TypeError, ValueError, OverflowError):
        raise ValueError("ожидается число") from None
    if not math.isfinite(value) or (integer and not value.is_integer()):
        raise ValueError("ожидается целое число" if integer else "ожидается конечное число")
    if not low <= value <= high:
        raise ValueError(f"допустимо от {low} до {high}")
    return int(value) if integer or value.is_integer() else value


def _clean_choice(value, choices):
    value = _clean_text(value, 32, allow_empty=False).lower()
    if value not in choices:
        raise ValueError("недопустимый вариант")
    return value


def _clean_bool(value):
    if not isinstance(value, bool):
        raise ValueError("ожидается true/false")
    return value


def _clean_url(value):
    value = _clean_text(value, 200, allow_empty=False)
    parsed = urlparse(value)
    try:
        parsed.port
    except ValueError:
        raise ValueError("некорректный порт") from None
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("нужен адрес вида http://localhost:11434/v1")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("учётные данные в адресе не допускаются")
    if parsed.query or parsed.fragment:
        raise ValueError("параметры и фрагменты в адресе не допускаются")
    return value


def _clean_microphone(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return _clean_int(value, 0, 1000)


SETTINGS_VALIDATORS = {
    "ai_provider": lambda v: _clean_choice(v, AI_PROVIDERS),
    "gemini_api_key": _clean_text,
    "gemini_model": lambda v: _clean_text(v, 200),
    "openrouter_api_key": _clean_text,
    "openrouter_model": lambda v: _clean_text(v, 200),
    "ollama_url": _clean_url,
    "ollama_model": lambda v: _clean_text(v, 200),
    "microphone_index": _clean_microphone,
    "speech_rate": lambda v: _clean_int(v, 50, 400),
    "active_timeout": lambda v: _clean_number(v, MIN_ACTIVE_TIMEOUT, MAX_ACTIVE_TIMEOUT),
    "wake_reply_timeout": lambda v: _clean_number(
        v, MIN_WAKE_REPLY_TIMEOUT, MAX_WAKE_REPLY_TIMEOUT
    ),
    "listen_timeout": lambda v: _clean_number(v, 1, 300),
    "phrase_time_limit": lambda v: _clean_number(v, 1, 300),
    "speech_pause_threshold": lambda v: _clean_number(
        v, MIN_SPEECH_PAUSE_THRESHOLD, MAX_SPEECH_PAUSE_THRESHOLD
    ),
    "voice_profile": lambda v: _clean_choice(v, VOICE_PROFILES),
    "offline_tts": _clean_bool,
    "alarm_sound": _clean_bool,
    "alarm_sound_profile": lambda v: _clean_choice(v, ALARM_SOUND_PROFILES),
    "voice_responses": _clean_bool,
    "wake_word_listening": _clean_bool,
    "wake_word": lambda v: _clean_text(v, 50, allow_empty=False),
}


def sanitize_settings_update(data):
    """Проверяет настройки, присланные из JS.

    Возвращает (чистые_значения, ошибки). Ключи вне белого списка SETTINGS_VALIDATORS
    молча отбрасываются, значения неверного типа попадают в ошибки: при любой
    ошибке вызывающий код ничего не сохраняет.
    """
    clean, errors = {}, {}
    if not isinstance(data, dict):
        return clean, {"_": "Неверный формат данных."}
    for key, validator in SETTINGS_VALIDATORS.items():
        if key not in data:
            continue
        try:
            clean[key] = validator(data[key])
        except ValueError as exc:
            errors[key] = str(exc)
    return clean, errors


@locked
def load_tasks():
    CONFIG_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    if not TASKS_FILE.exists():
        save_tasks([])
        return []

    try:
        with open(
            TASKS_FILE,
            "r",
            encoding="utf-8-sig"
        ) as file:
            tasks = json.load(file)

    except ValueError:
        # Следующее сохранение иначе затёрло бы повреждённый файл.
        # Копию делаем после закрытия файла: в Windows открытый файл не переименовать.
        backup_broken_file(TASKS_FILE)
        return []

    except OSError:
        return []

    if not isinstance(tasks, list):
        # Файл уже закрыт — иначе в Windows os.replace падает с PermissionError.
        backup_broken_file(TASKS_FILE)
        return []
    return [t for t in tasks if isinstance(t, dict) and isinstance(t.get("text"), str)]


def save_tasks(tasks):
    atomic_write_json(TASKS_FILE, tasks)


def wake_word():
    return load_settings()["wake_word"].strip() or "Пятница"


YES_WORDS = {"да", "ага", "конечно", "подтверждаю", "подтверждаю да", "выполняй", "yes"}


def is_yes(text):
    """Подтверждение вслух или текстом; знаки препинания не мешают («Да.», «да!»)."""
    return re.sub(r"[^\w\s]", "", str(text or "").lower()).strip() in YES_WORDS


def plural(n, one, few, many):
    """Склонение по числу: plural(1, 'час', 'часа', 'часов') -> 'час'."""
    n = abs(int(n))
    if 11 <= n % 100 <= 14:
        return many
    if n % 10 == 1:
        return one
    if 2 <= n % 10 <= 4:
        return few
    return many


def wake_command(text):
    """None — обращения нет, пустая строка — произнесено только имя."""
    text = str(text or "")
    word = wake_word()
    match = re.match(rf"^\s*{re.escape(word)}(?!\w)[\s,.:;!?—-]*", text, re.I)
    return text[match.end():].strip() if match else None
