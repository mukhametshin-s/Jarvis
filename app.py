import os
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
import queue
import datetime
import threading
import time
from pathlib import Path

import webview

from assistant.listener import listen
from assistant.speech import (
    speak,
    beep,
    stop_speaking,
    is_speaking,
    activation_sound,
    error_sound,
    shutdown_sound
)
from assistant.brain import get_response
from assistant.gemini_ai import gemini_brain
from assistant.commands import (
    handle_command,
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
is_running = True
active_window = None
tray_icon = None
pending_action = None
window_visible = True

EXIT_WORDS = ["выключись", "заверши работу", "выход из программы", "закройся"]
SLEEP_WORDS = ["отбой", "пока", "до свидания", "хватит", "спасибо пока", "спи", "усни"]
INTERRUPT_WORDS = ["стоп", "стой", "замолчи", "молчи", "тихо", "погоди"]
ACTIVE_TIMEOUT = 15


def is_wake_word(text):
    text = text.lower().strip()
    return any(w in text for w in ["пятница", "пятниц", "пятни", "пятн"])


def update_ui_state(state: str, text: str = ""):
    """Обновляет состояние сферы и текст в UI через JavaScript."""
    if active_window:
        try:
            safe_text = json.dumps(text, ensure_ascii=False)
            active_window.evaluate_js(f"window.updateAssistantState('{state}', {safe_text});")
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
        if active_window:
            if tray_icon:
                active_window.hide()
                window_visible = False
            else:
                active_window.minimize()

    def close(self):
        global is_running
        is_running = False
        stop_speaking()
        if tray_icon:
            try:
                tray_icon.stop()
            except Exception:
                pass
        if active_window:
            active_window.destroy()
        sys.exit(0)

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
            activation_sound()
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
        with command_lock:
            process_command(text, is_voice=False)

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
            "gemini_api_key": settings.get("gemini_api_key", ""),
            "gemini_model": settings.get("gemini_model", "gemini-3.5-flash-lite"),
            "openrouter_api_key": settings.get("openrouter_api_key", ""),
            "openrouter_model": settings.get("openrouter_model", "meta-llama/llama-3.3-70b-instruct"),
            "ollama_url": settings.get("ollama_url", "http://localhost:11434/v1"),
            "ollama_model": settings.get("ollama_model", "qwen2.5:3b"),
            "microphone_index": settings.get("microphone_index", 1),
            "speech_rate": settings.get("speech_rate", 185),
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
        """Сохраняет измененные настройки API и звука и обновляет конфигурацию на лету."""
        from config import load_settings, save_settings
        settings = load_settings()
        if isinstance(new_data, dict):
            if "microphone_index" in new_data and new_data["microphone_index"] not in ("", None):
                try:
                    new_data["microphone_index"] = int(new_data["microphone_index"])
                except (ValueError, TypeError):
                    pass
            if "speech_rate" in new_data:
                try:
                    new_data["speech_rate"] = int(new_data["speech_rate"])
                except (ValueError, TypeError):
                    pass

            settings.update(new_data)
            save_settings(settings)

            # Синхронизация с папкой dist если запущено из нее
            try:
                dist_cfg = BASE_DIR / "dist" / "config"
                if dist_cfg.exists():
                    with open(dist_cfg / "settings.json", "w", encoding="utf-8") as f:
                        json.dump(settings, f, ensure_ascii=False, indent=4)
            except Exception:
                pass

            if "gemini_api_key" in new_data:
                if new_data["gemini_api_key"]:
                    os.environ["GEMINI_API_KEY"] = new_data["gemini_api_key"]
                else:
                    os.environ.pop("GEMINI_API_KEY", None)
            if "openrouter_api_key" in new_data:
                if new_data["openrouter_api_key"]:
                    os.environ["OPENROUTER_API_KEY"] = new_data["openrouter_api_key"]
                else:
                    os.environ.pop("OPENROUTER_API_KEY", None)

            try:
                from assistant.gemini_ai import gemini_brain
                gemini_brain._initialize()
            except Exception:
                pass

            print("💾 Настройки успешно сохранены из GUI.")
            return {"success": True, "message": "Настройки успешно сохранены!"}
        return {"success": False, "error": "Неверный формат данных."}

    def test_api_connection(self):
        """Выполняет тестовый запрос к активной нейросети без записи в историю."""
        from assistant.brain import get_response
        try:
            res = get_response(
                "Проверка связи. Ответь кратко: 'Система F.R.I.D.A.Y. на связи'",
                save_history=False,
            )
            if res:
                return {"success": True, "message": res}
            return {"success": False, "error": "Нейросеть не вернула ответ. Проверьте ключ или соединение."}
        except Exception as e:
            return {"success": False, "error": str(e)}


def voice_loop():
    """Основной рабочий поток распознавания речи и диалога."""
    global is_running

    time.sleep(1.0)  # Даем окну загрузиться
    update_ui_state("idle", "Система готова к работе. Скажите «Пятница».")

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
        if not trigger:
            update_ui_state("idle")
            text = listen(timeout=1.0)
            if not text:
                continue

            if not is_wake_word(text):
                continue

        # Пятница активирована голосом!
        print("\n⚡ Сфера Джарвиса активирована!")
        activation_sound()
        update_ui_state("listening", "Слушаю вас...")
        speak("Слушаю.", block=True)

        # Режим непрерывного активного диалога
        while is_running:
            if command_lock.locked():
                break

            update_ui_state("listening", "Ожидаю голосовую команду...")
            command = listen(timeout=ACTIVE_TIMEOUT)

            if command_lock.locked():
                break

            if not command:
                # Время активности вышло — возврат в спящий режим
                stop_speaking()
                beep()
                update_ui_state("idle", "Возвращаюсь в режим ожидания.")
                speak("Возвращаюсь в режим ожидания.", block=True)
                break

            # Завершение работы
            if any(w in command for w in EXIT_WORDS):
                stop_speaking()
                shutdown_sound()
                update_ui_state("idle", "Завершаю работу.")
                speak("Хорошо, завершаю работу.", block=True)
                if active_window:
                    active_window.destroy()
                is_running = False
                sys.exit(0)

            # Уход в сон
            if any(w == command or command.startswith(w) for w in SLEEP_WORDS):
                stop_speaking()
                update_ui_state("idle", "Поняла, до связи.")
                speak("Поняла, до связи.", block=True)
                break

            # Прерывание речи
            if any(w == command or command.startswith(w) for w in INTERRUPT_WORDS):
                stop_speaking()
                update_ui_state("listening", "Молчу. Жду следующую команду.")
                continue

            # Обрабатываем команду с блокировкой
            with command_lock:
                process_command(command, is_voice=True)


def _is_yes(text: str) -> bool:
    return text.lower().strip() in ["да", "ага", "конечно", "подтверждаю", "выполняй"]


def _create_tray_image():
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (2, 6, 13, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, 60, 60), fill=(6, 18, 36, 255), outline=(0, 229, 255, 255), width=4)
    draw.ellipse((18, 18, 46, 46), fill=(0, 229, 255, 220))
    return img


def _start_tray_icon(api: JarvisJsApi):
    global tray_icon, window_visible
    try:
        import pystray

        def toggle_window(icon=None, item=None):
            global window_visible
            if not active_window:
                return
            if window_visible:
                active_window.hide()
                window_visible = False
            else:
                active_window.show()
                window_visible = True

        def activate_assistant(icon=None, item=None):
            if active_window and not window_visible:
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
    """Обрабатывает фразу через Gemini и систему команд, обновляя сферу."""
    global pending_action

    # Убираем имя ассистента из начала фразы
    for w in ["пятница", "пятниц", "пятни", "пятн"]:
        if command.startswith(w):
            command = command[len(w):].strip()

    if not command:
        speak("Да, я слушаю.", block=True)
        update_ui_state("idle", "Ожидаю команду...")
        return

    # Если команда пришла голосом, добавляем в ленту диалога
    if is_voice:
        set_ui_dialog("ВЫ 🎙", command)

    # Обработка ожидающего подтверждения (выключение/перезагрузка/справка)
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
            if _is_yes(command):
                shutdown_sound()
                msg = "Выключаю компьютер." if action == "shutdown" else "Перезагружаю компьютер."
                update_ui_state("speaking", msg)
                set_ui_dialog("ПЯТНИЦА ⚡", msg)
                speak(msg, block=True)
                if action == "shutdown":
                    shutdown_windows()
                else:
                    restart_windows()
                return
            msg = "Отмена."
            update_ui_state("speaking", msg)
            set_ui_dialog("ПЯТНИЦА ⚡", msg)
            speak(msg, block=True)
            update_ui_state("idle", "Ожидаю команду...")
            return

    update_ui_state("thinking", "Пятница думает...")

    # 1. Запрос в Gemini Brain (с Function Calling для всех действий)
    response = get_response(command)

    if not response:
        # 2. Локальный резервный обработчик
        response = handle_command(command)

    if response in ["__HELP_TOPICS__", "__CONFIRM_SHUTDOWN__", "__CONFIRM_RESTART__"]:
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
        msg = "Я пока не умею это делать."
        update_ui_state("speaking", msg)
        set_ui_dialog("ПЯТНИЦА ⚡", msg)
        speak(msg, block=True)

    # После завершения речи возвращаем сферу в режим ожидания
    update_ui_state("idle", "Ожидаю команду...")


def main():
    global active_window

    print("🚀 Запуск интерфейса Джарвиса F.R.I.D.A.Y....")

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

    # Запускаем иконку в системном трее
    _start_tray_icon(api)

    # Запускаем голосовой цикл в фоновом потоке
    worker_thread = threading.Thread(target=voice_loop, daemon=True)
    worker_thread.start()

    # Запуск оконного цикла GUI
    webview.start(debug=False)


if __name__ == "__main__":
    main()
