import json
import os
import re
from datetime import datetime
from functools import partial

from config import load_settings
from assistant.memory import memory_manager
from assistant.tools import OPENAI_TOOLS_SCHEMA, TOOL_DISPATCHER

# Подчёркивание внутри слова («Screenshot_2026») — часть имени файла, его не трогаем.
_MARKDOWN_RE = re.compile(r"[*#`~]+|(?<!\w)_+|_+(?!\w)|\[([^\]]+)\]\([^)]+\)")


# Windows-путь (C:\Папка\Файл.png): голос должен читать только имя файла, а не весь путь.
_WIN_PATH_RE = re.compile(r"(?:[A-Za-zА-Яа-я]:)?\\[^\s\\]+(?:\\[^\s\\]+)*")


def _shorten_path(match) -> str:
    parts = [part for part in match.group(0).split("\\") if part]
    return parts[-1] if parts else match.group(0)


def _clean_tts_text(text: str) -> str:
    text = _WIN_PATH_RE.sub(_shorten_path, text)
    return _MARKDOWN_RE.sub(lambda m: m.group(1) or "", text).strip()

# Таймауты (секунды) и число повторов HTTP-клиентов OpenAI-совместимых провайдеров.
OPENROUTER_TIMEOUT = 25.0
# 1.3.0: 180 секунд означали, что неудачный запрос «висит» три минуты. Модель
# прогревается заранее, поэтому 75 секунд — с запасом и без долгого ожидания.
OLLAMA_TIMEOUT = 75.0
CLIENT_MAX_RETRIES = 1
# С 0.7 модели на 3–8 млрд параметров «фантазировали» в фактах; ассистенту нужна точность, а не разнообразие.
TEMPERATURE = 0.3
KNOWLEDGE_TEMPERATURE = 0.1
# У Ollama контекст по умолчанию 4096 токенов, и больше половины занимает описание инструментов.
# Длинная история вытесняла из него указания, поэтому локальной модели отдаём только последние реплики.
LOCAL_HISTORY_MESSAGES = 6
KNOWLEDGE_HISTORY_MESSAGES = 4
# 1.3.0: ответ голосом — это 1–2 предложения. 1024 токена модель тратила на
# «размышление» после того, как ответ уже готов, и голос ждал лишние секунды.
OLLAMA_MAX_TOKENS = 512

SYSTEM_PROMPT = """Ты — Пятница (Friday), персональный голосовой ассистент пользователя на компьютере Windows.
Твоя цель — мгновенно и точно помогать пользователю: выполнять команды управления компьютером и отвечать на любые вопросы.
Характер: умная, тактичная, лаконичная, слегка ироничная помощница (как Пятница Тони Старка).

ВАЖНЫЕ ПРАВИЛА:
1. Твои ответы произносятся вслух голосовым движком (TTS). Отвечай на русском языке, кратко, живо и естественно (1-2 предложения, для объяснений до 4).
2. НЕ используй markdown-разметку (*, #, `, _), смайлики и списки — только чистый текст для озвучивания.
3. Если запрос пользователя подразумевает действие на компьютере (открыть программу или сайт, закрыть, найти файл, найти в интернете, погода, убавить звук, скриншот, таймер, статус ПК и т.д.) — ОБЯЗАТЕЛЬНО вызывай соответствующий инструмент (tool).
4. На общие вопросы (наука, история, факты, советы, «как сделать», перевод, беседа) отвечай сама, своими знаниями. НЕ открывай для них поиск в браузере: пользователь ждёт ответ, а не вкладку.
5. НИКОГДА не утверждай, что действие выполнено (открыла, запустила, нашла, закрыла, поставила, изменила звук и т.д.), если в этом же запросе НЕ был вызван инструмент и НЕ получено подтверждение успеха. Если инструмент вернул ошибку или не подходит — честно скажи об этом.
6. Сообщай только достоверные факты. Не придумывай термины, причины и числа. Если точно не знаешь — так и скажи.
"""

# Для вопросов на знания: без инструментов и роли, иначе небольшие модели отвлекаются на них и путают факты.
KNOWLEDGE_PROMPT = """Ты — голосовой ассистент. Ответь на вопрос пользователя на русском языке: 2–4 простых предложения, без списков, разметки и смайликов, потому что ответ читают вслух.
Сообщай только общепринятые, проверенные факты. Сначала назови главную причину или суть её обычным названием, затем коротко объясни. Не придумывай терминов, процессов и чисел. Если точно не знаешь ответа — прямо скажи об этом.
"""

# 1.3.0: короткий системный промпт для локальной модели. Подробный SYSTEM_PROMPT
# на 8B-модели без видеокарты съедал несколько секунд только на префикс запроса.
LOCAL_SYSTEM_PROMPT = """Ты — Пятница, голосовой ассистент на компьютере Windows. Отвечай по-русски, кратко и живо: 1–2 предложения, без разметки, списков и смайликов — ответ читают вслух.
Сообщай только достоверные факты, ничего не выдумывай. Для действия на компьютере вызови инструмент; если инструментов нет — прямо скажи, что не можешь выполнить действие.
"""

_ACTION_REQUEST_RE = re.compile(
    r"\b(?:открой|открыть|запусти|запустить|включи|включить|закрой|закрыть|"
    r"выключи|выключить|найди|найти|поищи|поищем|загугли|погугли|"
    r"поставь|поставить|убавь|прибавь|переключи|заблокируй|скриншот|"
    r"таймер|отметь|добавь)\b",
    re.IGNORECASE,
)
_FAKE_COMPLETION_RE = re.compile(
    r"\b(?:открываю|открыл|открыла|открыто|открыт|запускаю|запустил|запустила|запущен|"
    r"включаю|включил|включила|ищу|нашла|нашел|нашёл|закрываю|закрыл|закрыла|"
    r"выполнил|выполнила|выполнено|выполнена|готово|сделал|сделала|"
    r"поставил|поставила|убавил|убавила|прибавил|прибавила|"
    r"переключил|переключила|заблокировал|заблокировала|сохранил|сохранила)\b",
    re.IGNORECASE,
)
_HONEST_REFUSAL_MARKERS = (
    "не смог", "не могу", "не удалось", "не умею", "не получилось",
    "ошибка", "нет доступа", "не найден", "не найдено", "недоступ",
    "не выполнено", "нужна прямая команда", "неизвестн", "недопустим",
    "уточни", "попробуйте", "попробуй",
)


def tool_result_failed(text: str) -> bool:
    """Возвращает True, если строка результата инструмента сообщает об ошибке или отказе."""
    lowered = str(text or "").lower()
    return any(marker in lowered for marker in _HONEST_REFUSAL_MARKERS)


def response_has_honest_refusal(text: str) -> bool:
    """Возвращает True, если ответ честно сообщает о невозможности или ошибке."""
    lowered = str(text or "").lower()
    return any(marker in lowered for marker in _HONEST_REFUSAL_MARKERS)


def looks_like_fake_action_claim(user_text: str, assistant_text: str) -> bool:
    """Детектор ответа «только на словах»: пользователь просил действие, инструмент не вызывался, а ИИ отчитался об успехе."""
    if not user_text or not assistant_text:
        return False
    if response_has_honest_refusal(assistant_text):
        return False
    return bool(_ACTION_REQUEST_RE.search(user_text) and _FAKE_COMPLETION_RE.search(assistant_text))


FAKE_ACTION_FALLBACK = (
    "Я не смогла реально выполнить это действие. Попробуйте сказать короче, "
    "например: открой браузер или найди запрос в интернете."
)


# Чистые вопросы на знания: инструменты не нужны. Маленькие модели иначе открывают поиск вместо ответа,
# а описание всех инструментов заметно замедляет ответ на компьютере без видеокарты.
_KNOWLEDGE_RE = re.compile(
    r"^(?:а |и |ну )?(?:почему|зачем|отчего|что такое|что значит|что означает|кто такой|кто такая|кто такие|"
    r"кто (?:написал|придумал|изобрел|открыл|построил|снял|основал)|объясни|расскажи (?:о|об|про|анекдот|сказку|шутку)|"
    r"как переводится|в чем (?:разница|смысл)|сколько (?:планет|стран|людей|континентов|океанов))\b"
)
_NEEDS_TOOL_RE = re.compile(
    r"погод|температур|прогноз|курс|новост|компьютер|ноутбук|процессор|памят|диск|заряд|батаре|файл|папк|"
    r"задач|дела\b|таймер|\bмо[йяеи]|\bмен[яе]|\bмне\b|\bмной|сегодня|сейчас|завтра|найди|открой"
)

# 1.3.0: локальной модели описание 25 инструментов заметно замедляет ответ —
# это самый дорогой кусок префикса. Запросам без действий инструменты не нужны.
_TOOL_TOPIC_RE = re.compile(
    r"погод|температур|курс|новост|скриншот|снимок|таймер|задач|заметк|дел\b|"
    r"памят|запомни|забудь|истори|что у меня открыто|программы открыты|"
    r"загрузк|процессор|диск\b|интернет|выключи|закрой|удали",
    re.IGNORECASE,
)


def needs_tools(user_text: str) -> bool:
    """Нужны ли модели инструменты для этой фразы (влияет на скорость локального ответа)."""
    text = str(user_text or "")
    if _ACTION_REQUEST_RE.search(text):
        return True
    return bool(_TOOL_TOPIC_RE.search(text))


def is_knowledge_question(text: str) -> bool:
    lowered = " ".join(str(text or "").lower().replace("ё", "е").split())
    return bool(_KNOWLEDGE_RE.match(lowered)) and not _NEEDS_TOOL_RE.search(lowered)


_OTHER_LANGUAGE_RE = re.compile(r"перевод|перевед|язык|иероглиф|по-[а-я]+ски|английск|китайск|японск|корейск|латин", re.IGNORECASE)
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


def is_unreadable_answer(question: str, answer: str) -> bool:
    """Ответ не на русском или с битыми символами: локальные модели (Qwen) иногда сбиваются на китайский."""
    if _OTHER_LANGUAGE_RE.search(question or ""):
        return False
    if "\ufffd" in answer or _CJK_RE.search(answer):
        return True
    letters = [ch for ch in answer.lower() if ch.isalpha()]
    russian = sum("а" <= ch <= "я" or ch == "ё" for ch in letters)
    asked_in_russian = re.search("[а-яё]", (question or "").lower())
    return bool(asked_in_russian) and len(letters) > 40 and russian < len(letters) / 2


def _same_question(a: str, b: str) -> bool:
    def key(text):
        return re.sub(r"[^a-zа-я0-9]+", " ", str(text or "").lower().replace("ё", "е")).strip()
    return key(a) == key(b)


# Модели, которые предлагаем вместо не ответившей. Ту модель, которая уже не справилась,
# предлагать нельзя — пользователь получит то же самое и снова.
_MODEL_SUGGESTIONS = {
    "qwen3:8b": ("qwen2.5:3b", "qwen2.5:7b"),
    "qwen3:4b": ("qwen2.5:3b", "qwen2.5:7b"),
    "qwen2.5:7b": ("qwen2.5:3b", "qwen3:4b"),
    "qwen2.5:3b": ("qwen2.5:1.5b", "llama3.2:3b", "qwen3:4b"),
    "llama3.1:8b": ("llama3.2:3b", "qwen2.5:3b"),
    "llama3.2:3b": ("qwen2.5:3b", "llama3.1:8b"),
}


def other_model_suggestion(model: str, installed=None) -> str:
    """Другая модель для подсказки: та, что уже не ответила, не предлагается.

    Пустая строка — подсказывать нечего (например, установлена ровно одна модель).
    """
    failed = str(model or "").strip().lower()
    candidates = [name for name in _MODEL_SUGGESTIONS.get(failed, ()) if name.lower() != failed]
    if not candidates:
        candidates = [name for name in _MODEL_SUGGESTIONS.get(failed.split(":")[0], ())
                      if name.lower() != failed]
    installed_lower = [str(name).lower() for name in (installed or []) if name]
    for name in candidates:
        if name.lower() in installed_lower:
            return name
    for name in installed_lower:
        if name and name != failed and not re.search(r"embed|bge-|minilm|rerank|whisper", name):
            return name
    return candidates[0] if candidates else ""


def model_error_text(model: str, reason: str, installed=None) -> str:
    """Понятное сообщение о сбое локальной модели (без совета «поставьте ту же модель»)."""
    suggestion = other_model_suggestion(model, installed)
    tail = f" Попробуйте другую модель, например {suggestion}." if suggestion else \
        " Попробуйте выбрать другую модель в настройках."
    if reason == "timeout":
        return (f"Модель {model} не ответила за {int(OLLAMA_TIMEOUT)} секунд — "
                f"она не успела прогреться или слишком тяжёлая.{tail}")
    if reason == "empty":
        return f"Модель {model} вернула пустой ответ.{tail}"
    if reason == "garbage":
        return f"Модель {model} ответила неразборчиво.{tail}"
    return (f"Ollama вернула ошибку для модели {model}. "
            f"Проверьте, что модель загружена: выполните ollama list.{tail}")


class UniversalAIBrain:
    """Универсальный мозг ассистента с поддержкой Gemini, OpenRouter и Ollama."""

    def __init__(self):
        self.max_history = 10
        self.last_error = ""  # почему нет ответа — эту причину услышит пользователь

    def _get_system_prompt(self, local: bool = False) -> str:
        now = datetime.now().strftime("%d.%m.%Y, %H:%M")
        base = LOCAL_SYSTEM_PROMPT if local else SYSTEM_PROMPT
        # Время уходит в конец промпта: неизменная часть остаётся в кэше префикса Ollama,
        # и локальная модель не пересчитывает её на каждом запросе.
        context = memory_manager.get_system_prompt_context()
        return f"{base}{context}\nСейчас {now}."

    def _recent_history(self, user_text: str, limit: int) -> list:
        """Последние реплики диалога без прошлых ответов на этот же вопрос.

        Иначе модель повторяет свою старую ошибку: она видит её в истории и считает верной.
        """
        history = [{"role": turn["role"], "content": turn["content"]}
                   for turn in memory_manager.get_short_term_history()
                   if turn.get("role") in ("user", "assistant") and turn.get("content")]
        result = []
        skip_answer = False
        for turn in history:
            if turn["role"] == "user":
                skip_answer = _same_question(turn["content"], user_text)
            if not skip_answer:
                result.append(turn)
        result = result[-limit:]
        if result and result[0]["role"] == "assistant":
            result = result[1:]  # ответ без вопроса только сбивает модель
        return result

    def _build_openai_messages(self, user_text: str, history_limit: int = None, local: bool = False) -> list:
        """Собирает системный промпт с долгосрочной памятью + скользящую краткосрочную историю."""
        limit = history_limit or self.max_history * 2
        from assistant.planner import is_followup
        if is_knowledge_question(user_text) or is_followup(user_text):
            prompt, limit = KNOWLEDGE_PROMPT, min(limit, KNOWLEDGE_HISTORY_MESSAGES)
            if is_followup(user_text):
                prompt += '\nЭто короткая реплика к предыдущему ответу. Продолжи конкретную тему из истории, не пересказывай всё сначала. Если тема неясна — уточни, о чём речь.'
        else:
            prompt = self._get_system_prompt(local=local)
        return [{"role": "system", "content": prompt}, *self._recent_history(user_text, limit),
                {"role": "user", "content": user_text}]

    def _execute_openai_tool_calls(self, tool_calls):
        results = []
        for tc in tool_calls:
            fn_name = getattr(getattr(tc, "function", None), "name", "")
            try:
                fn_args = json.loads(tc.function.arguments or "{}")
                if not isinstance(fn_args, dict):
                    raise ValueError("arguments must be object")
                res = TOOL_DISPATCHER[fn_name](fn_args)
            except (KeyError, ValueError, TypeError, AttributeError) as error:
                print(f"⚠️ Ошибка вызова инструмента '{fn_name}': {error}")
                res = f"Не удалось выполнить действие '{fn_name}': недопустимая функция или аргументы."
            results.append({"tool_call_id": tc.id, "name": fn_name, "content": str(res)})
        return results

    def _process_openai_compatible(self, client, model: str, user_text: str, max_tokens: int, save_history: bool,
                                   no_think: bool = False, create=None, history_limit: int = None,
                                   allow_tools: bool = True, local: bool = False):
        create = create or client.chat.completions.create
        messages = self._build_openai_messages(user_text, history_limit, local=local)
        if no_think:
            # Qwen3: отключаем длинные рассуждения, иначе они съедают лимит токенов.
            messages[0]["content"] += "\n/no_think"
        from assistant.planner import is_followup
        knowledge = is_knowledge_question(user_text) or is_followup(user_text)
        if not allow_tools and not knowledge:
            # Локальная модель без инструментов: описание 25 функций съедало
            # несколько секунд только на префикс. Честно говорим, что действий нет.
            from assistant.ollama_manager import _NO_TOOLS_NOTE
            messages[0]["content"] += _NO_TOOLS_NOTE
            knowledge = True
        temperature = KNOWLEDGE_TEMPERATURE if knowledge else TEMPERATURE
        tools = {} if knowledge else {"tools": OPENAI_TOOLS_SCHEMA, "tool_choice": "auto"}
        resp = create(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            **tools,
        )
        choices = getattr(resp, "choices", None) or []
        if not choices:
            return None
        msg = choices[0].message
        tool_results = []

        if msg.tool_calls:
            messages.append(msg)
            tool_results = self._execute_openai_tool_calls(msg.tool_calls)
            for tr in tool_results:
                messages.append({
                    "role": "tool",
                    "tool_call_id": tr["tool_call_id"],
                    "content": tr["content"],
                })
            try:
                followup = create(
                    model=model,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                followup_choices = getattr(followup, "choices", None) or []
                final_text = (followup_choices[0].message.content or "").strip() if followup_choices else ""
            except Exception:
                final_text = ""
            if not final_text:
                final_text = " ".join(tr["content"] for tr in tool_results) or "Не удалось получить результат выполнения."
        else:
            final_text = (msg.content or "").strip()

        from assistant.ollama_manager import strip_thinking
        final_text = strip_thinking(final_text)
        clean_text = _clean_tts_text(final_text)

        if not tool_results and is_unreadable_answer(user_text, clean_text):
            print(f"⚠️ Модель {model} ответила не по-русски, спрашиваю ещё раз: {clean_text[:200]}")
            messages.append({"role": "user", "content": f"Ответь только на русском языке: {user_text}"})
            retry = create(model=model, messages=messages, temperature=0, max_tokens=max_tokens)
            retry_choices = getattr(retry, "choices", None) or []
            clean_text = _clean_tts_text(strip_thinking(
                (retry_choices[0].message.content or "") if retry_choices else ""))
            if is_unreadable_answer(user_text, clean_text):
                self.last_error = model_error_text(model, "garbage")
                return None

        if tool_results:
            failed = [tr["content"] for tr in tool_results if tool_result_failed(tr["content"])]
            if failed and not response_has_honest_refusal(clean_text):
                print(f"⚠️ ИИ скрыл ошибку инструмента, возвращаю реальный результат: {failed}")
                clean_text = _clean_tts_text(" ".join(failed))
        elif looks_like_fake_action_claim(user_text, clean_text):
            print(f"⚠️ Перехвачен ответ без вызова инструмента на '{user_text}': {clean_text}")
            clean_text = FAKE_ACTION_FALLBACK

        if not clean_text:
            # Пустой ответ в историю не пишем: иначе модель потом отвечает сразу на все старые вопросы.
            self.last_error = model_error_text(model, "empty")
            return None

        if save_history:
            memory_manager.add_message("user", user_text)
            memory_manager.add_message("assistant", clean_text)
        return clean_text

    def _process_with_gemini(self, user_text: str, settings: dict, save_history: bool = True):
        from assistant.gemini_ai import gemini_brain
        if gemini_brain.is_available():
            answer = gemini_brain.process(user_text, save_history=save_history)
            if not answer:
                self.last_error = "Gemini не ответила. Проверьте интернет и ключ в настройках."
            return answer
        self.last_error = "Для Gemini нужен ключ. Укажите его в настройках."
        return None

    def _process_with_openrouter(self, user_text: str, settings: dict, save_history: bool = True):
        api_key = (settings.get("openrouter_api_key") or "").strip() or os.environ.get("OPENROUTER_API_KEY", "").strip()
        if not api_key:
            self.last_error = "Для OpenRouter нужен ключ. Укажите его в настройках."
            return None

        from openai import OpenAI
        model = settings.get("openrouter_model", "meta-llama/llama-3.3-70b-instruct")
        try:
            # with закрывает HTTP-соединения клиента после каждого запроса.
            with OpenAI(
                base_url="https://openrouter.ai/api/v1",
                api_key=api_key,
                timeout=OPENROUTER_TIMEOUT,
                max_retries=CLIENT_MAX_RETRIES,
                default_headers={
                    "HTTP-Referer": "https://github.com/friday-assistant",
                    "X-Title": "Friday Voice Assistant",
                },
            ) as client:
                return self._process_openai_compatible(client, model, user_text, max_tokens=250,
                                                       save_history=save_history)
        except Exception as e:
            print(f"⚠️ Ошибка OpenRouter: {e}")
            self.last_error = "OpenRouter не ответил. Проверьте интернет и ключ в настройках."
            return None

    def _process_with_ollama(self, user_text: str, settings: dict, save_history: bool = True):
        from openai import OpenAI
        from assistant import ollama_manager
        url = settings.get("ollama_url", "http://localhost:11434/v1")
        model = settings.get("ollama_model", "qwen3:8b")
        # Сервер Ollama запускается автоматически, если он локальный и ещё не работает.
        if not ollama_manager.ensure_running(url):
            reason = ollama_manager.last_error() or "не найдена или не запустилась."
            print("⚠️ Ollama недоступна:", reason)
            self.last_error = (
                "Ollama не установлена. Скачайте её с сайта ollama.com."
                if "не найдена" in reason
                else "Ollama не отвечает. Запустите её или проверьте адрес в настройках."
            )
            return None
        wanted, model = model, ollama_manager.pick_model(url, model)
        if not model:
            print(f"⚠️ В Ollama нет моделей. Выполните в PowerShell: ollama pull {wanted or 'qwen3:8b'}")
            self.last_error = (f"В Ollama не установлена ни одна модель. "
                               f"Выполните в PowerShell команду ollama pull {wanted or 'qwen3:8b'}.")
            return None
        if model != wanted:
            print(f"ℹ️ Модель {wanted} не установлена, отвечает {model}.")
        # Первый запрос 8B-модели грузит её в память, поэтому таймаут увеличен.
        http_client = None
        client_entered = False
        try:
            # Локальный сервер — мимо системного прокси, без глобальной правки NO_PROXY.
            extra = {}
            http_client = ollama_manager.local_http_client(url)
            if http_client is not None:
                extra["http_client"] = http_client
            with OpenAI(base_url=url, api_key="ollama", timeout=OLLAMA_TIMEOUT,
                        max_retries=0, **extra) as client:
                client_entered = True
                return self._process_openai_compatible(client, model, user_text, max_tokens=OLLAMA_MAX_TOKENS,
                                                       save_history=save_history,
                                                       history_limit=LOCAL_HISTORY_MESSAGES,
                                                       no_think=ollama_manager.is_qwen3(model),
                                                       allow_tools=needs_tools(user_text),
                                                       local=True,
                                                       create=partial(ollama_manager.create_chat, client))
        except Exception as e:
            print(f"⚠️ Ошибка Ollama (модель {model}): {e}")
            timeout = "timeout" in type(e).__name__.lower()
            self.last_error = model_error_text(
                model,
                "timeout" if timeout else "error",
                ollama_manager.installed_models(url),
            )
            return None
        finally:
            if http_client is not None and not client_entered:
                try:
                    http_client.close()
                except Exception:
                    pass

    @staticmethod
    def _has_key(name: str, settings: dict) -> bool:
        return bool(str(settings.get(f"{name}_api_key") or "").strip()
                    or os.environ.get(f"{name.upper()}_API_KEY", "").strip())

    def process(self, user_text: str, save_history: bool = True) -> str:
        """Главная точка входа обработки запроса с поддержкой авто-выбора и fallback."""
        self.last_error = ""
        settings = load_settings()
        provider = settings.get("ai_provider", "auto").lower()

        providers = {
            "gemini": self._process_with_gemini,
            "openrouter": self._process_with_openrouter,
            "ollama": self._process_with_ollama,
        }
        order = list(providers) if provider == "auto" else [provider]
        if provider == "ollama":
            # Локальная модель не ответила или ответила неразборчиво — спрашиваем сервисы, для которых есть ключ.
            order += [name for name in ("gemini", "openrouter") if self._has_key(name, settings)]
        for name in order:
            if name not in providers or (name == "gemini" and not settings.get("gemini_enabled", True)):
                continue
            try:
                result = providers[name](user_text, settings, save_history=save_history)
            except Exception as exc:
                print(f"Ошибка подключения {name}: {exc}")
                self.last_error = "Нейросеть не ответила. Проверьте её в настройках."
                continue
            if result:
                return result
        return None


ai_brain = UniversalAIBrain()
