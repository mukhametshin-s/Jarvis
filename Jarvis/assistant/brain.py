import re
from datetime import datetime
from config import load_settings, plural
from assistant.ai_brain import ai_brain
from assistant.commands import handle_command


WEEKDAYS = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
          "ноября", "декабря")
_DATE_RE = re.compile(
    r"(?:скажи |а )?(?:какое|какой|какая) (?:сегодня|сейчас) (?:число|день(?: недели)?|дата)"
    r"|(?:какое|какой) (?:число|день(?: недели)?) (?:сегодня|сейчас)|сегодняшняя дата|какой год|какой сейчас год"
)


def route_command(text):
    text = str(text or "")
    local = handle_command(text.strip().rstrip('.!?'))
    if local is not None:
        return local
    reply = get_response(text)
    # Служебные ответы принимаем только от локального обработчика.
    if reply not in ('__HELP_TOPICS__', '__CONFIRM_SHUTDOWN__', '__CONFIRM_RESTART__'):
        return reply


def no_answer_message():
    """Что сказать, когда route_command вернул None: настоящая причина, а не общее «не умею»."""
    if not load_settings().get("ai_enabled", True):
        return "Такой команды я не знаю, а нейросеть отключена в настройках."
    return ai_brain.last_error or "Я пока не умею это делать."


def get_response(text, save_history: bool = True):
    text = str(text or "")
    text_clean = text.lower().strip().rstrip(".!?")
    settings = load_settings()
    if text_clean in ("выключи компьютер", "выключи пк", "перезагрузи компьютер", "перезагрузи пк"):
        return None

    if text_clean in [
        "привет",
        "здравствуй",
        "здравствуйте",
        "добрый день",
        "доброе утро",
        "добрый вечер"
    ]:
        return "Привет! Рада тебя слышать."

    if text_clean in [
        "как дела",
        "как ты",
        "как поживаешь"
    ]:
        return "У меня всё отлично. Готова к работе."

    if text_clean in [
        "кто ты",
        "ты кто",
        "что ты такое"
    ]:
        name = settings.get("assistant_name", "Пятница")
        return f"Я {name}, твой персональный голосовой ассистент."

    if text_clean in [
        "спасибо",
        "спасибо тебе",
        "благодарю"
    ]:
        return "Всегда к твоим услугам."

    if (
        text_clean == "который час"
        or text_clean == "сколько времени"
        or text_clean == "сколько сейчас времени"
        or text_clean == "время"
        or text_clean == "скажи время"
        or "который час" in text_clean
    ):
        now = datetime.now()
        hours = now.hour
        minutes = now.minute

        hours_text = f"{hours} {plural(hours, 'час', 'часа', 'часов')}"

        if minutes == 0:
            return f"Сейчас {hours_text} ровно."

        minutes_text = f"{minutes} {plural(minutes, 'минута', 'минуты', 'минут')}"
        return f"Сейчас {hours_text} {minutes_text}."

    # Дату нейросеть не знает и выдумывает, поэтому отвечаем сами.
    if _DATE_RE.fullmatch(text_clean):
        now = datetime.now()
        return f"Сегодня {WEEKDAYS[now.weekday()]}, {now.day} {MONTHS[now.month - 1]} {now.year} года."

    if settings.get("ai_enabled", True):
        return ai_brain.process(text, save_history=save_history)
    return None
