
import os
import re
import shutil
import subprocess
import time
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
            for pattern in ("*.lnk", "*.url"):
                for shortcut in directory.rglob(pattern):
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


def launch_from_start_menu(app_name):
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
    matches = find_app_shortcuts(system_command or app_name)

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

    return "not_found", None, []
