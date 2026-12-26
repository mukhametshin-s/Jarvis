"""Регрессии релиза 1.3.2.

Проверяют то, что чинили в 1.3.2:
- год произносится словами и по падежу («1899» -> «тысяча восемьсот девяносто девятый»);
- скриншоты: правильный GUID папки, статический импорт PIL.ImageGrab, рабочий PowerShell-fallback;
- «открой что-нибудь для поиска в интернете» и подобные фразы уходят в браузер, а не в Qwen;
- громкость на компьютере: больше, меньше, выключить, включить;
- сообщения об ошибках модели не предлагают ту же модель, которая не ответила;
- список моделей Ollama кэшируется, а прогрев задевает кэш префикса.
"""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class YearSpeech(unittest.TestCase):
    """Календарный год озвучивается словами с учётом падежа."""

    def setUp(self):
        from assistant import speech
        self.speech = speech

    def test_year_words_by_case(self):
        self.assertEqual(self.speech.year_in_words(1899, "nominative"),
                         "одна тысяча восемьсот девяносто девятый")
        self.assertEqual(self.speech.year_in_words(1899, "genitive"),
                         "одна тысяча восемьсот девяносто девятого")
        self.assertEqual(self.speech.year_in_words(1899, "prepositional"),
                         "одна тысяча восемьсот девяносто девятом")
        self.assertEqual(self.speech.year_in_words(2026, "prepositional"),
                         "две тысячи двадцать шестом")
        self.assertEqual(self.speech.year_in_words(2026, "dative"),
                         "две тысячи двадцать шестому")
        self.assertEqual(self.speech.year_in_words(2026, "instrumental"),
                         "две тысячи двадцать шестым")

    def test_round_year_declines_last_word(self):
        self.assertEqual(self.speech.year_in_words(1900, "prepositional"),
                         "одна тысяча девятисотом")
        self.assertEqual(self.speech.year_in_words(2000, "genitive"), "двух тысяч")

    def test_tts_reads_year_as_words(self):
        text = self.speech.prepare_tts_text("1899 год")
        self.assertNotRegex(text, r"\d")
        self.assertIn("девяносто девятый", text)

    def test_tts_agrees_with_case(self):
        self.assertIn("девяносто девятом", self.speech.prepare_tts_text("в 1899 году"))
        self.assertIn("девяносто девятого", self.speech.prepare_tts_text("1899 года"))
        self.assertIn("двадцать шестого", self.speech.prepare_tts_text("25 декабря 2026 года"))

    def test_plain_number_stays_cardinal(self):
        self.assertEqual(self.speech.prepare_tts_text("Стоимость 1500 рублей"),
                         "Стоимость одна тысяча пятьсот рублей")

    def test_silero_text_has_no_digits(self):
        self.assertNotRegex(self.speech.prepare_silero_text("в 2024 году"), r"\d")

    def test_date_in_words(self):
        self.assertEqual(self.speech.date_in_words(25, "декабря", 2026),
                         "двадцать пятого декабря две тысячи двадцать шестого")


class ScreenshotFixes(unittest.TestCase):
    """Скриншоты: папка Windows, захват в frozen-сборке и запасной способ."""

    def test_known_folder_guid_is_correct(self):
        from assistant import commands
        # FOLDERID_Screenshots = {b7bede81-df94-4682-a7d8-57a52620b86f}.
        self.assertEqual(commands._SCREENSHOTS_FOLDER_ID, "B7BEDE81-DF94-4682-A7D8-57A52620B86F")

    def test_powershell_fallback_passes_path_via_environment(self):
        from assistant import commands
        with patch.object(commands.subprocess, "run",
                          return_value=SimpleNamespace(returncode=0, stderr=b"")) as run:
            commands._make_screenshot_powershell(Path("/tmp/shot.png"))
        self.assertTrue(run.called)
        args, kwargs = run.call_args
        self.assertIn("JARVIS_SCREENSHOT_PATH", kwargs.get("env", {}))
        self.assertNotIn("$args[0]", args[0][-1])

    def test_more_phrases_are_understood(self):
        from assistant import commands
        for phrase in ("сделай скриншот", "сделай скриншот экрана", "скриншот",
                       "сделай скриншот окна", "сделай снимок экрана", "сфотографируй экран"):
            self.assertTrue(commands._MAKE_SCREENSHOT_RE.fullmatch(phrase), phrase)

    def test_pil_imagegrab_is_statically_imported(self):
        source = (ROOT / "assistant" / "commands.py").read_text(encoding="utf-8")
        self.assertIn("from PIL import ImageGrab", source)
        spec = (ROOT / "Windows.spec").read_text(encoding="utf-8")
        self.assertIn("PIL.ImageGrab", spec)


class DeterministicWebRoutes(unittest.TestCase):
    """Поддерживаемые веб-команды не уходят в Qwen."""

    def test_browser_request_is_not_a_literal_search(self):
        from assistant import intent
        parsed = intent.parse("открой что нибудь для поиска в интернете")
        self.assertIsNotNone(parsed)
        self.assertEqual((parsed.kind, parsed.target, parsed.place), ("search", "", "web"))

    def test_similar_phrases_open_browser(self):
        from assistant import intent
        for phrase in ("открой что-нибудь для поиска в интернете", "открой браузер для поиска",
                       "открой интернет для поиска", "открой поиск в интернете"):
            parsed = intent.parse(phrase)
            self.assertEqual((parsed.kind, parsed.target), ("search", ""), phrase)

    def test_command_opens_browser_locally(self):
        from assistant import commands
        with patch.object(commands, "_open_browser", return_value="Открываю Яндекс Браузер.") as browser:
            answer = commands.handle_command("открой что нибудь для поиска в интернете")
        self.assertEqual(answer, "Открываю Яндекс Браузер.")
        self.assertTrue(browser.called)

    def test_local_command_does_not_reach_ai(self):
        from assistant import brain
        from assistant import commands
        with patch.object(commands, "volume_up", return_value=True):
            with patch.object(brain, "get_response", side_effect=AssertionError("ИИ не должен вызываться")):
                answer = brain.route_command("сделай громче")
        self.assertIsNotNone(answer)


class VolumeCommands(unittest.TestCase):
    """Громкость: больше, меньше, выключить и включить — в том числе «на компьютере»."""

    def test_action_detection(self):
        from assistant import commands
        cases = {
            "сделай громче": "up",
            "погромче": "up",
            "прибавь громкость": "up",
            "увеличь громкость на компьютере": "up",
            "громкость больше": "up",
            "сделай тише": "down",
            "убавь громкость на компьютере": "down",
            "уменьши звук": "down",
            "выключи звук": "mute",
            "выключи звук на компьютере": "mute",
            "без звука": "mute",
            "включи звук": "unmute",
            "включи громкость на компьютере": "unmute",
            "верни звук": "unmute",
        }
        for phrase, expected in cases.items():
            self.assertEqual(commands.volume_action(phrase), expected, phrase)

    def test_unrelated_phrase_is_not_volume(self):
        from assistant import commands
        self.assertIsNone(commands.volume_action("найди файл на компьютере"))
        self.assertIsNone(commands.volume_action("открой звук"))

    def test_handled_locally(self):
        from assistant import commands
        with patch.object(commands, "volume_up", return_value=True), \
                patch.object(commands, "volume_down", return_value=True), \
                patch.object(commands, "volume_mute", return_value=True), \
                patch.object(commands, "volume_unmute", return_value=True):
            self.assertEqual(commands.handle_command("увеличь громкость на компьютере"), "Делаю громче.")
            self.assertEqual(commands.handle_command("убавь громкость на компьютере"), "Делаю тише.")
            self.assertEqual(commands.handle_command("выключи звук на компьютере"), "Выключаю звук.")
            self.assertEqual(commands.handle_command("включи звук"), "Включаю звук.")

    def test_tool_supports_unmute(self):
        from assistant import tools
        with patch.object(tools, "volume_unmute", return_value=True) as unmute:
            result = tools.tool_volume_control("unmute")
        self.assertTrue(unmute.called)
        self.assertIn("включ", result.lower())


class ModelErrorMessages(unittest.TestCase):
    """Ошибки модели понятны и не предлагают ту же модель, что не ответила."""

    def test_suggestion_is_another_model(self):
        from assistant.ai_brain import other_model_suggestion
        for model in ("qwen2.5:3b", "qwen3:8b", "qwen2.5:7b", "qwen3:4b"):
            self.assertNotEqual(other_model_suggestion(model, [model]), model)

    def test_timeout_message_does_not_offer_same_model(self):
        from assistant.ai_brain import model_error_text
        text = model_error_text("qwen2.5:3b", "timeout", ["qwen2.5:3b"])
        self.assertNotIn("например qwen2.5:3b", text)
        self.assertIn("Попробуйте", text)
        self.assertIn("qwen2.5:3b", text)  # какая модель не ответила — это понятно сказать

    def test_messages_are_human_readable(self):
        from assistant.ai_brain import model_error_text
        for reason in ("timeout", "error", "empty", "garbage"):
            text = model_error_text("qwen3:8b", reason)
            self.assertTrue(text.strip())
            self.assertNotIn("Traceback", text)


class SpeedImprovements(unittest.TestCase):
    """Локальная модель отвечает быстрее: кэш моделей и прогрев префикса."""

    def test_installed_models_are_cached(self):
        from assistant import ollama_manager
        calls = []

        def fake_get_json(url, timeout=2.0):
            calls.append(url)
            return {"models": [{"name": "qwen2.5:3b"}]}

        ollama_manager.invalidate_models_cache()
        with patch.object(ollama_manager, "_get_json", side_effect=fake_get_json):
            first = ollama_manager.installed_models("http://localhost:11434/v1")
            second = ollama_manager.installed_models("http://localhost:11434/v1")
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1)

    def test_cache_can_be_refreshed(self):
        from assistant import ollama_manager
        with patch.object(ollama_manager, "_get_json", return_value={"models": [{"name": "qwen2.5:3b"}]}) as getter:
            ollama_manager.installed_models("http://localhost:11434/v1", max_age=0)
            ollama_manager.installed_models("http://localhost:11434/v1", max_age=0)
        self.assertEqual(getter.call_count, 2)

    def test_preload_warms_weights_and_prefix(self):
        from assistant import ollama_manager
        posted = []

        def fake_post(path, payload, timeout=8):
            posted.append((path, payload))
            return {}

        with patch.object(ollama_manager, "_post_json", side_effect=fake_post):
            ok = ollama_manager.preload_model("http://localhost:11434/v1", "qwen2.5:3b", "системный промпт")
        self.assertTrue(ok)
        self.assertTrue(any(path.endswith("/api/generate") for path, _ in posted))
        self.assertTrue(any(path.endswith("/api/chat") for path, _ in posted))

    def test_local_system_prompt_stays_a_stable_prefix(self):
        from assistant.ai_brain import LOCAL_SYSTEM_PROMPT, UniversalAIBrain
        prompt = UniversalAIBrain()._get_system_prompt(local=True)
        self.assertTrue(prompt.startswith(LOCAL_SYSTEM_PROMPT))
        self.assertIn("Сейчас ", prompt)


class Version(unittest.TestCase):
    """Версия релиза."""

    def test_version_is_not_older_than_132(self):
        import app_version

        parts = tuple(int(item) for item in app_version.__version__.split("."))
        self.assertGreaterEqual(parts, (1, 3, 2))


if __name__ == "__main__":
    unittest.main()
