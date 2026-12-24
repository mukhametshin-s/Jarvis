import array
import re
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

_ONECORE_VOICES_CATEGORY = r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices"
_SAPI_VOICES_CATEGORY = r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices"

_LATIN_RE = re.compile(r"[A-Za-z]")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
_WORDCHAR_RE = re.compile(r"\w", re.UNICODE)
_ENGLISH_PREFERRED_NAMES = ("mark", "david", "george", "guy", "james", "richard", "ryan")

_english_token_cache = {"loaded": False, "id": None}
_english_token_lock = threading.Lock()


def split_by_language(text: str):
    """Делит текст на последовательные фрагменты [(lang, text), ...], lang: 'ru' или 'en'.

    Латинские буквы -> 'en', кириллица -> 'ru'. Цифры, пробелы и знаки препинания
    остаются в языке соседнего слова, поэтому фразы не дробятся без нужды.
    """
    text = str(text or "")
    langs = []
    for ch in text:
        if _LATIN_RE.match(ch):
            langs.append("en")
        elif _CYRILLIC_RE.match(ch):
            langs.append("ru")
        else:
            langs.append(None)

    # Нейтральные символы наследуют язык предыдущей буквы (в начале - следующей).
    last = None
    for i, lang in enumerate(langs):
        if lang is None:
            langs[i] = last
        else:
            last = lang
    nxt = None
    for i in range(len(langs) - 1, -1, -1):
        if langs[i] is None:
            langs[i] = nxt
        else:
            nxt = langs[i]

    segments = []
    for ch, lang in zip(text, langs):
        lang = lang or "ru"
        if segments and segments[-1][0] == lang:
            segments[-1][1].append(ch)
        else:
            segments.append((lang, [ch]))
    return [(lang, "".join(chars)) for lang, chars in segments if "".join(chars).strip()]


def has_english(text: str) -> bool:
    return bool(_LATIN_RE.search(str(text or "")))


def _is_speakable(text: str) -> bool:
    return bool(_WORDCHAR_RE.search(text))


def _resample_mono16(pcm_bytes: bytes, src_rate: int, dst_rate: int) -> bytes:
    """Линейная передискретизация 16-бит моно PCM (нужна, если частоты голосов различаются)."""
    if src_rate == dst_rate or not pcm_bytes or len(pcm_bytes) % 2 != 0:
        return pcm_bytes
    src = array.array("h")
    src.frombytes(pcm_bytes)
    n_src = len(src)
    n_dst = max(1, int(n_src * dst_rate / src_rate))
    out = array.array("h", [0]) * n_dst
    ratio = src_rate / dst_rate
    for i in range(n_dst):
        pos = i * ratio
        idx = int(pos)
        frac = pos - idx
        a = src[min(idx, n_src - 1)]
        b = src[min(idx + 1, n_src - 1)]
        out[i] = int(a + (b - a) * frac)
    return out.tobytes()


def _downmix_to_mono(pcm_bytes: bytes, channels: int) -> bytes:
    """Сводит многоканальный 16-бит PCM к моно (среднее каналов), чтобы фрагмент
    с другим числом каналов не терялся при склейке голосов."""
    if channels <= 1 or len(pcm_bytes) % 2 != 0:
        return pcm_bytes
    samples = array.array("h")
    samples.frombytes(pcm_bytes)
    usable = len(samples) - len(samples) % channels
    out = array.array("h", [0]) * (usable // channels)
    for i in range(usable // channels):
        out[i] = sum(samples[i * channels:(i + 1) * channels]) // channels
    return out.tobytes()


def _find_english_voice_token_id():
    """Ищет установленный английский голос SAPI/OneCore (предпочтительно мужской en-US)."""
    with _english_token_lock:
        if _english_token_cache["loaded"]:
            return _english_token_cache["id"]
        best_id, best_score = None, -1
        for category_id in (_ONECORE_VOICES_CATEGORY, _SAPI_VOICES_CATEGORY):
            try:
                category = win32com.client.Dispatch("SAPI.SpObjectTokenCategory")
                category.SetId(category_id, False)
                tokens = category.EnumerateTokens()
                count = int(tokens.Count)
            except Exception:
                continue
            for i in range(count):
                try:
                    token = tokens.Item(i)
                    lang_attr = str(token.GetAttribute("Language") or "")
                    primary = int(lang_attr.split(";")[0].strip(), 16) if lang_attr else 0
                    if primary & 0x3FF != 0x09:  # 0x09 - английский язык
                        continue
                    gender = str(token.GetAttribute("Gender") or "").lower()
                    name = str(token.GetAttribute("Name") or token.GetDescription() or "").lower()
                except Exception:
                    continue
                score = 1
                if primary == 0x409:
                    score += 2
                if gender == "male":
                    score += 4
                if any(n in name for n in _ENGLISH_PREFERRED_NAMES):
                    score += 1
                if score > best_score:
                    best_id, best_score = token.Id, score
        _english_token_cache["loaded"] = True
        _english_token_cache["id"] = best_id
        return best_id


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

    @staticmethod
    def _pick_pyttsx3_voice_id(engine, english: bool):
        """Возвращает id английского (english=True) или русского голоса pyttsx3, если он есть."""
        try:
            voices = engine.getProperty("voices")
        except Exception:
            return None
        best_id, best_score = None, 0
        for voice in voices:
            name = (voice.name or "").lower()
            langs = str(getattr(voice, "languages", "")).lower()
            vid = str(getattr(voice, "id", "")).lower()
            if english:
                is_match = (
                    "english" in name or "en-us" in langs or "en-gb" in langs
                    or "en_us" in vid or "en-us" in vid or "enus" in vid
                    or any(n in name for n in ("david", "zira", "mark", "hazel", "george"))
                )
            else:
                is_match = "russian" in name or "irina" in name or "pavel" in name or "ru-ru" in langs or "ru_ru" in vid
            if not is_match:
                continue
            score = 1 + (2 if any(n in name for n in _ENGLISH_PREFERRED_NAMES) and english else 0)
            if score > best_score:
                best_id, best_score = voice.id, score
        return best_id

    def _synthesize_segment_pcm(self, text: str, token_id: str, settings: dict, english: bool = False):
        """Синтезирует один фрагмент выбранным голосом SAPI, возвращает (pcm, rate, channels).

        english=True: фрагмент помечается языком en-US (0x409), а понижение тона, рассчитанное на
        русский голос Pavel, не применяется — иначе английский звучит глухо и «неразборчиво».
        """
        voice = win32com.client.Dispatch("SAPI.SpVoice")
        token = win32com.client.Dispatch("SAPI.SpObjectToken")
        token.SetId(token_id)
        voice.Voice = token

        speech_rate = int(settings.get("speech_rate", 210))
        sapi_rate = max(-10, min(10, round((speech_rate - 185) / 20)))
        voice.Rate = sapi_rate
        voice.Volume = 100

        mem = win32com.client.Dispatch("SAPI.SpMemoryStream")
        try:
            mem.Format.Type = 22  # SPSF_22kHz16BitMono: единый формат для всех голосов
        except Exception:
            pass
        voice.AudioOutputStream = mem

        safe_text = xml_escape(text)
        if english:
            ssml = f"<lang langid='409'>{safe_text}</lang>"
        else:
            # Понижаем тембр для спокойного баритона в стиле Д.Ж.А.Р.В.И.С.
            ssml = f"<pitch absmiddle='-4'>{safe_text}</pitch>"
        voice.Speak(ssml, 8)  # 8 = SVSFIsXML

        pcm_bytes = bytes(mem.GetData())
        fmt = mem.Format.GetWaveFormatEx()
        return pcm_bytes, int(fmt.SamplesPerSec), int(fmt.Channels)

    def _synthesize_jarvis_pcm(self, text: str, settings: dict, with_effect: bool = True):
        """Синтезирует речь: русский - голосом Pavel, английские фразы - английским голосом."""
        segments = split_by_language(text)
        english_id = _find_english_voice_token_id() if any(l == "en" for l, _ in segments) else None

        chunks = []  # [(pcm, rate, channels)]
        for lang, part in segments:
            if not _is_speakable(part):
                continue
            result = None
            if lang == "en" and english_id:
                try:
                    result = self._synthesize_segment_pcm(part, english_id, settings, english=True)
                except Exception as e:
                    print(f"⚠️ Английский голос недоступен ({e}), читаю фрагмент голосом Pavel.")
            if result is None:
                result = self._synthesize_segment_pcm(part, _ONECORE_PAVEL_TOKEN, settings)
            if result[0]:
                chunks.append(result)

        if not chunks:
            return b"", 22050, 1

        # Все голоса сводим к моно и приводим к частоте первого фрагмента:
        # иначе фрагмент с другим числом каналов молча терялся бы.
        sample_rate = chunks[0][1]
        parts = []
        for pcm, rate, ch in chunks:
            mono = _downmix_to_mono(pcm, ch)
            parts.append(_resample_mono16(mono, rate, sample_rate))
        pcm_bytes = b"".join(parts)
        channels = 1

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
            # Озвучка выключена: уже идущая речь тоже должна замолчать.
            self.stop()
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
                segments = split_by_language(text)
                if any(lang == "en" for lang, _ in segments):
                    en_id = self._pick_pyttsx3_voice_id(engine, english=True)
                    ru_id = self._pick_pyttsx3_voice_id(engine, english=False)
                    if en_id:
                        for lang, part in segments:
                            if not _is_speakable(part):
                                continue
                            voice_id = en_id if lang == "en" else ru_id
                            if voice_id:
                                engine.setProperty("voice", voice_id)
                            engine.say(part)
                    else:
                        engine.say(text)
                else:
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
