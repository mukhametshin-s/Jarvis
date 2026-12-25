"""Регрессии 1.2.3: распознавание команд по смыслу, поиск в браузере, ответы Ollama."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import config
from assistant import ai_brain, app_closer, app_launcher, brain, commands, connection, gemini_ai, intent, tools
from assistant import ollama_manager as om

HTML = (Path(__file__).resolve().parents[1] / 'gui' / 'index.html').read_text(encoding='utf-8')
URL = 'http://localhost:11434/v1'


class ResolveApp(unittest.TestCase):
    def check(self, expected, *names):
        for name in names:
            with self.subTest(name=name):
                app = intent.resolve_app(name)
                self.assertIsNotNone(app)
                self.assertEqual(app.key, expected)

    def test_settings_synonyms(self):
        self.check('параметры windows', 'настройки', 'параметры', 'Параметры', 'настройки windows', 'параметры системы',
                   'настройки компьютера', 'настроики', 'settings')
        self.assertEqual(intent.resolve_app('параметры').uris, ('ms-settings:',))

    def test_settings_pages(self):
        for phrase, page in (('настройки звука', 'sound'), ('параметры экрана', 'display'),
                             ('настройки языка', 'regionlanguage'), ('настройки блютуз', 'bluetooth')):
            self.assertEqual(intent.resolve_app(phrase).uris, ('ms-settings:' + page,), phrase)

    def test_settings_of_other_program_are_not_windows_settings(self):
        self.assertIsNone(intent.resolve_app('настройки телеграма'))
        self.assertIs(intent.resolve_app('настройки джарвиса'), intent.JARVIS_SETTINGS)

    def test_russian_names_typos_and_layout(self):
        self.check('paint', 'пеинт', 'пейнт', 'паинт', 'пэйнт', 'пейн', 'paint', 'зфште', 'программу пеинт')
        self.check('калькулятор', 'калькулятор', 'калькулятр', 'калкулятор', 'rfkmrekznjh')
        self.check('диспетчер задач', 'диспетчер задач', 'диспечер задач', 'task manager')

    def test_paths_and_unknown_words_are_rejected(self):
        for name in ('c:calc', 'C:\\Windows\\System32\\calc.exe', 'cmd /c calc', 'секрет', 'свет', '', 'фантазию'):
            self.assertIsNone(intent.resolve_app(name), name)


class ParseIntent(unittest.TestCase):
    def test_search_strips_command_words(self):
        for phrase, target, place in (
            ('найди в браузере википедия', 'википедия', 'web'),
            ('Найди в интернете рецепт борща', 'рецепт борща', 'web'),
            ('поищи в браузере погода в москве', 'погода в москве', 'web'),
            ('загугли как варить рис', 'как варить рис', 'google'),
            ('найди мне в браузере котиков', 'котиков', 'web'),
            ('пожалуйста найди рецепт борща в интернете', 'рецепт борща', 'web'),
            ('найди уроки python на ютубе', 'уроки python', 'youtube'),
            ('найди в википедии эйнштейн', 'эйнштейн', 'wikipedia'),
            ('открой браузер и найди котиков', 'котиков', 'web'),
            ('включи видео про котиков', 'котиков', 'youtube'),
            ('найди main.py', 'main.py', 'files'),
        ):
            with self.subTest(phrase=phrase):
                found = intent.parse(phrase)
                self.assertEqual((found.kind, found.target, found.place), ('search', target, place))

    def test_wrong_keyboard_layout(self):
        self.assertEqual(intent.parse('jnrhjq yfcnhjqrb'), intent.Intent('open', 'настройки'))
        self.assertEqual(intent.fix_keyboard_layout('open notepad please'), 'open notepad please')

    def test_verb_typo_and_politeness(self):
        self.assertEqual(intent.parse('отрой калькулятор').target, 'калькулятор')
        self.assertEqual(intent.parse('можешь открыть мне пожалуйста блокнот').target, 'блокнот')

    def test_questions_are_not_commands(self):
        for phrase in ('как открыть настройки', 'почему не открывается браузер', 'что такое таймер',
                       'почему небо голубое', 'не выключай компьютер', 'расскажи про космос'):
            self.assertIsNone(intent.parse(phrase), phrase)


class HandleCommand(unittest.TestCase):
    def setUp(self):
        self.url = self.enterContext(patch.object(commands, 'open_url', return_value=True))

    def test_known_site_opens_directly(self):
        for phrase in ('найди в браузере википедия', 'найди в браузере википедию', 'открой википедию в браузере'):
            self.url.reset_mock()
            self.assertIn('Открываю', commands.handle_command(phrase))
            self.url.assert_called_once_with('https://ru.wikipedia.org/')

    def test_search_uses_only_the_query(self):
        with patch.object(commands, 'google_search', return_value=True) as google:
            self.assertEqual(commands.handle_command('найди в интернете рецепт борща'), 'Ищу рецепт борща.')
        google.assert_called_once_with('рецепт борща')

    def test_settings_open_windows_settings(self):
        for phrase in ('настройки', 'открой настройки', 'открой параметры'):
            with patch.object(commands.os, 'startfile', create=True) as start, \
                    patch.object(commands, '_protocol_registered', return_value=True):
                self.assertEqual(commands.handle_command(phrase), 'Открываю Параметры Windows.', phrase)
            start.assert_called_once_with('ms-settings:')

    def test_known_app_failure_is_honest(self):
        with patch.object(commands, 'open_application', return_value=('not_found', None, [])):
            self.assertIn('Не удалось открыть Photoshop', commands.handle_command('открой фотошоп'))

    def test_questions_reach_ai(self):
        for phrase in ('почему небо голубое', 'как выключить компьютер', 'что такое таймер', 'как сделать скриншот',
                       'что завтра за погода будет в казани', 'сколько времени лететь до луны', 'что такое скриншот'):
            with self.subTest(phrase=phrase), patch.object(ai_brain.ai_brain, 'process', return_value='ответ') as ask:
                self.assertEqual(brain.route_command(phrase), 'ответ')
                ask.assert_called_once()

    def test_percent_from_help_example(self):
        self.assertEqual(commands.handle_command('сколько 15 процентов от 2400'), '360')

    def test_date_is_answered_locally(self):
        with patch.object(ai_brain.ai_brain, 'process') as ask:
            self.assertRegex(brain.route_command('Какое сегодня число?'), r'^Сегодня \w+, \d+ \w+ \d{4} года\.$')
        ask.assert_not_called()


class ShortcutMatching(unittest.TestCase):
    def test_language_shortcut_is_not_settings(self):
        """«параметры» открывали языковые параметры: ярлык просто содержал это слово."""
        self.assertLess(app_launcher.match_score('параметры', 'Языковые параметры Office'),
                        app_launcher.match_score('параметры', 'Параметры'))

    def test_closer_knows_classic_calculator(self):
        self.assertIn('win32calc', app_closer.get_process_names('калькулятор'))

    def test_closer_knows_russian_names(self):
        self.assertEqual(app_closer.get_process_names('пеинт'), {'mspaint'})
        self.assertEqual(app_closer.get_process_names('telegram'), {'telegram', 'telegramdesktop'})


class PickModel(unittest.TestCase):
    def pick(self, installed, wanted):
        with patch.object(om, 'installed_models', return_value=installed):
            return om.pick_model(URL, wanted)

    def test_configured_model_wins(self):
        self.assertEqual(self.pick(['qwen3:8b', 'gemma3:1b'], 'gemma3:1b'), 'gemma3:1b')

    def test_falls_back_to_installed(self):
        self.assertEqual(self.pick(['qwen2.5:3b'], 'qwen3:8b'), 'qwen2.5:3b')
        self.assertEqual(self.pick(['llama3.2:latest', 'qwen3:14b'], 'qwen3:8b'), 'qwen3:14b')
        self.assertEqual(self.pick(['nomic-embed-text:latest', 'custom:latest'], 'qwen3:8b'), 'custom:latest')

    def test_thinking_only_model_is_last_choice(self):
        self.assertEqual(self.pick(['qwen3:4b', 'qwen2.5:3b'], 'qwen3:8b'), 'qwen2.5:3b')
        self.assertEqual(self.pick(['qwen3:4b'], 'qwen3:8b'), 'qwen3:4b')
        self.assertEqual(self.pick(['qwen3:4b', 'qwen2.5:3b'], 'qwen3:4b'), 'qwen3:4b')

    def test_nothing_suitable(self):
        self.assertIsNone(self.pick([], 'qwen3:8b'))
        self.assertIsNone(self.pick(['nomic-embed-text:latest'], 'qwen3:8b'))

    def test_saved_model_is_not_replaced(self):
        """Настройка qwen2.5:3b молча превращалась в неустановленную qwen3:8b."""
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'settings.json').write_text('{"ollama_model": "qwen2.5:3b"}', encoding='utf-8')
            with patch.object(config, 'CONFIG_DIR', folder), \
                    patch.object(config, 'SETTINGS_FILE', folder / 'settings.json'):
                self.assertEqual(config.load_settings()['ollama_model'], 'qwen2.5:3b')


class BadRequest(Exception):
    status_code = 400


def reply(text='', finish='stop'):
    message = SimpleNamespace(content=text, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=finish)])


class OllamaAnswers(unittest.TestCase):
    def setUp(self):
        self.brain = ai_brain.UniversalAIBrain()
        self.client = MagicMock()
        self.create = self.client.chat.completions.create
        self.memory = self.enterContext(patch.object(ai_brain, 'memory_manager'))
        self.memory.get_system_prompt_context.return_value = ''
        self.memory.get_short_term_history.return_value = []

    def test_reasoning_is_disabled(self):
        self.create.return_value = reply('ок')
        om.create_chat(self.client, model='qwen3:8b', messages=[])
        extra = self.create.call_args.kwargs['extra_body']
        self.assertEqual(extra['reasoning_effort'], 'none')
        # 1.3.0: модель остаётся в памяти между запросами и работает с меньшим контекстом.
        self.assertEqual(extra['keep_alive'], '30m')
        self.assertEqual(extra['options']['num_ctx'], 2048)

    def test_model_without_tools_still_answers(self):
        self.create.side_effect = [BadRequest('gemma3:1b does not support tools'), reply('Привет')]
        result = om.create_chat(self.client, model='gemma3:1b', messages=[], tools=[1], tool_choice='auto')
        self.assertEqual(result.choices[0].message.content, 'Привет')
        self.assertNotIn('tools', self.create.call_args.kwargs)
        self.assertNotIn('tool_choice', self.create.call_args.kwargs)

    def test_thinking_only_model_keeps_reasoning_separate(self):
        """qwen3:4b с отключёнными рассуждениями писала их прямо в ответ."""
        self.create.return_value = reply('ок')
        om.create_chat(self.client, model='qwen3:4b', messages=[], max_tokens=300)
        extra = self.create.call_args.kwargs['extra_body']
        self.assertNotIn('reasoning_effort', extra)
        self.assertEqual(self.create.call_args.kwargs['max_tokens'], om.THINKING_MAX_TOKENS)

    def test_model_without_tools_is_told_not_to_invent(self):
        """gemma3 без инструментов выдумала погоду «по данным Gismeteo»."""
        self.create.side_effect = [BadRequest('does not support tools'), reply('Не знаю')]
        messages = [{'role': 'system', 'content': 'S'}, {'role': 'user', 'content': 'погода'}]
        om.create_chat(self.client, model='gemma3:1b', messages=messages, tools=[1])
        self.assertIn('НЕТ доступа', self.create.call_args.kwargs['messages'][0]['content'])
        self.assertEqual(messages[0]['content'], 'S')

    def test_old_server_without_reasoning_option(self):
        self.create.side_effect = [BadRequest('invalid reasoning value'), reply('Привет')]
        om.create_chat(self.client, model='qwen3:8b', messages=[])
        self.assertNotIn('extra_body', self.create.call_args.kwargs)

    def test_other_errors_are_not_retried(self):
        self.create.side_effect = BadRequest('context length exceeded')
        with self.assertRaises(BadRequest):
            om.create_chat(self.client, model='x', messages=[], tools=[1])
        self.assertEqual(self.create.call_count, 1)

    def test_knowledge_question_goes_without_tools(self):
        self.create.return_value = reply('Из-за рассеяния света.')
        self.brain._process_openai_compatible(self.client, 'm', 'Почему небо голубое?', 100, False)
        self.assertNotIn('tools', self.create.call_args.kwargs)
        self.brain._process_openai_compatible(self.client, 'm', 'Что завтра за погода в Казани?', 100, False)
        self.assertIn('tools', self.create.call_args.kwargs)

    def test_empty_answer_is_not_saved_and_explained(self):
        self.create.return_value = reply('', 'length')
        self.assertIsNone(self.brain._process_openai_compatible(self.client, 'm', 'Вопрос', 100, True))
        self.memory.add_message.assert_not_called()
        self.assertIn('пустой ответ', self.brain.last_error)

    def test_reason_when_no_models(self):
        with patch.object(om, 'ensure_running', return_value=True), patch.object(om, 'installed_models', return_value=[]):
            self.assertIsNone(self.brain._process_with_ollama('вопрос', {'ollama_model': 'qwen3:8b'}))
        self.assertIn('ollama pull qwen3:8b', self.brain.last_error)

    def test_reason_reaches_user(self):
        settings = dict(config.DEFAULT_SETTINGS)
        with patch.object(brain, 'load_settings', return_value=settings), \
                patch.object(brain.ai_brain, 'last_error', 'Ollama не установлена.'):
            self.assertEqual(brain.no_answer_message(), 'Ollama не установлена.')
            settings['ai_enabled'] = False
            self.assertIn('отключена', brain.no_answer_message())

    def test_empty_gemini_falls_back_to_ollama(self):
        gemini = gemini_ai.GeminiBrain.__new__(gemini_ai.GeminiBrain)
        gemini.client, gemini.chat = MagicMock(), MagicMock()
        gemini.chat.send_message.return_value = MagicMock(text='', automatic_function_calling_history=[])
        with patch.object(gemini_ai, 'gemini_brain', gemini), \
                patch.object(ai_brain, 'load_settings', return_value=dict(config.DEFAULT_SETTINGS)), \
                patch.dict('os.environ', {'OPENROUTER_API_KEY': ''}), \
                patch.object(self.brain, '_process_with_ollama', return_value='Ответ Ollama'):
            self.assertEqual(self.brain.process('вопрос'), 'Ответ Ollama')

    def test_connection_check_names_real_model(self):
        with patch.object(connection, 'load_settings', return_value=dict(config.DEFAULT_SETTINGS)), \
                patch.object(connection, '_probe', return_value='OK'), \
                patch.object(om, 'installed_models', return_value=['qwen2.5:3b']):
            result = connection.check_connection({'ai_provider': 'ollama'})
        self.assertTrue(result['success'])
        self.assertIn('qwen2.5:3b', result['message'])


class Weather(unittest.TestCase):
    def test_tomorrow_is_a_real_forecast(self):
        """Инструмент отдавал только текущую погоду, и модель выдавала её за завтрашнюю."""
        geo, forecast = MagicMock(), MagicMock()
        geo.json.return_value = {'results': [{'latitude': 1, 'longitude': 2, 'name': 'Казань'}]}
        forecast.json.return_value = {
            'current': {'temperature_2m': 0, 'apparent_temperature': -4, 'wind_speed_10m': 5, 'weather_code': 3},
            'daily': {'weather_code': [3, 71], 'temperature_2m_min': [-2, -9], 'temperature_2m_max': [1, -6]}}
        with patch.object(tools.requests, 'get', side_effect=[geo, forecast]):
            answer = tools.tool_get_weather('Казань')
        self.assertIn('Сейчас в городе Казань', answer)
        self.assertRegex(answer, r'Завтра: .+, от -9 до -6 градусов')


class Hud(unittest.TestCase):
    def test_wake_word_is_not_hardcoded(self):
        self.assertIn("`Скажите «${currentWakeWord}».`", HTML)
        self.assertNotIn("text || 'Скажите «Пятница»'", HTML)


if __name__ == '__main__':
    unittest.main()
