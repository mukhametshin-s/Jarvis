"""Структурированный планировщик намерений. Python выполняет только белый список действий."""
import json
import re
import threading
from dataclasses import dataclass

from assistant import intent


@dataclass(frozen=True)
class Action:
    action: str
    target: str = ''
    seconds: int | None = None
    delta: int | None = None
    label: str = ''
    mode: str = ''


# Разделитель учитывается только перед новым действием. «Купи хлеб и молоко» и
# «таймер на час и полчаса» остаются одной командой; повторения не дедуплицируются.
_START = (
    r'откро[йи]|откройте|открыть|открывай|запусти|запустите|запустить|закро[йи]|закройте|закрыть|выключи|выключить|'
    r'включи|включить|зайди|перейди|найди|найти|поищи|загугли|погугли|'
    r'покажи|показать|посмотри|посмотреть|сделай|сделать|сделал|сделала|выполни|выполнил|выполнить|'
    r'отметь|отметить|пометь|пометить|добавь|добавить|создай|создать|запиши|записать|удали|удалить|удалите|убери|убрать|'
    r'сотри|переименуй|переименовать|поставь|поставить|засеки|заведи|укороти|укоротить|сократи|'
    r'уменьши|уменьшить|увеличь|увеличить|продли|продлить|прибавь|прибавить|отними|вычти|'
    r'продолжи|продолжить|возобнови|возобновить|отмени|отменить|сбрось|останови|остановить|сними|снять|'
    r'заблокируй|перезагрузи|перезагрузить|скажи|расскажи|объясни|напомни|напомнить|'
    r'пауза|громче|тише|следующий|предыдущий|сколько|который|какие|что'
)
_START_RE = re.compile(rf'^(?:{_START})(?=\s|$)', re.IGNORECASE)
_BOUNDARY_RE = re.compile(
    rf'(?:[,;]\s*(?:(?:а\s+)?(?:потом|затем|после этого|и|а)\s+)?|'
    rf'\s+(?:(?:а\s+)?(?:потом|затем|после этого)\s*(?:,\s*)?(?:и\s+)?|и\s+))'
    rf'(?=(?:{_START})(?:\s|$))', re.IGNORECASE,
)
_SCREENSHOT_PRONOUN = re.compile(r'^сделай\s+(?:скриншот|снимок экрана)\s+и\s+открой\s+его$', re.I)


def split_commands(text):
    """Разделяет фразу на действия, сохраняя порядок, повторы, кавычки и регистр."""
    text = ' '.join(str(text or '').split()).strip()
    if not text or _SCREENSHOT_PRONOUN.fullmatch(text):
        return [text] if text else []
    # Не делим внутри кавычек; «найди "закрой, открой"» — один запрос.
    parts, start = [], 0
    for match in _BOUNDARY_RE.finditer(text):
        prefix = text[:match.start()]
        quote = ''
        for char in prefix:
            if char in '«»"“”':
                if char in '«“':
                    quote = char
                elif char in '»”':
                    quote = ''
                elif quote == char:
                    quote = ''
                elif not quote:
                    quote = char
        if quote:
            continue
        left = text[start:match.start()].strip(' ,;')
        if left and _START_RE.match(left):
            parts.append(left)
            start = match.end()
    if not parts:
        return [text]
    tail = text[start:].strip(' ,;')
    if tail:
        parts.append(tail)
    return parts


_ACK = re.compile(
    r'^(?:(?:о|ох|а|ну|вау|ого|хм)[,\s]+)?(?:прик(?:ольно|ольная|ольный)|круто|интересно|'
    r'здорово|класс|понятно|ясно|ок|окей|супер|ничего себе|удивительно|вот это да|ага|да)'
    r'(?:\s+(?:спасибо|круто|интересно|понятно|класс))?[.!?]*$', re.I,
)
_FOLLOW = re.compile(
    r'^(?:(?:а|ну|и|так)\s+)?(?:почему|зачем|а почему|а зачем|что дальше|а дальше|'
    r'расскажи (?:подробнее|еще|ещё|больше|поподробнее|об этом)|'
    r'объясни (?:подробнее|еще|ещё|это)|продолжай|продолжи (?:рассказ|мысль)|'
    r'что ты (?:имеешь в виду|имела в виду)|как это|а что (?:это|с этим)|а еще|а ещё)[.!?]*$', re.I,
)
_ACTION = re.compile(
    rf'^(?:{_START})(?=\s|$)', re.I,
)
_QUESTION = re.compile(r'^(?:а\s+|ну\s+)?(?:как|почему|зачем|что такое|что значит|кто|где|когда|сколько|который)\b', re.I)


def acknowledgment(text):
    return bool(_ACK.fullmatch(intent.normalize_text(text).strip()))


def is_followup(text):
    return bool(_FOLLOW.fullmatch(intent.normalize_text(text).strip()))


def needs_planning(text):
    phrase = intent.clean_phrase(text)
    if not phrase or is_followup(phrase) or acknowledgment(phrase) or _QUESTION.match(phrase):
        return False
    if intent.is_question(phrase):
        return False
    return bool(_ACTION.match(phrase))


_TASK_NOUN = r'(?:задани[еяю]|задач[аиу]|дело|дела)'
_TASK_PREFIX = re.compile(
    rf'^(?:(?:пожалуйста|мне|нам|сейчас|уже|я|ты|можешь|могла бы ты|не могла бы ты)\s+)*'
    rf'(?:(?P<verb>выполни(?:л|ла|ть)?|заверши(?:л|ла|ть)?|закончил|закончила|пометь|пометить|отметь|отметить|сделал|сделала|сделай|'
    rf'удали(?:ть)?|убери|убрать|сотри|отмени(?:ть)?|добавь|добавить|создай|создать|запиши|записать|'
    rf'поставь|поставить|готово)\s+)?'
    rf'(?:(?:мо[её]|моя|мой|это|эту|эту|текущее|существующее|новое|новую|новая)\s+)?'
    rf'(?:(?P<noun>{_TASK_NOUN})\s+)?(?P<target>.+)?$', re.I,
)
_TASK_DONE_SUFFIX = re.compile(r'\s+(?:как\s+)?(?:выполненн(?:ым|ой|ая|ое|о)|выполнен(?:а|о)?|завершенн(?:ым|ой|ая|ое|о)|готов(?:о|а|ый|ая)|сделан(?:о|а|ы)?)[.!?]*$', re.I)
_TASK_COMPLETE_END = re.compile(rf'^{_TASK_NOUN}\s+(.+?)\s+(?:готов(?:о|а|ый)|выполнен(?:о|а|ы)?|сделан(?:о|а|ы)?)[.!?]*$', re.I)
_TASK_LIST = re.compile(r'^(?:покажи|скажи|какие|что|список)\s+(?:мои\s+|у меня\s+)?(?:задачи|задания|дела|планы)(?:\s+на\s+(сегодня|завтра))?\s*[?!.]*$', re.I)


def task_action(text):
    """Возвращает (действие, объект), не превращая отметку в добавление."""
    phrase = intent.clean_phrase(text).strip(' .!?')
    if not phrase:
        return None
    listing = _TASK_LIST.fullmatch(phrase)
    if listing:
        return ('list_tomorrow' if listing.group(1) == 'завтра' else 'list_today'), ''
    end = _TASK_COMPLETE_END.fullmatch(phrase)
    if end:
        return 'complete', end.group(1)
    match = _TASK_PREFIX.fullmatch(phrase)
    if not match:
        return None
    verb, noun, target = match.group('verb'), match.group('noun'), (match.group('target') or '').strip()
    verb = (verb or '').lower()
    if verb.startswith(('добав', 'созда', 'запиш', 'постав')) and noun:
        return 'add', target
    if verb.startswith(('удал', 'убер', 'убр', 'сотр', 'отмен')) and noun:
        return 'delete', target
    if verb.startswith(('удал', 'убер', 'убр', 'сотр')) and re.search(r'\s+из\s+(?:списка\s+)?(?:задач|заданий|дел)$', target):
        return 'delete', re.sub(r'\s+из\s+(?:списка\s+)?(?:задач|заданий|дел)$', '', target).strip()
    if target in ('выполненной', 'выполнено', 'выполнена', 'готово', 'сделано', 'завершено'):
        target = ''
    if verb.startswith(('выполн', 'заверш', 'отмет', 'помет', 'закончил', 'сделал', 'сделала')):
        explicit = noun or verb.startswith(('сделал', 'сделала', 'закончил')) or _TASK_DONE_SUFFIX.search(target)
        implicit = target and verb.startswith(('выполн', 'заверш', 'отмет', 'помет')) and not re.match(r'^(?:команд|программ|скрипт|файл|папк|поиск|точк)', target)
        if explicit or implicit:
            return 'complete', _TASK_DONE_SUFFIX.sub('', target).strip() or (noun or '')
    if verb == 'сделай' and noun and (not target or _TASK_DONE_SUFFIX.search(target)):
        return 'complete', _TASK_DONE_SUFFIX.sub('', target).strip() or noun
    if verb == 'готово' and (noun or target):
        return 'complete', _TASK_DONE_SUFFIX.sub('', target).strip() or noun
    return None


_ALLOWED = {'open_app', 'close_app', 'open_website', 'search_web', 'search_files', 'open_folder',
            'add_task', 'complete_task', 'delete_task', 'list_today', 'list_tomorrow', 'set_timer',
            'adjust_timer', 'pause_timer', 'resume_timer', 'cancel_timer', 'timer_status', 'screenshot',
            'open_screenshot', 'music', 'media', 'volume', 'weather', 'system_info', 'running_apps',
            'lock', 'clarify'}
_ALIASES = {'launch_app': 'open_app', 'open_application': 'open_app', 'close_application': 'close_app',
            'task_add': 'add_task', 'task_complete': 'complete_task', 'task_delete': 'delete_task',
            'timer_adjust': 'adjust_timer', 'timer_pause': 'pause_timer', 'timer_resume': 'resume_timer',
            'timer_cancel': 'cancel_timer', 'timer_status': 'timer_status', 'web_search': 'search_web',
            'open_site': 'open_website'}


def _integer(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r'-?\d{1,7}', value):
        return int(value)
    return None


def parse_plan(payload):
    """Принимает только безопасный JSON; неизвестные действия и лишние поля отбрасываются."""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (ValueError, TypeError):
            match = re.search(r'\{.*\}', payload, re.S)
            if not match:
                return []
            try:
                payload = json.loads(match.group())
            except (ValueError, TypeError):
                return []
    if not isinstance(payload, dict) or not isinstance(payload.get('actions'), list):
        return []
    actions = []
    for item in payload['actions'][:12]:
        if not isinstance(item, dict):
            continue
        name = str(item.get('action') or item.get('type') or '').strip().lower()
        name = _ALIASES.get(name, name)
        if name not in _ALLOWED:
            continue
        target = item.get('target', item.get('app_name', item.get('task_text', item.get('query', ''))))
        if not isinstance(target, str):
            target = ''
        target = target.strip()[:300]
        seconds = _integer(item.get('seconds'))
        delta = _integer(item.get('delta', item.get('delta_seconds')))
        if name == 'set_timer' and (seconds is None or not 0 < seconds <= 7 * 24 * 3600):
            continue
        if name == 'adjust_timer' and (delta is None or delta == 0 or abs(delta) > 7 * 24 * 3600):
            continue
        if name in {'open_app', 'close_app', 'open_website', 'search_web', 'search_files', 'open_folder',
                    'add_task', 'complete_task', 'delete_task', 'clarify'} and not target:
            continue
        label = item.get('label', '')
        mode = item.get('mode', '')
        actions.append(Action(name, target, seconds, delta, label[:200] if isinstance(label, str) else '',
                              mode[:50] if isinstance(mode, str) else ''))
    return actions


PLAN_PROMPT = '''Ты планировщик действий Пятницы в Windows. Верни только JSON без markdown и без рассуждений.
Формат: {"actions":[{"action":"имя","target":"объект","seconds":0,"delta":0,"mode":""}]}.
Действия по порядку, повторы сохраняй. Допустимые action: open_app, close_app, open_website, search_web,
search_files, open_folder, add_task, complete_task, delete_task, list_today, list_tomorrow, set_timer,
adjust_timer, pause_timer, resume_timer, cancel_timer, timer_status, screenshot, open_screenshot, music,
media, volume, weather, system_info, running_apps, lock, clarify. Указывай только нужные поля.
complete_task = отметить существующее задание выполненным, НИКОГДА не add_task; delete_task = удалить задание.
«сделал X», «задание X готово» = complete_task. «его/её» = последнее приложение из контекста, если оно известно.
Таймер: укоротить/убрать = отрицательный delta в секундах; продлить/добавить = положительный delta.
«поставь на паузу» = pause_timer, «продолжи» = resume_timer, если речь о таймере. Для новой длительности set_timer.
Громкость: mode = up (громче), down (тише), mute, unmute, set (поставить уровень), add (прибавить), sub (убавить).
Для set/add/sub проценты клади в target числом: «громкость 39%» → mode=set, target=39; «прибавь 20%» → mode=add, target=20.
Если объект неясен — clarify с target-вопросом. Не выдумывай объекты, пути, факты и действия. Если это не команда — actions:[].'''


_match_lock = threading.Lock()


def _ollama_settings(settings):
    if not settings.get('ai_enabled', True) or str(settings.get('ai_provider', 'auto')).lower() not in ('auto', 'ollama'):
        return None
    return settings


def _query(settings, system, user, max_tokens=192):
    from assistant import ollama_manager
    settings = _ollama_settings(settings)
    if not settings:
        return None
    url = settings.get('ollama_url', 'http://localhost:11434/v1')
    # Если сервер ещё не поднят, прогрев работает в фоне; команда не ждёт 45 секунд.
    if not ollama_manager.is_running(url):
        ollama_manager.warm_up_async(settings)
        return None
    model = ollama_manager.pick_planner_model(url, settings.get('ollama_model', 'qwen3:8b'))
    if not model:
        return None
    try:
        return ollama_manager.request_json(url, model, [{'role': 'system', 'content': system},
                                                         {'role': 'user', 'content': user}],
                                           timeout=8.0, max_tokens=max_tokens)
    except Exception as error:
        print(f'⚠️ Планировщик Ollama: {error}')
        return None


def plan(text, settings, history=()):
    """Один компактный JSON-запрос; при ошибке или недоступности Ollama — локальные правила."""
    local = fallback_plan(text)
    if local:
        return local
    recent = [{'role': item['role'], 'content': str(item['content'])[:400]} for item in history
              if isinstance(item, dict) and item.get('role') in ('user', 'assistant') and item.get('content')]
    context = json.dumps(recent[-4:], ensure_ascii=False)
    return parse_plan(_query(settings, PLAN_PROMPT, f'История: {context}\nЗапрос: {text}'))


def fallback_plan(text):
    phrase = intent.clean_phrase(text)
    task = task_action(phrase)
    if task:
        action, target = task
        if action.startswith('list_'):
            return [Action(action)]
        if target and target not in ('задание', 'задачу', 'дело'):
            return [Action(action + '_task', target)]
    parsed = intent.parse(phrase)
    if parsed and parsed.kind in ('open', 'close'):
        if parsed.kind == 'open' and parsed.place in ('web', 'google', 'yandex', 'youtube', 'wikipedia'):
            return [Action('search_web', parsed.target, mode=parsed.place)] if parsed.target else []
        app = intent.resolve_app(parsed.target)
        if app and parsed.kind == 'close':
            return [Action('close_app', app.key)]
        if app and parsed.kind == 'open':
            return [Action('open_app', app.key)]
    return []


def task_match(query, tasks, settings):
    """ИИ выбирает только ID из переданного списка; Python сам проверяет принадлежность."""
    if not tasks or len(intent.normalize_text(query).split()) < 2:
        return None
    options = [{'id': str(t.get('id', '')), 'text': str(t.get('text', ''))[:300]}
               for t in tasks if t.get('id') and not t.get('done')]
    if not options:
        return None
    with _match_lock:
        payload = _query(settings, 'Выбери существующее задание по смыслу. Верни только JSON: '
                         '{"id":"идентификатор или пустая строка"}. Если несколько одинаково подходят или нет совпадения — id пустой.',
                         json.dumps({'query': query, 'tasks': options[:30]}, ensure_ascii=False), max_tokens=64)
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (ValueError, TypeError):
            return None
    if not isinstance(payload, dict):
        return None
    chosen = payload.get('id')
    return chosen if isinstance(chosen, str) and chosen in {item['id'] for item in options} else None


_VOLUME_MODES = ('up', 'down', 'mute', 'unmute', 'set', 'add', 'sub')


def _volume_mode(action):
    """Действие громкости из плана.

    Если модель написала только проценты («39%»), это считается точной установкой.
    """
    mode = str(action.mode or '').strip().lower()
    if mode in _VOLUME_MODES:
        return mode
    target = str(action.target or '').strip().lower()
    if target in _VOLUME_MODES:
        return target
    if re.search(r'\d', target) or isinstance(action.delta, int):
        return 'set'
    return 'up'


def _volume_percent(action):
    """Проценты громкости из плана: target или delta, если это число."""
    for value in (action.target, action.delta):
        if isinstance(value, int) and not isinstance(value, bool):
            return max(0, min(100, value))
        if isinstance(value, str):
            match = re.search(r'-?\d{1,3}', value)
            if match:
                return max(0, min(100, int(match.group())))
    return None


def execute(actions):
    """Выполняет план по порядку; повторяющиеся действия не объединяются."""
    from assistant import commands, tools
    results = []
    for action in actions:
        name, target = action.action, action.target
        try:
            if name == 'clarify':
                result = target
            elif name == 'open_app':
                result = commands._handle_open(intent.Intent('open', target)) or tools.tool_launch_app(target)
            elif name == 'close_app':
                resolved = commands.resolve_app_reference(target)
                result = tools.tool_close_app(resolved) if resolved else 'Не знаю, какое приложение вы открывали последним. Назовите его.'
            elif name == 'open_website':
                result = tools.tool_open_website(target)
            elif name == 'search_web':
                result = commands._handle_search(intent.Intent('search', target, action.mode))
            elif name == 'search_files':
                result = tools.tool_search_files(target)
            elif name == 'open_folder':
                result = tools.tool_open_folder(target)
            elif name == 'add_task':
                result = commands.add_task(target)
            elif name == 'complete_task':
                result = commands.complete_task(target)
            elif name == 'delete_task':
                result = commands.delete_task(target)
            elif name == 'list_today':
                result = commands.get_today_tasks()
            elif name == 'list_tomorrow':
                result = commands.get_tomorrow_tasks()
            elif name == 'set_timer':
                result = tools.tool_set_timer(action.seconds, action.label)
            elif name == 'adjust_timer':
                result = commands.adjust_timer(action.delta)
            elif name == 'pause_timer':
                result = commands.pause_timer()
            elif name == 'resume_timer':
                result = commands.resume_timer()
            elif name == 'cancel_timer':
                result = tools.tool_cancel_timer()
            elif name == 'timer_status':
                result = tools.tool_get_timer_status()
            elif name == 'screenshot':
                result = tools.tool_take_screenshot()
            elif name == 'open_screenshot':
                result = tools.tool_open_screenshot()
            elif name == 'music':
                result = tools.tool_open_music()
            elif name == 'media':
                result = tools.tool_media_control(action.mode or target)
            elif name == 'volume':
                result = tools.tool_volume_control(
                    _volume_mode(action), _volume_percent(action)
                )
            elif name == 'weather':
                result = tools.tool_get_weather(target)
            elif name == 'system_info':
                result = tools.tool_get_system_info()
            elif name == 'running_apps':
                result = tools.tool_get_running_apps()
            elif name == 'lock':
                result = tools.tool_power_control('lock')
            else:
                result = 'Не поняла это действие. Уточните, что сделать.'
        except Exception as error:
            print(f'⚠️ Действие {name}: {error}')
            result = f'Не удалось выполнить действие: {name}.'
        if result:
            results.append(str(result))
    return ' '.join(results) if results else None
