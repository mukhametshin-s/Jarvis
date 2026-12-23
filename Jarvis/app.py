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
import re
import datetime
import threading
import time
import traceback
from pathlib import Path

import webview

from assistant.listener import listen, last_listen_status
from app_version import __version__
from config import wake_word, wake_command, load_settings, is_yes, sanitize_settings_update, LOG_FILE
from assistant.speech import (
    speak,
    beep,
    stop_speaking,
    is_speaking,
    activation_sound,
    error_sound,
    shutdown_sound
)
from assistant.brain import no_answer_message, route_command
from assistant.commands import (
    get_help_topics_text,
    get_help_for_topic,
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

SECRET_MASK = "••••••••"
_SECRET_KEYS = ("gemini_api_key", "openrouter_api_key")

EXIT_WORDS = ["выключись", "заверши работу", "выход из программы", "закройся"]
SLEEP_WORDS = ["отбой", "пока", "до свидания", "хватит", "спасибо пока", "спи", "усни"]
INTERRUPT_WORDS = ["стоп", "стой", "замолчи", "молчи", "тихо", "погоди"]
DEFAULT_ACTIVE_TIMEOUT = 30


def _normalize_phrase(text: str) -> str:
    cleaned = re.sub(r"[.,!?;:—\-]+", " ", str(text or "").lower())
    return " ".join(cleaned.split())


def get_active_timeout():
    """Время ожидания команды в активном режиме; читается из настроек при каждом ожидании."""
    try:
        value = load_settings().get("active_timeout", DEFAULT_ACTIVE_TIMEOUT)
    except Exception:
        return DEFAULT_ACTIVE_TIMEOUT
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return DEFAULT_ACTIVE_TIMEOUT
    return value


def return_to_idle(message="Ожидаю команду..."):
    """Сфера возвращается в режим ожидания, даже если после сбоя что-то ещё не работает."""
    try:
        update_ui_state("idle", message)
    except Exception:
        pass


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


def set_ui_dialog(author: str, message: str):
    """Выводит реплику в поле единого диалога."""
    if active_window:
        try:
            safe_author = json.dumps(author, ensure_ascii=False)
            safe_message = json.dumps(message, ensure_ascii=False)
            now_time = datetime.datetime.now().strftime("%H:%M:%S")
            safe_time = json.dumps(now_time)
            active_window.evaluate_js(f"window.appendMessage({safe_author}, {safe_message}, {safe_time});")
        except Exception:
            pass


class JarvisJsApi:
    """API, доступный из JavaScript в окне интерфейса."""

    def minimize(self):
        global window_visible
        with window_lock:
            if not active_window:
                return
            try:
                if tray_icon:
                    active_window.hide()
                    window_visible = False
                else:
                    active_window.minimize()
            except Exception:
                pass

    def close(self):
        shutdown_app()

    def stop_speech(self):
        print("⏹️ Речь прервана кнопкой СТОП в UI.")
        stop_speaking()
        try:
            from assistant.listener import abort_listening
            abort_listening()
        except Exception:
            pass
        update_ui_state("idle", "Речь прервана.")

    def on_sphere_clicked(self):
        """Клик по сфере: если говорила — прерывает, если спала — активирует."""
        if is_speaking():
            print("⏹️ Прерывание по клику на сферу.")
            stop_speaking()
            try:
                from assistant.listener import abort_listening
                abort_listening()
            except Exception:
                pass
            update_ui_state("idle", "Речь прервана.")
        else:
            print("⚡ Активация по клику на сферу.")
            try:
                from assistant.listener import abort_listening
                abort_listening()
            except Exception:
                pass
            command_queue.put("__FORCE_WAKE__")

    def send_text(self, text: str):
        """Отправка текстовой команды из поля ввода с немедленным исполнением."""
        text = str(text or "").strip()
        if not text:
            return
        print(f"⌨️ Введена команда текстом: {text}")
        stop_speaking()
        try:
            from assistant.listener import abort_listening
            abort_listening()
        except Exception:
            pass

        # Немедленный запуск обработки текста в фоновом потоке
        threading.Thread(target=self._execute_text_command, args=(text,), daemon=True).start()

    def _execute_text_command(self, text: str):
        try:
            normalized = _normalize_phrase(text)
            if normalized in EXIT_WORDS:
                stop_speaking()
                shutdown_sound()
                update_ui_state("idle", "Завершаю работу.")
                speak("Хорошо, завершаю работу.", block=True)
                shutdown_app()
                return
            if normalized in SLEEP_WORDS:
                stop_speaking()
                update_ui_state("idle", "Поняла, до связи.")
                speak("Поняла, до связи.", block=True)
                return
            if normalized in INTERRUPT_WORDS:
                stop_speaking()
                return_to_idle("Речь прервана.")
                return
            with command_lock:
                process_command(text, is_voice=False)
        except Exception:
            traceback.print_exc()
            return_to_idle("Не удалось выполнить команду.")

    def get_dialog_history(self):
        """Возвращает историю недавних реплик для отображения в единой ленте диалога."""
        try:
            from assistant.memory import memory_manager
            return memory_manager.get_short_term_history()
        except Exception:
            return []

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
            "voice_profile": settings.get("voice_profile", "jarvis"),
            "voice_responses": settings.get("voice_responses", True),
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

        try:
            from assistant.gemini_ai import gemini_brain
            gemini_brain._initialize()
        except Exception:
            pass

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
            return_to_idle("Произошла ошибка. Ожидаю команду...")
            time.sleep(1.0)  # без паузы постоянная ошибка забила бы журнал


def _voice_session():
    """Распознавание речи и диалог (до выхода из программы или до первого сбоя)."""
    time.sleep(1.0)  # Даем окну загрузиться
    update_ui_state("idle", f"Система готова к работе. Скажите «{wake_word()}».")

    while is_running:
        # Если сейчас обрабатывается команда или ассистент говорит — не мешаем
        if command_lock.locked() or is_speaking():
            time.sleep(0.15)
            continue

        trigger = False
        try:
            queued = command_queue.get_nowait()
            if queued == "__FORCE_WAKE__":
                trigger = True
        except queue.Empty:
            pass

        # Слушаем микрофон в ожидании слова «Пятница»
        first_command = None
        if not trigger:
            update_ui_state("idle")
            text = listen(timeout=1.0)
            if not text:
                continue

            first_command = wake_command(text)
            if first_command is None:
                continue

        # Пятница активирована голосом!
        print("\n⚡ Сфера Джарвиса активирована!")
        activation_sound()
        update_ui_state("listening", "Слушаю вас...")
        if not first_command:
            speak("Слушаю.", block=True)

        # Режим непрерывного активного диалога (с дедлайном: шум и нераспознанная речь не усыпляют ассистента)
        timeout_budget = get_active_timeout()
        deadline = time.monotonic() + timeout_budget
        fresh_wait = True
        while is_running:
            if command_lock.locked():
                break

            update_ui_state("listening", "Ожидаю голосовую команду...")
            if first_command:
                command = first_command
                first_command = None
            else:
                remaining = timeout_budget if fresh_wait else max(1.0, deadline - time.monotonic())
                fresh_wait = False
                command = listen(timeout=remaining)

            if command_lock.locked():
                break

            if not command:
                status = last_listen_status()
                if status == "aborted":
                    break
                if status in ("unrecognized", "error") and time.monotonic() < deadline:
                    if status == "error":
                        time.sleep(0.1)
                    else:
                        update_ui_state("listening", "Не расслышала, повторите...")
                    continue
                # Время активности вышло — возврат в спящий режим
                stop_speaking()
                beep()
                update_ui_state("idle", "Возвращаюсь в режим ожидания.")
                speak("Возвращаюсь в режим ожидания.", block=True)
                break

            normalized = _normalize_phrase(command)

            # Завершение работы
            if normalized in EXIT_WORDS:
                stop_speaking()
                shutdown_sound()
                update_ui_state("idle", "Завершаю работу.")
                speak("Хорошо, завершаю работу.", block=True)
                shutdown_app()
                return

            # Уход в сон
            if normalized in SLEEP_WORDS:
                stop_speaking()
                update_ui_state("idle", "Поняла, до связи.")
                speak("Поняла, до связи.", block=True)
                break

            # Прерывание речи
            if normalized in INTERRUPT_WORDS:
                stop_speaking()
                update_ui_state("listening", "Молчу. Жду следующую команду.")
                timeout_budget = get_active_timeout()
                deadline = time.monotonic() + timeout_budget
                fresh_wait = True
                continue

            # Обрабатываем команду с блокировкой
            with command_lock:
                process_command(command, is_voice=True)
            timeout_budget = get_active_timeout()
            deadline = time.monotonic() + timeout_budget
            fresh_wait = True


def _create_tray_image():
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (2, 6, 13, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, 60, 60), fill=(6, 18, 36, 255), outline=(0, 229, 255, 255), width=4)
    draw.ellipse((18, 18, 46, 46), fill=(0, 229, 255, 220))
    return img


def _start_tray_icon(api: JarvisJsApi):
    global tray_icon
    try:
        import pystray

        def toggle_window(icon=None, item=None):
            global window_visible
            with window_lock:
                if not active_window:
                    return
                try:
                    if window_visible:
                        active_window.hide()
                        window_visible = False
                    else:
                        active_window.show()
                        window_visible = True
                except Exception:
                    pass

        def activate_assistant(icon=None, item=None):
            with window_lock:
                should_show = bool(active_window and not window_visible)
            if should_show:
                toggle_window()
            api.on_sphere_clicked()

        def quit_app(icon=None, item=None):
            api.close()

        menu = pystray.Menu(
            pystray.MenuItem("Показать / скрыть", toggle_window, default=True),
            pystray.MenuItem("Активировать", activate_assistant),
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
        update_ui_state("idle", "Ожидаю команду...")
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
            update_ui_state("idle", "Ожидаю команду...")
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
            update_ui_state("idle", "Ожидаю команду...")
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
        speak(response, block=True)
    else:
        error_sound()
        msg = no_answer_message()
        update_ui_state("speaking", msg)
        set_ui_dialog("ПЯТНИЦА ⚡", msg)
        speak(msg, block=True)

    # После завершения текстовой команды возвращаем сферу в режим ожидания.
    # В голосовом диалоге следующее состояние (listening) выставит цикл _voice_session.
    if not is_voice:
        update_ui_state("idle", "Ожидаю команду...")


WEBVIEW2_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"


def main():
    global active_window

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

    active_window.events.loaded += lambda: print("✅ Интерфейс загружен.")

    # Фоновый автозапуск Ollama, если она выбрана провайдером
    try:
        from config import load_settings
        from assistant.ollama_manager import warm_up_async
        warm_up_async(load_settings())
    except Exception:
        traceback.print_exc()

    # Запускаем иконку в системном трее
    _start_tray_icon(api)

    # Запускаем голосовой цикл в фоновом потоке
    worker_thread = threading.Thread(target=voice_loop, daemon=True)
    worker_thread.start()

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
