import json
import os
import re
import shutil
import subprocess
import time
from difflib import SequenceMatcher
from pathlib import Path


def normalize_name(name):
    """Приводит название приложения к единому виду."""
    name = str(name).lower().replace("ё", "е")
    name = re.sub(r"\.exe$", "", name)
    return re.sub(r"[^a-zа-я0-9]", "", name)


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


def get_start_apps():
    """Все программы из «Пуска» через Get-StartApps, включая приложения Microsoft Store."""
    global _start_apps_cache
    if os.name != "nt":
        return []
    loaded_at, apps = _start_apps_cache
    if apps and time.monotonic() - loaded_at < _START_APPS_TTL:
        return apps
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW)
        data = json.loads(result.stdout.decode("utf-8-sig", "replace") or "[]")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print("Не удалось получить список программ «Пуска»:", error)
        return []
    items = data if isinstance(data, list) else [data]
    apps = [StoreApp(item["Name"], item["AppID"]) for item in items
            if isinstance(item, dict) and item.get("Name") and item.get("AppID")
            and not str(item["AppID"]).lower().startswith("http")]
    _start_apps_cache = (time.monotonic(), apps)
    return apps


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
    shortcuts = []
    for directory in get_start_menu_dirs():
        for pattern in ("*.lnk", "*.url"):
            try:
                shortcuts.extend(directory.rglob(pattern))
            except OSError:
                continue
    score, matches = _best_matches(app_name, shortcuts, min_score)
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
        try:
            os.startfile(shell_target)
            return "launched", app_name, []
        except OSError as error:
            print("Ошибка запуска Store-приложения, ищу ярлык:", error)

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
                    if type(proc).__module__ == "subprocess":
                        time.sleep(0.2)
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

        try:
            os.startfile(str(shortcut))
            return "launched", shortcut.stem, []

        except OSError as error:
            print("Ошибка запуска ярлыка:", error)
            return "error", None, []

    return "not_found", None, []
