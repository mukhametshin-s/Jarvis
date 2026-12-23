import json
import os
import re

from config import load_settings
from assistant.memory import memory_manager
from assistant.tools import OPENAI_TOOLS_SCHEMA, TOOL_DISPATCHER

_MARKDOWN_RE = re.compile(r"[*#`_~]+|\[([^\]]+)\]\([^)]+\)")


def _clean_tts_text(text: str) -> str:
    return _MARKDOWN_RE.sub(lambda m: m.group(1) or "", text).strip()

# Таймауты (секунды) и число повторов HTTP-клиентов OpenAI-совместимых провайдеров.
OPENROUTER_TIMEOUT = 30.0
OLLAMA_TIMEOUT = 180.0  # первый запрос 8B-модели грузит её в память
CLIENT_MAX_RETRIES = 1

SYSTEM_PROMPT = """Ты — Пятница (Friday), персональный голосовой ассистент пользователя на компьютере Windows.
Твоя цель — мгновенно и точно помогать пользователю: выполнять команды управления компьютером и отвечать на любые вопросы.
Характер: умная, тактичная, лаконичная, слегка ироничная помощница (как Пятница Тони Старка).

ВАЖНЫЕ ПРАВИЛА:
1. Твои ответы произносятся вслух голосовым движком (TTS). Отвечай максимально кратко, живо и естественно (1-2 предложения).
2. НЕ используй markdown-разметку (*, #, `, _), смайлики и списки — только чистый текст для озвучивания.
3. Если запрос пользователя подразумевает действие на компьютере (открыть программу или сайт, закрыть, найти файл, найти в интернете, погода, убавить звук, скриншот, таймер, статус ПК и т.д.) — ОБЯЗАТЕЛЬНО вызывай соответствующий инструмент (tool).
4. НИКОГДА не утверждай, что действие выполнено (открыла, запустила, нашла, закрыла, поставила, изменила звук и т.д.), если в этом же запросе НЕ был вызван инструмент и НЕ получено подтверждение успеха. Если инструмент вернул ошибку или не подходит — честно скажи об этом.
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


class UniversalAIBrain:
    """Универсальный мозг ассистента с поддержкой Gemini, OpenRouter и Ollama."""

    def __init__(self):
        self.max_history = 10

    def _get_system_prompt(self) -> str:
        return SYSTEM_PROMPT + memory_manager.get_system_prompt_context()

    def _build_openai_messages(self, user_text: str) -> list:
        """Собирает системный промпт с долгосрочной памятью + скользящую краткосрочную историю."""
        messages = [{"role": "system", "content": self._get_system_prompt()}]
        recent_history = memory_manager.get_short_term_history()
        for turn in recent_history[-(self.max_history * 2):]:
            r = turn.get("role")
            c = turn.get("content")
            if r in ["user", "assistant"] and c:
                messages.append({"role": r, "content": c})

        messages.append({"role": "user", "content": user_text})
        return messages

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
                                   no_think: bool = False):
        messages = self._build_openai_messages(user_text)
        if no_think:
            # Qwen3: отключаем длинные рассуждения, иначе они съедают лимит токенов.
            messages[0]["content"] += "\n/no_think"
        resp = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=OPENAI_TOOLS_SCHEMA,
            tool_choice="auto",
            temperature=0.7,
            max_tokens=max_tokens,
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
                followup = client.chat.completions.create(
                    model=model,
                    messages=messages,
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

        if tool_results:
            failed = [tr["content"] for tr in tool_results if tool_result_failed(tr["content"])]
            if failed and not response_has_honest_refusal(clean_text):
                print(f"⚠️ ИИ скрыл ошибку инструмента, возвращаю реальный результат: {failed}")
                clean_text = _clean_tts_text(" ".join(failed))
        elif looks_like_fake_action_claim(user_text, clean_text):
            print(f"⚠️ Перехвачен ответ без вызова инструмента на '{user_text}': {clean_text}")
            clean_text = FAKE_ACTION_FALLBACK

        if save_history:
            memory_manager.add_message("user", user_text)
            memory_manager.add_message("assistant", clean_text)
        return clean_text

    def _process_with_gemini(self, user_text: str, settings: dict, save_history: bool = True):
        from assistant.gemini_ai import gemini_brain
        if gemini_brain.is_available():
            return gemini_brain.process(user_text, save_history=save_history)
        return None

    def _process_with_openrouter(self, user_text: str, settings: dict, save_history: bool = True):
        api_key = (settings.get("openrouter_api_key") or "").strip() or os.environ.get("OPENROUTER_API_KEY", "").strip()
        if not api_key:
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
            return None

    def _process_with_ollama(self, user_text: str, settings: dict, save_history: bool = True):
        from openai import OpenAI
        from assistant import ollama_manager
        url = settings.get("ollama_url", "http://localhost:11434/v1")
        model = settings.get("ollama_model", "qwen3:8b")
        # Сервер Ollama запускается автоматически, если он локальный и ещё не работает.
        if not ollama_manager.ensure_running(url):
            print("⚠️ Ollama недоступна:", ollama_manager.last_error() or "не найдена или не запустилась.")
            return None
        if not ollama_manager.has_model(url, model):
            print(f"⚠️ Модель {model} не установлена. Выполните в PowerShell: ollama pull {model}")
            return None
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
                        max_retries=CLIENT_MAX_RETRIES, **extra) as client:
                client_entered = True
                return self._process_openai_compatible(client, model, user_text, max_tokens=300,
                                                       save_history=save_history,
                                                       no_think=ollama_manager.is_qwen3(model))
        except Exception as e:
            print(f"⚠️ Ошибка Ollama (проверьте, запущена ли программа Ollama): {e}")
            return None
        finally:
            if http_client is not None and not client_entered:
                try:
                    http_client.close()
                except Exception:
                    pass

    def process(self, user_text: str, save_history: bool = True) -> str:
        """Главная точка входа обработки запроса с поддержкой авто-выбора и fallback."""
        settings = load_settings()
        provider = settings.get("ai_provider", "auto").lower()

        providers = {
            "gemini": self._process_with_gemini,
            "openrouter": self._process_with_openrouter,
            "ollama": self._process_with_ollama,
        }
        for name in (providers if provider == "auto" else [provider]):
            if name not in providers or (name == "gemini" and not settings.get("gemini_enabled", True)):
                continue
            try:
                result = providers[name](user_text, settings, save_history=save_history)
            except Exception as exc:
                print(f"Ошибка подключения {name}: {exc}")
                continue
            if result:
                return result
        return None


ai_brain = UniversalAIBrain()
