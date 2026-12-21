from assistant.listener import listen
from config import wake_word, wake_command, load_settings
from assistant.speech import (
    speak,
    beep,
    stop_speaking,
    activation_sound,
    error_sound,
    shutdown_sound
)
from assistant.brain import get_response
from assistant.commands import (
    handle_command,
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

ACTIVE_TIMEOUT = load_settings()["active_timeout"]


def is_yes(text):
    text = text.lower().strip()
    return text in [
        "да",
        "ага",
        "конечно",
        "подтверждаю",
        "подтверждаю да",
        "выполняй"
    ]


def main():
    try:
        print("=" * 60)
        print("🟢 Ассистент «Пятница» запущен и готов к работе.")
        print("Провайдер ИИ:", load_settings()["ai_provider"])
        print(f"💤 Жду активации: скажите «{wake_word()}»...")

        while True:
            text = listen(timeout=None)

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

                # Цикл активного непрерывного диалога
                while True:
                    if not command:
                        print(f"🟢 Диалог активен (жду реплику {ACTIVE_TIMEOUT} сек)...")
                        command = listen(timeout=ACTIVE_TIMEOUT)

                    if not command:
                        # Если пользователь молчит дольше таймаута — уходим в режим сна
                        stop_speaking()
                        beep()
                        print("💤 Диалог завершен по таймауту. Перехожу в режим ожидания.")
                        speak("Возвращаюсь в режим ожидания.", block=True)
                        print(f"\n💤 Жду слово «{wake_word()}»...")
                        break

                    # Если пользователь хочет полностью завершить приложение
                    if any(w in command for w in EXIT_WORDS):
                        stop_speaking()
                        shutdown_sound()
                        speak("Хорошо, завершаю работу.", block=True)
                        raise SystemExit

                    # Если пользователь хочет отправить ассистента в сон
                    if any(command.strip(".!?") == w for w in SLEEP_WORDS):
                        stop_speaking()
                        speak("Поняла, до связи.", block=True)
                        print(f"\n💤 Жду слово «{wake_word()}»...")
                        break

                    # Если пользователь сказал просто прервать речь ("Стоп", "Замолчи", "Тихо")
                    if any(command.strip(".!?") == w for w in INTERRUPT_WORDS):
                        stop_speaking()
                        print("⏹️ Речь прервана по просьбе пользователя.")
                        command = None
                        continue

                    stripped = wake_command(command)
                    if stripped is not None:
                        command = stripped

                    if not command:
                        speak("Да, я слушаю.", block=False)
                        continue

                    print("📋 Обработка запроса:", command)

                    # 1. Основная обработка через Gemini Brain (AI + Function Calling)
                    response = get_response(command)

                    if response:
                        beep()
                        # Воспроизводим ответ в фоновом режиме, чтобы пользователь мог перебить в любой момент!
                        speak(response, block=False)
                        command = None
                        continue

                    # 2. Локальный обработчик (резервный)
                    command_response = handle_command(command)

                    if command_response == "__HELP_TOPICS__":
                        speak("На какую тему вы бы хотели посмотреть команды?", block=False)
                        topic = listen(timeout=10)
                        if topic:
                            help_response = get_help_for_topic(topic)
                            speak(help_response, block=False)
                        command = None
                        continue

                    if command_response == "__CONFIRM_SHUTDOWN__":
                        speak("Вы уверены, что хотите выключить компьютер?", block=True)
                        confirmation = listen(timeout=10)
                        if is_yes(confirmation):
                            shutdown_sound()
                            speak("Выключаю компьютер.", block=True)
                            shutdown_windows()
                            raise SystemExit
                        speak("Отмена.", block=False)
                        command = None
                        continue

                    if command_response == "__CONFIRM_RESTART__":
                        speak("Вы уверены, что хотите перезагрузить компьютер?", block=True)
                        confirmation = listen(timeout=10)
                        if is_yes(confirmation):
                            shutdown_sound()
                            speak("Перезагружаю компьютер.", block=True)
                            restart_windows()
                            raise SystemExit
                        speak("Отмена.", block=False)
                        command = None
                        continue

                    if command_response:
                        beep()
                        speak(command_response, block=False)
                        command = None
                        continue

                    error_sound()
                    speak("Я пока не умею это делать.", block=False)
                    command = None

    except KeyboardInterrupt:
        stop_speaking()
        print("\n🛑 Ассистент остановлен с клавиатуры.")

    finally:
        stop_speaking()
        print("👋 Программа завершена.")


if __name__ == '__main__':
    main()
