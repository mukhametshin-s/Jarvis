
import os
import re
import shutil
import subprocess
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


def find_app_shortcuts(app_name):
    """Ищет ярлыки приложений в меню Пуск."""
    query = normalize_name(app_name)

    if not query:
        return []

    matches = []

    for directory in get_start_menu_dirs():
        try:
            for shortcut in directory.rglob("*.lnk"):
                name = normalize_name(shortcut.stem)

                if name == query:
                    score = 100
                elif name.startswith(query):
                    score = 80
                elif len(query) >= 3 and query in name:
                    score = 60
                else:
                    continue

                matches.append((score, shortcut))

        except OSError:
            continue

    if not matches:
        return []

    matches.sort(key=lambda item: item[0], reverse=True)
    best_score = matches[0][0]

    return [
        shortcut
        for score, shortcut in matches
        if score == best_score
    ]


def find_system_command(app_name):
    """Ищет исполняемую команду через PATH Windows."""
    candidates = [app_name.strip()]

    if not app_name.lower().endswith(".exe"):
        candidates.append(app_name.strip() + ".exe")

    for candidate in candidates:
        path = shutil.which(candidate)

        if path:
            return path

    return None


def launch_from_start_menu(app_name):
    """
    Ищет и запускает приложение.
    Сначала проверяет ярлыки, затем системные команды.
    """
    aliases = {
        "paint": "mspaint",
        "\u0431\u043b\u043e\u043a\u043d\u043e\u0442": "notepad",
        "\u043a\u0430\u043b\u044c\u043a\u0443\u043b\u044f\u0442\u043e\u0440": "C:\\Windows\\System32\\calc.exe",
        "\u043f\u0440\u043e\u0432\u043e\u0434\u043d\u0438\u043a": "C:\\Windows\\explorer.exe",
        "\u043a\u043e\u043c\u0430\u043d\u0434\u043d\u0430\u044f\u0441\u0442\u0440\u043e\u043a\u0430": "cmd",
        "\u0434\u0438\u0441\u043f\u0435\u0442\u0447\u0435\u0440\u0437\u0430\u0434\u0430\u0447": "taskmgr",
        "telegram": "shell:AppsFolder\\TelegramMessengerLLP.TelegramDesktop_t4vj0pshhgkwm!Telegram.TelegramDesktop.Store",
    }

    query = normalize_name(app_name)
    search_name = aliases.get(query, app_name)

    # 1. Поиск ярлыков в меню Пуск.
    # 1. Поиск ярлыков в меню Пуск.
    if search_name.startswith("shell:"):
        try:
            os.startfile(search_name)
            return "launched", app_name, []
        except OSError as error:
            print("Ошибка запуска приложения:", error)
            return "error", None, []

    matches = [] if "\\" in search_name else find_app_shortcuts(search_name)
    if len(matches) > 1:
        names = [shortcut.stem for shortcut in matches]
        return "ambiguous", None, names

    if len(matches) == 1:
        shortcut = matches[0]

        try:
            os.startfile(str(shortcut))
            return "launched", shortcut.stem, []

        except OSError as error:
            print("Ошибка запуска ярлыка:", error)
            return "error", None, []

    # 2. Поиск системной команды.
    executable = find_system_command(search_name)

    if executable:
        try:
            subprocess.Popen([executable])
            return "launched", Path(executable).stem, []

        except OSError as error:
            print("Ошибка запуска приложения:", error)
            return "error", None, []

    return "not_found", None, []