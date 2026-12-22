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
# Обращения к локальному серверу не должны идти через системный прокси Windows.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
os.environ["NO_PROXY"] = ",".join(filter(None, [os.environ.get("NO_PROXY", ""),
                                                "localhost,127.0.0.1,::1"]))
os.environ["no_proxy"] = os.environ["NO_PROXY"]


def _root_url(openai_url: str) -> str:
    """http://localhost:11434/v1 -> http://localhost:11434"""
    parsed = urlparse(openai_url or "http://localhost:11434/v1")
    return f"{parsed.scheme or 'http'}://{parsed.netloc or 'localhost:11434'}"


def _probe_root(openai_url: str) -> str:
    """Адрес для проверки: localhost заменяем на 127.0.0.1, чтобы не ждать IPv6 (::1)."""
    root = _root_url(openai_url)
    return root.replace("//localhost", "//127.0.0.1", 1) if is_local(openai_url) else root


def is_local(openai_url: str) -> bool:
    return (urlparse(openai_url or "").hostname or "localhost").lower() in LOCAL_HOSTS


def _get_json(url: str, timeout: float = 2.0):
    try:
        with _OPENER.open(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None


def is_running(openai_url: str) -> bool:
    return _get_json(_probe_root(openai_url) + "/api/version") is not None


def installed_models(openai_url: str) -> list:
    data = _get_json(_probe_root(openai_url) + "/api/tags", timeout=5.0) or {}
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
    if sys.platform == "win32":  # путь установки из реестра (если выбрали другой диск)
        try:
            import winreg
            for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                for sub in (r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{44E83376-CE68-45EB-8FC1-393500EB558C}_is1",
                            r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Ollama"):
                    try:
                        with winreg.OpenKey(root, sub) as key:
                            loc = winreg.QueryValueEx(key, "InstallLocation")[0]
                    except OSError:
                        continue
                    exe = Path(str(loc).strip('"')) / "ollama.exe"
                    if exe.is_file():
                        return str(exe)
        except Exception:
            pass
    return None


def _child_env(openai_url: str) -> dict:
    """Окружение для ollama.exe без следов PyInstaller.

    В собранном Jarvis.exe PATH начинается с папки _internal, где лежат свои DLL
    (vcruntime, zlib, ssl). Ollama подхватывала их и падала сразу после запуска.
    """
    env = dict(os.environ)
    bundle = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and bundle:
        bundle_norm = os.path.normcase(os.path.abspath(bundle))
        parts = [p for p in env.get("PATH", "").split(os.pathsep)
                 if p and not os.path.normcase(os.path.abspath(p)).startswith(bundle_norm)]
        env["PATH"] = os.pathsep.join(parts)
    for key in list(env):
        if key.startswith(("_PYI", "_MEIPASS", "PYTHON")) or key in ("TCL_LIBRARY", "TK_LIBRARY"):
            env.pop(key, None)
    host = urlparse(openai_url or "").netloc
    if host and "OLLAMA_HOST" not in env and host not in ("localhost:11434", "127.0.0.1:11434"):
        env["OLLAMA_HOST"] = host  # нестандартный порт из настроек
    return env


def _log_path():
    base = os.environ.get("APPDATA") or str(Path.home())
    folder = Path(base) / "Jarvis"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return folder / "ollama-serve.log"


def ensure_running(openai_url: str, wait: float = 45.0) -> bool:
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
        log_file = None
        log_path = _log_path()
        try:
            log_file = open(log_path, "ab") if log_path else None
        except OSError:
            log_file = None
        out = log_file or subprocess.DEVNULL
        kwargs = {"stdin": subprocess.DEVNULL, "stdout": out, "stderr": subprocess.STDOUT,
                  "env": _child_env(openai_url), "cwd": str(Path(exe).parent)}
        if sys.platform == "win32":
            # Только CREATE_NO_WINDOW: со скрытой консолью дочерние процессы Ollama
            # (runner) не открывают окна. DETACHED_PROCESS давал мигающие окна и сбои.
            kwargs["creationflags"] = (subprocess.CREATE_NO_WINDOW
                                       | subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            kwargs["start_new_session"] = True
        try:
            proc = subprocess.Popen([exe, "serve"], **kwargs)
        except OSError as exc:
            print(f"⚠️ Не удалось запустить Ollama: {exc}")
            return False
        finally:
            if log_file:
                log_file.close()

        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if is_running(openai_url):
                print("✅ Ollama запущена.")
                return True
            code = proc.poll() if hasattr(proc, "poll") else None
            if isinstance(code, int):
                # `ollama serve` завершился: порт занят (Ollama уже запускается из трея) или сбой.
                time.sleep(1.5)
                if is_running(openai_url):
                    print("✅ Ollama запущена.")
                    return True
                print(f"⚠️ ollama serve завершился с кодом {code}. Подробности: {log_path}")
                return False
            time.sleep(0.5)
        print(f"⚠️ Ollama не ответила после запуска. Подробности: {log_path}")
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
