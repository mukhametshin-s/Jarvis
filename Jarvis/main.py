import time
import traceback

def listen(*args, **kwargs):
    from assistant.listener import listen as implementation
    return implementation(*args, **kwargs)


def last_listen_status():
    from assistant.listener import last_listen_status as implementation
    return implementation()


from config import (
    DEFAULT_ACTIVE_TIMEOUT, DEFAULT_WAKE_REPLY_TIMEOUT,
    wake_word, wake_command, load_settings, is_yes,
    normalize_active_timeout, normalize_wake_reply_timeout,
)
from assistant.speech import (
    speak,
    beep,
    stop_speaking,
    activation_sound,
    error_sound,
    shutdown_sound,
    unrecognized_sound
)
from assistant.brain import no_answer_message, route_command
from assistant.voice_control import control_action
from assistant.commands import (
    get_help_for_topic,
    shutdown_windows,
    restart_windows
)


def get_active_timeout():
    """Консольный режим использует тот же таймаут диалога 10–15 секунд, что и GUI."""
    try:
        value = load_settings().get("active_timeout", DEFAULT_ACTIVE_TIMEOUT)
    except Exception:
        return DEFAULT_ACTIVE_TIMEOUT
    return normalize_active_timeout(value)


def get_wake_reply_timeout():
    """Такой же отдельный таймаут первой речи, как в графическом режиме."""
    try:
        settings = load_settings()
        value = settings.get(
            "wake_reply_timeout",
            settings.get("active_timeout", DEFAULT_WAKE_REPLY_TIMEOUT),
        )
    except Exception:
        return DEFAULT_WAKE_REPLY_TIMEOUT
    return normalize_wake_reply_timeout(value)


def wait_for_activation(muted=False):
    """Возвращает команду или "" (просто активация). None — слово активации не прозвучало.

    Без разрешения слушать в фоне микрофон включается только по Enter.
    Речь без слова активации отбрасывается: команд в фоне не выполняется.
    """
    if muted or not load_settings().get("wake_word_listening", True):
        input("🔇 Микрофон выключен. Нажмите Enter и говорите... ")
        return ""
    text = listen(timeout=None)
    return wake_command(text) if text else None


def confirm(question, action, message, failure):
    speak(question, block=True)
    if not is_yes(listen(timeout=10)):
        speak("Отмена.", block=True)
        return
    shutdown_sound()
    speak(message, block=True)
    if action():
        raise SystemExit
    error_sound()
    speak(failure, block=True)


def run_command(command):
    """Выполняет одну команду. Ответ озвучивается до конца: микрофон в это время закрыт."""
    print("📋 Обработка запроса:", command)
    response = route_command(command)
    if response == "__HELP_TOPICS__":
        speak("На какую тему вы бы хотели посмотреть команды?", block=True)
        topic = listen(timeout=10)
        if topic:
            speak(get_help_for_topic(topic), block=True)
    elif response == "__CONFIRM_SHUTDOWN__":
        confirm("Вы уверены, что хотите выключить компьютер?", shutdown_windows,
                "Выключаю компьютер.", "Не удалось выключить компьютер.")
    elif response == "__CONFIRM_RESTART__":
        confirm("Вы уверены, что хотите перезагрузить компьютер?", restart_windows,
                "Перезагружаю компьютер.", "Не удалось перезагрузить компьютер.")
    elif response:
        beep()
        speak(response, block=True)
    else:
        error_sound()
        speak(no_answer_message(), block=True)


def listen_for_command(wake_reply=False):
    """Ждёт команду, не сокращая ожидание из-за шума или досрочного timeout.

    ``wake_reply=True`` применяется только к первой фразе после активации;
    последующие команды используют active_timeout.
    """
    budget = get_wake_reply_timeout() if wake_reply else get_active_timeout()
    deadline = time.monotonic() + budget
    remaining = budget
    while True:
        print(f"🟢 Слушаю команду (до {round(remaining)} сек)...")
        command = listen(timeout=remaining)
        if command:
            return command
        status = last_listen_status()
        if status == "aborted":
            return ""
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return ""
        if status == "unrecognized":
            if not wake_reply:
                unrecognized_sound()
            time.sleep(min(0.05, remaining))
        else:
            # В том числе timeout/empty: ждём оставшееся время, а не выходим
            # через секунду из-за внутреннего статуса микрофона.
            time.sleep(min(0.1, remaining))
        remaining = deadline - time.monotonic()


def main():
    muted = False
    try:
        print("=" * 60)
        print("🟢 Ассистент «Пятница» запущен и готов к работе.")
        print("Провайдер ИИ:", load_settings()["ai_provider"])
        if load_settings().get("wake_word_listening", True):
            print(f"💤 Жду активации: скажите «{wake_word()}»...")

        while True:
            try:
                command = wait_for_activation(muted)
                if command is None:
                    continue
                muted = False
                if not command:
                    activation_sound()
                    command = listen_for_command(wake_reply=True)
                    if command and wake_command(command) == "":  # сказали только «Пятница»
                        command = listen_for_command(wake_reply=True)
                if not command:
                    if last_listen_status() != "aborted":
                        beep()
                        speak("Возвращаюсь в режим ожидания.", block=True)
                    continue

                # Сессия: команды следуют друг за другом, пока не прозвучит
                # «остановись» или listen_for_command не вернёт тишину по таймауту.
                while True:
                    action = control_action(command)
                    if action == "exit":
                        stop_speaking()
                        shutdown_sound()
                        speak("Хорошо, завершаю работу.", block=True)
                        raise SystemExit
                    if action == "sleep":
                        speak("Поняла, до связи.", block=True)
                        break
                    if action == "stop":
                        stop_speaking()
                        print("🔇 Сессия остановлена, возвращаюсь в спящий режим.")
                        break

                    stripped = wake_command(command)
                    run_command(command if not stripped else stripped)
                    command = listen_for_command()
                    if not command:
                        if last_listen_status() != "aborted":
                            beep()
                            speak("Возвращаюсь в режим ожидания.", block=True)
                        break
            except (KeyboardInterrupt, SystemExit, EOFError):
                raise
            except Exception:
                traceback.print_exc()
                error_sound()
                time.sleep(0.5)

    except (KeyboardInterrupt, EOFError):
        stop_speaking()
        print("\n🛑 Ассистент остановлен с клавиатуры.")

    finally:
        stop_speaking()
        print("👋 Программа завершена.")


if __name__ == '__main__':
    main()
