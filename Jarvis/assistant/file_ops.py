"""Файлы и папки по имени: поиск, нумерованный список, выбор по номеру, переименование.

Модуль без состояния: поиск получает корни, переименование — путь. Состояние «последний
список» и подтверждение удаления живут в commands.py рядом с «открой его».
"""

import os
import re
import time
from pathlib import Path

MAX_MATCHES = 30          # сколько совпадений показываем и запоминаем
SPOKEN_LIST_LIMIT = 10    # сколько названий читаем вслух
MAX_DEPTH = 8
WIDE_SEARCH_SECONDS = 8.0  # бюджет времени для поиска по всему диску
LIST_TTL_SECONDS = 15 * 60

SKIP_DIRS = {"node_modules", ".git", "__pycache__", "$recycle.bin", "system volume information",
             "windows", "program files", "program files (x86)", "programdata", "appdata"}

INVALID_NAME_CHARS = set('\\/:*?"<>|')

_ORDINAL_STEMS = {
    "перв": 1, "втор": 2, "трет": 3, "четверт": 4, "пят": 5,
    "шест": 6, "седьм": 7, "восьм": 8, "девят": 9, "десят": 10,
}

_VERB = r"(?:открой|открыть|покажи|показать|удали|удалить|переименуй|переименовать)"
_KIND = r"(?:папку|папки|папка|файлы|файла|файл|объекты|объекта|объект|номер|под номером)"
_SELECT_RE = re.compile(
    rf"(?P<verb>{_VERB})\s+(?:{_KIND}\s+)*(?P<pos>\d+|[а-я]+)"
    rf"(?:\s+(?:папку|папки|папка|файлы|файла|файл|объекты|объекта|объект))?(?:\s+в\s+(?P<new>.+))?"
    , re.IGNORECASE)
_FIND_RE = re.compile(
    r"(?:найди|найти|поищи|ищи)(?:те)?\s+(?P<all>все\s+)?(?:(?P<kind>папку|папки|папка|файлы|файла|файл|объекты|объекта|объект)\s+)?(?P<name>.+)"
    , re.IGNORECASE)
_DELETE_RE = re.compile(r"(?:удали|удалить|сотри)\s+(?P<kind>файлы|файла|файл|папку|папки|папка|объекты|объекта|объект)\s+(?P<name>.+)", re.IGNORECASE)
_RENAME_RE = re.compile(
    r"переименуй(?:те)?\s+(?:(?P<kind>файлы|файла|файл|папку|папки|папка|объекты|объекта|объект)\s+)?(?P<old>.+?)\s+в\s+(?P<new>.+)"
    , re.IGNORECASE)
_PATH_RE = re.compile(
    r"(?:найди|покажи|скажи)?\s*(?:путь|дорогу)\s+(?:к|до)\s+(?:файлу\s+|папке\s+|папке\s+|файлу\s+)?(?P<name>.+)"
    r"|(?:где|куда)\s+(?:лежит|находится|находятся)\s+(?P<name2>.+)"
    , re.IGNORECASE)


def clean_name(text):
    """Убирает кавычки и лишние пробелы вокруг имени из фразы."""
    value = " ".join(str(text or "").split())
    return value.strip(" «»\"'.,!?")


def ordinal_index(word):
    """«первую» -> 1, «2» -> 2, «проекты» -> None."""
    word = str(word or "").replace("ё", "е").lower()
    if word.isdigit():
        number = int(word)
        return number if number >= 1 else None
    for stem, number in _ORDINAL_STEMS.items():
        if word.startswith(stem) and len(word) - len(stem) <= 3:
            return number
    return None


def parse_selection(text):
    """«открой вторую» -> ('open', 2, None); «переименуй первую в Отчёт» -> ('rename', 1, 'Отчёт').

    Регистр сохраняется: новое имя «Отчёты» остаётся «Отчёты», а не превращается в «отчёты».
    """
    match = _SELECT_RE.fullmatch(text)
    if not match:
        return None
    index = ordinal_index(match.group("pos"))
    if index is None:
        return None
    verb = match.group("verb").lower()
    if verb.startswith("удал"):
        action = "delete"
    elif verb.startswith("переимен"):
        action = "rename"
    else:
        action = "open"
    new_name = clean_name(match.group("new")) if match.group("new") else None
    if action == "rename" and not new_name:
        new_name = None
    return action, index, new_name


def parse_find(text):
    """«найди папку minecraft» -> ('папка', 'minecraft', False). Возвращает None, если это не поиск по имени."""
    match = _FIND_RE.fullmatch(text)
    if not match:
        return None
    kind = match.group("kind")
    name = clean_name(match.group("name"))
    if not kind and not match.group("all"):
        return None  # «найди мой проект» — это обычный поиск, его ведёт intent
    if not name:
        return None
    return (kind or "все").lower(), name, bool(match.group("all"))


def parse_delete(text):
    match = _DELETE_RE.fullmatch(text)
    if not match:
        return None
    name = clean_name(match.group("name"))
    return (match.group("kind").lower(), name) if name else None


def parse_rename(text):
    match = _RENAME_RE.fullmatch(text)
    if not match:
        return None
    old = clean_name(match.group("old"))
    new = clean_name(match.group("new"))
    if not old or not new:
        return None
    return old, new


def parse_path_request(text):
    match = _PATH_RE.fullmatch(text)
    if not match:
        return None
    name = clean_name(match.group("name") or match.group("name2"))
    # Во фразе «где лежит файл X» слово «файл» — тип объекта, а не часть имени.
    name = re.sub(r"^(?:файл|файлы|папка|папку|объект)\s+", "", name, flags=re.IGNORECASE)
    return name or None


def _key(value):
    return str(value).lower().replace("ё", "е")


def _score(query, name):
    """Чем меньше, тем лучше: точное имя, затем начало имени, затем просто совпадение."""
    lowered = _key(name)
    stem = os.path.splitext(lowered)[0]
    if lowered == query or stem == query:
        return 0
    if lowered.startswith(query) or stem.startswith(query):
        return 1
    return 2


def find_by_name(query, roots, *, kind="все", limit=MAX_MATCHES, max_depth=MAX_DEPTH, deadline=None):
    """Ищет файлы и папки, в имени которых есть query. kind: «папка», «файл» или «все»."""
    wanted = _key(clean_name(query))
    if not wanted:
        return []
    found = []
    seen = set()

    def accept(path, is_dir):
        if kind.startswith("папк") and not is_dir:
            return False
        if kind.startswith("файл") and is_dir:
            return False
        return wanted in _key(path.name)

    for root in roots:
        root = Path(root)
        if not root.is_dir():
            continue
        base_depth = len(root.parts)
        for dirpath, dirnames, filenames in os.walk(root, onerror=lambda error: None):
            if deadline is not None and time.monotonic() > deadline:
                return _sorted(found, wanted)
            current = Path(dirpath)
            if len(current.parts) - base_depth >= max_depth:
                dirnames[:] = []
            dirnames[:] = [name for name in dirnames if _key(name) not in SKIP_DIRS and not name.startswith(".")]
            for name in dirnames:
                _add(found, seen, current / name, True, accept, limit)
                if len(found) >= limit:
                    return _sorted(found, wanted)
            for name in filenames:
                _add(found, seen, current / name, False, accept, limit)
                if len(found) >= limit:
                    return _sorted(found, wanted)
    return _sorted(found, wanted)


def _add(found, seen, path, is_dir, accept, limit):
    if len(found) >= limit:
        return
    key = os.path.normcase(str(path))
    if key in seen or not accept(path, is_dir):
        return
    seen.add(key)
    found.append(path)


def _sorted(found, wanted):
    # Порядок стабильный: сначала лучшее совпадение имени, затем путь поменьше и по алфавиту.
    return sorted(found, key=lambda p: (_score(wanted, p.name), len(p.parts), str(p).lower()))


def merge_matches(groups, query, limit=MAX_MATCHES):
    """Объединяет результаты разных корней без повторов и сохраняет рейтинг имён."""
    wanted = _key(clean_name(query))
    seen = set()
    merged = []
    for group in groups:
        for path in group:
            key = os.path.normcase(str(path))
            if key in seen:
                continue
            seen.add(key)
            merged.append(Path(path))
    return _sorted(merged, wanted)[:limit]


def wide_search_roots():
    """Корни для поиска «по всему диску»: диски Windows либо домашняя папка в других системах."""
    roots = []
    if os.name == "nt":
        import string
        for letter in string.ascii_uppercase:
            drive = f"{letter}:\\"
            if os.path.isdir(drive):
                roots.append(Path(drive))
    else:
        roots.append(Path.home())
    return roots


def kind_word(path):
    return "папка" if path.is_dir() else "файл"


def count_phrase(count, kind):
    """«10 папок», «2 файла», «1 объект»."""
    if kind == "папка":
        return f"{count} " + _plural(count, "папка", "папки", "папок")
    if kind == "файл":
        return f"{count} " + _plural(count, "файл", "файла", "файлов")
    return f"{count} " + _plural(count, "объект", "объекта", "объектов")


def _plural(n, one, few, many):
    n = abs(int(n))
    if 11 <= n % 100 <= 14:
        return many
    if n % 10 == 1:
        return one
    if 2 <= n % 10 <= 4:
        return few
    return many


def numbered_lines(paths):
    """Строки «1. minecraft — в папке Документы» для окна. Только имя родительской папки, без полного пути."""
    lines = []
    for number, path in enumerate(paths, start=1):
        parent = path.parent.name or str(path.parent)
        lines.append(f"{number}. {path.name} — в папке {parent}")
    return lines


def spoken_list(paths):
    """Что читает голос: номера и названия, без путей."""
    parts = [f"{number}. {path.name}." for number, path in enumerate(paths[:SPOKEN_LIST_LIMIT], start=1)]
    rest = len(paths) - SPOKEN_LIST_LIMIT
    if rest > 0:
        parts.append(f"И ещё {rest}, полный список на экране.")
    return " ".join(parts)


def validate_new_name(name, old_path):
    """Проверка нового имени. Возвращает текст ошибки или None."""
    if not name:
        return "Назовите новое имя."
    if len(name) > 200:
        return "Имя слишком длинное."
    if any(char in INVALID_NAME_CHARS for char in name) or any(ord(char) < 32 for char in name):
        return "В имени есть недопустимые символы: \\ / : * ? \" < > |."
    if name in (".", "..") or name.endswith((" ", ".")):
        return "Такое имя не подходит."
    if name == old_path.name:
        return "Имя не изменилось."
    target = old_path.parent / name
    if target.exists():
        try:
            if os.path.samefile(target, old_path):
                return None  # меняется только регистр букв
        except OSError:
            pass
        return f"В этой папке уже есть {kind_word(target)} с именем {name}. Выберите другое имя."
    return None


def rename_path(old_path, new_name):
    """Переименовывает файл или папку. Возвращает (успех, новый путь или None, текст для пользователя)."""
    old_path = Path(old_path)
    if not old_path.exists():
        return False, None, "Этого файла или папки уже нет на месте."
    error = validate_new_name(new_name, old_path)
    if error:
        return False, None, error
    target = old_path.parent / new_name
    try:
        old_path.rename(target)
    except OSError:
        return False, None, f"Не получилось переименовать {kind_word(old_path)} {old_path.name}."
    return True, target, f"Переименовала: {old_path.name} в {new_name}."
