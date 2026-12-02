from pathlib import Path
import json
import sys

for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            try:
                _stream.reconfigure(errors="replace")
            except Exception:
                pass


if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent


CONFIG_DIR = BASE_DIR / "config"

SETTINGS_FILE = CONFIG_DIR / "settings.json"
TASKS_FILE = CONFIG_DIR / "tasks.json"


DEFAULT_SETTINGS = {
    "assistant_name": "Пятница",
    "language": "ru-RU",
    "microphone_index": 1,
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
    "ollama_model": "qwen2.5:3b"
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
        result.update(settings)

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
            return json.load(file)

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


SETTINGS = load_settings()
