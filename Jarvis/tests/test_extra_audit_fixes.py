import json
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config
from assistant import ai_brain, app_closer, app_launcher, commands, memory, ollama_manager, tools


class ConfigAuditFixes(unittest.TestCase):
    def test_clean_url_rejects_credentials_query_and_fragment(self):
        for bad in (
            'http://user:pass@localhost:11434/v1',
            'http://localhost:11434/v1?debug=1',
            'http://localhost:11434/v1#section',
        ):
            clean, errors = config.sanitize_settings_update({'ollama_url': bad})
            self.assertIn('ollama_url', errors, bad)
            self.assertNotIn('ollama_url', clean, bad)
        clean, errors = config.sanitize_settings_update({'ollama_url': 'http://localhost:11434/v1'})
        self.assertEqual(errors, {})
        self.assertEqual(clean['ollama_url'], 'http://localhost:11434/v1')

    def test_load_tasks_reads_bom_and_backs_up_non_list(self):
        with TemporaryDirectory() as d:
            tasks_file = Path(d) / 'tasks.json'
            with patch.object(config, 'CONFIG_DIR', Path(d)), patch.object(config, 'TASKS_FILE', tasks_file):
                tasks_file.write_bytes('\ufeff[{"text": "купить молоко", "done": false}]'.encode('utf-8'))
                tasks = config.load_tasks()
                self.assertEqual(len(tasks), 1)
                self.assertEqual(tasks[0]['text'], 'купить молоко')

                tasks_file.write_text('{"wrong": true}', encoding='utf-8')
                self.assertEqual(config.load_tasks(), [])
                self.assertTrue(tasks_file.with_name('tasks.json.bak').exists())

    def test_load_settings_backs_up_non_dict(self):
        with TemporaryDirectory() as d:
            settings_file = Path(d) / 'settings.json'
            with patch.object(config, 'CONFIG_DIR', Path(d)), patch.object(config, 'SETTINGS_FILE', settings_file):
                settings_file.write_text('[1, 2, 3]', encoding='utf-8')
                result = config.load_settings()
                self.assertEqual(result, config.DEFAULT_SETTINGS)
                self.assertTrue(settings_file.with_name('settings.json.bak').exists())


class MemoryAuditFixes(unittest.TestCase):
    def test_memory_coerces_non_string_and_caps_facts(self):
        with TemporaryDirectory() as d:
            lt_file = Path(d) / 'user_memory.json'
            st_file = Path(d) / 'dialog_history.json'
            mgr = memory.MemoryManager()
            with patch.object(memory, 'LONG_TERM_FILE', lt_file), patch.object(memory, 'SHORT_TERM_FILE', st_file):
                msg = mgr.remember_fact(None, 123, 456)
                self.assertIn('123', msg)
                self.assertIn('456', msg)
                self.assertIn('123', mgr.forget_fact(123))

                for i in range(memory.MAX_FACTS_PER_CATEGORY + 5):
                    mgr.remember_fact('important_facts', f'k{i}', f'v{i}')
                facts = mgr.get_long_term_data()['important_facts']
                self.assertEqual(len(facts), memory.MAX_FACTS_PER_CATEGORY)
                self.assertNotIn('k0', facts)

    def test_memory_reads_bom_and_backs_up_wrong_root_type(self):
        with TemporaryDirectory() as d:
            lt_file = Path(d) / 'user_memory.json'
            st_file = Path(d) / 'dialog_history.json'
            mgr = memory.MemoryManager()
            with patch.object(memory, 'LONG_TERM_FILE', lt_file), patch.object(memory, 'SHORT_TERM_FILE', st_file):
                st_file.write_bytes('\ufeff[{"role": "user", "content": "привет"}]'.encode('utf-8'))
                self.assertEqual(mgr.get_short_term_history()[0]['content'], 'привет')
                st_file.write_text('{"not": "list"}', encoding='utf-8')
                self.assertEqual(mgr.get_short_term_history(), [])
                self.assertTrue(st_file.with_name('dialog_history.json.bak').exists())


class CommandsAuditFixes(unittest.TestCase):
    def test_safe_calculate_rejects_bool_and_giant_pow_base(self):
        self.assertIsNone(commands.safe_calculate('True + True'))
        self.assertIsNone(commands.safe_calculate('False * 5'))
        self.assertIsNone(commands.safe_calculate('(' + '9' * 30 + ') ** 10'))
        self.assertEqual(commands.safe_calculate('2 + 3 * 4'), 14)

    def test_extract_math_percentages_and_bare_numbers(self):
        for phrase, expected in (
            ('сколько будет 20% от 100', 20),
            ('посчитай 21 процент от 100', 21),
            ('сколько будет 2 процента от 50', 1),
            ('посчитай 20 процентов от 150', 30),
        ):
            expr = commands.extract_math_expression(phrase)
            self.assertIsNotNone(expr, phrase)
            self.assertEqual(commands.safe_calculate(expr), expected, phrase)
        self.assertIsNone(commands.extract_math_expression('посчитай до 2'))

    def test_timer_bounds_and_compound_half_hour(self):
        self.assertFalse(commands.start_timer(commands.MAX_TIMER_SECONDS + 1))
        self.assertFalse(commands.start_timer(True))
        self.assertFalse(commands.start_timer(10 ** 1000))
        self.assertEqual(commands.extract_timer_seconds('таймер на час и полчаса'), 5400)
        self.assertEqual(commands.extract_timer_seconds('таймер на полторы минуты'), 90)
        self.assertEqual(commands.extract_timer_seconds('таймер на полтора часа'), 5400)

    def test_timer_rejects_malformed_or_unbounded_numbers(self):
        for phrase in ('таймер на -5 минут', 'таймер на 1.2.3 минута',
                       'таймер на 1e9999 минут', 'таймер на ' + '9' * 10000 + ' минут'):
            with self.subTest(phrase=phrase[:60]):
                self.assertIsNone(commands.extract_timer_seconds(phrase))
        self.assertEqual(commands.extract_timer_seconds('таймер на 5минут'), 300)
        self.assertIsNone(commands.extract_timer_seconds('9' * 10000))

    def test_direct_power_commands_reject_hypothetical_sentences(self):
        self.assertIsNone(commands.handle_command('если я скажу выключи компьютер, не делай'))
        self.assertIsNone(commands.handle_command('не выключай компьютер'))
        self.assertEqual(commands.handle_command('выключи компьютер'), '__CONFIRM_SHUTDOWN__')
        self.assertEqual(commands.handle_command('пожалуйста перезагрузи пк'), '__CONFIRM_RESTART__')

    def test_universal_launcher_passes_unknown_to_ai(self):
        with patch.object(commands, 'launch_from_start_menu', return_value=('not_found', None, [])):
            self.assertIsNone(commands.handle_command('включи фантазию'))
            self.assertIsNone(commands.handle_command('открой секрет'))

    def test_file_search_uses_plural(self):
        fake = [Path(f'/tmp/doc_{i}.txt') for i in range(2)]
        with patch.object(commands, 'search_files', return_value=fake):
            text = commands.format_file_search_results('doc')
        self.assertIn('2 файла', text)

    def test_complete_task_removes_only_trailing_suffix(self):
        with patch.object(commands, 'complete_task', return_value='ok') as mock_complete:
            commands.handle_command('отметь задачу выполненной')
            mock_complete.assert_called_once_with('задачу')

    def test_generic_close_supports_notepad_and_calculator(self):
        with patch.object(commands, 'close_app', return_value=True) as mock_close:
            res = commands.handle_command('закрой блокнот')
            mock_close.assert_called_once_with('блокнот')
            self.assertIn('Блокнот', res)


class OtherModulesAuditFixes(unittest.TestCase):
    def test_ollama_strip_thinking_unclosed_and_bad_port(self):
        self.assertEqual(ollama_manager.strip_thinking('Ответ.<think>черновик без конца'), 'Ответ.')
        self.assertEqual(ollama_manager._probe_root('http://localhost:99999/v1'), 'http://127.0.0.1:11434')
        with patch.object(ollama_manager, '_get_json', return_value=['not', 'dict']):
            self.assertEqual(ollama_manager.installed_models('http://localhost:11434/v1'), [])

    def test_tools_dispatcher_and_timer_validation(self):
        res = tools.TOOL_DISPATCHER['tool_set_timer']({'seconds': 'abc'})
        self.assertIn('числом', res)
        self.assertIn('7 суток', tools.tool_set_timer(tools.MAX_TIMER_SECONDS + 10))
        self.assertIn('числом', tools.tool_set_timer(True))
        self.assertIsInstance(tools.tool_media_control(None), str)
        self.assertIsInstance(tools.tool_volume_control(None), str)
        self.assertIsInstance(tools.tool_manage_tasks(None), str)
        self.assertIsInstance(tools.tool_power_control(None), str)

    def test_ai_brain_empty_choices_and_clean_markdown(self):
        brain = ai_brain.UniversalAIBrain()
        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(choices=[])
        self.assertIsNone(brain._process_openai_compatible(fake_client, 'm', 'hi', max_tokens=100, save_history=False))
        self.assertEqual(ai_brain._clean_tts_text('**Привет** [мир](https://example.com) `ok`'), 'Привет мир ok')

    def test_app_launcher_store_fallback_to_start_menu(self):
        with patch.object(app_launcher, 'find_app_shortcuts', return_value=[Path('Telegram.lnk')]), \
             patch.object(app_launcher.os, 'startfile', side_effect=[OSError('missing'), None], create=True):
            status, name, _ = app_launcher.launch_from_start_menu('telegram')
        self.assertEqual(status, 'launched')
        self.assertEqual(name, 'Telegram')

    def test_app_closer_configures_user32_argtypes(self):
        fake_user32 = MagicMock()
        app_closer._configure_user32(fake_user32)
        self.assertIsNotNone(fake_user32.IsWindowVisible.argtypes)
        self.assertIsNotNone(fake_user32.PostMessageW.argtypes)


if __name__ == '__main__':
    unittest.main()
