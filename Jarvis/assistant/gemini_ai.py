import os
import re
import threading
from google import genai
from google.genai import types

from config import load_settings
from assistant.ai_brain import (
    FAKE_ACTION_FALLBACK,
    KNOWLEDGE_PROMPT,
    KNOWLEDGE_TEMPERATURE,
    KNOWLEDGE_HISTORY_MESSAGES,
    TEMPERATURE,
    is_knowledge_question,
    looks_like_fake_action_claim,
    response_has_honest_refusal,
    tool_result_failed,
)
from assistant.memory import memory_manager
from assistant.tools import ALL_TOOLS

GEMINI_TIMEOUT_MS = 30_000
_MARKDOWN_RE = re.compile(r"[*#`_~]+|\[([^\]]+)\]\([^)]+\)")
_LOCK_INIT_GUARD = threading.Lock()


def _clean_tts_text(text: str) -> str:
    return _MARKDOWN_RE.sub(lambda m: m.group(1) or "", text).strip()

SYSTEM_INSTRUCTION = """Ты — Пятница (Friday), персональный голосовой ассистент пользователя на компьютере Windows.
Твоя цель — мгновенно и точно помогать пользователю в любых делах: выполнять команды управления компьютером и отвечать на любые вопросы.
Характер: вежливая, сообразительная, лаконичная, слегка ироничная и преданная помощница (как Пятница Тони Старка).

КРИТИЧЕСКИЕ ПРАВИЛА:
1. Твои ответы будут произнесены вслух голосовым движком (TTS). Поэтому отвечай на русском языке, кратко, живо и естественно (1-2 предложения, для объяснений до 4).
2. НЕ используй списки, markdown-символы (*, #, `, _, []), смайлики и таблицы — только чистый текст для озвучивания.
3. Если запрос пользователя подразумевает действие на компьютере (открыть приложение или сайт, закрыть окно, найти файл, найти в интернете, узнать погоду, поставить таймер, сделать скриншот, найти видео/музыку, убавить/прибавить звук, узнать статус ПК, заблокировать и т.д.) — ОБЯЗАТЕЛЬНО вызывай соответствующую функцию (tool).
4. Если пользователь задает общий вопрос (о мире, науке, погоде, фактах, советах, программировании) или просто беседует — дай умный, точный и лаконичный ответ.
5. НИКОГДА не утверждай, что выполнила действие на компьютере, если в этом же запросе НЕ вызвала инструмент и НЕ получила от него подтверждение успеха. Если инструмент вернул ошибку или недоступен — честно скажи об этом.
6. Сообщай только достоверные, общепринятые факты. Не придумывай термины, причины и числа. Если точно не знаешь — так и скажи.
"""


def _extract_tool_responses(response) -> list:
    """Извлекает строковые результаты реально вызванных инструментов из ответа Gemini."""
    history = getattr(response, "automatic_function_calling_history", None) or []
    results = []
    for item in history:
        parts = getattr(item, "parts", None) or []
        for part in parts:
            fn_resp = getattr(part, "function_response", None)
            if fn_resp is None:
                continue
            payload = getattr(fn_resp, "response", None)
            if isinstance(payload, dict):
                text = str(payload.get("result") or payload.get("error") or payload).strip()
            else:
                text = str(payload or "").strip()
            if text:
                results.append(text)
    return results


AUTH_ERROR_CODES = (401, 403)
AUTH_ERROR_STATUSES = ("UNAUTHENTICATED", "PERMISSION_DENIED")


def is_auth_error(error) -> bool:
    """Ошибка авторизации Gemini API: HTTP 401/403 (ключ неверен, отозван или без доступа)."""
    for attr in ("code", "status_code"):
        code = getattr(error, attr, None)
        if isinstance(code, int) and not isinstance(code, bool) and code in AUTH_ERROR_CODES:
            return True
    status = getattr(error, "status", None)
    return isinstance(status, str) and status.upper() in AUTH_ERROR_STATUSES


class GeminiBrain:
    def __init__(self):
        self._lock = threading.RLock()
        self.client = None
        self.chat = None
        self.model_name = "gemini-3.5-flash-lite"
        self._initialize()

    def _get_lock(self):
        lock = getattr(self, "_lock", None)
        if lock is None:
            with _LOCK_INIT_GUARD:
                lock = getattr(self, "_lock", None)
                if lock is None:
                    lock = threading.RLock()
                    self._lock = lock
        return lock

    def _get_api_key(self) -> str:
        key = load_settings().get("gemini_api_key", "").strip()
        return key or os.environ.get("GEMINI_API_KEY", "").strip()

    def _build_config(self, knowledge: bool = False, followup: bool = False):
        if knowledge:
            # Отдельный чат без инструментов: для продолжения передаём только короткую историю из памяти.
            prompt = KNOWLEDGE_PROMPT
            if followup:
                prompt += '\nЭто короткая реплика к предыдущему ответу. Продолжи конкретную тему из истории, не пересказывай всё сначала. Если тема неясна — уточни, о чём речь.'
            return types.GenerateContentConfig(
                tools=None,
                system_instruction=prompt,
                temperature=KNOWLEDGE_TEMPERATURE,
            )
        full_prompt = SYSTEM_INSTRUCTION + memory_manager.get_system_prompt_context()
        return types.GenerateContentConfig(
            tools=ALL_TOOLS,
            system_instruction=full_prompt,
            temperature=TEMPERATURE,
        )

    @staticmethod
    def _close_client(client):
        close = getattr(client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass

    def _initialize(self):
        with self._get_lock():
            old_client = self.client
            api_key = self._get_api_key()
            if not api_key:
                self.client = None
                self.chat = None
                self._close_client(old_client)
                return

            try:
                settings = load_settings()
                self.model_name = settings.get("gemini_model", "gemini-3.5-flash-lite")
                http_options = types.HttpOptions(timeout=GEMINI_TIMEOUT_MS)
                self.client = genai.Client(api_key=api_key, http_options=http_options)
                self.chat = self.client.chats.create(
                    model=self.model_name,
                    config=self._build_config(),
                )
                print(f"✨ Gemini Brain успешно инициализирован (модель: {self.model_name}).")
            except Exception as e:
                print(f"⚠️ Ошибка инициализации Gemini Brain: {e}")
                self.client = None
                self.chat = None
            finally:
                if old_client is not None and old_client is not self.client:
                    self._close_client(old_client)

    def sync_memory(self, reset_chat: bool = False):
        """Обновляет системный промпт или сбрасывает чат после изменения памяти."""
        with self._get_lock():
            if not self.client:
                return
            if reset_chat or self.chat is None:
                self.chat = self.client.chats.create(
                    model=self.model_name,
                    config=self._build_config(),
                )
            else:
                history = self.chat.get_history()
                self.chat = self.client.chats.create(
                    model=self.model_name,
                    config=self._build_config(),
                    history=history,
                )

    def is_available(self) -> bool:
        with self._get_lock():
            return self.client is not None and self.chat is not None

    def process(self, user_text: str, save_history: bool = True) -> str:
        """
        Обрабатывает фразу пользователя через Gemini.
        Автоматически вызывает необходимые инструменты и возвращает итоговый ответ для синтеза речи.
        """
        with self._get_lock():
            if not self.is_available():
                self._initialize()
                if not self.is_available():
                    return None
            from assistant.planner import is_followup
            followup = is_followup(user_text)
            if is_knowledge_question(user_text) or followup:
                # Постоянный чат с инструментами не должен влиять на точность фактов.
                # Для коротких уточнений переносим только последние реплики из общей памяти.
                kwargs = {}
                if followup:
                    history = memory_manager.get_short_term_history()[-KNOWLEDGE_HISTORY_MESSAGES:]
                    if history and history[0].get('role') != 'user':
                        history = history[1:]
                    if history and history[-1].get('role') != 'assistant':
                        history = history[:-1]
                    if history:
                        kwargs['history'] = [types.Content(role='model' if turn['role'] == 'assistant' else 'user',
                                                            parts=[types.Part(text=turn['content'])]) for turn in history]
                chat = self.client.chats.create(
                    model=self.model_name,
                    config=self._build_config(knowledge=True, followup=followup),
                    **kwargs,
                )
            else:
                chat = self.chat

        try:
            response = chat.send_message(user_text)
            tool_outputs = _extract_tool_responses(response)
            text = _clean_tts_text(response.text or "")
            if not text:
                if not tool_outputs:
                    return None  # пустой ответ: пусть попробует следующий провайдер
                final_text = _clean_tts_text(" ".join(tool_outputs))
            elif tool_outputs:
                failed = [out for out in tool_outputs if tool_result_failed(out)]
                if failed and not response_has_honest_refusal(text):
                    print(f"⚠️ Gemini скрыл ошибку инструмента, возвращаю реальный результат: {failed}")
                    final_text = _clean_tts_text(" ".join(failed))
                else:
                    final_text = text
            elif looks_like_fake_action_claim(user_text, text):
                print(f"⚠️ Перехвачен ответ Gemini без вызова инструмента на '{user_text}': {text}")
                final_text = FAKE_ACTION_FALLBACK
            else:
                final_text = text
            if save_history:
                memory_manager.add_message("user", user_text)
                memory_manager.add_message("assistant", final_text)
            return final_text
        except Exception as e:
            print(f"⚠️ Ошибка вызова Gemini API: {e}")
            # Клиент и чат пересоздаются только при отказе в доступе (ключ могли заменить).
            # Сеть, лимиты и прочие сбои историю чата стирать не должны.
            if is_auth_error(e):
                try:
                    self._initialize()
                except Exception:
                    pass
            return None


gemini_brain = GeminiBrain()
