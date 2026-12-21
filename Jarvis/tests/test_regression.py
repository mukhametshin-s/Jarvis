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
