import json
import os
import re
import shutil
import subprocess
import threading
import time
from difflib import SequenceMatcher
from pathlib import Path


def normalize_name(name):
    """Приводит название приложения к единому виду."""
    name = str(name).lower().replace("ё", "е")
    name = re.sub(r"\.exe$", "", name)
    return re.sub(r"[^a-zа-я0-9]", "", name)


def run_detached(action, wait=0.3):
    """Выполняет запуск в отдельном потоке, не дожидаясь, пока программа откроется.

    ShellExecute иногда возвращает управление только через секунды (браузер ещё стартует).
    Ошибка «не найдено» приходит почти сразу, поэтому ждём ответ не дольше wait секунд:
    пришёл — возвращаем его, не пришёл — запуск идёт, True.
    """
    result = {}
    done = threading.Event()

    def worker():
        try:
            result["value"] = action()
        except Exception as error:
            print("Ошибка запуска:", error)
            result["value"] = False
        finally:
            done.set()

    threading.Thread(target=worker, daemon=True).start()
    return result["value"] if done.wait(wait) else True


def _startfile(target, wait=0.3):
    """os.startfile без ожидания. False — Windows сразу сообщила об ошибке."""
    startfile = os.startfile

    def action():
        try:
            startfile(target)
            return True
        except OSError as error:
            print(f"Не удалось запустить {target}: {error}")
            return False

    return run_detached(action, wait)


def get_start_menu_dirs():
    """Возвращает папки меню Пуск Windows."""
    directories = []

    for variable in ("APPDATA", "PROGRAMDATA"):
        base = os.environ.get(variable)

        if base:
            directory = (
                Path(base)
                / "Microsoft"
                / "Windows"
                / "Start Menu"
                / "Programs"
            )

            if directory.exists():
                directories.append(directory)

    return directories


_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ж": "zh", "з": "z", "и": "i", "й": "i",
    "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "i", "ь": "", "э": "e",
    "ю": "yu", "я": "ya",
}
_SOUNDS = (("ph", "f"), ("ck", "k"), ("oo", "u"), ("ee", "i"), ("sh", "ш"), ("ch", "ч"), ("c", "k"), ("w", "v"),
           ("x", "ks"), ("q", "k"), ("y", "i"))
_JUNK_SHORTCUT_RE = re.compile(r"удал|деинстал|uninstall|remove|справка|\bhelp\b|readme|manual|документац", re.I)


def phonetic(name):
    """Ключ «как слышится»: «фотошоп» и «Photoshop», «ворд» и «Word» дают одно и то же."""
    key = "".join(_TRANSLIT.get(char, char) for char in normalize_name(name))
    for spelled, sound in _SOUNDS:
        key = key.replace(spelled, sound)
    return re.sub(r"(.)\1+", r"\1", key)


def match_score(query, name):
    """Насколько название ярлыка подходит запросу: 0 — не подходит, 100 — совпало."""
    wanted, title = normalize_name(query), normalize_name(name)
    if not wanted or not title:
        return 0
    if wanted == title:
        return 100
    sound, title_sound = phonetic(query), phonetic(name)
    if len(sound) >= 3 and sound == title_sound:
        return 95
    # Сравнение по целым словам: «код» не должен находиться внутри «декодер».
    query_words = [normalize_name(w) for w in re.split(r"[\s\-_.]+", str(query)) if normalize_name(w)]
    title_words = [normalize_name(w) for w in re.split(r"[\s\-_.]+", str(name)) if normalize_name(w)]
    if title_words[:len(query_words)] == query_words:
        return 80
    if all(any(t == q or (len(q) >= 4 and t.startswith(q)) for t in title_words) for q in query_words):
        return 60
    title_sounds = [phonetic(w) for w in title_words]
    if len(sound) >= 4 and (sound in title_sounds or all(phonetic(q) in title_sounds for q in query_words)):
        return 55
    if len(sound) >= 5 and SequenceMatcher(None, sound, title_sound).ratio() >= 0.85:
        return 45
    return 0


class StoreApp:
    """Приложение из списка «Пуск», у которого нет ярлыка .lnk (Microsoft Store)."""

    def __init__(self, name, app_id):
        self.stem = name
        self.app_id = app_id

    def __str__(self):
        return "shell:AppsFolder\\" + self.app_id


_start_apps_cache = (0.0, [])
_START_APPS_TTL = 300
_start_apps_lock = threading.Lock()
_shortcuts_cache = {}  # папки меню «Пуск» -> список ярлыков


def _load_start_apps():
    """Спрашивает список программ у PowerShell. Это 1–3 секунды, поэтому список готовится заранее."""
    global _start_apps_cache
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        data = json.loads(result.stdout.decode("utf-8-sig", "replace") or "[]")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print("Не удалось получить список программ «Пуска»:", error)
        # Неудачу тоже запоминаем: иначе каждая команда заново ждала бы PowerShell до 15 секунд.
        _start_apps_cache = (time.monotonic(), _start_apps_cache[1])
        return
    items = data if isinstance(data, list) else [data]
    apps = [StoreApp(item["Name"], item["AppID"]) for item in items
            if isinstance(item, dict) and item.get("Name") and item.get("AppID")
            and not str(item["AppID"]).lower().startswith("http")]
    _start_apps_cache = (time.monotonic(), apps)


def _refresh_start_apps():
    with _start_apps_lock:
        loaded_at = _start_apps_cache[0]
        if not loaded_at or time.monotonic() - loaded_at >= _START_APPS_TTL:
            _load_start_apps()


def get_start_apps(wait=False):
    """Все программы из «Пуска» через Get-StartApps, включая приложения Microsoft Store.

    Устаревший список отдаётся сразу, а обновляется в фоне; wait=True только для команды, не GUI.
    """
    if os.name != "nt":
        return []
    loaded_at, apps = _start_apps_cache
    if not loaded_at:
        if wait:
            _refresh_start_apps()
            return _start_apps_cache[1]
        if not _start_apps_lock.locked():
            threading.Thread(target=_refresh_start_apps, daemon=True).start()
        return []
    if time.monotonic() - loaded_at >= _START_APPS_TTL:
        threading.Thread(target=_refresh_start_apps, daemon=True).start()
    return apps


def list_shortcuts(refresh=False):
    """Ярлыки меню «Пуск». Папки обходятся один раз, а не для каждого варианта названия."""
    directories = tuple(get_start_menu_dirs())
    if not refresh and directories in _shortcuts_cache:
        return _shortcuts_cache[directories]
    shortcuts = []
    for directory in directories:
        for pattern in ("*.lnk", "*.url"):
            try:
                shortcuts.extend(directory.rglob(pattern))
            except OSError:
                continue
    _shortcuts_cache[directories] = shortcuts
    return shortcuts


def warm_up_async():
    """Готовит списки программ в фоне при старте, чтобы первая команда не ждала."""
    def worker():
        list_shortcuts(refresh=True)
        get_start_apps()

    threading.Thread(target=worker, daemon=True).start()


def _best_matches(app_name, candidates, min_score):
    """Лучшие совпадения без дублей (один ярлык часто лежит и у пользователя, и в общей папке)."""
    best_score, best = 0, {}
    for candidate in candidates:
        if _JUNK_SHORTCUT_RE.search(candidate.stem) and not _JUNK_SHORTCUT_RE.search(str(app_name)):
            continue
        score = match_score(app_name, candidate.stem)
        if score < min_score or score < best_score:
            continue
        if score > best_score:
            best_score, best = score, {}
        best.setdefault(normalize_name(candidate.stem), candidate)
    matches = list(best.values())
    return best_score, matches[:1] if best_score >= 95 else matches


def find_app_shortcuts(app_name, min_score=1):
    """Ищет приложение в меню «Пуск»: сначала ярлыки, затем полный список с приложениями Store."""
    if not normalize_name(app_name):
        return []
    score, matches = _best_matches(app_name, list_shortcuts(), min_score)
    if score < 80 or not all(not isinstance(match, Path) or match.exists() for match in matches):
        # Не нашли или ярлык уже удалён: программу могли только что установить — перечитываем папки.
        score, matches = _best_matches(app_name, list_shortcuts(refresh=True), min_score)
    if score < 80:
        store_score, store = _best_matches(app_name, get_start_apps(), min_score)
        if store_score > score:
            return store
    return matches


# Системные программы, которые разрешено запускать по имени команды (имя -> команда в PATH).
SYSTEM_COMMAND_ALIASES = {
    "paint": "mspaint",
    "\u0431\u043b\u043e\u043a\u043d\u043e\u0442": "notepad",
    "\u043a\u0430\u043b\u044c\u043a\u0443\u043b\u044f\u0442\u043e\u0440": "calc",
    "\u043f\u0440\u043e\u0432\u043e\u0434\u043d\u0438\u043a": "explorer",
    "\u043a\u043e\u043c\u0430\u043d\u0434\u043d\u0430\u044f\u0441\u0442\u0440\u043e\u043a\u0430": "cmd",
    "\u0434\u0438\u0441\u043f\u0435\u0442\u0447\u0435\u0440\u0437\u0430\u0434\u0430\u0447": "taskmgr",
}

# Известные приложения, запускаемые через shell: (Microsoft Store и т.п.).
SHELL_ALIASES = {
    "telegram": "shell:AppsFolder\\TelegramMessengerLLP.TelegramDesktop_t4vj0pshhgkwm!Telegram.TelegramDesktop.Store",
    "телеграм": "shell:AppsFolder\\TelegramMessengerLLP.TelegramDesktop_t4vj0pshhgkwm!Telegram.TelegramDesktop.Store",
    "xbox": "shell:AppsFolder\\Microsoft.GamingApp_8wekyb3d8bbwe!Microsoft.Xbox.App",
    "roblox": "shell:AppsFolder\\ROBLOXCORPORATION.ROBLOX_55nm5eh3cm0pr!App",
    "роблокс": "shell:AppsFolder\\ROBLOXCORPORATION.ROBLOX_55nm5eh3cm0pr!App",
}

_PATH_CHARS = ("\\", "/", ":")


def find_system_command(app_name):
    """
    Ищет исполняемую команду через PATH Windows.
    Принимает только имя команды: пути и диски (\\ / :) отклоняются,
    чтобы голосовая команда не запускала произвольный файл.
    """
    name = str(app_name or "").strip()

    if not name or any(char in name for char in _PATH_CHARS):
        return None

    candidates = [name]

    if not name.lower().endswith(".exe"):
        candidates.append(name + ".exe")

    for candidate in candidates:
        path = shutil.which(candidate)

        if path:
            return path

    return None


def launch_from_start_menu(app_name, min_score=1):
    """
    Ищет и запускает приложение.
    По системной команде запускаются только известные aliases
    (SYSTEM_COMMAND_ALIASES), всё остальное — только ярлыки меню Пуск.
    """
    query = normalize_name(app_name)

    # 1. Известные приложения Microsoft Store.
    shell_target = SHELL_ALIASES.get(query)

    if shell_target:
        # Этот адрес может не существовать (Telegram установлен не из Store), поэтому ответа ждём дольше.
        if _startfile(shell_target, wait=1.0):
            return "launched", app_name, []

    # 2. Известные системные программы: сначала команда из PATH (нечёткий поиск
    #    по ярлыкам мог бы подхватить посторонний «calc» или «cmder»).
    system_command = SYSTEM_COMMAND_ALIASES.get(query)

    if system_command:
        executable = find_system_command(system_command)

        if executable:
            try:
                proc = subprocess.Popen([executable])
                poll = getattr(proc, "poll", None)
                if callable(poll):
                    code = poll()
                    if isinstance(code, int) and not isinstance(code, bool) and code != 0:
                        print(f"Ошибка запуска приложения {executable}: код выхода {code}")
                        return "error", None, []
                return "launched", Path(executable).stem, []

            except OSError as error:
                print("Ошибка запуска приложения:", error)
                return "error", None, []

    # 3. Остальное — только ярлыки меню Пуск.
    matches = find_app_shortcuts(system_command or app_name, min_score)

    if len(matches) > 1:
        names = [shortcut.stem for shortcut in matches[:5]]
        return "ambiguous", None, names

    if len(matches) == 1:
        shortcut = matches[0]

        if _startfile(str(shortcut)):
            return "launched", shortcut.stem, []
        return "error", None, []

    return "not_found", None, []
