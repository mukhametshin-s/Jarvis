"""Регрессии 1.2.4–1.2.6: скорость команд, выключение микрофона, таймауты, спокойная сфера, точность ответов."""
import re
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import config
from assistant import ai_brain, app_launcher, brain, commands, gemini_ai
from assistant.voice_control import control_action
try:
    from test_audit_fixes import windows_stubs
except ImportError:
    from tests.test_audit_fixes import windows_stubs

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / 'gui' / 'index.html').read_text(encoding='utf-8')


class StopWords(unittest.TestCase):
    def test_stop_synonyms(self):
        for phrase in ('остановись', 'Стоп!', 'стоп, стоп', 'стой', 'замолчи', 'хватит', 'всё, хватит', 'прекрати слушать',
                       'хватит меня слушать', 'перестань слушать меня', 'не слушай', 'не слушай меня больше',
                       'выключи микрофон', 'отключи прослушивание', 'тихо', 'помолчи, пожалуйста', 'хватит говорить',
                       'Пятница, остановись'):
            with self.subTest(phrase=phrase):
                self.assertEqual(control_action(phrase), 'stop')

    def test_sleep_and_exit(self):
        for phrase in ('пока', 'до свидания', 'отбой', 'спасибо, пока'):
            self.assertEqual(control_action(phrase), 'sleep', phrase)
        for phrase in ('выключись', 'заверши работу', 'закройся'):
            self.assertEqual(control_action(phrase), 'exit', phrase)

    def test_ordinary_commands_are_untouched(self):
        for phrase in ('останови музыку', 'стоп музыка', 'открой википедию', 'сделай тише', 'выключи компьютер',
                       'выключи звук', 'почему люди молчат', 'пока не забыла поставь таймер', 'пятница', '', None):
            with self.subTest(phrase=phrase):
                self.assertIsNone(control_action(phrase))


class MicrophoneOff(unittest.TestCase):
    """Сон и сессия: пробуждение по слову, продолжение до «остановись»/тишины."""

    def setUp(self):
        stack = windows_stubs()
        stack.__enter__()
        self.addCleanup(stack.__exit__, None, None, None)
        import app
        self.app = app
        self.settings = dict(config.DEFAULT_SETTINGS)
        self.heard = []
        self.phrases = []
        self.clock = [100.0]

        def fake_speak(text, block=True):
            if 'Возвращаюсь в режим ожидания' in text:
                app.is_running = False

        for name, value in (('load_settings', lambda: dict(self.settings)), ('listen', self.listen),
                            ('is_speaking', lambda: False), ('speak', MagicMock(side_effect=fake_speak)), ('stop_speaking', MagicMock()),
                            ('activation_sound', MagicMock()), ('beep', MagicMock()), ('standby_sound', MagicMock()), ('unrecognized_sound', MagicMock()), ('update_ui_state', MagicMock()),
                            ('last_listen_status', lambda: 'timeout')):
            patcher = patch.object(app, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(app.time, 'monotonic', lambda: self.clock[0])
        patcher.start()
        self.addCleanup(patcher.stop)
        real_sleep = self.sleep = time.sleep
        patcher = patch.object(app.time, 'sleep', lambda seconds: real_sleep(min(seconds, 0.01)))
        patcher.start()
        self.addCleanup(patcher.stop)
        app.is_running = True
        self.addCleanup(setattr, app, 'is_running', False)

    def listen(self, timeout=None):
        self.heard.append(timeout)
        if self.phrases:
            return self.phrases.pop(0)
        # Детерминированно приближаем дедлайн, чтобы тест не ждал реальные
        # 15 секунд после исправления повторных ожиданий.
        self.clock[0] += 20
        return ''

    def run_session(self, process=None, seconds=0.4, during=None):
        with patch.object(self.app, 'process_command', side_effect=process) as mocked:
            thread = threading.Thread(target=self.app._voice_session, daemon=True)
            thread.start()
            self.sleep(seconds)
            if during:
                during()
                self.sleep(seconds)
            self.app.is_running = False
            thread.join(3)
        self.assertFalse(thread.is_alive())
        return mocked

    def last_state(self):
        return self.app.update_ui_state.call_args.args

    def test_wake_word_and_session_defaults(self):
        self.assertIs(config.DEFAULT_SETTINGS['wake_word_listening'], True)
        self.assertEqual(config.DEFAULT_SETTINGS['active_timeout'], 15)
        self.assertEqual(self.app.DEFAULT_ACTIVE_TIMEOUT, 15)
        self.assertTrue(self.app.wake_listening())

    def test_sleeping_listens_for_wake_word_without_click(self):
        self.run_session()
        self.assertTrue(self.heard)                      # фон слушал, клика не было
        self.assertEqual(self.heard[0], self.app.WAKE_POLL_TIMEOUT)
        self.assertLessEqual(self.app.WAKE_POLL_TIMEOUT, 1.0)
        self.assertEqual(self.last_state()[0], 'idle')   # сон, а не «микрофон выключен»

    def test_background_speech_without_wake_word_is_ignored(self):
        self.phrases = ['просто разговор, не команда', 'пятница', '']
        process = self.run_session()
        process.assert_not_called()
        self.assertEqual(self.last_state()[0], 'idle')

    def test_wake_word_with_command_in_one_utterance(self):
        self.phrases = ['пятница, открой википедию', '']
        self.run_session().assert_called_once_with('открой википедию', is_voice=True)

    def test_wake_word_alone_waits_for_command(self):
        self.phrases = ['пятница', 'который час', '']
        self.run_session().assert_called_once_with('который час', is_voice=True)

    def test_session_continues_until_silence(self):
        self.phrases = ['пятница', 'который час', 'поставь таймер', '']
        process = self.run_session()
        self.assertEqual([c.args[0] for c in process.call_args_list],
                         ['который час', 'поставь таймер'])
        self.assertEqual(self.last_state()[0], 'idle')

    def test_session_ends_on_stop_word(self):
        self.phrases = ['пятница', 'который час', 'остановись', 'не должно услышать']
        process = self.run_session()
        process.assert_called_once_with('который час', is_voice=True)
        self.assertEqual(self.last_state()[0], 'idle')
        self.assertEqual(self.last_state()[1], 'Скажите «Пятница».')

    def test_wake_word_plus_stop_does_not_execute(self):
        self.phrases = ['пятница, хватит', 'не должно услышать']
        self.run_session().assert_not_called()
        self.assertEqual(self.last_state()[0], 'idle')
        self.assertEqual(self.last_state()[1], 'Скажите «Пятница».')

    def test_click_is_an_optional_activation(self):
        self.phrases = ['который час', '']
        self.app.JarvisJsApi().on_sphere_clicked()
        self.run_session().assert_called_once_with('который час', is_voice=True)
        self.assertEqual(self.last_state()[0], 'idle')

    def test_question_of_assistant_is_answered_without_second_click(self):
        self.phrases = ['выключи компьютер', 'нет', '']

        def process(command, is_voice=False):
            self.app.pending_action = 'shutdown' if command == 'выключи компьютер' else None

        self.app.JarvisJsApi().on_sphere_clicked()
        self.assertEqual(self.run_session(process).call_count, 2)

    def test_second_click_stops_listening(self):
        self.app.dialog_active = True
        self.app.JarvisJsApi().on_sphere_clicked()
        self.assertTrue(self.app.stop_dialog.is_set())
        self.assertTrue(self.app.command_queue.empty())

    def test_typed_stop_word_returns_to_sleep(self):
        self.app.command_queue.put('__FORCE_WAKE__')
        self.app.pending_action = 'shutdown'
        self.app.JarvisJsApi()._execute_text_command('прекрати слушать')
        self.assertTrue(self.app.command_queue.empty())
        self.assertIsNone(self.app.pending_action)
        self.assertEqual(self.last_state()[0], 'idle')
        self.assertEqual(self.last_state()[1], 'Скажите «Пятница».')

    def test_background_listening_can_be_disabled(self):
        self.settings['wake_word_listening'] = False
        self.run_session()
        self.assertEqual(self.heard, [])
        self.assertEqual(self.last_state()[0], 'muted')
        clean, errors = config.sanitize_settings_update({'wake_word_listening': False})
        self.assertEqual((clean, errors), ({'wake_word_listening': False}, {}))


class ClearDialogHistory(unittest.TestCase):
    def test_api_clears_memory_and_resets_gemini_chat(self):
        with windows_stubs():
            import app
            from assistant import memory as memory_module
            gemini = MagicMock()
            gemini.gemini_brain.is_available.return_value = True
            with patch.dict('sys.modules', {'assistant.gemini_ai': gemini}), \
                    patch.object(memory_module.memory_manager, 'clear_short_term') as clear:
                result = app.JarvisJsApi().clear_dialog_history()
            self.assertTrue(result['success'])
            clear.assert_called_once_with()
            gemini.gemini_brain.sync_memory.assert_called_once_with(reset_chat=True)

    def test_clear_short_term_keeps_long_term_facts(self):
        from tempfile import TemporaryDirectory
        from assistant import memory as memory_module
        with TemporaryDirectory() as tmp:
            short, long_ = Path(tmp) / 'short.json', Path(tmp) / 'long.json'
            with patch.object(memory_module, 'SHORT_TERM_FILE', short), \
                    patch.object(memory_module, 'LONG_TERM_FILE', long_):
                manager = memory_module.MemoryManager()
                manager.add_message('user', 'привет')
                manager.add_message('assistant', 'привет!')
                manager.remember_fact('preferences', 'язык', 'русский')
                manager.clear_short_term()
                self.assertEqual(manager.get_short_term_history(), [])
                self.assertEqual(manager.get_long_term_data()['preferences'], {'язык': 'русский'})

    def test_gui_has_clear_button_with_confirmation(self):
        self.assertIn('clearDialogHistoryBtn', HTML)
        self.assertIn('clear_dialog_history', HTML)
        self.assertIn('confirm(', HTML)
        self.assertIn('ОЧИСТИТЬ', HTML)


class HideToTray(unittest.TestCase):
    """1.2.8: скрытие приложения — только в трей, без быстрой панели."""

    def setUp(self):
        stack = windows_stubs()
        stack.__enter__()
        self.addCleanup(stack.__exit__, None, None, None)
        import app
        self.app = app

    def test_hiding_main_window_only_hides_it(self):
        main_win = MagicMock()
        self.app.active_window = main_win
        self.app.window_visible = True
        self.app._set_window_visible(False)
        main_win.hide.assert_called_once_with()
        self.assertFalse(self.app.window_visible)
        self.app._set_window_visible(True)
        main_win.show.assert_called_once_with()
        self.assertTrue(self.app.window_visible)

    def test_no_quick_panel_left(self):
        self.assertFalse(hasattr(self.app, 'QUICK_PANEL_HTML'))
        self.assertFalse(hasattr(self.app, '_create_quick_panel'))
        self.assertFalse(hasattr(self.app, 'quick_window'))
        self.assertFalse(hasattr(self.app.JarvisJsApi, 'quick_listen'))


class ListenerTimeouts(unittest.TestCase):
    CHUNK_SECONDS = 1024 / 16000

    def setUp(self):
        stack = windows_stubs()
        stack.__enter__()
        self.addCleanup(stack.__exit__, None, None, None)
        from assistant import listener
        self.listener = listener
        self.clock = 100.0
        self.reads = 0
        recognizer = listener.recognizer
        recognizer.energy_threshold = 300
        recognizer.non_speaking_duration = 0.5
        recognizer.dynamic_energy_adjustment_damping = 0.15
        recognizer.dynamic_energy_ratio = 1.5
        self.source = MagicMock(CHUNK=1024, SAMPLE_RATE=16000, SAMPLE_WIDTH=2)
        self.microphone = MagicMock()
        self.microphone.__enter__.return_value = self.source
        self.microphone.__exit__.return_value = False
        for target, name, value in ((listener, 'get_microphone', lambda index: self.microphone),
                                    (listener, 'load_settings', lambda: dict(config.DEFAULT_SETTINGS)),
                                    (listener, 'is_speaking', lambda: False),
                                    (listener, 'check_keyboard_interrupt', lambda: False),
                                    (recognizer, 'adjust_for_ambient_noise', MagicMock()),
                                    (recognizer, 'recognize_google', MagicMock(return_value='Открой Википедию')),
                                    (listener.audioop, 'rms', lambda buffer, width: buffer[0] * 10),
                                    (listener.time, 'monotonic', lambda: self.clock)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def feed(self, loudness, read_seconds=CHUNK_SECONDS):
        """loudness(секунда) -> громкость блока; read_seconds — сколько на самом деле длилось чтение."""
        def read(size, exception_on_overflow=False):
            level = loudness(self.reads * self.CHUNK_SECONDS)
            self.reads += 1
            self.clock += read_seconds
            return bytes([level]) * 4
        self.source.stream.read = read

    def test_silence_ends_on_time_and_closes_microphone(self):
        self.feed(lambda second: 1)
        self.assertEqual(self.listener.listen(timeout=5), '')
        self.assertEqual(self.listener.last_listen_status(), 'timeout')
        self.assertAlmostEqual(self.clock - 100, 5, delta=0.1)
        self.microphone.__exit__.assert_called_once()

    def test_slow_driver_does_not_stretch_timeout(self):
        self.feed(lambda second: 1, read_seconds=1.0)
        self.listener.listen(timeout=5)
        self.assertAlmostEqual(self.clock - 100, 5, delta=1.1)

    def test_short_command_is_recognized_quickly(self):
        # 1.3.0: фраза не обрывается раньше, чем пройдёт пауза до конца фразы (1,2 с),
        # поэтому команда распознаётся примерно через 2,4 с, а не через 1,9 с.
        self.feed(lambda second: 200 if second < 1.2 else 1)
        self.assertEqual(self.listener.listen(timeout=5), 'открой википедию')
        self.assertEqual(self.listener.last_listen_status(), 'ok')
        self.assertLess(self.clock - 100, 1.2 + 1.4)

    def test_long_question_may_have_pauses(self):
        self.feed(lambda second: 200 if second < 4 or 4.85 < second < 6 else 1)
        self.listener.listen(timeout=5)
        self.assertGreater(self.clock - 100, 6.9)

    def test_noise_above_threshold_does_not_stretch_recording(self):
        self.listener.recognizer.energy_threshold = 60
        self.feed(lambda second: 200 if second < 1.2 else 10)     # шум громче порога, но намного тише голоса
        self.listener.listen(timeout=5)
        self.assertLess(self.clock - 100, 1.2 + 1.4)

    def test_status_is_reset_between_calls(self):
        self.listener._set_listen_status('unrecognized')
        with patch.object(self.listener, '_listen', return_value=''):
            self.listener.listen()
        self.assertEqual(self.listener.last_listen_status(), 'empty')


class FastLaunch(unittest.TestCase):
    """Запуск не спит, не ждёт программу и не спрашивает нейросеть."""

    def assert_fast(self, action, limit=1.0):
        started = time.perf_counter()
        result = action()
        self.assertLess(time.perf_counter() - started, limit)
        return result

    def test_website_opens_without_ai_and_without_waiting_for_browser(self):
        opened = threading.Event()

        def slow_browser(url):
            self.assertEqual(url, 'https://ru.wikipedia.org/')
            opened.set()
            time.sleep(3)
            return True

        for phrase in ('открой Википедию', 'открыть Википедию'):
            opened.clear()
            with patch.object(commands.webbrowser, 'open', side_effect=slow_browser), \
                    patch.object(brain.ai_brain, 'process') as ai:
                reply = self.assert_fast(lambda: brain.route_command(phrase))
                self.assertTrue(opened.is_set())
            ai.assert_not_called()
            self.assertIn('ткрываю', reply)

    def test_app_start_never_sleeps(self):
        process = MagicMock()
        process.poll.return_value = None
        with patch.object(commands, 'shutil_which', return_value='C:\\Windows\\System32\\calc.exe'), \
                patch.object(commands.subprocess, 'Popen', return_value=process) as popen, \
                patch('time.sleep', side_effect=AssertionError('пауза в пути запуска')):
            status, _, _ = self.assert_fast(lambda: commands.open_application('калькулятор'))
        self.assertEqual(status, 'launched')
        popen.assert_called_once()

    def test_no_sleep_in_launch_modules(self):
        for name in ('commands.py', 'app_launcher.py', 'intent.py', 'brain.py'):
            self.assertNotIn('sleep(', (ROOT / 'assistant' / name).read_text(encoding='utf-8'), name)

    def test_slow_startfile_does_not_block(self):
        started = threading.Event()

        def startfile(target):
            started.set()
            time.sleep(3)

        with patch.object(app_launcher.os, 'startfile', startfile, create=True):
            self.assertTrue(self.assert_fast(lambda: app_launcher._startfile('x.lnk')))
            self.assertTrue(started.is_set())

    def test_startfile_error_is_reported(self):
        with patch.object(app_launcher.os, 'startfile', side_effect=OSError('нет файла'), create=True):
            self.assertFalse(app_launcher._startfile('x.lnk'))

    def test_start_menu_is_scanned_once(self):
        folder = MagicMock()
        folder.rglob.return_value = []
        app_launcher._shortcuts_cache.clear()
        self.addCleanup(app_launcher._shortcuts_cache.clear)
        with patch.object(app_launcher, 'get_start_menu_dirs', return_value=[folder]):
            for _ in range(5):
                app_launcher.list_shortcuts()
        self.assertEqual(folder.rglob.call_count, 2)       # *.lnk и *.url

    def test_stale_program_list_does_not_wait_for_powershell(self):
        apps = [app_launcher.StoreApp('Telegram', 'tg')]
        with patch.object(app_launcher, '_start_apps_cache', (time.monotonic() - 1000, apps)), \
                patch.object(app_launcher.os, 'name', 'nt'), \
                patch.object(app_launcher, '_refresh_start_apps', side_effect=lambda: time.sleep(2)):
            self.assertEqual(self.assert_fast(app_launcher.get_start_apps, 0.5), apps)


GOOD = 'Небо голубое из-за рэлеевского рассеяния: молекулы воздуха сильнее рассеивают короткие синие волны, чем красные.'
BAD = 'Это природная сублимация кислорода и углекислого газа.'
SKY = 'Почему небо голубое?'


class AnswerAccuracy(unittest.TestCase):
    def setUp(self):
        self.brain = ai_brain.UniversalAIBrain()
        self.create = MagicMock(side_effect=self.model)
        self.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=self.create)))
        self.history = []
        patcher = patch.object(ai_brain, 'memory_manager')
        self.memory = patcher.start()
        self.addCleanup(patcher.stop)
        self.memory.get_short_term_history.side_effect = lambda: self.history
        self.memory.get_system_prompt_context.return_value = ''

    @staticmethod
    def model(**request):
        """Как настоящая небольшая модель: ошибается при высокой температуре и повторяет ошибку из истории."""
        poisoned = any('сублимация' in item['content'] for item in request['messages'])
        text = BAD if poisoned or request['temperature'] > 0.5 else GOOD
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text, tool_calls=None))])

    def ask(self, question=SKY, **kwargs):
        return self.brain._process_openai_compatible(self.client, 'qwen3:8b', question, 300, True, **kwargs)

    def test_sky_is_blue_because_of_scattering(self):
        self.history = [{'role': 'user', 'content': 'почему небо голубое'}, {'role': 'assistant', 'content': BAD}]
        answer = self.ask()
        self.assertNotIn('сублимац', answer.lower())
        self.assertIn('рассе', answer.lower())
        self.assertRegex(answer.lower(), 'коротк|син')

    def test_question_reaches_ai_through_router_unchanged(self):
        with patch.object(brain.ai_brain, 'process', return_value=GOOD) as process, \
                patch.object(brain, 'load_settings', return_value=dict(config.DEFAULT_SETTINGS)):
            self.assertEqual(brain.route_command(SKY), GOOD)
        self.assertEqual(process.call_args.args[0], SKY)

    def test_request_parameters(self):
        self.ask()
        request = self.create.call_args.kwargs
        self.assertLessEqual(request['temperature'], 0.2)
        self.assertNotIn('tools', request)
        self.assertIn('на русском', request['messages'][0]['content'])
        self.assertIn('Не придумывай', request['messages'][0]['content'])
        self.assertEqual(request['messages'][-1], {'role': 'user', 'content': SKY})
        self.ask('поставь таймер на минуту')
        self.assertLessEqual(self.create.call_args.kwargs['temperature'], 0.4)

    def test_no_wrong_facts_in_prompts(self):
        for prompt in (ai_brain.SYSTEM_PROMPT, ai_brain.KNOWLEDGE_PROMPT, gemini_ai.SYSTEM_INSTRUCTION):
            self.assertNotIn('сублимац', prompt.lower())
            self.assertRegex(prompt, 'Не придумывай')

    def test_local_model_gets_short_history(self):
        self.history = [{'role': role, 'content': f'{role} {i}'} for i in range(12) for role in ('user', 'assistant')]
        messages = self.brain._build_openai_messages('открой почту', ai_brain.LOCAL_HISTORY_MESSAGES)
        self.assertEqual(len(messages), 1 + 6 + 1)
        self.assertEqual(messages[1]['role'], 'user')
        self.assertEqual(messages[-2]['content'], 'assistant 11')
        self.assertEqual(len(self.brain._build_openai_messages('открой почту')), 1 + 20 + 1)

    def answers(self, *texts):
        self.create.side_effect = [SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=text, tool_calls=None))]) for text in texts]

    def test_foreign_answer_is_asked_again(self):
        self.answers('天空是蓝色的', GOOD)
        self.assertEqual(self.ask(), GOOD)
        self.answers('天空是蓝色的', '蓝色')
        self.memory.add_message.reset_mock()
        self.assertIsNone(self.ask())
        self.memory.add_message.assert_not_called()
        self.assertIn('неразборчиво', self.brain.last_error)

    def test_translation_may_contain_other_scripts(self):
        self.answers('Привет по-китайски: 你好')
        self.assertIn('你好', self.ask('как переводится привет на китайский'))

    def process(self, settings, local=None):
        base = {**config.DEFAULT_SETTINGS, 'ai_provider': 'ollama', **settings}

        def ollama(*args, **kwargs):
            self.brain.last_error = 'Ollama не отвечает.'
            return local

        with patch.object(ai_brain, 'load_settings', return_value=base), \
                patch.dict('os.environ', {'GEMINI_API_KEY': '', 'OPENROUTER_API_KEY': ''}), \
                patch.object(self.brain, '_process_with_ollama', side_effect=ollama), \
                patch.object(self.brain, '_process_with_gemini', return_value=GOOD) as gemini, \
                patch.object(self.brain, '_process_with_openrouter', return_value=None) as openrouter:
            return self.brain.process(SKY), gemini.called, openrouter.called

    def test_cloud_fallback_only_with_key(self):
        self.assertEqual(self.process({}), (None, False, False))
        self.assertEqual(self.brain.last_error, 'Ollama не отвечает.')
        self.assertEqual(self.process({'gemini_api_key': 'k'}), (GOOD, True, False))
        self.assertEqual(self.process({'gemini_api_key': 'k'}, local='Свой ответ'), ('Свой ответ', False, False))


class GeminiAccuracy(unittest.TestCase):
    """Путь Gemini раньше оставался на temperature=0.7 и всегда с инструментами."""

    def make_brain(self):
        brain = gemini_ai.GeminiBrain.__new__(gemini_ai.GeminiBrain)
        brain.client = MagicMock()
        brain.chat = MagicMock()
        brain.model_name = 'gemini-3.5-flash-lite'
        return brain

    def test_configs_use_low_temperature(self):
        brain = self.make_brain()
        normal = brain._build_config()
        self.assertLessEqual(normal.temperature, 0.4)
        self.assertEqual(normal.tools, gemini_ai.ALL_TOOLS)
        knowledge = brain._build_config(knowledge=True)
        self.assertLessEqual(knowledge.temperature, 0.2)
        self.assertIsNone(knowledge.tools)
        self.assertIn('Не придумывай', knowledge.system_instruction)

    def test_knowledge_question_uses_fresh_chat_without_tools(self):
        brain = self.make_brain()
        fresh = MagicMock()
        fresh.send_message.return_value = MagicMock(
            text=GOOD, automatic_function_calling_history=[])
        brain.client.chats.create.return_value = fresh
        with patch.object(gemini_ai.memory_manager, 'add_message'):
            self.assertEqual(brain.process(SKY), GOOD)
        brain.client.chats.create.assert_called_once()
        config = brain.client.chats.create.call_args.kwargs['config']
        self.assertLessEqual(config.temperature, 0.2)
        self.assertIsNone(config.tools)
        fresh.send_message.assert_called_once_with(SKY)
        brain.chat.send_message.assert_not_called()

    def test_action_question_keeps_persistent_chat(self):
        brain = self.make_brain()
        brain.chat.send_message.return_value = MagicMock(
            text='Всё отлично.', automatic_function_calling_history=[])
        with patch.object(gemini_ai.memory_manager, 'add_message'):
            self.assertEqual(brain.process('как дела'), 'Всё отлично.')
        brain.client.chats.create.assert_not_called()
        brain.chat.send_message.assert_called_once_with('как дела')


class CalmSphere(unittest.TestCase):
    def test_amplitude_and_period_are_calm(self):
        modes = re.findall(r'(\w+):\s+\{ color.*?spin: ([\d.]+), amplitude: ([\d.]+), period: ([\d.]+)', HTML)
        self.assertEqual({mode[0] for mode in modes}, {'idle', 'muted', 'listening', 'thinking', 'speaking'})
        for name, spin, amplitude, period in modes:
            self.assertGreater(float(amplitude), 0, name)              # сфера остаётся живой
            self.assertLessEqual(float(amplitude), 4, name)            # раньше до 22 px
            self.assertGreaterEqual(float(period), 3, name)            # раньше полсекунды
            # 1.2.8: по просьбе ускорены слушание, мысль и речь; потолок скорости поднят, покой (период) сохранён
            self.assertLessEqual(float(spin), 1.2, name)
        by_name = {name: (float(spin), float(amplitude), float(period))
                   for name, spin, amplitude, period in modes}
        self.assertGreater(by_name['listening'][0], by_name['idle'][0])
        self.assertGreater(by_name['thinking'][0], by_name['idle'][0])
        self.assertGreater(by_name['speaking'][0], by_name['idle'][0])
        self.assertLessEqual(by_name['idle'][1], 2)                    # сон — самый спокойный

    def test_motion_depends_on_time_not_on_frame_rate(self):
        self.assertIn('view.spin * dt', HTML)
        self.assertIn('prefers-reduced-motion', HTML)
        self.assertNotIn('pulseTime', HTML)


if __name__ == '__main__':
    unittest.main()
