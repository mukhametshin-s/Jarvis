import os
from google import genai
from google.genai import types

from config import load_settings
from assistant.memory import memory_manager
from assistant.tools import ALL_TOOLS

SYSTEM_INSTRUCTION = """Ты — Пятница (Friday), персональный голосовой ассистент пользователя на компьютере Windows.
Твоя цель — мгновенно и точно помогать пользователю в любых делах: выполнять команды управления компьютером и отвечать на любые вопросы.
Характер: вежливая, сообразительная, лаконичная, слегка ироничная и преданная помощница (как Пятница Тони Старка).

КРИТИЧЕСКИЕ ПРАВИЛА:
1. Твои ответы будут произнесены вслух голосовым движком (TTS). Поэтому отвечай максимально кратко, живо и естественно (1-2 предложения).
2. НЕ используй списки, markdown-символы (*, #, `, _, []), смайлики и таблицы — только чистый текст для озвучивания.
3. Если запрос пользователя подразумевает действие на компьютере (открыть приложение, закрыть окно, найти файл, узнать погоду, поставить таймер, сделать скриншот, найти видео/музыку, убавить/прибавить звук, узнать статус ПК, заблокировать и т.д.) — ОБЯЗАТЕЛЬНО вызывай соответствующую функцию (tool).
4. Если пользователь задает общий вопрос (о мире, науке, погоде, фактах, советах, программировании) или просто беседует — дай умный, точный и лаконичный ответ.
"""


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
        self.client = None
        self.chat = None
        self.model_name = "gemini-3.5-flash-lite"
        self._initialize()

    def _get_api_key(self) -> str:
        key = load_settings().get("gemini_api_key", "").strip()
        return key or os.environ.get("GEMINI_API_KEY", "").strip()

    def _build_config(self):
        full_prompt = SYSTEM_INSTRUCTION + memory_manager.get_system_prompt_context()
        return types.GenerateContentConfig(
            tools=ALL_TOOLS,
            system_instruction=full_prompt,
            temperature=0.7,
        )

    def _initialize(self):
        api_key = self._get_api_key()
        if not api_key:
            self.client = None
            self.chat = None
            return

        try:
            settings = load_settings()
            self.model_name = settings.get("gemini_model", "gemini-3.5-flash-lite")
            self.client = genai.Client(api_key=api_key)
            self.chat = self.client.chats.create(
                model=self.model_name,
                config=self._build_config(),
            )
            print(f"✨ Gemini Brain успешно инициализирован (модель: {self.model_name}).")
        except Exception as e:
            print(f"⚠️ Ошибка инициализации Gemini Brain: {e}")
            self.client = None
            self.chat = None

    def sync_memory(self, reset_chat: bool = False):
        """Обновляет системный промпт или сбрасывает чат после изменения памяти."""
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
        return self.client is not None and self.chat is not None

    def process(self, user_text: str, save_history: bool = True) -> str:
        """
        Обрабатывает фразу пользователя через Gemini.
        Автоматически вызывает необходимые инструменты и возвращает итоговый ответ для синтеза речи.
        """
        if not self.is_available():
            self._initialize()
            if not self.is_available():
                return None

        try:
            response = self.chat.send_message(user_text)
            text = (response.text or "").strip()
            text = text.replace("*", "").replace("#", "").replace("`", "")
            final_text = text if text else "Команда выполнена."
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
