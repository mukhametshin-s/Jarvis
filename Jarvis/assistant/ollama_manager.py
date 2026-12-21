"""Автозапуск локального сервера Ollama и вспомогательные функции для моделей Qwen3."""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
_start_lock = threading.Lock()
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def _root_url(openai_url: str) -> str:
    """http://localhost:11434/v1 -> http://localhost:11434"""
    parsed = urlparse(openai_url or "http://localhost:11434/v1")
    return f"{parsed.scheme or 'http'}://{parsed.netloc or 'localhost:11434'}"


def is_local(openai_url: str) -> bool:
    return (urlparse(openai_url or "").hostname or "localhost").lower() in LOCAL_HOSTS


def _get_json(url: str, timeout: float = 2.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None


def is_running(openai_url: str) -> bool:
    return _get_json(_root_url(openai_url) + "/api/version") is not None


def installed_models(openai_url: str) -> list:
    data = _get_json(_root_url(openai_url) + "/api/tags", timeout=5.0) or {}
    return [m.get("name", "") for m in data.get("models", []) if isinstance(m, dict)]


def has_model(openai_url: str, model: str) -> bool:
    names = installed_models(openai_url)
    wanted = model if ":" in model else model + ":latest"
    return wanted in names


def find_executable():
    """Ищет ollama.exe в PATH и в стандартных местах установки Windows."""
    found = shutil.which("ollama")
    if found:
        return found
    candidates = []
    for var, sub in (("LOCALAPPDATA", r"Programs\Ollama"),
                     ("ProgramFiles", "Ollama"),
                     ("ProgramFiles(x86)", "Ollama")):
        base = os.environ.get(var)
        if base:
            candidates.append(Path(base) / sub / "ollama.exe")
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def ensure_running(openai_url: str, wait: float = 25.0) -> bool:
    """Гарантирует, что локальный сервер Ollama отвечает. Возвращает True при успехе.

    Для удалённых адресов ничего не запускается: только проверка доступности.
    """
    if is_running(openai_url):
        return True
    if not is_local(openai_url):
        return False

    with _start_lock:
        if is_running(openai_url):
            return True
        exe = find_executable()
        if not exe:
            print("⚠️ Ollama не найдена. Установите её с https://ollama.com/download")
            return False
        print(f"▶ Запускаю Ollama: {exe}")
        kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                  "stderr": subprocess.DEVNULL}
        if sys.platform == "win32":
            kwargs["creationflags"] = (subprocess.CREATE_NO_WINDOW
                                       | subprocess.DETACHED_PROCESS
                                       | subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            kwargs["start_new_session"] = True
        try:
            subprocess.Popen([exe, "serve"], **kwargs)
        except OSError as exc:
            print(f"⚠️ Не удалось запустить Ollama: {exc}")
            return False

        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if is_running(openai_url):
                print("✅ Ollama запущена.")
                return True
            time.sleep(0.5)
        print("⚠️ Ollama не ответила после запуска.")
        return False


def warm_up_async(settings: dict) -> None:
    """Фоновый запуск Ollama при старте Jarvis, чтобы первый ответ был быстрее."""
    if not settings.get("ai_enabled", True):
        return
    if str(settings.get("ai_provider", "auto")).lower() not in ("auto", "ollama"):
        return
    url = settings.get("ollama_url", "http://localhost:11434/v1")

    def worker():
        try:
            if ensure_running(url):
                model = settings.get("ollama_model", "")
                if model and not has_model(url, model):
                    print(f"⚠️ Модель {model} не установлена. Выполните: ollama pull {model}")
        except Exception as exc:
            print(f"⚠️ Автозапуск Ollama: {exc}")

    threading.Thread(target=worker, daemon=True).start()


def is_qwen3(model: str) -> bool:
    return (model or "").lower().startswith("qwen3")


def strip_thinking(text: str) -> str:
    """Убирает блок рассуждений <think>…</think>, который выдаёт Qwen3."""
    if not text:
        return text
    text = _THINK_RE.sub("", text)
    if "</think>" in text:  # открывающий тег мог быть обрезан
        text = text.split("</think>", 1)[1]
    return text.strip()
