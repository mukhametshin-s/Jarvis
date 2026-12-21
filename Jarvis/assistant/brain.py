from datetime import datetime
from config import load_settings
from assistant.ai_brain import ai_brain


def get_response(text, save_history: bool = True):
    text_clean = text.lower().strip()

    # 1. Запрос в универсальный AI мозг (Gemini / OpenRouter / Ollama)
    settings = load_settings()
    if text_clean.rstrip(".!?") in ("выключи компьютер", "выключи пк", "перезагрузи компьютер", "перезагрузи пк"):
        return None  # Только локальная обработка с явным подтверждением.
    if settings.get("ai_enabled", True):
        ai_response = ai_brain.process(text, save_history=save_history)
        if ai_response:
            return ai_response

    # 2. Локальный оффлайн-резерв базовых фраз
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

        if minutes == 0:
            return f"Сейчас {hours} часов ровно."

        return f"Сейчас {hours} часов {minutes} минут."

    return None
