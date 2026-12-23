import re
import time
import traceback

from assistant.listener import listen, last_listen_status
from config import wake_word, wake_command, load_settings, is_yes
from assistant.speech import (
    speak,
    beep,
    stop_speaking,
    activation_sound,
    error_sound,
    shutdown_sound
)
from assistant.brain import no_answer_message, route_command
from assistant.commands import (
    get_help_for_topic,
    shutdown_windows,
    restart_windows
)


EXIT_WORDS = [
    "выключись",
    "заверши работу",
    "выход из программы",
    "закройся"
]

SLEEP_WORDS = [
    "отбой",
    "пока",
    "до свидания",
    "хватит",
    "спасибо пока",
    "спи",
    "усни",
    "заверши диалог"
]

INTERRUPT_WORDS = [
    "стоп",
    "стой",
    "замолчи",
    "молчи",
    "тихо",
    "хватит говорить",
    "погоди"
]

DEFAULT_ACTIVE_TIMEOUT = 30


def get_active_timeout():
    try:
        value = load_settings().get("active_timeout", DEFAULT_ACTIVE_TIMEOUT)
    except Exception:
        return DEFAULT_ACTIVE_TIMEOUT
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return DEFAULT_ACTIVE_TIMEOUT
    return value


def _normalize_phrase(text: str) -> str:
    cleaned = re.sub(r"[.,!?;:—\-]+", " ", str(text or "").lower())
    return " ".join(cleaned.split())


def main():
    try:
        print("=" * 60)
        print("🟢 Ассистент «Пятница» запущен и готов к работе.")
        print("Провайдер ИИ:", load_settings()["ai_provider"])
        print(f"💤 Жду активации: скажите «{wake_word()}»...")

        while True:
            try:
                text = listen(timeout=None)
            except Exception:
                traceback.print_exc()
                time.sleep(0.5)
                continue

            if not text:
                continue

            cleaned_text = wake_command(text)
            if cleaned_text is not None:
                activation_sound()
                if cleaned_text:
                    command = cleaned_text
                else:
                    speak("Слушаю.", block=False)
                    command = None

                # Цикл активного непрерывного диалога (шум и ошибки STT не усыпляют ассистента до дедлайна)
                timeout_budget = get_active_timeout()
                deadline = time.monotonic() + timeout_budget
                fresh_wait = True
                while True:
                    try:
                        if not command:
                            remaining = timeout_budget if fresh_wait else max(1.0, deadline - time.monotonic())
                            fresh_wait = False
                            print(f"🟢 Диалог активен (жду реплику {round(remaining)} сек)...")
                            command = listen(timeout=remaining)

                        if not command:
                            status = last_listen_status()
                            if status == "aborted":
                                break
                            if status in ("unrecognized", "error") and time.monotonic() < deadline:
                                if status == "error":
                                    time.sleep(0.1)
                                continue
                            # Если пользователь молчит дольше таймаута — уходим в режим сна
                            stop_speaking()
                            beep()
                            print("💤 Диалог завершен по таймауту. Перехожу в режим ожидания.")
                            speak("Возвращаюсь в режим ожидания.", block=True)
                            print(f"\n💤 Жду слово «{wake_word()}»...")
                            break

                        normalized = _normalize_phrase(command)

                        # Если пользователь хочет полностью завершить приложение
                        if normalized in EXIT_WORDS:
                            stop_speaking()
                            shutdown_sound()
                            speak("Хорошо, завершаю работу.", block=True)
                            raise SystemExit

                        # Если пользователь хочет отправить ассистента в сон
                        if normalized in SLEEP_WORDS:
                            stop_speaking()
                            speak("Поняла, до связи.", block=True)
                            print(f"\n💤 Жду слово «{wake_word()}»...")
                            break

                        # Если пользователь сказал просто прервать речь ("Стоп", "Замолчи", "Тихо")
                        if normalized in INTERRUPT_WORDS:
                            stop_speaking()
                            print("⏹️ Речь прервана по просьбе пользователя.")
                            command = None
                            timeout_budget = get_active_timeout()
                            deadline = time.monotonic() + timeout_budget
                            fresh_wait = True
                            continue

                        stripped = wake_command(command)
                        if stripped is not None:
                            command = stripped

                        if not command:
                            speak("Да, я слушаю.", block=False)
                            timeout_budget = get_active_timeout()
                            deadline = time.monotonic() + timeout_budget
                            fresh_wait = True
                            continue

                        print("📋 Обработка запроса:", command)

                        command_response = route_command(command)

                        if command_response == "__HELP_TOPICS__":
                            speak("На какую тему вы бы хотели посмотреть команды?", block=False)
                            topic = listen(timeout=10)
                            if topic:
                                help_response = get_help_for_topic(topic)
                                speak(help_response, block=False)
                            command = None
                            timeout_budget = get_active_timeout()
                            deadline = time.monotonic() + timeout_budget
                            fresh_wait = True
                            continue

                        if command_response == "__CONFIRM_SHUTDOWN__":
                            speak("Вы уверены, что хотите выключить компьютер?", block=True)
                            confirmation = listen(timeout=10)
                            if is_yes(confirmation):
                                shutdown_sound()
                                speak("Выключаю компьютер.", block=True)
                                if shutdown_windows():
                                    raise SystemExit
                                error_sound()
                                speak("Не удалось выключить компьютер.", block=False)
                            else:
                                speak("Отмена.", block=False)
                            command = None
                            timeout_budget = get_active_timeout()
                            deadline = time.monotonic() + timeout_budget
                            fresh_wait = True
                            continue

                        if command_response == "__CONFIRM_RESTART__":
                            speak("Вы уверены, что хотите перезагрузить компьютер?", block=True)
                            confirmation = listen(timeout=10)
                            if is_yes(confirmation):
                                shutdown_sound()
                                speak("Перезагружаю компьютер.", block=True)
                                if restart_windows():
                                    raise SystemExit
                                error_sound()
                                speak("Не удалось перезагрузить компьютер.", block=False)
                            else:
                                speak("Отмена.", block=False)
                            command = None
                            timeout_budget = get_active_timeout()
                            deadline = time.monotonic() + timeout_budget
                            fresh_wait = True
                            continue

                        if command_response:
                            beep()
                            speak(command_response, block=False)
                            command = None
                            timeout_budget = get_active_timeout()
                            deadline = time.monotonic() + timeout_budget
                            fresh_wait = True
                            continue

                        error_sound()
                        speak(no_answer_message(), block=False)
                        command = None
                        timeout_budget = get_active_timeout()
                        deadline = time.monotonic() + timeout_budget
                        fresh_wait = True
                    except (KeyboardInterrupt, SystemExit):
                        raise
                    except Exception:
                        traceback.print_exc()
                        error_sound()
                        command = None
                        time.sleep(0.5)

    except KeyboardInterrupt:
        stop_speaking()
        print("\n🛑 Ассистент остановлен с клавиатуры.")

    finally:
        stop_speaking()
        print("👋 Программа завершена.")


if __name__ == '__main__':
    main()
