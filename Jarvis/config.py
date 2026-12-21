from pathlib import Path
import json
import os
import sys
import re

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
            LOG_FILE.replace(LOG_FILE.with_name("jarvis.old.log"))
        stream = open(LOG_FILE, "a", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        return None
    sys.stdout = sys.stderr = stream
    return LOG_FILE


setup_logging()

SETTINGS_FILE = CONFIG_DIR / "settings.json"
TASKS_FILE = CONFIG_DIR / "tasks.json"


DEFAULT_SETTINGS = {
    "assistant_name": "Пятница",
    "language": "ru-RU",
    "microphone_index": None,
    "phrase_time_limit": 10,
    "listen_timeout": 15,
    "active_timeout": 15,
    "speech_rate": 210,
    "voice_profile": "jarvis",
    "wake_word": "Пятница",
    "startup_sound": True,
    "command_sound": True,
    "error_sound": True,
    "shutdown_sound": True,
    "voice_responses": True,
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


def ensure_config():
    CONFIG_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    if not SETTINGS_FILE.exists():
        with open(
            SETTINGS_FILE,
            "w",
            encoding="utf-8"
        ) as file:
            json.dump(
                DEFAULT_SETTINGS,
                file,
                ensure_ascii=False,
                indent=4
            )


def load_settings():
    ensure_config()

    try:
        with open(
            SETTINGS_FILE,
            "r",
            encoding="utf-8"
        ) as file:
            settings = json.load(file)

        result = DEFAULT_SETTINGS.copy()
        if not isinstance(settings, dict):
            return result
        result.update(settings)
        # Прежняя модель по умолчанию заменена на qwen3:8b.
        if result.get("ollama_model") == "qwen2.5:3b":
            result["ollama_model"] = DEFAULT_SETTINGS["ollama_model"]
        for key, default in DEFAULT_SETTINGS.items():
            if default is not None and type(result[key]) is not type(default):
                result[key] = default

        return result

    except (
        json.JSONDecodeError,
        OSError
    ):
        return DEFAULT_SETTINGS.copy()


def save_settings(settings):
    CONFIG_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    with open(
        SETTINGS_FILE,
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(
            settings,
            file,
            ensure_ascii=False,
            indent=4
        )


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
            encoding="utf-8"
        ) as file:
            tasks = json.load(file)
            if not isinstance(tasks, list):
                return []
            return [t for t in tasks if isinstance(t, dict) and isinstance(t.get("text"), str)]

    except (
        json.JSONDecodeError,
        OSError
    ):
        return []


def save_tasks(tasks):
    CONFIG_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    with open(
        TASKS_FILE,
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(
            tasks,
            file,
            ensure_ascii=False,
            indent=4
        )


def wake_word():
    return load_settings()["wake_word"].strip() or "Пятница"


YES_WORDS = {"да", "ага", "конечно", "подтверждаю", "выполняй", "yes"}


def is_yes(text):
    """Подтверждение вслух или текстом; знаки препинания не мешают («Да.», «да!»)."""
    return re.sub(r"[^\w\s]", "", str(text or "").lower()).strip() in YES_WORDS


def wake_command(text):
    """None — обращения нет, пустая строка — произнесено только имя."""
    word = wake_word()
    match = re.match(rf"^\s*{re.escape(word)}(?!\w)[\s,.:;!?—-]*", text, re.I)
    return text[match.end():].strip() if match else None


SETTINGS = load_settings()
