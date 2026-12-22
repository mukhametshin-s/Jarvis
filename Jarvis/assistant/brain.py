from datetime import datetime
from config import load_settings, plural
from assistant.ai_brain import ai_brain
from assistant.commands import handle_command


def route_command(text):
    local = handle_command(text.strip().rstrip('.!?'))
    if local is not None:
        return local
    reply = get_response(text)
    # Служебные ответы принимаем только от локального обработчика.
    if reply not in ('__HELP_TOPICS__', '__CONFIRM_SHUTDOWN__', '__CONFIRM_RESTART__'):
        return reply


def get_response(text, save_history: bool = True):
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

    if settings.get("ai_enabled", True):
        return ai_brain.process(text, save_history=save_history)
    return None
