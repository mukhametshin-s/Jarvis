import ast
import json
import sys
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import config
from assistant import brain, commands, connection, tools

ROOT = Path(__file__).resolve().parent.parent


class Plural(unittest.TestCase):
    def test_forms(self):
        cases = {1: 'час', 2: 'часа', 4: 'часа', 5: 'часов', 11: 'часов', 12: 'часов', 14: 'часов',
                 21: 'час', 22: 'часа', 25: 'часов', 101: 'час', 111: 'часов', 0: 'часов'}
        for n, word in cases.items():
            self.assertEqual(config.plural(n, 'час', 'часа', 'часов'), word, n)

    def test_format_duration(self):
        self.assertEqual(commands.format_duration(0), '0 секунд')
        self.assertEqual(commands.format_duration(3600), '1 час')
        self.assertEqual(commands.format_duration(21 * 60), '21 минуту')
        self.assertEqual(commands.format_duration(22 * 60 + 1), '22 минуты 1 секунду')
        self.assertEqual(commands.format_duration(2 * 3600 + 11 * 60 + 5), '2 часа 11 минут 5 секунд')
        self.assertEqual(commands.format_duration(24 * 3600 + 21), '24 часа 21 секунду')

    def test_brain_time(self):
        for (hour, minute), expected in {
            (1, 0): 'Сейчас 1 час ровно.',
            (5, 21): 'Сейчас 5 часов 21 минута.',
            (22, 2): 'Сейчас 22 часа 2 минуты.',
            (12, 11): 'Сейчас 12 часов 11 минут.',
        }.items():
            with patch('assistant.brain.datetime') as dt, \
                    patch('assistant.brain.load_settings', return_value={'ai_enabled': False}):
                dt.now.return_value = datetime(2024, 1, 1, hour, minute)
                self.assertEqual(brain.get_response('который час'), expected)

    def test_today_tasks(self):
        def tasks(n):
            return [{'text': f'задача {i}', 'done': False} for i in range(n)]

        for n, head in {1: 'У тебя 1 активная задача.', 2: 'У тебя 2 активные задачи.',
                        5: 'У тебя 5 активных задач.', 21: 'У тебя 21 активная задача.'}.items():
            with patch('assistant.commands.load_tasks', return_value=tasks(n)):
                self.assertTrue(commands.get_today_tasks().startswith(head), n)


class Settings(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.file = self.dir / 'settings.json'
        self.enterContext(patch.object(config, 'CONFIG_DIR', self.dir))
        self.enterContext(patch.object(config, 'SETTINGS_FILE', self.file))

    def test_utf8_bom(self):
        self.file.write_bytes(b'\xef\xbb\xbf' + json.dumps({'assistant_name': 'Зина'}, ensure_ascii=False).encode())
        self.assertEqual(config.load_settings()['assistant_name'], 'Зина')
        self.assertFalse(self.file.with_name('settings.json.bak').exists())

    def test_broken_json_is_backed_up(self):
        self.file.write_text('{"assistant_name": ', encoding='utf-8')
        self.assertEqual(config.load_settings(), config.DEFAULT_SETTINGS)
        self.assertEqual(self.file.with_name('settings.json.bak').read_text(encoding='utf-8'),
                         '{"assistant_name": ')
        self.assertEqual(config.load_settings(), config.DEFAULT_SETTINGS)

    def test_undecodable_file_is_backed_up(self):
        self.file.write_bytes('{"assistant_name": "Зина"}'.encode('cp1251'))
        self.assertEqual(config.load_settings(), config.DEFAULT_SETTINGS)
        self.assertTrue(self.file.with_name('settings.json.bak').exists())

    def test_numbers_keep_int_and_float(self):
        self.file.write_text(json.dumps({'phrase_time_limit': 7.5, 'speech_rate': 190.0, 'listen_timeout': 20}))
        result = config.load_settings()
        self.assertEqual(result['phrase_time_limit'], 7.5)
        self.assertEqual(result['speech_rate'], 190.0)
        self.assertEqual(result['listen_timeout'], 20)

    def test_wrong_types_fall_back_to_defaults(self):
        self.file.write_text(json.dumps({'phrase_time_limit': '7', 'speech_rate': True, 'listen_timeout': None,
                                         'ai_enabled': 1, 'wake_word': 5}))
        result = config.load_settings()
        for key in ('phrase_time_limit', 'speech_rate', 'listen_timeout', 'ai_enabled', 'wake_word'):
            self.assertEqual(result[key], config.DEFAULT_SETTINGS[key], key)

    def test_non_finite_number_is_rejected(self):
        self.file.write_text('{"phrase_time_limit": NaN, "speech_rate": Infinity}')
        result = config.load_settings()
        self.assertEqual(result['phrase_time_limit'], config.DEFAULT_SETTINGS['phrase_time_limit'])
        self.assertEqual(result['speech_rate'], config.DEFAULT_SETTINGS['speech_rate'])


class ConnectionErrors(unittest.TestCase):
    def setUp(self):
        self.settings = config.DEFAULT_SETTINGS.copy()
        self.enterContext(patch.dict('os.environ', {}, clear=True))
        self.enterContext(patch('assistant.connection.load_settings', return_value=self.settings))
        self.probe = self.enterContext(patch('assistant.connection._probe'))

    def test_model_not_installed(self):
        self.probe.side_effect = connection.ModelNotInstalled('qwen3:8b')
        result = connection.check_connection({'ai_provider': 'ollama'})
        self.assertIn('не установлена', result['error'])
        self.assertIn('ollama pull', result['error'])

    def test_other_lookup_errors_are_not_model_errors(self):
        for error in (KeyError('choices'), IndexError('list index out of range'), LookupError('x')):
            self.probe.side_effect = error
            result = connection.check_connection({'ai_provider': 'ollama'})
            self.assertFalse(result['success'])
            self.assertNotIn('не установлена', result['error'], repr(error))


class RealProbe(unittest.TestCase):
    def test_missing_model_raises_dedicated_exception(self):
        from assistant import ollama_manager
        with patch.object(ollama_manager, 'ensure_running', return_value=True), \
                patch.object(ollama_manager, 'has_model', return_value=False):
            with self.assertRaises(connection.ModelNotInstalled):
                connection._probe('ollama', 'qwen3:8b', 'ollama', 'http://localhost:11434/v1')

    def test_exception_is_not_lookup_error(self):
        self.assertFalse(issubclass(connection.ModelNotInstalled, LookupError))


class NumberWords(unittest.TestCase):
    def test_compound_numbers(self):
        convert = commands.replace_number_words
        self.assertEqual(convert('двадцать пять минут'), '25 минут')
        self.assertEqual(convert('сто двадцать секунд'), '120 секунд')
        self.assertEqual(convert('двести три'), '203')
        self.assertEqual(convert('сто пятнадцать'), '115')
        self.assertEqual(convert('одну минуту'), '1 минуту')
        self.assertEqual(convert('ноль плюс три'), '0 плюс 3')

    def test_separate_numbers_are_not_merged(self):
        convert = commands.replace_number_words
        self.assertEqual(convert('пять пять'), '5 5')
        self.assertEqual(convert('пятнадцать пять'), '15 5')
        self.assertEqual(convert('двадцать двадцать'), '20 20')
        self.assertEqual(convert('две минуты три секунды'), '2 минуты 3 секунды')

    def test_timer_seconds(self):
        extract = commands.extract_timer_seconds
        self.assertEqual(extract('поставь таймер на двадцать пять минут'), 25 * 60)
        self.assertEqual(extract('таймер на сто двадцать секунд'), 120)
        self.assertEqual(extract('таймер на одну минуту'), 60)
        self.assertEqual(extract('таймер на час'), 3600)
        self.assertEqual(extract('таймер на минуту'), 60)
        self.assertEqual(extract('таймер на полчаса'), 1800)
        self.assertEqual(extract('таймер на 1,5 часа'), 5400)
        self.assertIsNone(extract('таймер'))


class TimerCommand(unittest.TestCase):
    def test_timer_only_with_keyword(self):
        with patch('assistant.commands.start_timer', return_value=True) as start, \
                patch('assistant.commands.press_key'), patch('assistant.commands.open_yandex_music'):
            for text in ('поставь будильник на пять минут', 'поставь музыку на 5 минут', '10', 'поставь 10 минут'):
                self.assertNotIn('Таймер поставлен', commands.handle_command(text) or '', text)
            start.assert_not_called()
            self.assertEqual(commands.handle_command('таймер на 5 минут'), 'Таймер поставлен на 5 минут.')
            self.assertEqual(commands.handle_command('засеки двадцать пять минут'),
                             'Таймер поставлен на 25 минут.')
            self.assertEqual(commands.handle_command('поставь таймер на час'), 'Таймер поставлен на 1 час.')
            self.assertEqual(commands.handle_command('поставь таймер на минуту'),
                             'Таймер поставлен на 1 минуту.')
            self.assertEqual([c.args for c in start.call_args_list], [(300,), (1500,), (3600,), (60,)])

    def test_label_is_passed_to_timer_and_spoken(self):
        self.addCleanup(commands.cancel_timer)
        with patch('threading.Timer') as timer:
            commands.start_timer(60, 'чай')
            timer.assert_called_once_with(60, commands.timer_finished, args=('чай',))
        spoken = []
        with patch.dict(sys.modules, {'assistant.speech': MagicMock(speak=spoken.append)}):
            commands.speak_timer_finished('чай')
            commands.speak_timer_finished()
            commands.speak_timer_finished('  ')
        self.assertEqual(spoken, ['Время вышло: чай.', 'Время вышло.', 'Время вышло.'])


class Calculator(unittest.TestCase):
    def test_trigger_only_at_start(self):
        extract = commands.extract_math_expression
        self.assertEqual(commands.safe_calculate(extract('сколько будет 2 плюс 2')), 4)
        self.assertEqual(extract('посчитай двадцать пять плюс три').split(), ['25', '+', '3'])
        self.assertEqual(commands.safe_calculate(extract('вычисли 3 умножить на 4')), 12)
        for text in ('сколько осталось', 'сколько времени', 'сколько стоит 5 яблок', 'скажи, сколько будет 2 плюс 2',
                     'посчитайте 2 плюс 2'):
            self.assertIsNone(extract(text), text)

    def test_calculator_answers_locally(self):
        self.assertEqual(commands.handle_command('сколько будет 2 плюс 2'), '4')

    def test_unparsable_goes_to_ai(self):
        self.assertIsNone(commands.handle_command('посчитай ( 5 плюс 3'))
        # 1.2.8: деление на ноль — честный локальный ответ, без выдумок ИИ
        self.assertEqual(commands.handle_command('сколько будет 1 разделить на 0'), 'На ноль делить нельзя.')
        with patch('assistant.brain.ai_brain.process', return_value='Ответ ИИ') as ask, \
                patch('assistant.brain.load_settings', return_value={'ai_enabled': True}):
            self.assertEqual(brain.route_command('посчитай ( 5 плюс 3'), 'Ответ ИИ')
        ask.assert_called_once()

    def test_non_finite_and_complex_results(self):
        calc = commands.safe_calculate
        self.assertIsNone(calc('1e999 * 10'))
        self.assertIsNone(calc('10.0 ** 308 * 10'))
        self.assertIsNone(calc('(-8) ** 0.5'))
        self.assertEqual(calc('7 / 2'), 3.5)


class SmallFixes(unittest.TestCase):
    def test_google_search_quotes_query(self):
        with patch('webbrowser.open') as opened:
            commands.google_search('c++ & python 100%')
        opened.assert_called_once_with('https://www.google.com/search?q=c%2B%2B+%26+python+100%25')

    def test_empty_arguments(self):
        tasks = [{'text': 'купить хлеб', 'done': False}]
        with patch('assistant.commands.load_tasks', return_value=tasks), \
                patch('assistant.commands.save_tasks') as save:
            self.assertIn('Не понял', commands.complete_task(''))
            self.assertIn('Не понял', commands.complete_task('   '))
            save.assert_not_called()
            self.assertFalse(tasks[0]['done'])
        self.assertEqual(commands.get_help_for_topic(''), commands.get_help_topics_text())
        self.assertIn('Команды по теме музыка', commands.get_help_for_topic('музыка'))

    def test_search_files_skips_junk_and_limits(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            for junk in ('node_modules', '.git', '__pycache__', 'a/node_modules'):
                (root / junk).mkdir(parents=True)
                (root / junk / 'report_junk.txt').write_text('x')
            (root / 'docs').mkdir()
            (root / 'docs' / 'Report_final.txt').write_text('x')
            with patch.object(commands, 'SEARCH_ROOTS', [root, root / 'missing']):
                found = commands.search_files('REPORT')
                self.assertEqual([p.name for p in found], ['Report_final.txt'])
            for i in range(25):
                (root / f'many_{i}.txt').write_text('x')
            with patch.object(commands, 'SEARCH_ROOTS', [root]):
                self.assertEqual(len(commands.search_files('many')), 10)

    def test_search_files_survives_unreadable_folder(self):
        def fake_walk(root, onerror=None):
            self.assertIsNotNone(onerror)
            onerror(PermissionError('denied'))
            yield str(root), [], ['notes.txt']

        with TemporaryDirectory() as d, patch.object(commands, 'SEARCH_ROOTS', [Path(d)]), \
                patch('os.walk', fake_walk):
            self.assertEqual([p.name for p in commands.search_files('notes')], ['notes.txt'])

    def test_screenshot_folder_name_is_consistent(self):
        # 1.2.8: общая папка скриншотов Windows (Screenshots / «Снимки экрана»), не своя «Friday»
        self.assertNotIn('Friday', str(commands.SCREENSHOT_DIR))
        with patch.object(commands, 'SCREENSHOT_DIR', Path('C:/Users/u/Pictures/Screenshots')), \
                patch('assistant.commands.make_screenshot', return_value=Path('x.png')):
            answer = commands.handle_command('сделай скриншот')
        self.assertIn('Screenshots', answer)
        self.assertNotIn('Пятница', answer)

    def test_my_is_a_whole_word(self):
        with patch('assistant.commands.google_search') as search, \
                patch('assistant.commands.format_file_search_results', return_value='файлы'):
            self.assertEqual(commands.handle_command('найди мой проект'), 'файлы')
            search.assert_not_called()
            self.assertEqual(commands.handle_command('найди смысл жизни'), 'Ищу смысл жизни.')
            self.assertEqual(commands.handle_command('найди домой дорогу'), 'Ищу домой дорогу.')
            self.assertEqual(search.call_count, 2)

    def test_music_does_not_press_play_right_after_opening(self):
        with patch('assistant.commands.open_yandex_music') as opened, patch('assistant.commands.press_key') as key:
            self.assertTrue(commands.handle_command('поставь музыку'))
        opened.assert_called_once()
        key.assert_not_called()

    def test_broken_comment_is_restored(self):
        self.assertNotIn('????', (ROOT / 'assistant' / 'commands.py').read_text(encoding='utf-8'))


class Tools(unittest.TestCase):
    def test_weather_codes_are_complete(self):
        for code in (0, 1, 2, 3, 45, 48, 51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 71, 73, 75, 77,
                     80, 81, 82, 85, 86, 95, 96, 99):
            self.assertIn(code, tools._WEATHER_CODES, code)

    def test_set_timer_casts_seconds_and_passes_label(self):
        with patch('assistant.tools.start_timer', return_value=True) as start:
            self.assertIn('запущен', tools.tool_set_timer(300.0, 'чай'))
            start.assert_called_once_with(300, 'чай')
            self.assertIsInstance(start.call_args.args[0], int)
            start.reset_mock()
            self.assertIn('числом', tools.tool_set_timer('abc'))
            self.assertIn('положительной', tools.tool_set_timer(0))
            start.assert_not_called()


class Wiring(unittest.TestCase):
    def test_main_uses_config_is_yes(self):
        source = (ROOT / 'main.py').read_text(encoding='utf-8')
        self.assertNotIn('def is_yes', source)
        tree = ast.parse(source)
        imported = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module == 'config'
            for alias in node.names
        }
        self.assertIn('is_yes', imported)

    def test_voice_name_may_be_null(self):
        stubs = {name: MagicMock() for name in ('winsound', 'pyaudio', 'pythoncom', 'pyttsx3', 'win32com',
                                                'win32com.client')}
        with patch.dict(sys.modules, stubs):
            sys.modules.pop('assistant.speech', None)
            from assistant import speech
            stubs['pyttsx3'].init.return_value.getProperty.return_value = []
            with patch.object(speech, 'load_settings', return_value={'voice_name': None}):
                speech.VoiceManager()._setup_pyttsx3_engine()
            sys.modules.pop('assistant.speech', None)


if __name__ == '__main__':
    unittest.main()
