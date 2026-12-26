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
_NO_PROXY_HOSTS = "localhost,127.0.0.1,::1"
LOG_MAX_BYTES = 1_000_000


def _with_no_proxy(env: dict) -> dict:
    """Добавляет localhost в NO_PROXY только в переданную копию окружения (os.environ не трогаем)."""
    current = env.get("NO_PROXY") or env.get("no_proxy") or ""
    env["NO_PROXY"] = env["no_proxy"] = ",".join(filter(None, [current, _NO_PROXY_HOSTS]))
    return env


def local_http_client(openai_url: str):
    """HTTP-клиент openai без системных прокси для локального сервера Ollama (иначе None).

    Заменяет прежнюю глобальную правку NO_PROXY: удалённые адреса и остальные
    библиотеки продолжают работать через системный прокси.
    """
    if not is_local(openai_url):
        return None
    # DefaultHttpxClient из openai не привязан к конкретному пакету (httpx / httpx2).
    from openai import DefaultHttpxClient
    return DefaultHttpxClient(trust_env=False)


def _root_url(openai_url: str) -> str:
    """http://localhost:11434/v1 -> http://localhost:11434"""
    parsed = urlparse(openai_url or "http://localhost:11434/v1")
    return f"{parsed.scheme or 'http'}://{parsed.netloc or 'localhost:11434'}"


def _probe_root(openai_url: str) -> str:
    """Адрес для проверки: localhost/0.0.0.0/::1 заменяем на 127.0.0.1.

    Так не приходится ждать IPv6 (::1), а к 0.0.0.0 на Windows подключиться нельзя.
    """
    if not is_local(openai_url):
        return _root_url(openai_url)
    parsed = urlparse(openai_url or "http://localhost:11434/v1")
    try:
        port = parsed.port or 11434
    except ValueError:
        port = 11434
    return f"{parsed.scheme or 'http'}://127.0.0.1:{port}"


def is_local(openai_url: str) -> bool:
    return (urlparse(openai_url or "").hostname or "localhost").lower() in LOCAL_HOSTS


def _get_json(url: str, timeout: float = 2.0):
    try:
        with _OPENER.open(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None


def is_running(openai_url: str) -> bool:
    return _get_json(_probe_root(openai_url) + "/api/version", timeout=0.7) is not None


_MODELS_CACHE = {}
_MODELS_LOCK = threading.Lock()
# Список моделей меняется редко: без кэша каждый запрос ждал лишний HTTP-обмен с сервером.
MODELS_CACHE_TTL = 20.0


def installed_models(openai_url: str, max_age: float = MODELS_CACHE_TTL) -> list:
    """Модели, установленные на сервере. Список кэшируется на несколько секунд."""
    root = _probe_root(openai_url)
    now = time.monotonic()
    if max_age > 0:
        with _MODELS_LOCK:
            cached = _MODELS_CACHE.get(root)
            if cached and now - cached[0] < max_age:
                return list(cached[1])
    data = _get_json(root + "/api/tags", timeout=5.0)
    names = []
    if isinstance(data, dict):
        models = data.get("models", [])
        if isinstance(models, list):
            names = [m.get("name", "") for m in models if isinstance(m, dict)]
    with _MODELS_LOCK:
        _MODELS_CACHE[root] = (now, list(names))
    return names


def invalidate_models_cache() -> None:
    """Забыть кэш моделей (после загрузки новой модели в настройках)."""
    with _MODELS_LOCK:
        _MODELS_CACHE.clear()


def has_model(openai_url: str, model: str, max_age: float = MODELS_CACHE_TTL) -> bool:
    model = (model or "").strip()
    if not model:
        return False
    names = installed_models(openai_url, max_age=max_age)
    wanted = model if ":" in model else model + ":latest"
    return wanted in names


# Модели, которые умеют вызывать инструменты и хорошо говорят по-русски, — в порядке предпочтения.
_PREFERRED_FAMILIES = ("qwen3", "qwen2.5", "llama3.1", "llama3.2", "llama3.3", "mistral", "gemma3", "gemma2", "llama3")
_NOT_CHAT_RE = re.compile(r"embed|bge-|minilm|rerank|whisper|ocr", re.IGNORECASE)


# Эти модели рассуждают всегда: если рассуждения «отключить», они попадают прямо в текст ответа.
_THINKING_ONLY_RE = re.compile(r"(?:^|/)qwen3:4b(?:$|-q)|thinking|gpt-oss", re.IGNORECASE)
THINKING_MAX_TOKENS = 4096

_NO_TOOLS_NOTE = (
    "\nСейчас у тебя НЕТ доступа к интернету, погоде, файлам и управлению компьютером. "
    "Если для ответа нужны свежие данные или действие на компьютере, честно скажи, что не можешь, и ничего не выдумывай."
)


def is_thinking_only(model: str) -> bool:
    return bool(_THINKING_ONLY_RE.search(model or ""))


def _without_tools(request: dict) -> None:
    """Убирает инструменты и предупреждает об этом модель: иначе она выдумывает погоду и новости."""
    request.pop("tools", None)
    request.pop("tool_choice", None)
    messages = list(request.get("messages") or [])
    if messages and isinstance(messages[0], dict) and messages[0].get("role") == "system":
        messages[0] = {**messages[0], "content": messages[0]["content"] + _NO_TOOLS_NOTE}
        request["messages"] = messages


def pick_model(openai_url: str, wanted: str, max_age: float = MODELS_CACHE_TTL):
    """Модель, которой можно ответить: выбранная в настройках или, если её нет, лучшая из установленных.

    None — на сервере нет ни одной подходящей модели.
    """
    wanted = (wanted or "").strip()
    if wanted and has_model(openai_url, wanted, max_age=max_age):
        return wanted
    models = [name for name in installed_models(openai_url, max_age=max_age)
              if name and not _NOT_CHAT_RE.search(name)]
    models.sort(key=is_thinking_only)  # «думающие» — в последнюю очередь: голосом их слишком долго ждать
    families = [wanted.split(":")[0].lower()] if wanted else []
    for family in (*families, *_PREFERRED_FAMILIES):
        for name in models:
            if is_thinking_only(name) and len(models) > 1:
                continue
            if name.lower().split("/")[-1].split(":")[0] == family.split("/")[-1]:
                return name
    return models[0] if models else None


_planner_models = {}
_planner_lock = threading.Lock()


def pick_planner_model(openai_url, wanted):
    """Кеширует список моделей; Qwen3 предпочтительнее, быстрые варианты не блокируют GUI."""
    key = (openai_url, wanted)
    now = time.monotonic()
    with _planner_lock:
        cached = _planner_models.get(key)
        if cached and now - cached[0] < 120:
            return cached[1]
    names = installed_models(openai_url)
    result = None
    if wanted in names or (wanted and ':' not in wanted and wanted + ':latest' in names):
        result = wanted
    if not result:
        qwen = [name for name in names if name.lower().startswith(('qwen3', 'qwen2.5'))]
        if qwen:
            result = sorted(qwen, key=lambda name: (':8b' not in name, ':4b' not in name, name))[0]
    with _planner_lock:
        _planner_models[key] = (now, result)
    return result


def _post_json(path, payload, timeout=8):
    request = urllib.request.Request(path, data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                                     headers={'Content-Type': 'application/json'}, method='POST')
    with _OPENER.open(request, timeout=timeout) as response:
        return json.loads(response.read().decode('utf-8', 'replace'))


def request_json(openai_url, model, messages, timeout=8.0, max_tokens=192):
    """Нативный Ollama JSON mode и /no_think: один короткий запрос, без tool-loop."""
    body = {'model': model, 'messages': messages, 'stream': False, 'format': 'json',
            'options': {'temperature': 0, 'num_predict': max_tokens, 'num_ctx': 2048}, 'keep_alive': '30m'}
    if is_qwen3(model):
        body['think'] = False
    try:
        data = _post_json(_probe_root(openai_url) + '/api/chat', body, timeout)
    except Exception as error:
        if not (is_qwen3(model) and ('think' in str(error).lower() or getattr(error, 'code', None) == 400)):
            raise
        body.pop('think', None)
        data = _post_json(_probe_root(openai_url) + '/api/chat', body, timeout)
    message = data.get('message', {}) if isinstance(data, dict) else {}
    content = strip_thinking(message.get('content', '')) if isinstance(message, dict) else ''
    if not content:
        return None
    try:
        return json.loads(content)
    except (ValueError, TypeError):
        return content


def preload_model(openai_url, model, system: str = ""):
    """Прогрев модели: пустой generate загружает веса в память.

    Короткий чат с системным промптом дополнительно прогревает кэш префикса,
    поэтому первый настоящий запрос обрабатывается заметно быстрее.
    """
    if not model:
        return False
    body = {'model': model, 'keep_alive': '30m', 'stream': False}
    try:
        _post_json(_probe_root(openai_url) + '/api/generate', body, timeout=30)
    except Exception as error:
        print(f'⚠️ Прогрев модели Ollama: {error}')
        return False
    if system:
        chat = {
            'model': model,
            'messages': [{'role': 'system', 'content': system},
                         {'role': 'user', 'content': 'Привет.'}],
            'keep_alive': '30m',
            'stream': False,
            'options': {'num_predict': 8, 'num_ctx': 2048},
        }
        if is_qwen3(model):
            chat['think'] = False
        try:
            _post_json(_probe_root(openai_url) + '/api/chat', chat, timeout=60)
        except Exception as error:
            print(f'ℹ️ Прогрев префикса не удался: {error}')
    return True


def create_chat(client, **request):
    """Запрос к Ollama без размышлений вслух; лишнее для этой модели или версии сервера убирается.

    Рассуждения (qwen3, deepseek-r1 и др.) съедали весь лимит токенов, и ответ приходил пустым.
    Старые версии Ollama не знают reasoning_effort=none, а часть моделей (gemma3) не умеет
    вызывать инструменты: в обоих случаях сервер отвечает 400, и мы повторяем запрос проще.
    """
    if is_thinking_only(request.get("model", "")):
        request["max_tokens"] = max(request.get("max_tokens") or 0, THINKING_MAX_TOKENS)
    else:
        request.setdefault("extra_body", {"reasoning_effort": "none"})
    # 1.3.0: скорость локального ответа.
    # keep_alive — модель не выгружается из памяти между запросами;
    # num_ctx — меньше KV-кэш, а значит быстрее префикс и генерация;
    # num_predict — не даём модели «думать» после готового ответа.
    extra = dict(request.get("extra_body") or {})
    extra.setdefault("keep_alive", "30m")
    options = dict(extra.get("options") or {})
    options.setdefault("num_ctx", 4096 if request.get("tools") else 2048)
    max_tokens = request.get("max_tokens")
    if isinstance(max_tokens, int) and max_tokens > 0:
        options.setdefault("num_predict", max_tokens)
    extra["options"] = options
    request["extra_body"] = extra
    for _ in range(3):
        try:
            return client.chat.completions.create(**request)
        except Exception as error:
            if getattr(error, "status_code", None) != 400:
                raise
            text = str(error).lower()
            if "tools" in request and "tool" in text:
                print("ℹ️ Модель не умеет вызывать инструменты, отвечаю без них.")
                _without_tools(request)
            elif "extra_body" in request and ("reasoning" in text or "think" in text):
                request.pop("extra_body")
            else:
                raise
    return client.chat.completions.create(**request)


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


def find_tray_executable(server_exe=None):
    """Ищет «ollama app.exe» (трей-приложение Ollama для Windows) рядом с ollama.exe."""
    folders = []
    if server_exe:
        folders.append(Path(server_exe).parent)
    for var, sub in (("LOCALAPPDATA", r"Programs\Ollama"),
                     ("ProgramFiles", "Ollama"),
                     ("ProgramFiles(x86)", "Ollama")):
        base = os.environ.get(var)
        if base:
            folders.append(Path(base) / sub)
    for folder in folders:
        exe = folder / "ollama app.exe"
        if exe.is_file():
            return str(exe)
    return None


def _child_env(openai_url: str) -> dict:
    """Окружение для ollama.exe без следов PyInstaller.

    В собранном Jarvis.exe PATH начинается с папки _internal, где лежат свои DLL
    (vcruntime, zlib, ssl). Ollama подхватывала их и падала сразу после запуска.
    """
    env = dict(os.environ)
    bundle = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and bundle:
        bundle_norm = os.path.normcase(os.path.abspath(bundle)).rstrip(os.sep)
        bundle_prefix = bundle_norm + os.sep
        parts = [
            p for p in env.get("PATH", "").split(os.pathsep)
            if p and not (
                (norm_p := os.path.normcase(os.path.abspath(p)).rstrip(os.sep)) == bundle_norm
                or norm_p.startswith(bundle_prefix)
            )
        ]
        env["PATH"] = os.pathsep.join(parts)
    _with_no_proxy(env)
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


def _rotate_log(log_path, max_bytes: int = LOG_MAX_BYTES) -> None:
    """Журнал `ollama serve` дописывается при каждом запуске: большой файл уходит в .old."""
    if not log_path or _log_size(log_path) <= max_bytes:
        return
    try:
        os.replace(log_path, Path(log_path).with_name(Path(log_path).name + ".old"))
    except OSError:
        pass


_last_error = ""
_PORT_BUSY_RE = re.compile(r"address already in use|only one usage|bind:|порт", re.IGNORECASE)


def last_error() -> str:
    """Причина последнего неудачного запуска (для показа пользователю)."""
    return _last_error


def _set_error(text: str) -> None:
    global _last_error
    _last_error = text
    if text:
        print(f"⚠️ {text}")


def _log_size(log_path) -> int:
    try:
        return log_path.stat().st_size if log_path else 0
    except OSError:
        return 0


def _log_tail(log_path, offset: int = 0, limit: int = 600) -> str:
    """Последние строки журнала `ollama serve`, записанные после смещения offset."""
    if not log_path:
        return ""
    try:
        with open(log_path, "rb") as fh:
            fh.seek(offset)
            data = fh.read().decode("utf-8", "replace").strip()
    except OSError:
        return ""
    return data[-limit:]


def _spawn(cmd: list, openai_url: str, log_path, variant: int = 0):
    """Запускает процесс Ollama. variant 0: CREATE_NO_WINDOW; 1: STARTUPINFO SW_HIDE."""
    log_file = None
    try:
        log_file = open(log_path, "ab") if log_path else None
    except OSError:
        log_file = None
    out = log_file or subprocess.DEVNULL
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": out, "stderr": subprocess.STDOUT,
              "env": _child_env(openai_url), "cwd": str(Path(cmd[0]).parent)}
    if sys.platform == "win32":
        if variant == 0:
            # Только CREATE_NO_WINDOW: со скрытой консолью дочерние процессы Ollama
            # (runner) не открывают окна. DETACHED_PROCESS давал мигающие окна и сбои.
            kwargs["creationflags"] = (subprocess.CREATE_NO_WINDOW
                                       | subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = 0  # SW_HIDE
            kwargs["startupinfo"] = startup
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    try:
        return subprocess.Popen(cmd, **kwargs)
    finally:
        if log_file:
            log_file.close()


def _wait_for_server(proc, openai_url: str, timeout: float, log_path=None, offset: int = 0):
    """Ждёт ответа сервера. Возвращает 'ok', 'exited' (процесс завершился) или 'timeout'."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if is_running(openai_url):
            return "ok"
        code = proc.poll() if hasattr(proc, "poll") else None
        if isinstance(code, int):
            # `ollama serve` завершился: порт занят (Ollama уже стартует из трея) или сбой.
            # Трей-версия может отвечать не сразу, поэтому ждём дольше, а не сдаёмся через секунду.
            busy = bool(_PORT_BUSY_RE.search(_log_tail(log_path, offset)))
            grace = min(deadline, time.monotonic() + (30.0 if busy or code == 0 else 6.0))
            while time.monotonic() < grace:
                if is_running(openai_url):
                    return "ok"
                time.sleep(0.5)
            return "exited"
        time.sleep(0.5)
    return "timeout"


def ensure_running(openai_url: str, wait: float = 45.0) -> bool:
    """Гарантирует, что локальный сервер Ollama отвечает. Возвращает True при успехе.

    Для удалённых адресов ничего не запускается: только проверка доступности.
    При неудаче причина доступна через last_error().
    """
    if is_running(openai_url):
        return True
    if not is_local(openai_url):
        _set_error("Удалённый сервер Ollama не отвечает. Проверьте адрес в настройках.")
        return False

    with _start_lock:
        if is_running(openai_url):
            return True
        exe = find_executable()
        if not exe:
            _set_error("Ollama не найдена. Установите её с https://ollama.com/download")
            return False
        print(f"▶ Запускаю Ollama: {exe}")
        log_path = _log_path()
        _rotate_log(log_path)

        # Порядок попыток: serve (скрытое окно), serve (STARTUPINFO), трей-приложение.
        attempts = [([exe, "serve"], 0)]
        if sys.platform == "win32":
            attempts.append(([exe, "serve"], 1))
            tray = find_tray_executable(exe)
            if tray:
                attempts.append(([tray], 0))

        failures = []
        for cmd, variant in attempts:
            offset = _log_size(log_path)
            try:
                proc = _spawn(cmd, openai_url, log_path, variant)
            except OSError as exc:
                detail = f"{Path(cmd[0]).name}: {exc}"
                failures.append(detail)
                print(f"⚠️ Не удалось запустить {detail}")
                continue
            result = _wait_for_server(proc, openai_url, wait, log_path, offset)
            if result == "ok":
                print("✅ Ollama запущена.")
                _set_error("")
                return True
            tail = _log_tail(log_path, offset)
            if result == "timeout":
                # Процесс жив, но не отвечает: повторные запуски только создадут дубли.
                _set_error(f"Ollama запущена, но не отвечает (подробности: {log_path})."
                           + (f" {tail}" if tail else ""))
                return False
            code = proc.poll() if hasattr(proc, "poll") else None
            detail = f"{Path(cmd[0]).name} завершился с кодом {code}" + (f": {tail}" if tail else "")
            failures.append(detail)
            print(f"⚠️ {detail}")

        _set_error(f"Не удалось запустить Ollama ({'; '.join(failures) or 'неизвестная ошибка'}). "
                   f"Журнал: {log_path}")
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
                picked = pick_model(url, model, max_age=0)
                if not picked:
                    print(f"⚠️ В Ollama нет моделей. Выполните: ollama pull {model or 'qwen3:8b'}")
                elif picked != model:
                    print(f"⚠️ Модель {model} не установлена, отвечать будет {picked}.")
                if picked:
                    # Прогреваем и веса, и кэш префикса системного промпта.
                    try:
                        from assistant.ai_brain import LOCAL_SYSTEM_PROMPT

                        preload_model(url, picked, LOCAL_SYSTEM_PROMPT)
                    except Exception:
                        preload_model(url, picked)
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
    if "<think>" in text.lower():  # закрывающий тег мог не поместиться в max_tokens
        lower = text.lower()
        idx = lower.find("<think>")
        text = text[:idx]
    return text.strip()
