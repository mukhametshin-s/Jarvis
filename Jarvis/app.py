import sys

for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            try:
                _stream.reconfigure(errors="replace")
            except Exception:
                pass

import json
import os
import queue
import datetime
import threading
import time
import traceback
from pathlib import Path

from assistant.lazy import LazyModule
webview = LazyModule('webview')

# Импорт speech_recognition и PyAudio откладывается до первого обращения к микрофону.
def listen(*args, **kwargs):
    from assistant.listener import listen as implementation
    return implementation(*args, **kwargs)


def last_listen_status():
    from assistant.listener import last_listen_status as implementation
    return implementation()
from app_version import __version__
from config import (
    DEFAULT_ACTIVE_TIMEOUT, DEFAULT_WAKE_REPLY_TIMEOUT, DEFAULT_SPEECH_PAUSE_THRESHOLD,
    wake_word, wake_command, load_settings, is_yes, sanitize_settings_update,
    normalize_active_timeout, normalize_wake_reply_timeout, LOG_FILE,
)
from assistant.speech import (
    speak,
    beep,
    stop_speaking,
    is_speaking,
    activation_sound,
    error_sound,
    shutdown_sound,
    standby_sound,
    unrecognized_sound
)
from assistant.brain import no_answer_message, route_command
from assistant.reply import spoken_text
from assistant.voice_control import control_action
from assistant.commands import (
    get_help_topics_text,
    get_help_for_topic,
    get_timer_remaining,
    get_timer_label,
    timer_paused,
    shutdown_windows,
    restart_windows
)

BASE_DIR = Path(__file__).resolve().parent

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    HTML_PATH = Path(sys._MEIPASS) / "gui" / "index.html"
    if not HTML_PATH.exists():
        HTML_PATH = Path(sys.executable).resolve().parent / "gui" / "index.html"
else:
    HTML_PATH = BASE_DIR / "gui" / "index.html"

# Очередь команд из UI (текстовый ввод или клик по сфере)
command_queue = queue.Queue()
command_lock = threading.Lock()
window_lock = threading.Lock()
is_running = True
active_window = None
tray_icon = None
pending_action = None
pending_until = 0
window_visible = True
window_loaded = False
_pending_ui_dialogs = []
_ui_dialog_lock = threading.Lock()

SECRET_MASK = "••••••••"
_SECRET_KEYS = ("gemini_api_key", "openrouter_api_key")

WAKE_POLL_TIMEOUT = 0.5  # шаг опроса микрофона в спящем режиме: пробуждение без лишней задержки

dialog_active = False  # идёт голосовой диалог: микрофон ждёт команду или ответ на вопрос
stop_dialog = threading.Event()


def get_active_timeout():
    """Время ожидания команды после активации: всегда безопасные 10–15 секунд."""
    try:
        value = load_settings().get("active_timeout", DEFAULT_ACTIVE_TIMEOUT)
    except Exception:
        return DEFAULT_ACTIVE_TIMEOUT
    return normalize_active_timeout(value)


def get_wake_reply_timeout():
    """Время ожидания первой речи после слова активации или клика.

    Для старых частичных конфигов используется active_timeout как совместимый
    fallback; в обычном load_settings() новый ключ уже имеет значение 15 секунд.
    """
    try:
        settings = load_settings()
        value = settings.get(
            "wake_reply_timeout",
            settings.get("active_timeout", DEFAULT_WAKE_REPLY_TIMEOUT),
        )
    except Exception:
        return DEFAULT_WAKE_REPLY_TIMEOUT
    return normalize_wake_reply_timeout(value)


def wake_listening() -> bool:
    """Слушаем ли микрофон в фоне в ожидании слова активации (по умолчанию да).

    Фоновый режим распознаёт только слово активации: речь без него никуда
    не уходит и команд не выполняет. Выключается только в настройках.
    """
    try:
        return bool(load_settings().get("wake_word_listening", True))
    except Exception:
        return True


def return_to_idle(message=""):
    """Сфера возвращается в спящий режим: ожидание слова активации."""
    try:
        if wake_listening():
            update_ui_state("idle", message or f"Скажите «{wake_word()}».")
        else:
            update_ui_state("muted", message or "Нажмите на сферу и говорите.")
    except Exception:
        pass


def stop_listening():
    """Прекращает текущее прослушивание, даже если диалог только начинается и микрофон ещё не открыт."""
    stop_dialog.set()
    try:
        from assistant.listener import abort_listening
        abort_listening()
    except Exception:
        pass


def _clear_dialog_state():
    """Отменяет отложенное подтверждение и служебные сигналы активации."""
    global pending_action
    pending_action = None
    while not command_queue.empty():
        try:
            command_queue.get_nowait()
        except queue.Empty:
            break


def stop_session():
    """«Остановись»: речь и текущее слушание прекращаются, ассистент уходит спать.

    Спящий режим — это ожидание слова активации, а не отключённый микрофон:
    заново звать ассистента можно голосом («пятница»), клик по сфере не нужен.
    """
    _clear_dialog_state()
    stop_speaking()
    stop_listening()
    print("🔇 Сессия остановлена, возвращаюсь в спящий режим.")
    return_to_idle()


def mute_microphone():
    """Старое имя stop_session(): остановка сессии, а не блокировка микрофона."""
    return stop_session()


def shutdown_app():
    """Корректно завершает приложение: речь, значок в трее и окно."""
    global is_running
    is_running = False
    stop_speaking()
    if tray_icon:
        try:
            tray_icon.stop()
        except Exception:
            pass
    if active_window:
        try:
            active_window.destroy()
        except Exception:
            pass


# Сигнал фоновому циклу напоминаний: проверить сейчас (запуск, показ окна, трей).
reminder_wakeup = threading.Event()


def _set_window_visible(visible: bool):
    """Показывает или скрывает главное окно. Скрытое окно остаётся в трее, без всплывающих панелей."""
    global window_visible
    with window_lock:
        if not active_window:
            return
        try:
            if visible:
                active_window.show()
                window_visible = True
                reminder_wakeup.set()
            else:
                active_window.hide()
                window_visible = False
        except Exception:
            pass


def message_box(text: str, title: str = "Jarvis"):
    """Сообщение об ошибке: в приложении без консоли это единственный способ показать её."""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
    except Exception:
        print(text)


_instance_mutex = None


def acquire_single_instance() -> bool:
    """Не даёт запустить второй экземпляр: два ассистента одновременно слушали бы микрофон."""
    global _instance_mutex
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        _instance_mutex = kernel32.CreateMutexW(None, False, "Jarvis.Friday.HUD.Mutex")
        return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def update_ui_state(state: str, text: str = ""):
    """Обновляет состояние сферы и текст в UI через JavaScript."""
    if active_window:
        try:
            safe_state = json.dumps(str(state or ""), ensure_ascii=False)
            safe_text = json.dumps(text, ensure_ascii=False)
            active_window.evaluate_js(f"window.updateAssistantState({safe_state}, {safe_text});")
        except Exception:
            pass


def _append_ui_dialog(author: str, message: str):
    if not active_window:
        return
    try:
        safe_author = json.dumps(str(author), ensure_ascii=False)
        safe_message = json.dumps(str(message), ensure_ascii=False)
        now_time = datetime.datetime.now().strftime("%H:%M:%S")
        safe_time = json.dumps(now_time)
        active_window.evaluate_js(f"window.appendMessage({safe_author}, {safe_message}, {safe_time});")
    except Exception:
        pass


def set_ui_dialog(author: str, message: str):
    """Выводит реплику в поле единого диалога, не теряя её до загрузки HTML."""
    with _ui_dialog_lock:
        if not window_loaded:
            # Напоминание может прийти раньше WebView: голос уже сработал,
            # поэтому текст нужно отложить, а не молча потерять.
            _pending_ui_dialogs.append((str(author), str(message)))
            if len(_pending_ui_dialogs) > 100:
                del _pending_ui_dialogs[:-100]
            return
        _append_ui_dialog(author, message)


def _on_window_loaded():
    global window_loaded
    with _ui_dialog_lock:
        window_loaded = True
        print("✅ Интерфейс загружен.")
        pending = list(_pending_ui_dialogs)
        _pending_ui_dialogs.clear()
        for author, message in pending:
            _append_ui_dialog(author, message)


class JarvisJsApi:
    """API, доступный из JavaScript в окне интерфейса."""

    def minimize(self):
        _set_window_visible(False)

    def show_main(self):
        _set_window_visible(True)

    def close(self):
        shutdown_app()

    def stop_speech(self):
        print("⏹️ Речь прервана кнопкой СТОП в UI.")
        _clear_dialog_state()
        stop_speaking()
        stop_listening()
        return_to_idle()

    def on_sphere_clicked(self):
        """Клик по сфере — дополнительный способ активации: говорит — прерывает,
        слушает — завершает сессию, спит — активирует. Основной — слово активации."""
        if is_speaking():
            print("⏹️ Прерывание по клику на сферу.")
            _clear_dialog_state()
            stop_speaking()
            stop_listening()
            return_to_idle()
        elif dialog_active and not command_lock.locked():
            print("🔇 Сессия завершена по клику на сферу.")
            _clear_dialog_state()
            stop_listening()
            return_to_idle()
        else:
            print("⚡ Активация по клику на сферу.")
            stop_listening()  # освобождаем микрофон, если он ждёт слово активации
            if command_queue.empty():
                command_queue.put("__FORCE_WAKE__")

    def send_text(self, text: str):
        """Отправка текстовой команды из поля ввода с немедленным исполнением."""
        text = str(text or "").strip()
        if not text:
            return
        print(f"⌨️ Введена команда текстом: {text}")
        stop_speaking()
        stop_listening()

        # Немедленный запуск обработки текста в фоновом потоке
        threading.Thread(target=self._execute_text_command, args=(text,), daemon=True).start()

    def _execute_text_command(self, text: str):
        try:
            action = control_action(text)
            if action == "exit":
                stop_speaking()
                shutdown_sound()
                update_ui_state("idle", "Завершаю работу.")
                speak("Хорошо, завершаю работу.", block=True)
                shutdown_app()
                return
            if action == "sleep":
                _clear_dialog_state()
                stop_speaking()
                update_ui_state("speaking", "Поняла, до связи.")
                speak("Поняла, до связи.", block=True)
                return_to_idle()
                return
            if action == "stop":
                stop_session()
                return
            with command_lock:
                process_command(text, is_voice=False)
        except Exception:
            traceback.print_exc()
            return_to_idle("Не удалось выполнить команду.")

    def get_day_tasks(self, offset=0):
        """Задания на выбранный день окна «Задания» (0 — сегодня, 1 — завтра, …)."""
        try:
            from assistant.commands import list_day_tasks
            return list_day_tasks(offset)
        except Exception:
            traceback.print_exc()
            return {"day": "", "label": "", "offset": 0, "active_today": 0, "tasks": []}

    def add_day_task(self, text, day="", time_text=""):
        """Ручное добавление задания из окна «Задания»."""
        try:
            from assistant.commands import add_task_from_panel
            result = add_task_from_panel(text, day, time_text)
            if result.get("ok"):
                reminder_wakeup.set()
            return result
        except Exception:
            traceback.print_exc()
            return {"ok": False, "message": "Не удалось добавить задание."}

    def toggle_day_task(self, task_id):
        """Галочка в окне: задание выполнено, Джарвис озвучивает «Задание … выполнено»."""
        try:
            from assistant.commands import complete_task_by_id
            reply = complete_task_by_id(str(task_id or ""))
        except Exception:
            traceback.print_exc()
            return {"ok": False, "message": "Не удалось отметить задание."}
        if reply is None:
            return {"ok": False, "message": "Это задание уже выполнено."}
        message = str(reply)
        threading.Thread(target=_speak_quietly, args=(spoken_text(reply), message), daemon=True).start()
        return {"ok": True, "message": message}

    def get_timer_state(self):
        """Оставшееся время активного таймера для счётчика в углу окна."""
        try:
            remaining = get_timer_remaining()
            if remaining is None:
                return {"active": False, "remaining": 0, "label": "", "paused": False}
            return {"active": True, "remaining": int(remaining), "label": get_timer_label(), "paused": timer_paused()}
        except Exception:
            return {"active": False, "remaining": 0, "label": "", "paused": False}

    def get_dialog_history(self):
        """Возвращает историю недавних реплик для отображения в единой ленте диалога."""
        try:
            from assistant.memory import memory_manager
            return memory_manager.get_short_term_history()
        except Exception:
            return []

    def clear_dialog_history(self):
        """Очищает историю переписки: ленту в UI (JS) и краткосрочную память.

        Долгосрочные факты о пользователе (профиль, предпочтения) не удаляются.
        Чат Gemini сбрасывается, чтобы модель не видела очищенную историю.
        """
        try:
            from assistant.memory import memory_manager
            memory_manager.clear_short_term()
        except Exception:
            traceback.print_exc()
            return {"success": False, "error": "Не удалось очистить историю."}
        try:
            from assistant.gemini_ai import gemini_brain
            if gemini_brain.is_available():
                gemini_brain.sync_memory(reset_chat=True)
        except Exception:
            pass
        print("🧹 История переписки очищена по кнопке в интерфейсе.")
        return {"success": True}

    def get_settings(self):
        """Возвращает текущие настройки API и звука для отображения в форме настроек."""
        from config import load_settings
        settings = load_settings()
        return {
            "ai_provider": settings.get("ai_provider", "auto"),
            "gemini_api_key": SECRET_MASK if settings.get("gemini_api_key") else "",
            "gemini_model": settings.get("gemini_model", "gemini-3.5-flash-lite"),
            "openrouter_api_key": SECRET_MASK if settings.get("openrouter_api_key") else "",
            "openrouter_model": settings.get("openrouter_model", "meta-llama/llama-3.3-70b-instruct"),
            "ollama_url": settings.get("ollama_url", "http://localhost:11434/v1"),
            "ollama_model": settings.get("ollama_model", "qwen3:8b"),
            "microphone_index": settings.get("microphone_index", None),
            "speech_rate": settings.get("speech_rate", 210),
            "active_timeout": settings.get("active_timeout", DEFAULT_ACTIVE_TIMEOUT),
            "wake_reply_timeout": settings.get(
                "wake_reply_timeout", DEFAULT_WAKE_REPLY_TIMEOUT
            ),
            "listen_timeout": settings.get("listen_timeout", 30),
            "phrase_time_limit": settings.get("phrase_time_limit", 15),
            "speech_pause_threshold": settings.get(
                "speech_pause_threshold", DEFAULT_SPEECH_PAUSE_THRESHOLD
            ),
            "voice_profile": settings.get("voice_profile", "jarvis"),
            "offline_tts": settings.get("offline_tts", False),
            "alarm_sound": settings.get("alarm_sound", True),
            "alarm_sound_profile": settings.get("alarm_sound_profile", "gentle"),
            "voice_responses": settings.get("voice_responses", True),
            "wake_word_listening": settings.get("wake_word_listening", True),
            "wake_word": settings.get("wake_word", "Пятница"),
        }

    def get_audio_devices(self):
        """Возвращает список доступных микрофонов."""
        mics = []
        try:
            import speech_recognition as sr
            for idx, name in enumerate(sr.Microphone.list_microphone_names()):
                mics.append({"index": idx, "name": name})
        except Exception:
            pass
        return {"microphones": mics}

    def save_api_settings(self, new_data):
        """Сохраняет измененные настройки API и звука и обновляет конфигурацию на лету.

        Принимаются только ключи из белого списка config.sanitize_settings_update,
        значения проверяются по типам; произвольные ключи из JS отбрасываются.
        """
        from config import load_settings, save_settings
        if not isinstance(new_data, dict):
            return {"success": False, "error": "Неверный формат данных."}

        clean, errors = sanitize_settings_update(new_data)
        if errors:
            fields = ", ".join(sorted(errors))
            print(f"⚠️ Настройки не сохранены, неверные поля: {fields}")
            return {"success": False, "error": f"Неверные значения полей: {fields}.", "fields": errors}

        settings = load_settings()
        old_mic = settings.get("microphone_index")
        for secret_key in _SECRET_KEYS:
            if clean.get(secret_key) == SECRET_MASK:
                clean.pop(secret_key, None)
        settings.update(clean)
        save_settings(settings)

        if "microphone_index" in clean and clean["microphone_index"] != old_mic:
            try:
                from assistant.listener import reset_microphone
                reset_microphone()
            except Exception:
                pass

        if clean.get('offline_tts'):
            from assistant import silero
            silero.download_async()

        if any(key in clean for key in ('ai_provider', 'gemini_api_key', 'gemini_model')):
            try:
                from assistant.gemini_ai import gemini_brain
                gemini_brain._initialize()
            except Exception:
                pass

        if not (dialog_active or is_speaking() or command_lock.locked()):
            return_to_idle()  # подсказка зависит от слова активации и фонового прослушивания

        print("💾 Настройки успешно сохранены из GUI.")
        return {"success": True, "message": "Настройки успешно сохранены!"}

    def test_api_connection(self, form=None):
        from assistant.connection import check_connection
        if isinstance(form, dict):
            form = dict(form)
            saved = load_settings()
            for secret_key in _SECRET_KEYS:
                if form.get(secret_key) == SECRET_MASK:
                    form[secret_key] = saved.get(secret_key, "")
        return check_connection(form)


def voice_loop():
    """Основной рабочий поток: исключение не убивает его, сфера возвращается в ожидание."""
    while is_running:
        try:
            _voice_session()
        except Exception:
            traceback.print_exc()
            return_to_idle("Произошла ошибка. Повторите команду.")
            time.sleep(1.0)  # без паузы постоянная ошибка забила бы журнал


def _voice_session():
    """Ждёт слова активации и ведёт голосовую сессию (до выхода из программы или до первого сбоя).

    В спящем режиме микрофон слушает только слово активации; фраза без него
    отбрасывается и ничего не выполняет. После активации сессия продолжается,
    пока не прозвучит «остановись» или не истечёт таймаут тишины, а затем
    ассистент возвращается в спящий режим и снова ждёт слово активации.
    Клик по сфере — лишь дополнительный способ начать сессию.
    """
    global dialog_active
    time.sleep(1.0)  # Даем окну загрузиться
    return_to_idle()

    while is_running:
        # Если сейчас обрабатывается команда или ассистент говорит — не мешаем
        if command_lock.locked() or is_speaking():
            time.sleep(0.15)
            continue

        background = wake_listening()
        first_command = None
        try:
            queued_command = command_queue.get(block=not background, timeout=0.5)
            # Клик по сфере только открывает сессию; служебный сигнал не является
            # текстовой командой и не должен уходить в process_command().
            first_command = None if queued_command == "__FORCE_WAKE__" else queued_command
        except queue.Empty:
            if not background:
                continue
            text = listen(timeout=WAKE_POLL_TIMEOUT)
            first_command = wake_command(text) if text else None
            if first_command is None:
                continue  # фоновая речь без слова активации — не команда

        stop_dialog.clear()
        dialog_active = True
        try:
            if _voice_dialog(first_command) == "exit":
                return
        finally:
            dialog_active = False


def _voice_dialog(first_command=None):
    """Голосовая сессия после активации: команды следуют друг за другом.

    Сессия завершается словом «остановись» и его синонимами, таймаутом тишины
    (по умолчанию 15 с после активации или последней команды) или выходом
    из программы. Возвращает "exit", если попросили закрыть программу.
    """
    print("\n⚡ Сфера Джарвиса активирована!")
    initial_wake_reply = not first_command
    update_ui_state(
        "listening",
        "Слушаю... говорите команду" if initial_wake_reply else "Слушаю вас...",
    )
    if initial_wake_reply:
        activation_sound()

    # После wake word даём отдельные 15 секунд на первую фразу. Шум,
    # нераспознанная речь и досрочный timeout не завершают ожидание раньше срока.
    timeout_budget = (
        get_wake_reply_timeout() if initial_wake_reply else get_active_timeout()
    )
    deadline = time.monotonic() + timeout_budget
    fresh_wait = True
    command = first_command
    first_reply_pending = initial_wake_reply
    while is_running and not command_lock.locked() and not stop_dialog.is_set():
        if not command:
            if fresh_wait:
                remaining = timeout_budget
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    stop_speaking()
                    standby_sound()
                    return_to_idle()
                    speak("Возвращаюсь в режим ожидания.", block=True)
                    return
            fresh_wait = False
            command = listen(timeout=remaining)
            if command_lock.locked() or stop_dialog.is_set():
                return  # экран уже обновил тот, кто прервал диалог

        if not command:
            status = last_listen_status()
            if status == "aborted":
                return
            remaining = deadline - time.monotonic()
            if remaining > 0:
                # listen() может завершиться раньше дедлайна из-за шума,
                # ошибки драйвера или короткого внутреннего timeout. Продолжаем
                # ждать оставшееся время вместо мгновенного «не расслышала».
                if status == "unrecognized" and not first_reply_pending:
                    unrecognized_sound()
                    update_ui_state("listening", "Не расслышала, повторите...")
                    time.sleep(min(0.05, remaining))
                elif status == "error":
                    time.sleep(min(0.1, remaining))
                else:
                    time.sleep(min(0.1, remaining))
                continue
            # Тишина дольше таймаута — возвращаемся в спящий режим, ждём «пятницу»
            stop_speaking()
            standby_sound()
            return_to_idle()
            speak("Возвращаюсь в режим ожидания.", block=True)
            return

        action = control_action(command)
        if action == "exit":
            stop_speaking()
            shutdown_sound()
            update_ui_state("idle", "Завершаю работу.")
            speak("Хорошо, завершаю работу.", block=True)
            shutdown_app()
            return "exit"
        if action == "sleep":
            _clear_dialog_state()
            stop_speaking()
            update_ui_state("speaking", "Поняла, до связи.")
            speak("Поняла, до связи.", block=True)
            return_to_idle()
            standby_sound()
            return
        if action == "stop":
            stop_session()
            standby_sound()
            return

        if wake_command(command) == "":  # сказали только «Пятница» — ждём саму команду
            command = None
            first_reply_pending = True
            timeout_budget = get_wake_reply_timeout()
            deadline = time.monotonic() + timeout_budget
            fresh_wait = True
            update_ui_state("listening", "Слушаю... говорите команду")
            continue

        first_reply_pending = False
        with command_lock:
            process_command(command, is_voice=True)
        command = None
        # Сессия продолжается: сбрасываем таймаут тишины и ждём следующую
        # команду, пока не прозвучит «остановись» или не истечёт тишина.
        timeout_budget = get_active_timeout()
        deadline = time.monotonic() + timeout_budget
        fresh_wait = True
        if pending_action:
            # Ассистент задал вопрос («Вы уверены?») — ждём ответ без повторной активации.
            update_ui_state("listening", "Жду ответ...")
        else:
            update_ui_state("listening", "Слушаю вас...")


def _create_tray_image():
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (2, 6, 13, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, 60, 60), fill=(6, 18, 36, 255), outline=(0, 229, 255, 255), width=4)
    draw.ellipse((18, 18, 46, 46), fill=(0, 229, 255, 220))
    return img


def _speak_quietly(spoken, shown):
    """Озвучивает и показывает реплику из окна (отметка задания)."""
    set_ui_dialog("ПЯТНИЦА ⚡", shown)
    try:
        with command_lock:
            speak(spoken, block=True)
    except Exception:
        traceback.print_exc()


def _deliver_due_reminders():
    """Озвучивает и показывает наступившие напоминания. Если Джарвис сейчас занят — позже."""
    from assistant.commands import pop_due_reminders, reminder_message

    if not command_lock.acquire(blocking=False):
        return
    try:
        for task in pop_due_reminders():
            message = reminder_message(task)
            set_ui_dialog("ПЯТНИЦА ⚡", str(message))
            speak(spoken_text(message), block=True)
    finally:
        command_lock.release()


def _reminder_loop():
    """Фоновая проверка напоминаний: каждые 20 секунд и сразу по сигналу (запуск, окно, трей)."""
    time.sleep(3)
    while True:
        try:
            _deliver_due_reminders()
        except Exception:
            traceback.print_exc()
        reminder_wakeup.wait(timeout=20)
        reminder_wakeup.clear()


def _start_tray_icon(api: JarvisJsApi):
    global tray_icon
    try:
        import pystray

        def toggle_window(icon=None, item=None):
            _set_window_visible(not window_visible)
            reminder_wakeup.set()

        def activate_assistant(icon=None, item=None):
            if not window_visible:
                _set_window_visible(True)
            reminder_wakeup.set()
            api.on_sphere_clicked()

        def quit_app(icon=None, item=None):
            api.close()

        menu = pystray.Menu(
            pystray.MenuItem("Показать / скрыть", toggle_window, default=True),
            pystray.MenuItem("Слушать / не слушать", activate_assistant),
            pystray.MenuItem("Выход", quit_app),
        )
        tray_icon = pystray.Icon("FridayAssistant", _create_tray_image(), "F.R.I.D.A.Y.", menu)
        threading.Thread(target=tray_icon.run, daemon=True).start()
    except Exception as e:
        print(f"⚠️ Не удалось запустить иконку в трее: {e}")


def process_command(command: str, is_voice: bool = False):
    """Выполняет команду; любое исключение логируется, а сфера возвращается в ожидание."""
    global pending_action
    try:
        _process_command(command, is_voice)
    except Exception:
        traceback.print_exc()
        pending_action = None  # зависшее подтверждение не должно сработать на следующей фразе
        try:
            error_sound()
        except Exception:
            pass
        return_to_idle("Не удалось выполнить команду.")


def _process_command(command: str, is_voice: bool = False):
    """Обрабатывает фразу с приоритетом локальных команд, обновляя сферу."""
    global pending_action, pending_until

    stripped = wake_command(command)
    if stripped is not None:
        command = stripped

    if not command:
        speak("Да, я слушаю.", block=True)
        return_to_idle()
        return

    # Если команда пришла голосом, добавляем в ленту диалога
    if is_voice:
        set_ui_dialog("ВЫ 🎙", command)

    # Обработка ожидающего подтверждения (выключение/перезагрузка/справка)
    if time.monotonic() >= pending_until:
        pending_action = None
    if pending_action:
        action = pending_action
        pending_action = None
        if action == "help":
            response = get_help_for_topic(command)
            beep()
            update_ui_state("speaking", response)
            set_ui_dialog("ПЯТНИЦА ⚡", response)
            speak(response, block=True)
            return_to_idle()
            return
        if action in ("shutdown", "restart"):
            if is_yes(command):
                shutdown_sound()
                msg = "Выключаю компьютер." if action == "shutdown" else "Перезагружаю компьютер."
                update_ui_state("speaking", msg)
                set_ui_dialog("ПЯТНИЦА ⚡", msg)
                speak(msg, block=True)
                if shutdown_windows() if action == "shutdown" else restart_windows():
                    return
                # Команда не сработала: честно говорим об этом и возвращаем сферу в ожидание.
                error_sound()
                msg = "Не удалось выключить компьютер." if action == "shutdown" else "Не удалось перезагрузить компьютер."
            else:
                msg = "Отмена."
            update_ui_state("speaking", msg)
            set_ui_dialog("ПЯТНИЦА ⚡", msg)
            speak(msg, block=True)
            return_to_idle()
            return

    update_ui_state("thinking", "Пятница думает...")

    response = route_command(command)

    if response in ["__HELP_TOPICS__", "__CONFIRM_SHUTDOWN__", "__CONFIRM_RESTART__"]:
        pending_until = time.monotonic() + 30
        if response == "__CONFIRM_SHUTDOWN__":
            pending_action = "shutdown"
            response = "Вы уверены, что хотите выключить компьютер? Скажите да или нет."
        elif response == "__CONFIRM_RESTART__":
            pending_action = "restart"
            response = "Вы уверены, что хотите перезагрузить компьютер? Скажите да или нет."
        else:
            pending_action = "help"
            response = get_help_topics_text() + " На какую тему показать команды?"

    if response:
        beep()
        update_ui_state("speaking", response)
        set_ui_dialog("ПЯТНИЦА ⚡", response)
        speak(spoken_text(response), block=True)
    else:
        error_sound()
        msg = no_answer_message()
        update_ui_state("speaking", msg)
        set_ui_dialog("ПЯТНИЦА ⚡", msg)
        speak(msg, block=True)

    # После завершения текстовой команды возвращаем сферу в режим ожидания.
    # В голосовом диалоге следующее состояние (listening) выставит цикл _voice_session.
    if not is_voice:
        return_to_idle()


WEBVIEW2_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"


def main():
    global active_window, window_loaded

    window_loaded = False
    if not acquire_single_instance():
        message_box("Jarvis уже запущен. Значок ассистента находится в области уведомлений рядом с часами.")
        return

    print(f"🚀 Запуск Jarvis {__version__} (F.R.I.D.A.Y.)...")

    api = JarvisJsApi()
    active_window = webview.create_window(
        title="FRIDAY // STARK OS",
        url=str(HTML_PATH),
        js_api=api,
        width=490,
        height=700,
        resizable=False,
        frameless=True,
        easy_drag=True,
        on_top=True,
        background_color="#02060d"
    )

    active_window.events.loaded += _on_window_loaded

    # Никакого сетевого I/O или прогрева TTS на потоке GUI. Всё начинается после загрузки окна.
    def background_startup():
        try:
            from assistant.ollama_manager import warm_up_async
            warm_up_async(load_settings())
        except Exception:
            traceback.print_exc()
        try:
            from assistant.app_launcher import warm_up_async as warm_up_programs
            warm_up_programs()
        except Exception:
            traceback.print_exc()
        try:
            from assistant.memory import memory_manager
            memory_manager._ensure_memory_files()
        except Exception:
            traceback.print_exc()

    def start_background():
        threading.Thread(target=background_startup, name='Jarvis background', daemon=True).start()
        threading.Thread(target=voice_loop, name='Jarvis voice', daemon=True).start()
        threading.Thread(target=_reminder_loop, name='Jarvis reminders', daemon=True).start()
        threading.Thread(target=_start_tray_icon, args=(api,), name='Jarvis tray', daemon=True).start()

    active_window.events.loaded += start_background

    # Запуск оконного цикла GUI. Без WebView2 pywebview иначе откатывается к устаревшему
    # движку Internet Explorer, и интерфейс отображается неправильно.
    try:
        webview.start(gui="edgechromium", debug=False)
    except Exception:
        traceback.print_exc()
        shutdown_app()
        message_box(
            "Не удалось открыть окно Jarvis.\n\nУстановите Microsoft Edge WebView2 Runtime:\n"
            f"{WEBVIEW2_URL}\n\nПодробности записаны в журнал:\n{LOG_FILE or 'консоль'}"
        )


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        message_box(f"Jarvis аварийно завершился.\n\nЖурнал: {LOG_FILE or 'консоль'}")
    finally:
        shutdown_app()
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        if any(not t.daemon for t in threading.enumerate() if t is not threading.current_thread()):
            os._exit(0)
