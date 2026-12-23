import array
import threading
import winsound
from xml.sax.saxutils import escape as xml_escape

import pyaudio
import pythoncom
import pyttsx3
import win32com.client

from config import load_settings

_ONECORE_PAVEL_TOKEN = (
    r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens\MSTTS_V110_ruRU_PavelM"
)


def _apply_jarvis_effect(pcm_bytes: bytes, sample_rate: int = 22050, channels: int = 1) -> bytes:
    """Добавляет лёгкий студийный/AI-резонанс в стиле J.A.R.V.I.S. (глубина + чёткость)."""
    if not pcm_bytes or len(pcm_bytes) % 2 != 0:
        return pcm_bytes
    channels = max(1, int(channels or 1))
    samples = array.array("h")
    samples.frombytes(pcm_bytes)
    n = len(samples)
    if n == 0:
        return pcm_bytes

    delay = max(1, int(sample_rate * 0.013)) * channels  # ~13 мс микро-отражение
    out = array.array("h", [0]) * n
    prev = [0] * channels
    for i in range(n):
        ch = i % channels
        x = samples[i]
        echo = samples[i - delay] if i >= delay else 0
        # 86% основной сигнал + 16% микро-резонанс + 8% чёткость высоких частот
        val = int(x * 0.86 + echo * 0.16 + (x - prev[ch]) * 0.08)
        prev[ch] = x
        if val > 32767:
            val = 32767
        elif val < -32768:
            val = -32768
        out[i] = val
    return out.tobytes()


class VoiceManager:
    def __init__(self):
        self._engine = None
        self._pa = None
        self._thread = None
        self._is_speaking = False
        self._stop_event = threading.Event()
        self._lock = threading.RLock()
        self.current_text = ""

    def _setup_pyttsx3_engine(self):
        engine = pyttsx3.init()
        settings = load_settings()

        voices = engine.getProperty("voices")
        selected_voice = (settings.get("voice_name") or "").strip().lower()

        voice_chosen = False
        if selected_voice:
            for voice in voices:
                if selected_voice in (voice.name or "").lower():
                    engine.setProperty("voice", voice.id)
                    voice_chosen = True
                    break

        if not voice_chosen:
            for voice in voices:
                v_name = (voice.name or "").lower()
                v_lang = str(getattr(voice, "languages", "")).lower()
                if "irina" in v_name or "russian" in v_name or "ru-ru" in v_lang:
                    engine.setProperty("voice", voice.id)
                    voice_chosen = True
                    break

        engine.setProperty("rate", settings.get("speech_rate", 210))
        engine.setProperty("volume", 1.0)
        return engine

    def _synthesize_jarvis_pcm(self, text: str, settings: dict, with_effect: bool = True):
        """Синтезирует речь мужским голосом Microsoft Pavel с пониженным тембром."""
        voice = win32com.client.Dispatch("SAPI.SpVoice")
        token = win32com.client.Dispatch("SAPI.SpObjectToken")
        token.SetId(_ONECORE_PAVEL_TOKEN)
        voice.Voice = token

        speech_rate = int(settings.get("speech_rate", 210))
        sapi_rate = max(-10, min(10, round((speech_rate - 185) / 20)))
        voice.Rate = sapi_rate
        voice.Volume = 100

        mem = win32com.client.Dispatch("SAPI.SpMemoryStream")
        voice.AudioOutputStream = mem

        safe_text = xml_escape(text)
        # Понижаем тембр для спокойного баритона в стиле Д.Ж.А.Р.В.И.С.
        ssml = f"<pitch absmiddle='-4'>{safe_text}</pitch>"
        voice.Speak(ssml, 8)  # 8 = SVSFIsXML

        pcm_bytes = bytes(mem.GetData())
        fmt = mem.Format.GetWaveFormatEx()
        sample_rate = int(fmt.SamplesPerSec)
        channels = int(fmt.Channels)

        if with_effect and pcm_bytes:
            pcm_bytes = _apply_jarvis_effect(pcm_bytes, sample_rate, channels=channels)

        return pcm_bytes, sample_rate, channels

    def _get_pyaudio(self):
        with self._lock:
            if self._pa is None:
                self._pa = pyaudio.PyAudio()
            return self._pa

    def _reset_pyaudio(self):
        with self._lock:
            pa = self._pa
            self._pa = None
        if pa is not None:
            try:
                pa.terminate()
            except Exception:
                pass

    def _play_pcm(self, pcm_bytes: bytes, sample_rate: int, channels: int, stopped):
        stream = None
        try:
            pa = self._get_pyaudio()
            stream = pa.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=sample_rate,
                output=True,
            )
            chunk_bytes = 2048 * channels
            for offset in range(0, len(pcm_bytes), chunk_bytes):
                if stopped.is_set():
                    break
                stream.write(pcm_bytes[offset : offset + chunk_bytes])
        except Exception:
            self._reset_pyaudio()
            raise
        finally:
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass

    def speak(self, text: str, block: bool = True):
        text = str(text or "").strip()
        if not text:
            return

        print("🤖 Ассистент:", text)

        settings = load_settings()
        if not settings.get("voice_responses", True):
            return

        self.stop()
        with self._lock:
            self._stop_event.set()
            stopped = self._stop_event = threading.Event()
            self.current_text = text
            self._is_speaking = True
            worker = self._thread = threading.Thread(
                target=self._run_speech,
                args=(text, settings, stopped),
                daemon=True,
            )
            worker.start()

        if block:
            stopped.wait()

    def _run_speech(self, text: str, settings: dict, stopped):
        initialized = False
        profile = str(settings.get("voice_profile", "jarvis")).lower().strip()
        try:
            pythoncom.CoInitialize()
            initialized = True
            if profile in ("jarvis", "pavel"):
                try:
                    pcm, rate, channels = self._synthesize_jarvis_pcm(
                        text, settings, with_effect=(profile == "jarvis")
                    )
                    if pcm:
                        if not stopped.is_set():
                            self._play_pcm(pcm, rate, channels, stopped)
                        return
                except Exception as e:
                    print(f"⚠️ Ошибка голоса Jarvis ({e}), переключаюсь на стандартный TTS.")

            with self._lock:
                if stopped.is_set():
                    return
                engine = self._engine = self._setup_pyttsx3_engine()

            def _on_word(name, location, length):
                if stopped.is_set():
                    try:
                        engine.stop()
                    except Exception:
                        pass

            try:
                engine.connect("started-word", _on_word)
            except Exception:
                pass
            if not stopped.is_set():
                engine.say(text)
                engine.runAndWait()
        except Exception as exc:
            print("Ошибка синтеза речи:", exc)
        finally:
            with self._lock:
                if self._stop_event is stopped:
                    self._is_speaking = False
                    self._engine = None
            stopped.set()
            if initialized:
                pythoncom.CoUninitialize()

    def stop(self):
        """Мгновенно прерывает воспроизведение речи."""
        with self._lock:
            self._stop_event.set()
            thread = self._thread
            self._is_speaking = False

        if thread and thread.is_alive() and thread != threading.current_thread():
            thread.join(timeout=0.3)

    @property
    def is_speaking(self) -> bool:
        return self._is_speaking


voice_manager = VoiceManager()


def speak(text, block: bool = True):
    voice_manager.speak(text, block=block)


def stop_speaking():
    voice_manager.stop()


def is_speaking() -> bool:
    return voice_manager.is_speaking


def _beep(frequency: int, duration: int):
    """winsound.Beep бросает RuntimeError, если нет звукового устройства: звук не критичен."""
    try:
        winsound.Beep(frequency, duration)
    except (RuntimeError, OSError) as exc:
        print(f"⚠️ Не удалось воспроизвести сигнал: {exc}")


def beep():
    settings = load_settings()
    if settings.get("command_sound", True):
        _beep(1000, 100)


def activation_sound():
    settings = load_settings()
    if settings.get("startup_sound", True):
        _beep(1200, 80)
        _beep(1500, 100)


def error_sound():
    settings = load_settings()
    if settings.get("error_sound", True):
        _beep(500, 150)


def shutdown_sound():
    settings = load_settings()
    if settings.get("shutdown_sound", True):
        _beep(800, 100)
        _beep(600, 120)


def standby_sound():
    """Три нисходящие ноты: Пятница закончила работу и вернулась в режим ожидания."""
    settings = load_settings()
    if settings.get("standby_sound", True):
        _beep(1500, 70)
        _beep(1100, 70)
        _beep(750, 140)


def unrecognized_sound():
    """Низкий «вопросительный» сигнал: Пятница не расслышала или не распознала речь."""
    settings = load_settings()
    if settings.get("unrecognized_sound", True):
        _beep(650, 80)
        _beep(450, 80)
        _beep(550, 160)
