"""Регрессии 1.3.0: точное время, пауза по треку, Silero, голос калькулятора,
досрочный обрыв распознавания, скриншоты и скорость ответа ИИ."""
import threading
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import config
from assistant import ai_brain, commands, listener, ollama_manager, speech

try:
    from test_audit_fixes import windows_stubs
except ImportError:
    from tests.test_audit_fixes import windows_stubs


class ExactTime(unittest.TestCase):
    """«Сколько времени» — точный местный час, а не описание работы системы."""

    def test_time_question_answered_locally(self):
        now = datetime.now()
        answer = commands.handle_command("сколько времени")
        self.assertIsNotNone(answer)
        self.assertIn(f"{now.hour:02d}:{now.minute:02d}", str(answer))
        self.assertIn("Сейчас", str(answer))
        # Никаких рассуждений про uptime.
        self.assertNotIn("систем", str(answer).lower())

    def test_time_phrases_variants(self):
        for phrase in ("сколько времени", "сколько время", "какой сейчас час",
                       "который час", "какое время", "время"):
            with self.subTest(phrase=phrase):
                answer = commands.handle_command(phrase)
                self.assertIsNotNone(answer, phrase)
                self.assertIn("Сейчас", str(answer), phrase)

    def test_spoken_time_is_words_not_digits(self):
        answer = commands.handle_command("сколько времени")
        spoken = getattr(answer, "spoken", "")
        self.assertTrue(spoken)
        self.assertNotRegex(spoken, r"\d")
        self.assertIn("час", spoken)

    def test_date_question(self):
        now = datetime.now()
        answer = commands.handle_command("какое сегодня число")
        self.assertIsNotNone(answer)
        self.assertIn(str(now.day), str(answer))
        spoken = getattr(answer, "spoken", "")
        self.assertNotRegex(spoken, r"\d")

    def test_timer_question_still_about_timer(self):
        # «сколько времени осталось» — про таймер, а не про время суток.
        self.assertIn("таймер", str(commands.handle_command("сколько времени осталось")).lower())

    def test_other_time_questions_go_to_ai(self):
        # Про полёт до Луны — это вопрос по существу, его решает ИИ.
        self.assertIsNone(commands.handle_command("сколько времени лететь до луны"))


class MediaPause(unittest.TestCase):
    """«Поставь паузу на трек» — команда медиаплеера."""

    def test_pause_on_track(self):
        with patch.object(commands, "music_play_pause", return_value=True) as pause:
            answer = commands.handle_command("поставь паузу на трек")
        pause.assert_called_once()
        self.assertIn("Пауза", str(answer))

    def test_pause_phrases_variants(self):
        for phrase in ("поставь паузу на трек", "поставь на паузу трек", "пауза на треке",
                       "трек на паузу", "поставь паузу на песню", "поставь паузу на аудио",
                       "поставь паузу на видео", "поставь на паузу музыку"):
            with self.subTest(phrase=phrase):
                with patch.object(commands, "music_play_pause", return_value=True) as pause:
                    answer = commands.handle_command(phrase)
                pause.assert_called_once()
                self.assertIn("Пауза", str(answer))

    def test_timer_pause_not_confused(self):
        # «поставь таймер на паузу» — это таймер, а не трек.
        with patch.object(commands, "music_play_pause", return_value=True) as pause:
            commands.handle_command("поставь таймер на паузу")
        pause.assert_not_called()

    def test_resume_track(self):
        with patch.object(commands, "music_play_pause", return_value=True) as play:
            answer = commands.handle_command("продолжи трек")
        play.assert_called_once()
        self.assertIn("Продолжаю", str(answer))


class SileroVoice(unittest.TestCase):
    """Silero читает английские слова и цифры по-русски."""

    def test_latin_is_transliterated(self):
        self.assertEqual(speech.prepare_silero_text("Открываю YouTube"), "Открываю Ютуб")
        self.assertEqual(speech.prepare_silero_text("Chrome и Python"), "Хром и Пайтон")

    def test_digits_are_words(self):
        self.assertEqual(speech.prepare_silero_text("2024"), "две тысячи двадцать четыре")
        self.assertNotRegex(speech.prepare_silero_text("в 2024 году"), r"\d")

    def test_clock_is_words(self):
        self.assertEqual(speech.prepare_silero_text("14:32"), "четырнадцать часов тридцать две минуты")

    def test_number_words_grammar(self):
        self.assertEqual(speech.number_to_words_ru(1), "один")
        self.assertEqual(speech.number_to_words_ru(2), "два")
        self.assertEqual(speech.number_to_words_ru(5), "пять")
        self.assertEqual(speech.number_to_words_ru(11), "одиннадцать")
        self.assertEqual(speech.number_to_words_ru(100), "сто")
        self.assertEqual(speech.number_to_words_ru(2024), "две тысячи двадцать четыре")
        self.assertEqual(speech.number_to_words_ru(3.5), "три целых пять десятых")

    def test_silero_receives_prepared_text(self):
        with windows_stubs():
            manager = speech.VoiceManager()
            stopped = threading.Event()
            settings = {"voice_profile": "jarvis", "offline_tts": True, "speech_rate": 210}
            with patch("assistant.silero.synthesize", return_value=(b"\x00\x00", 24000, 1)) as synth, \
                    patch.object(manager, "_play_pcm") as play:
                manager._run_speech("Открываю YouTube, 2024", settings, stopped)
            synth.assert_called_once()
            spoken_text = synth.call_args.args[0]
            self.assertEqual(spoken_text, "Открываю Ютуб, две тысячи двадцать четыре")
            self.assertEqual(synth.call_args.args[1], "baya")
            play.assert_called_once()

    def test_silero_tries_alternatives_when_model_fails(self):
        with windows_stubs():
            manager = speech.VoiceManager()
            stopped = threading.Event()
            settings = {"voice_profile": "jarvis", "offline_tts": True, "speech_rate": 210}
            calls = []

            def flaky(text, speaker):
                calls.append(text)
                if len(calls) == 1:
                    raise RuntimeError("модель не справилась")
                return (b"\x00\x00", 24000, 1)

            with patch("assistant.silero.synthesize", side_effect=flaky) as synth, \
                    patch.object(manager, "_play_pcm") as play:
                manager._run_speech("Открываю YouTube, 2024", settings, stopped)
            self.assertGreaterEqual(len(calls), 2)
            self.assertEqual(calls[0], "Открываю Ютуб, две тысячи двадцать четыре")
            self.assertNotRegex(calls[0], r"[A-Za-z0-9]")
            play.assert_called_once()

    def test_silero_failure_falls_back_to_profile_voice(self):
        # Модель молчит — говорит тот же профиль голосом Windows, а не базовым SAPI.
        with windows_stubs():
            manager = speech.VoiceManager()
            stopped = threading.Event()
            settings = {"voice_profile": "kseniya", "offline_tts": True, "speech_rate": 210}
            with patch("assistant.silero.synthesize", side_effect=RuntimeError("нет модели")), \
                    patch.object(manager, "_synthesize_jarvis_pcm",
                                 return_value=(b"\x00\x00", 22050, 1)) as profile_voice, \
                    patch.object(manager, "_play_pcm") as play:
                manager._run_speech("Привет", settings, stopped)
            profile_voice.assert_called_once()
            play.assert_called_once()


class CalculatorVoice(unittest.TestCase):
    """Калькулятор озвучивается выбранным голосом, а не базовым голосом Windows."""

    def test_calculator_has_spoken_text(self):
        answer = commands.handle_command("сколько будет 2 плюс 2")
        self.assertEqual(str(answer), "4")
        self.assertEqual(getattr(answer, "spoken", ""), "Результат: четыре")

    def test_calculator_result_survives_plain_text(self):
        # Ответ в чате остаётся числом (совместимость с 1.2.11).
        self.assertEqual(commands.handle_command("сколько будет 15 умножить на 15"), "225")

    def test_calculator_uses_selected_voice(self):
        with windows_stubs():
            from assistant import speech as speech_module
            with patch.object(speech_module, "load_settings", return_value={
                    "voice_profile": "kseniya", "offline_tts": True, "speech_rate": 210}), \
                    patch("assistant.silero.synthesize", return_value=(b"\x00\x00", 24000, 1)) as synth, \
                    patch.object(speech_module.VoiceManager, "_play_pcm"):
                speech_module.speak("Результат: четыре")
        synth.assert_called_once()
        self.assertEqual(synth.call_args.args[1], "kseniya")


class RecognitionNotCut(unittest.TestCase):
    """Фраза не обрывается примерно через секунду; 15-секундная логика сохранена."""

    def test_minimum_silence_before_phrase_end(self):
        self.assertGreaterEqual(listener.MIN_END_SILENCE_SECONDS, 1.2)

    def test_no_short_pause_shortcut(self):
        # Короткая фраза ждёт ту же паузу, что и длинная.
        self.assertGreaterEqual(listener.SHORT_PAUSE_SECONDS, listener.MIN_END_SILENCE_SECONDS)

    def test_fifteen_second_session_logic_kept(self):
        self.assertEqual(config.DEFAULT_SETTINGS["phrase_time_limit"], 15)
        self.assertEqual(config.DEFAULT_SETTINGS["active_timeout"], 15)
        self.assertEqual(config.DEFAULT_ACTIVE_TIMEOUT, 15)

    def test_default_pause_threshold_is_comfortable(self):
        self.assertGreaterEqual(config.DEFAULT_SPEECH_PAUSE_THRESHOLD, 1.2)


class ScreenshotsWork(unittest.TestCase):
    """Скриншот действительно создаётся, открывается и лежит в общей папке."""

    def test_screenshot_file_is_created(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp)
            with patch.object(commands, "SCREENSHOT_DIR", target), \
                    patch.object(commands, "ImageGrab") as grab:
                grab.grab.return_value.save.side_effect = lambda path: Path(path).write_bytes(b"png")
                path = commands.make_screenshot()
            self.assertTrue(path.is_file())
            self.assertGreater(path.stat().st_size, 0)
            self.assertEqual(path.parent, target)

    def test_powershell_fallback_when_pil_fails(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp)

            def fake_powershell(path):
                Path(path).write_bytes(b"png")
                return True

            with patch.object(commands, "SCREENSHOT_DIR", target), \
                    patch.object(commands, "ImageGrab") as grab, \
                    patch.object(commands, "_make_screenshot_powershell", side_effect=fake_powershell) as ps:
                grab.grab.side_effect = OSError("screen grab failed")
                path = commands.make_screenshot()
            ps.assert_called_once()
            self.assertTrue(path.is_file())

    def test_honest_error_when_capture_impossible(self):
        with TemporaryDirectory() as tmp:
            with patch.object(commands, "SCREENSHOT_DIR", Path(tmp)), \
                    patch.object(commands, "ImageGrab") as grab, \
                    patch.object(commands, "_make_screenshot_powershell", return_value=False):
                grab.grab.side_effect = OSError("screen grab failed")
                answer = commands.handle_command("сделай скриншот")
            self.assertIn("Не получилось", str(answer))

    def test_make_screenshot_phrases(self):
        for phrase in ("сделай скриншот", "сделай снимок экрана", "сфотографируй экран",
                       "скриншот сделай"):
            with self.subTest(phrase=phrase):
                with patch.object(commands, "make_screenshot", return_value=Path("x.png")), \
                        patch.object(commands, "SCREENSHOT_DIR", Path("C:/Users/u/Pictures/Screenshots")):
                    answer = commands.handle_command(phrase)
                self.assertIn("Скриншот сохранён", str(answer))

    def test_open_folder_and_result(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp)
            shot = target / "Screenshot_2026-01-01_10-00-00.png"
            shot.write_bytes(b"png")
            with patch.object(commands, "SCREENSHOT_DIR", target), \
                    patch.object(commands, "_last_screenshot", None), \
                    patch.object(commands, "_startfile", return_value=True) as start:
                commands.handle_command("открой папку со скриншотами")
                start.assert_called_once_with(str(target))
            # Просмотрщик на Windows может быть «Фотографии», поэтому проверяем
            # сам вызов открытия картинки, а не конкретный способ.
            with patch.object(commands, "SCREENSHOT_DIR", target), \
                    patch.object(commands, "_last_screenshot", None), \
                    patch.object(commands, "open_image_file", return_value=True) as opener:
                answer = commands.handle_command("открин скриншот")
            opener.assert_called_once_with(shot)
            self.assertIn("Открываю", str(answer))


class AiSpeed(unittest.TestCase):
    """Ответ ИИ не должен тянуться десятки секунд."""

    def test_timeouts_are_bounded(self):
        self.assertLessEqual(ai_brain.OLLAMA_TIMEOUT, 90)
        self.assertLessEqual(ai_brain.OPENROUTER_TIMEOUT, 30)

    def test_answer_token_budget_is_small(self):
        self.assertLessEqual(ai_brain.OLLAMA_MAX_TOKENS, 512)

    def test_local_request_keeps_model_hot(self):
        client = MagicMock()
        client.chat.completions.create.return_value = MagicMock()
        ollama_manager.create_chat(client, model="qwen3:8b", messages=[], max_tokens=512)
        extra = client.chat.completions.create.call_args.kwargs["extra_body"]
        self.assertEqual(extra["keep_alive"], "30m")
        self.assertEqual(extra["options"]["num_ctx"], 2048)
        self.assertEqual(extra["options"]["num_predict"], 512)

    def test_tools_are_skipped_for_plain_questions(self):
        self.assertFalse(ai_brain.needs_tools("почему небо голубое"))
        self.assertFalse(ai_brain.needs_tools("расскажи анекдот"))
        self.assertTrue(ai_brain.needs_tools("открой браузер"))
        self.assertTrue(ai_brain.needs_tools("какая погода в Москве"))
        self.assertTrue(ai_brain.needs_tools("сделай скриншот"))

    def test_local_prompt_is_short(self):
        self.assertLess(len(ai_brain.LOCAL_SYSTEM_PROMPT), len(ai_brain.SYSTEM_PROMPT))


if __name__ == '__main__':
    unittest.main()
