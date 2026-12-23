import math
import time
import threading
import collections
try:
    import msvcrt
except ImportError:
    msvcrt = None
import audioop
import speech_recognition as sr

from config import load_settings
from assistant.speech import is_speaking, stop_speaking

recognizer = sr.Recognizer()
recognizer.operation_timeout = 10
recognizer.dynamic_energy_threshold = True
recognizer.pause_threshold = 1.1
recognizer.phrase_threshold = 0.3

# Пороги для защиты от «оглушения» динамической подстройкой шума на Windows.
MIN_ENERGY_THRESHOLD = 50
MAX_ENERGY_THRESHOLD = 4000

# Событие немедленного прерывания прослушивания (например, при вводе текста или нажатии кнопок)
listen_abort_event = threading.Event()
# Прерывание имеет смысл только пока listen() работает; иначе оно «зависло» бы
# в событии и без причины оборвало следующее прослушивание.
_state_lock = threading.Lock()
_listening = False
_last_listen_status = "empty"

# Микрофон создаётся не на каждый вызов listen(): sr.Microphone заново опрашивает PyAudio.
_microphone_lock = threading.Lock()
_microphone_cache = {}
_last_noise_adjust = 0.0


_last_audio_error = None


def _set_listen_status(status: str):
    global _last_listen_status
    with _state_lock:
        _last_listen_status = status


def last_listen_status() -> str:
    """Причина завершения последнего listen(): ok, timeout, unrecognized, error, aborted, empty."""
    with _state_lock:
        return _last_listen_status


def report_audio_error(message):
    """Пишет ошибку микрофона один раз, а не каждую секунду, пока она не исчезнет."""
    global _last_audio_error
    if message != _last_audio_error:
        _last_audio_error = message
        if message:
            print(message)


def abort_listening():
    """Сигнал для немедленного выхода из активного listen() без задержек.

    Если сейчас никто не слушает, сигнал игнорируется и следующий listen() не сбрасывается.
    """
    with _state_lock:
        if _listening:
            listen_abort_event.set()


def get_microphone(device_index):
    """Возвращает кэшированный микрофон для устройства (None — системный по умолчанию)."""
    with _microphone_lock:
        microphone = _microphone_cache.get(device_index)
        if microphone is not None:
            return microphone
        try:
            microphone = sr.Microphone(device_index=device_index)
        except Exception as e:
            report_audio_error(f"⚠️ Ошибка инициализации микрофона #{device_index}: {e}, использую системный по умолчанию.")
            microphone = sr.Microphone()
        _microphone_cache[device_index] = microphone
        return microphone


def reset_microphone():
    """Забывает кэш микрофонов (после ошибки захвата устройство могло измениться)."""
    global _last_noise_adjust
    with _microphone_lock:
        _microphone_cache.clear()
        _last_noise_adjust = 0.0


def _read_audio_chunk(stream, chunk_size):
    try:
        return stream.read(chunk_size, exception_on_overflow=False)
    except TypeError:
        return stream.read(chunk_size)


def check_keyboard_interrupt():
    """Проверяет нажатие любой клавиши для мгновенного прерывания речи."""
    if msvcrt is None:
        return False
    if msvcrt.kbhit():
        try:
            # Очищаем буфер нажатых клавиш
            while msvcrt.kbhit():
                msvcrt.getch()
        except Exception:
            pass
        if is_speaking():
            print("\n⏹️ Прерывание речи клавишей...")
            stop_speaking()
            return True
    return False


def listen(timeout=None, phrase_time_limit=None):
    """
    Слушает микрофон.
    Поддерживает мгновенную отмену через abort_listening() и не захватывает
    собственный голос ассистента из динамиков ноутбука.
    """
    global _listening
    with _state_lock:
        _listening = True
        _last_listen_status = "empty"
        listen_abort_event.clear()
    try:
        return _listen(timeout, phrase_time_limit)
    finally:
        with _state_lock:
            _listening = False
            listen_abort_event.clear()


def _listen(timeout=None, phrase_time_limit=None):
    # Если ассистент сейчас говорит — ждем завершения речи, чтобы микрофон не ловил эхо
    while is_speaking():
        if check_keyboard_interrupt() or listen_abort_event.is_set():
            listen_abort_event.clear()
            _set_listen_status("aborted")
            return ""
        time.sleep(0.05)

    if listen_abort_event.is_set():
        listen_abort_event.clear()
        _set_listen_status("aborted")
        return ""
    settings = load_settings()

    microphone_index = settings.get("microphone_index")
    # Преобразуем 0 или целое число, если None — системный микрофон
    if microphone_index is not None:
        try:
            microphone_index = int(microphone_index)
        except (ValueError, TypeError):
            microphone_index = None

    if timeout is None:
        timeout = settings.get("listen_timeout", 30)

    if phrase_time_limit is None:
        phrase_time_limit = settings.get("phrase_time_limit", 15)

    language = settings.get("language", "ru-RU")

    try:
        microphone = get_microphone(microphone_index)
    except Exception as error:
        report_audio_error(f"Микрофон недоступен: {error}")
        _set_listen_status("error")
        listen_abort_event.wait(1)
        return ""

    report_audio_error(None)
    try:
        with microphone as source:
            # Быстрая адаптация к фоновому шуму (только если ассистент не говорит и не прервано)
            if not is_speaking() and not listen_abort_event.is_set():
                now_mono = time.monotonic()
                global _last_noise_adjust
                if now_mono - _last_noise_adjust >= 30.0:
                    recognizer.adjust_for_ambient_noise(source, duration=0.2)
                    _last_noise_adjust = now_mono

            seconds_per_buffer = float(source.CHUNK) / source.SAMPLE_RATE
            pause_buffer_count = int(math.ceil(recognizer.pause_threshold / seconds_per_buffer))
            non_speaking_buffer_count = int(math.ceil(recognizer.non_speaking_duration / seconds_per_buffer))

            elapsed_time = 0
            frames = collections.deque()
            speaking_detected = False

            # 1. Ждем начала речи пользователя
            while True:
                if listen_abort_event.is_set():
                    listen_abort_event.clear()
                    _set_listen_status("aborted")
                    return ""

                check_keyboard_interrupt()

                buffer = _read_audio_chunk(source.stream, source.CHUNK)
                if not buffer:
                    break

                frames.append(buffer)
                if len(frames) > non_speaking_buffer_count:
                    frames.popleft()

                elapsed_time += seconds_per_buffer
                if timeout is not None and elapsed_time > timeout:
                    _set_listen_status("timeout")
                    return ""

                energy = audioop.rms(buffer, source.SAMPLE_WIDTH)

                if energy > recognizer.energy_threshold:
                    speaking_detected = True
                    break

                # Динамическая подстройка порога шума (только в тишине), с защитой от ухода в бесконечность.
                if recognizer.dynamic_energy_threshold:
                    damping = recognizer.dynamic_energy_adjustment_damping ** seconds_per_buffer
                    target_energy = energy * recognizer.dynamic_energy_ratio
                    updated = recognizer.energy_threshold * damping + target_energy * (1 - damping)
                    recognizer.energy_threshold = max(MIN_ENERGY_THRESHOLD, min(MAX_ENERGY_THRESHOLD, updated))

            if listen_abort_event.is_set():
                listen_abort_event.clear()
                _set_listen_status("aborted")
                return ""
            if not speaking_detected:
                _set_listen_status("timeout")
                return ""

            # 2. Записываем речь пользователя до паузы
            phrase_frames = list(frames)
            phrase_elapsed = 0
            pause_count = 0

            while True:
                if listen_abort_event.is_set():
                    listen_abort_event.clear()
                    _set_listen_status("aborted")
                    return ""

                check_keyboard_interrupt()

                buffer = _read_audio_chunk(source.stream, source.CHUNK)
                if not buffer:
                    break

                phrase_frames.append(buffer)
                phrase_elapsed += seconds_per_buffer

                if phrase_time_limit and phrase_elapsed > phrase_time_limit:
                    break

                energy = audioop.rms(buffer, source.SAMPLE_WIDTH)
                if energy > recognizer.energy_threshold:
                    pause_count = 0
                else:
                    pause_count += 1

                if pause_count > pause_buffer_count:
                    # Пользователь закончил говорить
                    break

            if listen_abort_event.is_set():
                listen_abort_event.clear()
                _set_listen_status("aborted")
                return ""

            raw_audio_data = b"".join(phrase_frames)
            audio = sr.AudioData(raw_audio_data, source.SAMPLE_RATE, source.SAMPLE_WIDTH)

    except sr.WaitTimeoutError:
        _set_listen_status("timeout")
        return ""
    except Exception as e:
        reset_microphone()
        report_audio_error(f"⚠️ Ошибка захвата звука: {e}")
        _set_listen_status("error")
        listen_abort_event.wait(1)
        return ""

    # Распознавание речи
    try:
        text = recognizer.recognize_google(audio, language=language)
        if listen_abort_event.is_set():
            listen_abort_event.clear()
            _set_listen_status("aborted")
            return ""
        text = text.strip()
        if text:
            print(f"🗣️ Ты сказал: {text}")
            _set_listen_status("ok")
            return text.lower()
        _set_listen_status("unrecognized")
        return ""
    except sr.UnknownValueError:
        _set_listen_status("unrecognized")
        return ""
    except (sr.RequestError, OSError, ValueError) as error:
        print("❌ Ошибка сервиса распознавания Google:", error)
        _set_listen_status("error")
        return ""
