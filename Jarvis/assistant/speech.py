import array
import math
import os
import re
import threading
import time
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from assistant.lazy import LazyModule

winsound = LazyModule('winsound')
pyaudio = LazyModule('pyaudio')
pythoncom = LazyModule('pythoncom')
pyttsx3 = LazyModule('pyttsx3')
win32com = LazyModule('win32com')

from config import load_settings

_ONECORE_PAVEL_TOKEN = (
    r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens\MSTTS_V110_ruRU_PavelM"
)
_ONECORE_IRINA_TOKEN = (
    r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens\MSTTS_V110_ruRU_IrinaM"
)

# Пять разных голосов, пять Silero-speaker ID; SAPI fallback различается тембром/скоростью.
VOICE_PROFILES = {
    'jarvis': {'label': 'Пятница — спокойный (Silero Baya)', 'speaker': 'baya', 'token': _ONECORE_PAVEL_TOKEN,
               'pitch': -4, 'rate': 0, 'effect': True},
    'kseniya': {'label': 'Ксения — тёплый женский (Silero Kseniya)', 'speaker': 'kseniya', 'token': _ONECORE_IRINA_TOKEN,
                'pitch': 0, 'rate': 0, 'effect': False},
    'xenia': {'label': 'Ксения 2 — мягкий женский (Silero Xenia)', 'speaker': 'xenia', 'token': _ONECORE_IRINA_TOKEN,
              'pitch': 2, 'rate': -10, 'effect': False},
    'aidar': {'label': 'Айдар — уверенный мужской (Silero Aidar)', 'speaker': 'aidar', 'token': _ONECORE_PAVEL_TOKEN,
              'pitch': -2, 'rate': 8, 'effect': False},
    'eugene': {'label': 'Евгений — глубокий мужской (Silero Eugene)', 'speaker': 'eugene', 'token': _ONECORE_PAVEL_TOKEN,
               'pitch': -6, 'rate': -12, 'effect': False},
    'pavel': {'label': 'Павел — системный голос (совместимость)', 'speaker': 'eugene', 'token': _ONECORE_PAVEL_TOKEN,
              'pitch': 0, 'rate': 0, 'effect': False},
    'default': {'label': 'Системный голос (совместимость)', 'speaker': 'baya', 'token': _ONECORE_PAVEL_TOKEN,
                'pitch': 0, 'rate': 0, 'effect': False},
}
SELECTABLE_VOICES = ('jarvis', 'kseniya', 'xenia', 'aidar', 'eugene')


def voice_profile(value):
    return VOICE_PROFILES.get(str(value or '').lower().strip(), VOICE_PROFILES['jarvis'])


_LATIN_RE = re.compile(r"[A-Za-z]")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
_WORDCHAR_RE = re.compile(r"\w", re.UNICODE)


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


# TTS всегда использует один русский голос. Латинские термины заменяются
# фонетическим написанием, чтобы SAPI не переключался на другой диктор.
_LATIN_WORD_RE = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)*")
_TTS_TERMS = {
    "chrome": "Хром", "chromium": "Хром", "telegram": "Телеграм",
    "whatsapp": "Ватсап", "minecraft": "Майнкрафт", "wikipedia": "Википедия",
    "youtube": "Ютуб", "google": "Гугл", "yandex": "Яндекс", "python": "Пайтон",
    "jarvis": "Джарвис", "friday": "Фрайдей", "vs": "Ви-эс", "vscode": "Ви-эс код",
    "code": "Код", "api": "ей-пи-ай", "tts": "ти-ти-эс", "pc": "пи-си",
    "ok": "окей", "hello": "Хеллоу", "world": "Ворлд", "browser": "Браузер",
    "steam": "Стим", "discord": "Дискорд", "spotify": "Спотифай", "vlc": "Ви-эл-си",
    "word": "Ворд", "excel": "Эксел", "powerpoint": "Пауэрпойнт", "notepad": "Блокнот",
    "calc": "Калькулятор", "calculator": "Калькулятор", "i": "Ай",
    "how": "Хау", "are": "Ар", "you": "Ю", "the": "Зэ", "and": "Энд",
    "open": "Опен", "play": "Плей", "music": "Мьюзик", "song": "Сонг",
    "time": "Тайм", "what": "Уот", "is": "Из", "my": "Май", "me": "Ми",
    "please": "Плиз", "thanks": "Тхэнкс", "don't": "Донт", "can't": "Кант",
    "won't": "Вонт", "i'm": "Ай м", "it's": "Итс", "that's": "Зетс", "what's": "Уотс",
}
_ACRONYM_LETTERS = {
    "a": "эй", "b": "би", "c": "си", "d": "ди", "e": "и", "f": "эф",
    "g": "джи", "h": "эйч", "i": "ай", "j": "джей", "k": "кей", "l": "эл",
    "m": "эм", "n": "эн", "o": "оу", "p": "пи", "q": "кью", "r": "ар",
    "s": "эс", "t": "ти", "u": "ю", "v": "ви", "w": "дабл-ю", "x": "экс",
    "y": "вай", "z": "зед",
}
_ACRONYM_WORDS = {
    "api", "tts", "pc", "vlc", "cpu", "gpu", "ram", "ssd", "http", "https",
    "url", "ip", "wifi", "usb", "pdf", "html", "css", "js", "ai",
}
_ENG_SOUND = {
    "a": "а", "b": "б", "c": "к", "d": "д", "e": "э", "f": "ф", "g": "г",
    "h": "х", "i": "и", "j": "дж", "k": "к", "l": "л", "m": "м", "n": "н",
    "o": "о", "p": "п", "q": "к", "r": "р", "s": "с", "t": "т", "u": "у",
    "v": "в", "w": "в", "x": "кс", "y": "и", "z": "з",
}
_ENG_DIGRAPHS = (
    ("tion", "шн"), ("sion", "шн"), ("tch", "ч"), ("igh", "ай"),
    ("ch", "ч"), ("sh", "ш"), ("ph", "ф"), ("th", "с"), ("wh", "в"),
    ("ck", "к"), ("qu", "кв"), ("ng", "нг"), ("ee", "и"), ("ea", "и"),
    ("oo", "у"), ("ou", "ау"), ("ow", "ау"), ("ai", "эй"), ("ay", "эй"),
    ("ey", "эй"), ("ie", "и"), ("er", "эр"), ("or", "ор"), ("ar", "ар"),
)


def _transliterate_english_word(word: str) -> str:
    lower = word.lower().replace("’", "'")
    if lower in _TTS_TERMS:
        return _TTS_TERMS[lower]
    # Известные аббревиатуры читаем по буквам в любом регистре. Обычное
    # uppercase-слово не превращаем в набор букв без необходимости.
    if lower in _ACRONYM_WORDS:
        return "-".join(_ACRONYM_LETTERS.get(ch, ch) for ch in lower)
    lower = lower.replace("'", "")
    result = []
    index = 0
    while index < len(lower):
        for source, target in _ENG_DIGRAPHS:
            if lower.startswith(source, index):
                result.append(target)
                index += len(source)
                break
        else:
            char = lower[index]
            result.append(_ENG_SOUND.get(char, char))
            index += 1
    return "".join(result)


def prepare_tts_text(text: str) -> str:
    """Возвращает текст для единого русского TTS без переключения языка голоса."""
    return _LATIN_WORD_RE.sub(lambda match: _transliterate_english_word(match.group(0)), str(text or ""))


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
        profile = str(settings.get('voice_profile', 'jarvis')).lower()
        if profile in ('kseniya', 'xenia') and not selected_voice:
            selected_voice = 'irina'
        if profile in ('jarvis', 'pavel', 'aidar', 'eugene') and not selected_voice:
            selected_voice = 'pavel'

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
    def _pick_pyttsx3_voice_id(engine, settings=None):
        """Сохраняет предпочтение профиля; если его нет, выбирает любой русский голос."""
        try:
            voices = engine.getProperty("voices")
        except Exception:
            return None
        settings = settings or {}
        selected = str(settings.get('voice_name') or '').strip().lower()
        profile = str(settings.get('voice_profile') or 'jarvis').lower().strip()
        if not selected:
            if profile in ('kseniya', 'xenia'):
                selected = 'irina'
            elif profile in ('jarvis', 'pavel', 'aidar', 'eugene'):
                selected = 'pavel'
        if selected:
            for voice in voices:
                name = str(getattr(voice, 'name', '') or '').lower()
                vid = str(getattr(voice, 'id', '') or '').lower()
                if (selected in name or selected in vid
                        or selected == 'irina' and 'ирина' in name
                        or selected == 'pavel' and 'павел' in name):
                    return voice.id
        for voice in voices:
            name = str(getattr(voice, 'name', '') or '').lower()
            langs = str(getattr(voice, 'languages', '')).lower()
            vid = str(getattr(voice, 'id', '')).lower()
            if ('russian' in name or 'irina' in name or 'pavel' in name or 'ирина' in name or 'павел' in name
                    or 'ru-ru' in langs or 'ru_ru' in vid or 'ru_ru' in name):
                return voice.id
        return None

    def _synthesize_segment_pcm(self, text: str, token_id: str, settings: dict):
        """Синтезирует текст выбранным токеном SAPI без смены диктора."""
        client = win32com.client
        voice = client.Dispatch("SAPI.SpVoice")
        token = client.Dispatch("SAPI.SpObjectToken")
        try:
            token.SetId(token_id)
            voice.Voice = token
        except Exception:
            if token_id == _ONECORE_IRINA_TOKEN:
                token.SetId(_ONECORE_PAVEL_TOKEN)
                voice.Voice = token
            else:
                raise

        profile = voice_profile(settings.get('voice_profile', 'jarvis'))
        speech_rate = int(settings.get("speech_rate", 210)) + profile['rate']
        sapi_rate = max(-10, min(10, round((speech_rate - 185) / 20)))
        voice.Rate = sapi_rate
        voice.Volume = 100

        mem = client.Dispatch("SAPI.SpMemoryStream")
        try:
            mem.Format.Type = 22  # SPSF_22kHz16BitMono: единый формат для всех голосов
        except Exception:
            pass
        voice.AudioOutputStream = mem

        safe_text = xml_escape(text)
        # Понижаем тембр для спокойного баритона в стиле Д.Ж.А.Р.В.И.С.
        # Не добавляем <lang>: он может заставить SAPI выбрать другой голос.
        pitch = profile['pitch']
        ssml = f"<pitch absmiddle='{pitch}'>{safe_text}</pitch>"
        voice.Speak(ssml, 8)  # 8 = SVSFIsXML

        pcm_bytes = bytes(mem.GetData())
        fmt = mem.Format.GetWaveFormatEx()
        return pcm_bytes, int(fmt.SamplesPerSec), int(fmt.Channels)

    def _synthesize_jarvis_pcm(self, text: str, settings: dict, with_effect: bool = True):
        """Синтезирует всю фразу одним русским голосом Pavel.

        Латинские слова заранее транслитерируются. Это убирает резкую смену
        тембра и не даёт SAPI самостоятельно переключаться на английский голос.
        """
        prepared = prepare_tts_text(text)
        if not _is_speakable(prepared):
            return b"", 22050, 1

        token = voice_profile(settings.get('voice_profile', 'jarvis'))['token']
        pcm_bytes, sample_rate, channels = self._synthesize_segment_pcm(
            prepared, token, settings
        )
        if not pcm_bytes:
            return b"", sample_rate, 1

        # Даже если драйвер вернул стерео, воспроизведение остаётся моно,
        # как и при едином русском профиле голоса.
        pcm_bytes = _downmix_to_mono(pcm_bytes, channels)
        channels = 1
        if with_effect:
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
            if os.name == 'nt':
                pythoncom.CoInitialize()
                initialized = True
            if profile in SELECTABLE_VOICES and settings.get('offline_tts', False):
                try:
                    from assistant import silero
                    pcm, rate, channels = silero.synthesize(text, voice_profile(profile)['speaker'])
                    if pcm:
                        if not stopped.is_set():
                            self._play_pcm(pcm, rate, channels, stopped)
                        return
                except Exception as e:
                    print(f'⚠️ Silero недоступен, использую SAPI: {e}')
            if profile in SELECTABLE_VOICES or profile == 'pavel':
                try:
                    pcm, rate, channels = self._synthesize_jarvis_pcm(
                        text, settings, with_effect=voice_profile(profile)['effect']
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
                # Выбираем русский голос один раз и озвучиваем всю фразу им же.
                # Английский фрагмент больше не переключает pyttsx3 на en-US.
                ru_id = self._pick_pyttsx3_voice_id(engine, settings)
                if ru_id:
                    engine.setProperty("voice", ru_id)
                engine.say(prepare_tts_text(text))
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
    except (RuntimeError, OSError, ImportError) as exc:
        print(f"⚠️ Не удалось воспроизвести сигнал: {exc}")


ALARM_MELODIES = {
    'gentle': ((523, .32), (659, .32), (784, .48), (659, .32), (523, .48)),
    'chime': ((659, .30), (784, .30), (988, .45), (784, .30), (659, .45)),
    'dawn': ((440, .32), (554, .32), (659, .36), (880, .55), (659, .40)),
}


def _play_alarm_tone(frequency, duration):
    """Мягкий синус с затуханием; стандартный Beep — fallback при отсутствии PyAudio."""
    if os.name != 'nt':
        return False
    sample_rate = 22050
    count = int(sample_rate * duration)
    envelope = max(1, int(sample_rate * .06))
    pcm = array.array('h')
    for i in range(count):
        fade = min(1, i / envelope, (count - i) / envelope)
        pcm.append(int(9000 * fade * math.sin(2 * math.pi * frequency * i / sample_rate)))
    try:
        pa = pyaudio.PyAudio()
        stream = pa.open(format=pyaudio.paInt16, channels=1, rate=sample_rate, output=True)
        try:
            stream.write(pcm.tobytes())
        finally:
            stream.stop_stream()
            stream.close()
            pa.terminate()
        return True
    except Exception:
        return False


def timer_alarm():
    """Долгий, приятный сигнал таймера/будильника; не прерывает озвучку, только после него."""
    settings = load_settings()
    if not settings.get('alarm_sound', True):
        return
    name = str(settings.get('alarm_sound_profile', 'gentle')).lower()
    melody = ALARM_MELODIES.get(name, ALARM_MELODIES['gentle'])
    for _ in range(2):
        for frequency, duration in melody:
            if not _play_alarm_tone(frequency, duration):
                _beep(frequency, int(duration * 1000))
            time.sleep(.07)
        time.sleep(.25)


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
