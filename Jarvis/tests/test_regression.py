import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import config
from assistant import commands, tools, brain
from assistant.ai_brain import UniversalAIBrain
from assistant.memory import memory_manager


class Regression(unittest.TestCase):
    def test_wake(self):
        with patch('config.wake_word', return_value='Джарвис'):
            self.assertEqual(config.wake_command('ДЖАРВИС, время'), 'время')
            self.assertEqual(config.wake_command('джарвис!'), '')
            self.assertIsNone(config.wake_command('Джарвисов'))
            self.assertIsNone(config.wake_command('пятница'))

    def test_explicit_provider(self):
        ai = UniversalAIBrain()
        ai._process_with_ollama = Mock(return_value=None)
        ai._process_with_gemini = Mock()
        with patch('assistant.ai_brain.load_settings', return_value={'ai_provider': 'ollama'}):
            self.assertIsNone(ai.process('test'))
        ai._process_with_ollama.assert_called_once()
        ai._process_with_gemini.assert_not_called()

    def test_auto(self):
        ai = UniversalAIBrain()
        ai._process_with_gemini = Mock()
        ai._process_with_openrouter = Mock(return_value=None)
        ai._process_with_ollama = Mock(return_value='ok')
        with patch('assistant.ai_brain.load_settings', return_value={'gemini_enabled': False}):
            self.assertEqual(ai.process('test'), 'ok')
        ai._process_with_gemini.assert_not_called()

    def test_power(self):
        with patch('assistant.brain.ai_brain.process') as ask, patch('subprocess.run') as run:
            for text, action in [('выключи компьютер', 'shutdown'), ('перезагрузи пк', 'restart')]:
                self.assertIsNone(brain.get_response(text))
                self.assertEqual(commands.handle_command(text), f'__CONFIRM_{action.upper()}__')
                self.assertIn('Не выполнено', tools.tool_power_control(action))
            ask.assert_not_called()
            run.assert_not_called()

    def test_timer(self):
        self.addCleanup(commands.cancel_timer)
        commands.start_timer(90)
        commands.start_timer(60)
        commands.timer_finished()  # late callback from a different thread
        self.assertIsInstance(tools.tool_get_timer_status(), str)
        self.assertTrue(commands.cancel_timer())
        self.assertIsNone(commands.get_timer_remaining())

    def test_malformed_settings(self):
        with TemporaryDirectory() as d, patch.object(config, 'SETTINGS_FILE', Path(d)/'settings.json'):
            for text in ['null', '{', '[]', '{"wake_word": 42}']:
                config.SETTINGS_FILE.write_text(text)
                self.assertEqual(config.wake_word(), 'Пятница')

    def test_history(self):
        with patch.object(memory_manager, '_load_json', return_value=[None, 3]):
            self.assertEqual(memory_manager.get_short_term_history(), [])
            self.assertEqual(memory_manager.get_system_prompt_context(), '')

    def test_malformed_calls(self):
        call = SimpleNamespace(id='1', function=SimpleNamespace(name='tool_set_timer', arguments='{'))
        with patch('assistant.tools.start_timer') as start:
            UniversalAIBrain()._execute_openai_tool_calls([call])
            start.assert_not_called()


class Routing(unittest.TestCase):
    @patch('assistant.brain.ai_brain.process')
    def test_local_first(self, ask):
        for text in ['Привет!', 'Который час?', 'Сколько времени?', 'Список команд']:
            self.assertTrue(brain.route_command(text))
        with patch('assistant.commands.start_timer') as timer:
            brain.route_command('поставь таймер на 5 минут')
            timer.assert_called_once_with(300)
        ask.assert_not_called()

    @patch('assistant.brain.ai_brain.process')
    def test_confirm_locally(self, ask):
        self.assertEqual(brain.route_command('Перезагрузи ПК!'), '__CONFIRM_RESTART__')
        self.assertEqual(brain.route_command('Выключи компьютер'), '__CONFIRM_SHUTDOWN__')
        ask.assert_not_called()

    @patch('assistant.brain.load_settings', return_value={'ai_enabled': True})
    @patch('assistant.brain.ai_brain.process', return_value='Ответ')
    def test_unknown(self, ask, settings):
        question = 'Почему небо голубое?'
        self.assertEqual(brain.route_command(question), 'Ответ')
        ask.assert_called_once_with(question, save_history=True)
        ask.return_value = '__CONFIRM_RESTART__'
        self.assertIsNone(brain.route_command(question))


class Connection(unittest.TestCase):
    def setUp(self):
        from assistant.connection import check_connection
        self.check = check_connection
        self.settings = config.DEFAULT_SETTINGS.copy()
        self.enterContext(patch.dict('os.environ', {}, clear=True))
        self.enterContext(patch('assistant.connection.load_settings', return_value=self.settings))
        self.probe = self.enterContext(patch('assistant.connection._probe', return_value='OK'))

    def test_form_without_save(self):
        with patch.object(memory_manager, 'add_message') as write, patch('config.save_settings') as save:
            result = self.check({'ai_provider': 'ollama', 'ollama_model': 'new', 'ollama_url': 'http://localhost:5555/v1'})
            self.assertTrue(result['success'])
            self.probe.assert_called_once_with('ollama', 'new', 'ollama', 'http://localhost:5555/v1')
            self.assertEqual(self.settings, config.DEFAULT_SETTINGS)
            save.assert_not_called()
            write.assert_not_called()

    def test_selected_no_fallback(self):
        self.probe.side_effect = RuntimeError('private')
        result = self.check({'ai_provider': 'openrouter', 'openrouter_api_key': 'private'})
        self.assertFalse(result['success'])
        self.assertNotIn('private', result['error'])
        self.probe.assert_called_once()

    def test_missing_key(self):
        self.assertFalse(self.check({'ai_provider': 'gemini'})['success'])
        self.probe.assert_not_called()

    def test_auto_empty_response(self):
        self.probe.side_effect = [' ', 'OK']
        result = self.check({'gemini_api_key': 'test'})
        self.assertEqual(result['provider'], 'ollama')
        self.assertEqual([c.args[0] for c in self.probe.call_args_list], ['gemini', 'ollama'])

    @patch.dict('os.environ', {'GEMINI_API_KEY': 'environment'})
    def test_form_key_precedence(self):
        self.check({'ai_provider': 'gemini', 'gemini_api_key': ' form '})
        self.assertEqual(self.probe.call_args.args[2], 'form')
        self.check({'ai_provider': 'gemini', 'gemini_api_key': ''})
        self.assertEqual(self.probe.call_args.args[2], 'environment')


class Hardening(unittest.TestCase):
    def test_confirmation_ignores_punctuation(self):
        for text in ['да', 'Да.', ' ДА! ', 'конечно,', 'Подтверждаю']:
            self.assertTrue(config.is_yes(text), text)
        for text in ['нет', 'не надо', '', None, 'да нет']:
            self.assertFalse(config.is_yes(text), text)

    def test_installed_app_keeps_data_outside_program_dir(self):
        installed = config.default_config_dir(True, Path('C:/Programs/Jarvis'), 'C:/Users/u/AppData/Roaming')
        self.assertEqual(installed, Path('C:/Users/u/AppData/Roaming/Jarvis/config'))
        self.assertEqual(config.default_config_dir(False, Path('/src/Jarvis')), Path('/src/Jarvis/config'))

    def test_calculator(self):
        calc = commands.safe_calculate
        self.assertEqual(calc('3*(4+5)'), 27)
        self.assertEqual(calc('2^10'), 1024)
        self.assertEqual(calc('2**-2'), 0.25)
        self.assertEqual(calc('2**200'), 2 ** 200)

    def test_calculator_rejects_hanging_and_unsafe_input(self):
        calc = commands.safe_calculate
        for text in ['9**9**9**9', '10**1001', '2**x', '__import__("os")', '"a"*5', '1/0']:
            self.assertIsNone(calc(text), text)

    def test_version_is_defined(self):
        import app_version
        self.assertRegex(app_version.__version__, r'^\d+\.\d+\.\d+$')
