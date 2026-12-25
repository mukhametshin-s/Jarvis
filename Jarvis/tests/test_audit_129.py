"""Регрессии аудита: единый TTS, таймауты/VAD и гонки меню заданий."""
import json
import sys
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import config

try:
    from test_audit_fixes import windows_stubs
except ImportError:
    from tests.test_audit_fixes import windows_stubs

ROOT = Path(__file__).resolve().parent.parent


class SpeechAndTimeoutSettings(unittest.TestCase):
    def test_loaded_durations_are_safe(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            settings_file = folder / "settings.json"
            settings_file.write_text(json.dumps({
                "active_timeout": 1,
                "speech_pause_threshold": 0.8,
                "listen_timeout": -2,
                "phrase_time_limit": 7.5,
            }), encoding="utf-8")
            with patch.object(config, "CONFIG_DIR", folder), \
                    patch.object(config, "SETTINGS_FILE", settings_file):
                loaded = config.load_settings()
        self.assertEqual(loaded["active_timeout"], 10)
        self.assertEqual(loaded["speech_pause_threshold"], 0.8)
        self.assertEqual(loaded["listen_timeout"], config.DEFAULT_SETTINGS["listen_timeout"])
        self.assertEqual(loaded["phrase_time_limit"], 7.5)

    def test_gui_values_are_validated(self):
        clean, errors = config.sanitize_settings_update({
            "active_timeout": "12",
            "listen_timeout": "20",
            "phrase_time_limit": "7.5",
            "speech_pause_threshold": "0.8",
        })
        self.assertEqual(errors, {})
        self.assertEqual(clean, {
            "active_timeout": 12,
            "listen_timeout": 20,
            "phrase_time_limit": 7.5,
            "speech_pause_threshold": 0.8,
        })
        clean, errors = config.sanitize_settings_update({
            "active_timeout": 12.5, "listen_timeout": 20.5,
        })
        self.assertEqual(errors, {})
        self.assertEqual(clean, {"active_timeout": 12.5, "listen_timeout": 20.5})
        for payload in (
            {"active_timeout": 9}, {"active_timeout": 16},
            {"listen_timeout": 0},
            {"phrase_time_limit": float("nan")},
            {"speech_pause_threshold": True}, {"speech_pause_threshold": 4},
            {"active_timeout": 10 ** 1000},
        ):
            with self.subTest(payload=payload):
                clean, errors = config.sanitize_settings_update(payload)
                self.assertEqual(clean, {})
                self.assertTrue(errors)

    def test_timeout_boundaries_are_normalized_on_python311(self):
        cases = (
            (config.normalize_active_timeout, config.MIN_ACTIVE_TIMEOUT, config.MAX_ACTIVE_TIMEOUT),
            (config.normalize_wake_reply_timeout, config.MIN_WAKE_REPLY_TIMEOUT, config.MAX_WAKE_REPLY_TIMEOUT),
            (config.normalize_speech_pause_threshold, config.MIN_SPEECH_PAUSE_THRESHOLD, config.MAX_SPEECH_PAUSE_THRESHOLD),
        )
        for normalize, low, high in cases:
            for value in (low, high, float(low), float(high)):
                with self.subTest(normalize=normalize.__name__, value=value):
                    self.assertEqual(normalize(value), value)

    def test_app_and_console_share_timeout_normalization(self):
        with windows_stubs():
            import app
            import main
            for module in (app, main):
                with patch.object(module, "load_settings", return_value={"active_timeout": 7}):
                    self.assertEqual(module.get_active_timeout(), 10)
                with patch.object(module, "load_settings", return_value={"active_timeout": 20}):
                    self.assertEqual(module.get_active_timeout(), 15)
                with patch.object(module, "load_settings", return_value={"active_timeout": 12}):
                    self.assertEqual(module.get_active_timeout(), 12)
        sys.modules.pop("main", None)


class SingleVoiceFallback(unittest.TestCase):
    def test_pyttsx3_fallback_speaks_transliterated_text_with_russian_voice(self):
        with windows_stubs():
            from assistant import speech
            manager = speech.VoiceManager()
            russian_voice = SimpleNamespace(
                name="Microsoft Irina - Russian", languages=["ru-RU"], id="RU-VOICE"
            )
            engine = MagicMock()
            engine.getProperty.return_value = [russian_voice]
            stopped = threading.Event()
            with patch.object(manager, "_setup_pyttsx3_engine", return_value=engine):
                manager._run_speech(
                    "Hello", {"voice_profile": "default", "speech_rate": 210}, stopped
                )
            engine.setProperty.assert_any_call("voice", "RU-VOICE")
            engine.say.assert_called_once_with("Хеллоу")
            self.assertTrue(stopped.is_set())

    def test_known_terms_and_acronyms_are_spoken_in_russian(self):
        with windows_stubs():
            from assistant import speech
            self.assertEqual(
                speech.prepare_tts_text("Открой Chrome и API"),
                "Открой Хром и ей-пи-ай",
            )
            self.assertEqual(speech.prepare_tts_text("HELLO world"), "Хеллоу Ворлд")


class _FakeStream:
    def __init__(self, chunks):
        self._chunks = iter(chunks)
        self.reads = 0

    def read(self, *args, **kwargs):
        self.reads += 1
        return next(self._chunks, b"")


class _FakeMicrophone:
    CHUNK = 160
    SAMPLE_RATE = 16000
    SAMPLE_WIDTH = 2

    def __init__(self, chunks):
        self.stream = _FakeStream(chunks)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ListenerVadRegression(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)
        from assistant import listener
        self.listener = listener
        self.addCleanup(
            setattr, listener.recognizer, "pause_threshold", listener.recognizer.pause_threshold
        )
        self.silence = b"\x00\x00" * 160
        self.speech = b"\x01\x00" * 160

    def run_listen(self, microphone, timeout, pause=0.2, non_speaking=0.02):
        listener = self.listener
        settings = {
            "microphone_index": None,
            "listen_timeout": 30,
            "phrase_time_limit": 15,
            "speech_pause_threshold": pause,
            "language": "ru-RU",
        }
        with patch.object(listener, "load_settings", return_value=settings), \
                patch.object(listener, "get_microphone", return_value=microphone), \
                patch.object(listener, "is_speaking", return_value=False), \
                patch.object(listener, "check_keyboard_interrupt", return_value=False), \
                patch.object(listener, "_last_noise_adjust", time.monotonic()), \
                patch.object(listener.recognizer, "energy_threshold", 0), \
                patch.object(listener.recognizer, "dynamic_energy_threshold", False), \
                patch.object(listener.recognizer, "non_speaking_duration", non_speaking), \
                patch.object(listener.recognizer, "recognize_google", return_value="открой хром") as recognize:
            result = listener.listen(timeout=timeout)
        return result, recognize, microphone.stream.reads

    def test_end_of_phrase_is_recognized_without_waiting_for_dialog_timeout(self):
        # 10 мс на блок. 1.3.0: пауза до конца фразы не короче 1,2 с
        # (MIN_END_SILENCE_SECONDS), даже если в настройках стоит 0,2 с, —
        # иначе фраза обрывалась примерно через секунду.
        microphone = _FakeMicrophone([self.speech] + [self.silence] * 200)
        result, recognize, reads = self.run_listen(microphone, timeout=15)
        self.assertEqual(result, "открой хром")
        recognize.assert_called_once()
        self.assertEqual(reads, 121)  # один блок речи + 120 блоков паузы (1,2 с)
        self.assertEqual(self.listener.last_listen_status(), "ok")

    def test_zero_preroll_does_not_drop_first_speech_block(self):
        microphone = _FakeMicrophone([self.speech] + [self.silence] * 20)
        result, recognize, reads = self.run_listen(
            microphone, timeout=15, non_speaking=0
        )
        self.assertEqual(result, "открой хром")
        self.assertTrue(recognize.call_args.args[0].frame_data.startswith(self.speech))

    def test_timeout_still_limits_wait_before_speech(self):
        microphone = _FakeMicrophone([self.silence] * 100)
        result, recognize, reads = self.run_listen(microphone, timeout=0.025)
        self.assertEqual(result, "")
        recognize.assert_not_called()
        self.assertEqual(reads, 3)  # 0.03 с уже превышает 0.025 с
        self.assertEqual(self.listener.last_listen_status(), "timeout")

    def test_long_phrase_keeps_long_pause_threshold(self):
        # 301 речевой блок = 3.01 с; 1.3.0 — пауза до конца фразы не короче 1.2 с,
        # то есть 120 тихих блоков, а не 0.7 с после вычитания паузы из длительности.
        microphone = _FakeMicrophone([self.speech] * 301 + [self.silence] * 200)
        result, recognize, reads = self.run_listen(microphone, timeout=15, pause=1.0)
        self.assertEqual(result, "открой хром")
        recognize.assert_called_once()
        self.assertEqual(reads, 421)


class TasksGuiRegression(unittest.TestCase):
    def test_tasks_have_modern_panel_and_stale_response_guards(self):
        html = (ROOT / "gui" / "index.html").read_text(encoding="utf-8")
        for needle in (
            'class="modal-overlay tasks-modal"', "tasks-panel", "tasks-day-picker",
            "tasksRequestSerial", "offset !== tasksOffset", "request !== tasksRequestSerial",
            "list.replaceChildren()", "prefers-reduced-motion",
        ):
            self.assertIn(needle, html)

    def test_voice_settings_are_wired_to_gui_and_backend(self):
        html = (ROOT / "gui" / "index.html").read_text(encoding="utf-8")
        for needle in (
            'id="cfgActiveTimeout"', 'id="cfgListenTimeout"',
            'id="cfgPhraseTimeLimit"', 'id="cfgSpeechPause"',
            "active_timeout: parseFloat", "speech_pause_threshold: parseFloat",
        ):
            self.assertIn(needle, html)
        app_source = (ROOT / "app.py").read_text(encoding="utf-8")
        for key in ("active_timeout", "listen_timeout", "phrase_time_limit", "speech_pause_threshold"):
            self.assertIn(f'"{key}"', app_source)


if __name__ == "__main__":
    unittest.main()
