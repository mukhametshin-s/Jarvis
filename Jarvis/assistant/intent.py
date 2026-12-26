"""Разбор фразы пользователя: что нужно сделать и с чем.

Схема: фраза -> нормализация (раскладка, вежливые слова, опечатки) -> намерение
(открыть / закрыть / найти) -> цель (приложение, раздел параметров, сайт, запрос).
Модуль ничего не запускает, поэтому полностью проверяется тестами без Windows.
Всё, что не распозналось как команда, уходит в ИИ.
"""
from dataclasses import dataclass
import re

# =========================================================
# НОРМАЛИЗАЦИЯ
# =========================================================

_EN = "qwertyuiop[]asdfghjkl;'zxcvbnm,.`"
_RU = "йцукенгшщзхъфывапролджэячсмитьбюё"
_EN_TO_RU = str.maketrans(_EN + _EN.upper(), _RU + _RU)
_RU_TO_EN = str.maketrans(_RU, _EN)

_POLITE = {"пожалуйста", "пожалуста", "плиз", "please"}
_FILLERS = (
    "не могла бы ты", "не мог бы ты", "могла бы ты", "мог бы ты", "ты можешь", "ты не могла бы",
    "можешь", "сможешь", "будь добра", "будь добр", "будь другом", "я хочу", "мне нужно", "мне надо",
    "хочу", "нужно", "надо", "давай", "слушай", "эй", "ну", "а", "так", "и",
)

OPEN_VERBS = {
    "открой", "открыть", "откройте", "открывай", "запусти", "запустить", "запустите", "запускай",
    "включи", "включить", "включите", "вруби", "врубай", "зайди", "зайти", "перейди", "перейти",
    "open", "launch", "start", "run",
}
CLOSE_VERBS = {
    "закрой", "закрыть", "закройте", "закрывай", "выключи", "выключить", "выруби", "заверши", "close",
}
SEARCH_VERBS = {
    "найди", "найти", "найдите", "поищи", "поищите", "поискать", "ищи", "искать", "отыщи",
    "загугли", "загуглить", "погугли", "погуглить", "гугли", "прогугли", "search",
}
_GOOGLE_VERBS = {"загугли", "загуглить", "погугли", "погуглить", "гугли", "прогугли"}

# Похожи на глаголы команд, но командами не являются.
_NOT_VERBS = {"открыто", "открыт", "открыта", "открыты", "закрыто", "закрыт", "закрыта", "закрыты", "запуски"}

QUESTION_WORDS = {
    "как", "что", "кто", "где", "когда", "почему", "зачем", "сколько", "какой", "какая", "какое", "какие",
    "чем", "куда", "откуда", "который", "расскажи", "объясни", "привет", "напиши", "переведи",
}
_HOWTO_RE = re.compile(
    r"^(?:а\s+|и\s+|ну\s+)?(?:как|почему|зачем|что такое|что значит|что будет если|для чего|кто|где|когда|"
    r"можно ли|стоит ли|нужно ли|правда ли|чем|расскажи|объясни)\b",
    re.IGNORECASE,
)


def normalize_text(text):
    return " ".join(str(text or "").lower().replace("ё", "е").split())


def is_question(text):
    """«Как включить…», «почему…», «что такое…» — вопрос для ИИ, а не команда."""
    return bool(_HOWTO_RE.match(normalize_text(text)))


def fix_keyboard_layout(text):
    """«jnrhjq yfcnhjqrb» -> «открой настройки». Обычный английский текст не меняется."""
    raw = str(text or "").strip()
    if not re.search(r"[a-z]", raw, re.I) or re.search(r"[а-яё]", raw, re.I):
        return raw
    converted = raw.rstrip(".!?").translate(_EN_TO_RU)
    first = normalize_text(converted).split(" ")[0]
    if first in OPEN_VERBS | CLOSE_VERBS | SEARCH_VERBS | QUESTION_WORDS or _exact_app(converted):
        return converted
    return raw


def clean_phrase(text):
    """Убирает знаки по краям слов, кавычки и вежливые слова: остаётся суть команды."""
    words = []
    for word in normalize_text(text).split():
        word = word.strip("«»\"'“”„,!?;:()")
        if word.endswith("."):
            word = word.rstrip(".")
        if word and word not in _POLITE:
            words.append(word)
    phrase = " ".join(words)
    changed = True
    while changed:
        changed = False
        for filler in _FILLERS:
            if phrase.startswith(filler + " "):
                phrase = phrase[len(filler) + 1:]
                changed = True
    return phrase


def edit_distance(a, b, limit=2):
    """Расстояние Дамерау — Левенштейна; больше limit точное значение не важно."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    before, previous = None, list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            value = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb))
            if before and i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                value = min(value, before[j - 2] + 1)
            current.append(value)
        before, previous = previous, current
    return previous[-1]


def _allowed_typos(length):
    return 0 if length < 5 else 1 if length < 8 else 2


def _verb_kind(word):
    for kind, verbs in (("open", OPEN_VERBS), ("close", CLOSE_VERBS), ("search", SEARCH_VERBS)):
        if word in verbs:
            return kind
    if len(word) < 5 or word in _NOT_VERBS:
        return None
    for kind, verbs in (("open", OPEN_VERBS), ("close", CLOSE_VERBS)):
        if any(len(v) >= 6 and edit_distance(word, v, 1) <= 1 for v in verbs):
            return kind
    return None


# =========================================================
# ПРИЛОЖЕНИЯ
# =========================================================

@dataclass(frozen=True)
class App:
    """Приложение, папка или раздел Windows, который известен ассистенту под разными именами."""
    key: str                # имя в таблицах commands.py
    name: str               # как назвать в ответе
    aliases: tuple = ()
    exes: tuple = ()        # команды из PATH / App Paths
    uris: tuple = ()        # ms-settings:, shell:… — только из этого списка, не из речи
    processes: tuple = ()
    shortcuts: tuple = ()   # названия ярлыков в меню «Пуск»


_SETTINGS = App(
    "параметры windows", "Параметры Windows",
    ("настройки", "параметры", "настройка", "параметр", "сеттингс", "settings", "опции",
     "настройки windows", "параметры windows"),
    uris=("ms-settings:",), processes=("SystemSettings.exe",))

APPS = (
    _SETTINGS,
    App("paint", "Paint", ("paint", "пеинт", "пейнт", "паинт", "пэйнт", "пейн", "пэйн", "пэинт", "пайнт", "mspaint", "рисовалка",
                           "рисовалку", "ms paint"),
        ("mspaint",), ("ms-paint:",), ("mspaint.exe",), ("Paint",)),
    App("блокнот", "Блокнот", ("блокнот", "notepad", "нотпад", "ноутпад", "текстовый редактор"),
        ("notepad",), (), ("notepad.exe",), ("Notepad", "Блокнот")),
    App("калькулятор", "Калькулятор", ("калькулятор", "calculator", "calc", "калк"),
        ("calc",), ("calculator:",), ("calculatorapp.exe", "calculator.exe", "calc.exe", "win32calc.exe"), ("Calculator", "Калькулятор")),
    App("проводник", "Проводник", ("проводник", "explorer", "мой компьютер", "этот компьютер", "файлы"),
        ("explorer",), (), ("explorer.exe",)),
    App("диспетчер задач", "Диспетчер задач", ("диспетчер задач", "диспетчер", "таск менеджер", "task manager", "taskmgr"),
        ("taskmgr",), (), ("taskmgr.exe",)),
    App("командная строка", "Командная строка", ("командная строка", "командную строку", "консоль", "cmd"),
        ("cmd",), (), ("cmd.exe",)),
    App("терминал", "Терминал", ("терминал", "terminal", "windows terminal"),
        ("wt",), (), ("windowsterminal.exe",), ("Terminal", "Терминал")),
    App("панель управления", "Панель управления", ("панель управления", "control panel"), ("control",)),
    App("ножницы", "Ножницы", ("ножницы", "snipping tool"), ("snippingtool",), (), ("snippingtool.exe",),
        ("Snipping Tool", "Ножницы")),
    App("камера", "Камера", ("камера", "camera", "веб камера", "вебка"), (), ("microsoft.windows.camera:",),
        ("windowscamera.exe",)),
    App("фотографии", "Фотографии", ("фотографии", "фото", "photos", "галерея"), (), ("ms-photos:",), ("photos.exe",)),
    App("магазин", "Microsoft Store", ("microsoft store", "магазин приложений", "майкрософт стор", "виндовс стор"),
        (), ("ms-windows-store:",), ("winstore.app.exe",)),
    App("часы", "Часы", ("часы", "будильник", "clock"), (), ("ms-clock:",), ("time.exe",)),
    # Папки пользователя
    App("загрузки", "папку «Загрузки»", ("загрузки", "папка загрузки", "downloads"), uris=("shell:Downloads",)),
    App("документы", "папку «Документы»", ("документы", "папка документы", "мои документы"), uris=("shell:Personal",)),
    App("рабочий стол", "папку «Рабочий стол»", ("папка рабочий стол", "рабочий стол"), uris=("shell:Desktop",)),
    App("изображения", "папку «Изображения»", ("изображения", "картинки", "папка изображения"),
        uris=("shell:My Pictures",)),
    App("корзина", "Корзину", ("корзина", "корзину"), uris=("shell:RecycleBinFolder",)),
    # Браузеры: пути и реестр описаны в commands.py
    App("браузер", "браузер", ("браузер", "browser"), processes=("browser.exe",)),
    App("яндекс браузер", "Яндекс Браузер", ("яндекс", "яндекс браузер", "yandex", "yandex browser"),
        processes=("browser.exe",), shortcuts=("Yandex", "Яндекс Браузер", "Yandex Browser")),
    App("хром", "Google Chrome", ("хром", "гугл хром", "chrome", "google chrome", "хроум"),
        processes=("chrome.exe",), shortcuts=("Google Chrome",)),
    App("edge", "Microsoft Edge", ("edge", "эдж", "эйдж", "microsoft edge", "майкрософт эдж"),
        processes=("msedge.exe",), shortcuts=("Microsoft Edge",)),
    App("firefox", "Firefox", ("firefox", "фаерфокс", "файрфокс", "фаирфокс", "мозила", "мозилла", "mozilla"),
        processes=("firefox.exe",), shortcuts=("Firefox",)),
    App("opera", "Opera", ("opera", "опера", "опера браузер"), ("opera",), (), ("opera.exe",),
        ("Opera", "Браузер Opera", "Opera Browser", "Opera GX")),
    # Общение
    App("телеграм", "Telegram", ("телеграм", "telegram", "телеграмм", "телега", "телегу", "тг"),
        processes=("telegram.exe", "telegramdesktop.exe"), shortcuts=("Telegram",)),
    App("дискорд", "Discord", ("дискорд", "discord", "дискорт", "дс"),
        processes=("discord.exe",), shortcuts=("Discord",)),
    App("whatsapp", "WhatsApp", ("whatsapp", "вотсап", "ватсап", "вацап", "воцап", "вотс ап"),
        (), ("whatsapp:",), ("whatsapp.exe", "whatsapp.root.exe"), ("WhatsApp",)),
    App("skype", "Skype", ("skype", "скайп"), (), (), ("skype.exe",), ("Skype",)),
    App("zoom", "Zoom", ("zoom", "зум"), (), (), ("zoom.exe",), ("Zoom", "Zoom Workplace")),
    # Работа
    App("word", "Word", ("word", "ворд", "майкрософт ворд", "microsoft word"), ("winword",), (), ("winword.exe",), ("Word",)),
    App("excel", "Excel", ("excel", "эксель", "ексель", "эксел", "microsoft excel"), ("excel",), (), ("excel.exe",), ("Excel",)),
    App("powerpoint", "PowerPoint", ("powerpoint", "повер поинт", "пауэр поинт", "повер пойнт", "power point"),
        ("powerpnt",), (), ("powerpnt.exe",), ("PowerPoint",)),
    App("outlook", "Outlook", ("outlook", "аутлук", "оутлук"), ("outlook",), (), ("outlook.exe", "olk.exe"),
        ("Outlook", "Outlook (new)", "Outlook (classic)")),
    App("вс код", "VS Code", ("вс код", "vs code", "vscode", "visual studio code", "визуал студио код", "вскод"),
        processes=("code.exe",), shortcuts=("Visual Studio Code",)),
    App("photoshop", "Photoshop", ("photoshop", "фотошоп", "adobe photoshop"), ("photoshop",), (), ("photoshop.exe",),
        ("Adobe Photoshop",)),
    App("obs", "OBS Studio", ("obs", "обс", "obs studio", "обс студио"), (), (), ("obs64.exe",), ("OBS Studio",)),
    # Медиа и игры
    App("spotify", "Spotify", ("spotify", "спотифай", "спотик"), ("spotify",), ("spotify:",), ("spotify.exe",), ("Spotify",)),
    App("яндекс музыка", "Яндекс Музыка", ("яндекс музыка", "яндекс музыку", "яндекс музыке", "yandex music",
        "yandexmusic", "яндекс мьюзик", "яндекс музыка приложение", "музыка яндекс"),
        ("YandexMusic", "Яндекс Музыка"), (), ("Яндекс Музыка.exe", "YandexMusic.exe", "Yandex.Music.exe"),
        ("Яндекс Музыка", "Yandex Music", "YandexMusic")),
    App("roblox", "Roblox", ("roblox", "роблокс", "роблокc", "роблокс плеер", "роблокс плейер", "roblox player",
        "roblox player beta", "roblox windows", "roblox - windows", "роблокс из xbox", "роблокс xbox"),
        ("RobloxPlayerBeta", "RobloxPlayer"), ("shell:AppsFolder\\ROBLOXCORPORATION.ROBLOX_55nm5eh3cm0pr!App",),
        ("RobloxPlayerBeta.exe", "RobloxPlayer.exe", "Roblox.exe", "RobloxPlayerLauncher.exe"),
        ("Roblox", "Roblox - Windows", "Roblox Player", "Roblox Player Beta")),
    App("xbox", "Xbox", ("xbox", "иксбокс", "икс бокс", "xbox app", "приложение xbox", "xbox pc"), (),
        ("shell:AppsFolder\\Microsoft.GamingApp_8wekyb3d8bbwe!Microsoft.Xbox.App",),
        ("GamingApp.exe", "XboxApp.exe"), ("Xbox", "Xbox App")),
    App("vlc", "VLC", ("vlc", "влс", "vlc media player"), ("vlc",), (), ("vlc.exe",), ("VLC media player",)),
    App("стим", "Steam", ("стим", "steam", "стиим"), processes=("steam.exe",), shortcuts=("Steam",)),
    App("дота 2", "Dota 2", ("дота", "доту", "дота 2", "доту 2", "dota", "dota 2", "dota2", "дота два"),
        processes=("dota2.exe",), shortcuts=("Dota 2",)),
    App("minecraft", "Minecraft", ("minecraft", "майнкрафт", "майн"), (), ("minecraft:",),
        ("minecraft.windows.exe", "minecraftlauncher.exe"), ("Minecraft", "Minecraft Launcher", "TLauncher")),
)

# Разделы «Параметров»: основы слов -> (страница ms-settings, название).
_SETTINGS_PAGES = (
    (("язык", "регион", "клавиатур"), "regionlanguage", "языка и региона"),
    (("звук", "аудио", "громкост", "динамик", "наушник"), "sound", "звука"),
    (("микрофон",), "privacy-microphone", "микрофона"),
    (("экран", "диспле", "монитор", "яркост", "разрешени"), "display", "экрана"),
    (("вайфай", "вайфа", "wifi", "wi-fi", "вай-фай"), "network-wifi", "Wi-Fi"),
    (("сет", "интернет", "network"), "network", "сети и интернета"),
    (("блютуз", "bluetooth", "блютус"), "bluetooth", "Bluetooth"),
    (("обновлени", "апдейт", "update"), "windowsupdate", "Центра обновления"),
    (("уведомлени",), "notifications", "уведомлений"),
    (("питани", "батаре", "спящ"), "powersleep", "питания"),
    (("персонализац", "обо", "фон"), "personalization", "персонализации"),
    (("тем", "цвет"), "colors", "цветов и темы"),
    (("врем", "дат", "час"), "dateandtime", "даты и времени"),
    (("автозагруз", "автозапуск"), "startupapps", "автозагрузки"),
    (("приложени", "программ"), "appsfeatures", "приложений"),
    (("мыш",), "mousetouchpad", "мыши"),
    (("принтер", "сканер"), "printers", "принтеров"),
    (("памят", "хранилищ", "диск"), "storagesense", "памяти устройства"),
    (("аккаунт", "учетн", "профил"), "yourinfo", "учётной записи"),
    (("приватност", "конфиденциальност"), "privacy", "конфиденциальности"),
)
_SETTINGS_WORD_RE = re.compile(r"^(?:настро[ей]\w*|параметр\w*|settings)$")
_SYSTEM_WORDS = {
    "windows", "виндовс", "виндоус", "винды", "винда", "виндус", "компьютера", "компа", "пк", "системы", "системные",
    "ноутбука", "ноута", "все", "общие", "основные", "главные", "мои", "устройства", "на", "в", "для", "по",
    "компьютере", "самого",
}
_ASSISTANT_WORDS = ("джарвис", "jarvis", "ассистент", "пятниц", "помощник", "нейросет", "ollama", "gemini", "свои", "твои")

# Эти слова сами по себе (без «открой») слишком обычные, чтобы считать их командой.
_NOT_BARE = {"часы", "фотографии", "документы", "загрузки", "изображения", "корзина", "рабочий стол", "проводник",
             "магазин", "яндекс браузер", "камера"}

JARVIS_SETTINGS = App("настройки jarvis", "настройки Jarvis")

_TARGET_PREFIX_RE = re.compile(
    r"^(?:мне|нам|себе|тут|сейчас|быстро|быстренько|само|саму|приложение|приложуху|программу|программа|прогу|"
    r"игру|игра|утилиту|папку|окно)\s+")
_TARGET_SUFFIX_RE = re.compile(
    r"\s+(?:для меня|сейчас|быстро|мне|приложение|программу|на компьютере|на компе|на пк|на ноутбуке)$")


def _key(text):
    return re.sub(r"[^a-zа-я0-9]", "", re.sub(r"\.exe$", "", normalize_text(text)))


_ALIASES = {}
for _app in APPS:
    for _alias in (_app.key, *_app.aliases):
        _ALIASES.setdefault(_key(_alias), _app)


def _exact_app(name):
    return _ALIASES.get(_key(name))


def clean_target(name):
    target = clean_phrase(name)
    for pattern in (_TARGET_PREFIX_RE, _TARGET_SUFFIX_RE):
        while True:
            shorter = pattern.sub("", target)
            if shorter == target or not shorter:
                break
            target = shorter
    return target


def _resolve_settings(target):
    """«настройки звука» -> раздел параметров; «настройки телеграма» -> None (это не Windows)."""
    words = target.split()
    if len(words) < 2 or not any(_SETTINGS_WORD_RE.match(word) for word in words):
        return None
    rest = [w for w in words if not _SETTINGS_WORD_RE.match(w) and w not in _SYSTEM_WORDS]
    if any(word.startswith(_ASSISTANT_WORDS) for word in rest):
        return JARVIS_SETTINGS
    if not rest:
        return _SETTINGS
    for stems, page, title in _SETTINGS_PAGES:
        if any(word.startswith(stems) for word in rest):
            return App("параметры " + page, "параметры " + title, uris=("ms-settings:" + page,),
                       processes=_SETTINGS.processes)
    return None


def resolve_app(name, fuzzy=True):
    """Находит известное приложение по названию, синониму, опечатке или неверной раскладке."""
    target = clean_target(name)
    # Пути и диски из речи не принимаются: «c:calc» не должно превратиться в «калькулятор».
    if not target or re.search(r"[\\/:]", str(name)):
        return None
    app = _resolve_settings(target) or _exact_app(target)
    if app:
        return app
    for table in (_EN_TO_RU, _RU_TO_EN):
        app = _exact_app(target.translate(table))
        if app:
            return app
    key = _key(target)
    typos = _allowed_typos(len(key))
    if not fuzzy or not typos:
        return None
    best = {}
    for alias, app in _ALIASES.items():
        if len(alias) < 5:
            continue
        distance = edit_distance(key, alias, typos)
        if distance <= min(typos, _allowed_typos(len(alias))):
            best[app.key] = min(best.get(app.key, 9), distance)
    if not best:
        return None
    closest = min(best.values())
    winners = [k for k, value in best.items() if value == closest]
    return _exact_app(winners[0]) if len(winners) == 1 else None


# =========================================================
# НАМЕРЕНИЕ
# =========================================================

@dataclass(frozen=True)
class Intent:
    kind: str               # open / close / search
    target: str = ""
    place: str = ""         # "", web, google, yandex, youtube, wikipedia, files


_NOT_SERVICE = r"(?!\s+(?:музык|карт|маркет|почт|такси|диск|погод))"
_PLACES = (
    ("youtube", r"(?:на|в)\s+(?:ютуб\w*|ютюб\w*|ютьюб\w*|youtube)"),
    ("wikipedia", r"(?:на|в)\s+(?:википеди\w+|вики|wikipedia)"),
    ("yandex", r"(?:в|через)\s+яндекс(?:е)?" + _NOT_SERVICE),
    ("google", r"(?:в|через)\s+(?:гугле?|google)"),
    ("web", r"(?:в|через|на)\s+(?:(?:яндекс\s+)?браузер[еа]?|интернете?|инете?|сети|нете|хроме?|поисковике|поиске|веб\w*)"),
    ("files", r"(?:на|в)\s+(?:компьютере|компе|пк|ноутбуке|диске|документах|загрузках|рабочем столе|моих файлах)"),
)
_HEAD_PLACES = [(name, re.compile(rf"^{pattern}(?:\s+|$)")) for name, pattern in _PLACES]
_TAIL_PLACES = [(name, re.compile(rf"(?:^|\s+){pattern}$")) for name, pattern in _PLACES]
_BROWSER_AND_RE = re.compile(r"^(?:в\s+)?(?:яндекс\s+)?(?:браузер|интернет|гугл|хром)\s+(?:и\s+)?(?:там\s+)?(?=\S+)")
# «открой что-нибудь для поиска в интернете» — это запуск браузера, а не поиск слова «что-нибудь».
_BROWSER_REQUEST_RE = re.compile(
    r"^(?:"
    r"что[-\s]?(?:нибудь|нибут|то|угодно)"
    r"|какой[-\s]?(?:нибудь|любой)(?:\s+(?:сайт|страниц\w*|ресурс))?"
    r"|(?:браузер|интернет|поиск|поисковик|веб|сайт|страниц\w+)"
    r")"
    r"(?:\s+для\s+(?:поиск\w*|интернет\w*|веб\w*))?$"
)
_VIDEO_RE = re.compile(r"^(?:видео|видос|ролик|клип)\w*\s+(?:(?:про|о|об|с|на тему)\s+)?(?=\S)")
_FILE_NAME_RE = re.compile(
    r"^[^/\\]+\.(?:py|txt|docx?|xlsx?|pptx?|pdf|csv|json|jpe?g|png|gif|mp3|mp4|avi|mkv|zip|rar|7z|exe|log|md|html?)$")
_FILES_HEAD_RE = re.compile(r"^(?:мой|мою|мое|мои|моего|файлы?|папку|документ|проект)\s+")


def _strip_places(rest):
    """Вырезает «в браузере», «в интернете», «на ютубе» в начале и в конце запроса."""
    place, changed = "", True
    while changed and rest:
        changed = False
        for patterns in (_HEAD_PLACES, _TAIL_PLACES):
            for name, pattern in patterns:
                shorter = pattern.sub("", rest, count=1).strip()
                if shorter != rest:
                    rest, changed = shorter, True
                    if not place or place == "web":
                        place = name
    return rest, place


def strip_search_words(query):
    """Запрос без командных слов: «найди в браузере википедия» -> «википедия»."""
    phrase = clean_phrase(query)
    first, _, rest = phrase.partition(" ")
    if first in SEARCH_VERBS and rest:
        phrase = re.sub(r"^(?:мне|нам|пожалуйста)\s+", "", rest)
    stripped = _strip_places(phrase)[0]
    return stripped or phrase


def parse(text):
    """Возвращает Intent или None, если фраза не похожа на «открой / закрой / найди»."""
    phrase = clean_phrase(fix_keyboard_layout(text))
    verb, _, rest = phrase.partition(" ")
    kind = _verb_kind(verb)
    if kind is None:
        app = resolve_app(phrase, fuzzy=False)
        return Intent("open", phrase) if app and app.key not in _NOT_BARE else None
    rest = rest.strip()

    if kind == "open":
        # «открой браузер и найди котиков» — это поиск, а не запуск браузера.
        compound = _BROWSER_AND_RE.match(rest)
        if compound:
            inner = clean_phrase(rest[compound.end():])
            if _verb_kind(inner.split(" ")[0]) == "search":
                found = parse(inner)
                return Intent("search", found.target, found.place or "web")
        if verb in ("зайди", "зайти", "перейди", "перейти"):
            rest = re.sub(r"^(?:в|на)\s+", "", rest)
        target, place = _strip_places(rest)
        if place == "files":
            target, place = rest, ""
        # «открой что-нибудь для поиска в интернете» — открываем браузер, а не ищем слово «что-нибудь».
        if _BROWSER_REQUEST_RE.match(normalize_text(target)):
            return Intent("search", "", place or "web")
        # «включи видео про котиков» — это YouTube, а не приложение «видео про котиков».
        if place in ("", "youtube") and _VIDEO_RE.match(target):
            return Intent("search", _VIDEO_RE.sub("", target), "youtube")
        return Intent("open", clean_target(target), place)

    if kind == "close":
        return Intent("close", clean_target(rest))

    rest = re.sub(r"^(?:мне|нам|ка)\s+", "", rest)
    query, place = _strip_places(rest)
    query = re.sub(r"^(?:мне|нам)\s+", "", query)
    if verb in _GOOGLE_VERBS and place in ("", "web"):
        place = "google"
    if not place and (_FILES_HEAD_RE.match(query) or _FILE_NAME_RE.match(query)):
        place = "files"
    if place == "files":
        query = _FILES_HEAD_RE.sub("", query)
    return Intent("search", query, place)


# =========================================================
# САЙТЫ
# =========================================================

def site_stem(name):
    """«википедию», «википедии», «википедия» -> одна основа. Короткие имена не меняются."""
    name = normalize_text(name)
    return re.sub(r"[аяуюеыио]$", "", name) if len(name) >= 5 and re.fullmatch(r"[а-я ]+", name) else name
