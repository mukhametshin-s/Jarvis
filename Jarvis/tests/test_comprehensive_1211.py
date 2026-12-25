"""Регрессии 1.2.11: действия, контекст, таймер, запуск, голоса и Ollama."""
import ast
import copy
import importlib
import json
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, call, patch

import config
from assistant import ai_brain, app_launcher, brain, commands, day_tasks, intent, ollama_manager, planner
from test_audit_fixes import windows_stubs

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = {'ai_enabled': True, 'ai_provider': 'ollama', 'ollama_url': 'http://localhost:11434/v1',
            'ollama_model': 'qwen3:8b'}


class Startup(unittest.TestCase):
    def test_gui_does_not_warm_services_before_window(self):
        with windows_stubs():
            import app
            class Event:
                def __init__(self): self.callbacks = []
                def __iadd__(self, callback):
                    self.callbacks.append(callback)
                    return self
            window = MagicMock()
            window.events.loaded = Event()
            with patch.object(app, 'webview') as web, patch.object(app, 'acquire_single_instance', return_value=True), \
                    patch.object(ollama_manager, 'warm_up_async') as ollama, \
                    patch.object(app_launcher, 'warm_up_async') as programs:
                web.create_window.return_value = window
                app.main()
                ollama.assert_not_called()
                programs.assert_not_called()
                self.assertEqual(len(window.events.loaded.callbacks), 2)
                web.start.assert_called_once_with(gui='edgechromium', debug=False)

    def test_lazy_module_imports_only_on_access(self):
        from assistant.lazy import LazyModule
        module = MagicMock()
        with patch.dict(sys.modules, {'jarvis_fake_dependency': module}):
            proxy = LazyModule('jarvis_fake_dependency')
            self.assertEqual(proxy.value, module.value)
            with patch.object(proxy, 'value', 'override'):
                self.assertEqual(proxy.value, 'override')
            self.assertEqual(proxy.value, module.value)


class TaskActions(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tasks = Path(tmp.name) / 'tasks.json'
        self.tasks.write_text('[]', encoding='utf-8')
        self.enterContext(patch.object(config, 'TASKS_FILE', self.tasks))
        self.enterContext(patch.object(config, 'CONFIG_DIR', self.tasks.parent))
        self.enterContext(patch.object(config, 'load_settings', return_value={'ai_enabled': False}))

    def add(self, text):
        task = day_tasks.new_task(text, commands._today())
        config.save_tasks([*config.load_tasks(), task])
        return task

    def test_natural_completion_never_creates(self):
        task = self.add('Написать промпт для дизайна интерфейса')
        with patch.object(commands, 'add_task') as add:
            result = commands.handle_command('я сделал задание написать промпт для дизайна интерфейса')
        self.assertIn('выполнено', str(result))
        self.assertTrue(config.load_tasks()[0]['done'])
        self.assertEqual(config.load_tasks()[0]['id'], task['id'])
        add.assert_not_called()

    def test_delete_never_creates_and_preserves_others(self):
        first = self.add('Купить хлеб')
        second = self.add('Позвонить врачу')
        with patch.object(commands, 'add_task') as add:
            result = commands.handle_command('удали задачу купить хлеб')
        self.assertIn('удалено', str(result))
        self.assertEqual([item['id'] for item in config.load_tasks()], [second['id']])
        add.assert_not_called()

    def test_completion_suffix_without_noun_and_missing_task(self):
        task = self.add('Сделать физику')
        self.assertIn('выполнено', str(commands.handle_command('отметь физику выполненной')))
        self.assertTrue(config.load_tasks()[0]['done'])
        self.assertIn('Не нашла', str(commands.handle_command('удали задачу выучить китайский')))
        self.assertEqual(len(config.load_tasks()), 1)

    def test_semantic_ollama_only_selects_existing_id(self):
        task = self.add('Написать промпт для дизайна интерфейса')
        with patch.object(config, 'load_settings', return_value=SETTINGS), \
                patch.object(planner, 'task_match', return_value=task['id']) as match:
            result = commands.complete_task('оформить экран')
        self.assertIn('выполнено', str(result))
        match.assert_called_once()
        self.assertTrue(config.load_tasks()[0]['done'])

    def test_ambiguous_tasks_are_not_modified(self):
        self.add('Купить хлеб и молоко')
        self.add('Купить хлеб и сыр')
        result = commands.complete_task('купить хлеб')
        self.assertIn('несколько', str(result))
        self.assertEqual(sum(item['done'] for item in config.load_tasks()), 0)

    def test_task_tool_exposes_delete(self):
        from assistant import tools
        schema = next(item['function'] for item in tools.OPENAI_TOOLS_SCHEMA if item['function']['name'] == 'tool_manage_tasks')
        self.assertIn('delete', schema['parameters']['properties']['action']['enum'])
        with patch.object(tools, 'internal_delete_task', return_value='удалено') as delete:
            self.assertEqual(tools.tool_manage_tasks('delete', 'хлеб'), 'удалено')
        delete.assert_called_once_with('хлеб')


class Compounds(unittest.TestCase):
    def test_split_preserves_repeated_actions(self):
        self.assertEqual(planner.split_commands('открой Telegram, затем закрой его и открой Telegram'),
                         ['открой Telegram', 'закрой его', 'открой Telegram'])
        self.assertEqual(planner.split_commands('добавь задачу купить хлеб и молоко'),
                         ['добавь задачу купить хлеб и молоко'])
        self.assertEqual(planner.split_commands('найди "закрой, открой, закрой" и открой Telegram'),
                         ['найди "закрой, открой, закрой"', 'открой Telegram'])

    def test_compound_executes_in_order_and_reports_each(self):
        with patch.object(commands, 'launch_app', return_value=True), patch.object(commands, 'close_app', return_value=True) as close:
            response = commands.handle_command('открой Telegram, закрой его, открой Telegram')
        self.assertEqual(response.count('Открываю Telegram'), 2)
        self.assertIn('Закрываю Telegram', response)
        self.assertEqual(close.call_args_list, [call('телеграм')])
        self.assertLess(response.index('Открываю'), response.index('Закрываю'))
        self.assertLess(response.index('Закрываю'), response.rindex('Открываю'))

    def test_compound_continues_after_failure(self):
        with patch.object(commands, 'launch_app', return_value=False), \
                patch.object(commands, 'launch_from_start_menu', return_value=('not_found', None, [])), \
                patch.object(commands, 'get_today_tasks', return_value='На сегодня задач нет.'):
            response = commands.handle_command('открой Telegram и покажи задачи')
        self.assertIn('Не удалось открыть Telegram', response)
        self.assertIn('На сегодня задач нет', response)


class InstalledApps(unittest.TestCase):
    def test_yandex_music_prefers_executable(self):
        with patch.object(commands, '_local_executable', return_value=r'C:\Music\Яндекс Музыка.exe'), \
                patch.object(commands, '_spawn_and_verify', return_value=True) as spawn, \
                patch.object(commands, 'open_url') as web:
            self.assertTrue(commands.open_yandex_music())
        spawn.assert_called_once_with([r'C:\Music\Яндекс Музыка.exe'], cwd=r'C:\Music')
        web.assert_not_called()

    def test_explicit_website_and_native_app_precedence(self):
        for phrase in ('открой яндекс музыку', 'запусти яндекс музыку', 'открой приложение яндекс музыка'):
            with patch.object(commands, 'open_yandex_music', return_value=True), \
                    patch.object(commands, 'open_url', return_value=True) as site, \
                    patch.object(commands, 'open_application', return_value=('launched', 'Яндекс Музыка', [])) as native:
                self.assertIn('Яндекс Музыку', commands.handle_command(phrase))
            site.assert_not_called()
        with patch.object(commands, 'open_url', return_value=True) as site, \
                patch.object(commands, 'open_application') as native:
            self.assertIn('Открываю сайт', commands.handle_command('открой сайт яндекс музыка'))
        site.assert_called_once_with('https://music.yandex.ru/')
        native.assert_not_called()

    def test_roblox_classic_client_without_website(self):
        with patch.object(commands, '_local_executable', return_value=r'C:\Roblox\RobloxPlayerBeta.exe'), \
                patch.object(commands, '_spawn_and_verify', return_value=True) as spawn, \
                patch.object(commands, 'open_url') as web:
            self.assertTrue(commands.launch_app('роблокс'))
        spawn.assert_called_once_with([r'C:\Roblox\RobloxPlayerBeta.exe'], cwd=r'C:\Roblox')
        web.assert_not_called()

    def test_roblox_uwp_uses_installed_aumid(self):
        app = app_launcher.StoreApp('Roblox - Windows', 'ROBLOXCORPORATION.ROBLOX_NEW!App')
        with patch.object(commands, '_local_executable', return_value=None), \
                patch.object(app_launcher, 'find_app_shortcuts', return_value=[app]), \
                patch.object(commands, '_shell_open', return_value=True) as shell, \
                patch.object(commands, 'open_url') as web:
            self.assertTrue(commands.launch_app('roblox'))
        shell.assert_called_once_with('shell:AppsFolder\\ROBLOXCORPORATION.ROBLOX_NEW!App')
        web.assert_not_called()

    def test_xbox_apps_folder(self):
        app = app_launcher.StoreApp('Xbox', 'Microsoft.GamingApp_8wekyb3d8bbwe!Microsoft.Xbox.App')
        with patch.object(app_launcher, 'find_app_shortcuts', return_value=[app]), \
                patch.object(commands, '_shell_open', return_value=True) as shell:
            self.assertTrue(commands.launch_app('xbox'))
        shell.assert_called_once_with('shell:AppsFolder\\Microsoft.GamingApp_8wekyb3d8bbwe!Microsoft.Xbox.App')

    def test_close_pronoun_uses_last_successful_app(self):
        with patch.object(commands, '_last_app', None), patch.object(commands, 'launch_app', return_value=True), \
                patch.object(commands, 'close_app', return_value=True) as close:
            commands.handle_command('открой Telegram')
            self.assertIn('Закрываю Telegram', commands.handle_command('закрой его'))
        close.assert_called_once_with('телеграм')

    def test_unknown_pronoun_does_not_close_random_app(self):
        with patch.object(commands, '_last_app', None), patch.object(commands, 'close_app') as close:
            self.assertIn('Назовите', commands.handle_command('закрой его'))
        close.assert_not_called()


class Timers(unittest.TestCase):
    def setUp(self):
        commands.cancel_timer()
        self.addCleanup(commands.cancel_timer)
        self.timer = self.enterContext(patch.object(commands.threading, 'Timer'))
        self.clock = self.enterContext(patch.object(commands.time, 'monotonic', return_value=1000))

    def test_shortening_and_extending_existing_timer(self):
        commands.start_timer(300, 'чай')
        self.assertIn('4 минуты', commands.handle_command('укороти таймер на 1 минуту'))
        self.assertEqual(commands.get_timer_remaining(), 240)
        self.assertEqual(commands.get_timer_label(), 'чай')
        self.clock.return_value = 1010
        self.assertIn('4 минуты 50 секунд', commands.handle_command('добавь 1 минуту'))
        self.assertEqual(commands.get_timer_remaining(), 290)
        self.assertEqual(commands.get_timer_label(), 'чай')

    def test_pause_resume_and_adjust_while_paused(self):
        commands.start_timer(300, 'чай')
        self.clock.return_value = 1010
        self.assertIn('паузе', commands.handle_command('поставь таймер на паузу'))
        self.clock.return_value = 1500
        self.assertEqual(commands.get_timer_remaining(), 290)
        self.assertIn('паузе', commands.handle_command('убери 30 секунд из таймера'))
        self.assertEqual(commands.get_timer_remaining(), 260)
        self.assertIn('продолжен', commands.handle_command('сними таймер с паузы'))
        self.assertEqual(commands.get_timer_remaining(), 260)
        self.assertEqual(commands.get_timer_label(), 'чай')

    def test_paused_state_reaches_tools_and_hud(self):
        from assistant import tools
        with windows_stubs():
            import app
            api = app.JarvisJsApi()
            self.assertEqual(api.get_timer_state(), {'active': False, 'remaining': 0, 'label': '', 'paused': False})
            commands.start_timer(60, 'чай')
            self.assertEqual(api.get_timer_state(), {'active': True, 'remaining': 60, 'label': 'чай', 'paused': False})
            commands.pause_timer()
            self.assertEqual(api.get_timer_state(), {'active': True, 'remaining': 60, 'label': 'чай', 'paused': True})
            self.assertIn('паузе', tools.tool_get_timer_status())
            self.assertIn('1 минуту', tools.tool_get_timer_status())
            self.assertIn('паузе', commands.handle_command('сколько осталось'))
            html = (ROOT / 'gui' / 'index.html').read_text(encoding='utf-8')
            self.assertIn("paused ? 'ПАУЗА' : 'ТАЙМЕР'", html)
            self.assertIn("classList.toggle('ending', !paused && left <= 10)", html)

    def test_modification_does_not_create_new_timer(self):
        self.assertIn('активного таймера нет', commands.handle_command('продли таймер на 2 минуты'))
        self.timer.assert_not_called()

    def test_zero_or_less_finishes_once(self):
        commands.start_timer(30, 'чай')
        with patch.object(commands, 'speak_timer_finished') as alarm:
            self.assertIn('завершён', commands.handle_command('убери 30 секунд из таймера'))
        alarm.assert_called_once_with('чай')
        self.assertIsNone(commands.get_timer_remaining())


class PlannerAndOllama(unittest.TestCase):
    def test_structured_json_whitelist_and_repeats(self):
        result = planner.parse_plan({'actions': [{'action': 'open_app', 'target': 'Telegram'},
                                                  {'action': 'danger', 'target': 'anything'},
                                                  {'action': 'close_app', 'target': 'его'},
                                                  {'action': 'open_app', 'target': 'Telegram'}]})
        self.assertEqual([item.action for item in result], ['open_app', 'close_app', 'open_app'])
        self.assertEqual(planner.parse_plan({'actions': [{'action': 'set_timer', 'seconds': -2}]}), [])
        self.assertEqual(planner.parse_plan('not json'), [])

    def test_local_fast_path_does_not_query_ollama(self):
        with patch.object(planner, '_query') as query:
            actions = planner.plan('открой Telegram', SETTINGS)
        self.assertEqual(actions, [planner.Action('open_app', 'телеграм')])
        query.assert_not_called()

    def test_planner_requests_qwen_json_and_no_think(self):
        with patch.object(ollama_manager, 'is_running', return_value=True), \
                patch.object(ollama_manager, 'pick_planner_model', return_value='qwen3:8b'), \
                patch.object(ollama_manager, 'request_json', return_value={'actions': [{'action': 'complete_task', 'target': 'физика'}]}) as request:
            self.assertEqual(planner.plan('сделай это', SETTINGS), [planner.Action('complete_task', 'физика')])
        self.assertEqual(request.call_args.args[1], 'qwen3:8b')
        self.assertEqual(request.call_args.kwargs['timeout'], 8.0)

    def test_native_ollama_json_options(self):
        with patch.object(ollama_manager, '_post_json', return_value={'message': {'content': '{"actions":[]}'}}) as post:
            self.assertEqual(ollama_manager.request_json('http://localhost:11434/v1', 'qwen3:8b', []), {'actions': []})
        self.assertTrue(post.call_args.args[0].endswith('/api/chat'))
        body = post.call_args.args[1]
        self.assertEqual(body['format'], 'json')
        self.assertFalse(body['think'])
        self.assertEqual(body['keep_alive'], '30m')

    def test_preload_really_loads_model(self):
        with patch.object(ollama_manager, '_post_json') as post:
            self.assertTrue(ollama_manager.preload_model('http://localhost:11434/v1', 'qwen3:8b'))
        self.assertTrue(post.call_args.args[0].endswith('/api/generate'))
        self.assertEqual(post.call_args.args[1]['model'], 'qwen3:8b')

    def test_semantic_task_match_rejects_unlisted_id(self):
        with patch.object(planner, '_query', return_value={'id': 'invented'}):
            self.assertIsNone(planner.task_match('оформить экран', [{'id': 'real', 'text': 'дизайн интерфейса'}], SETTINGS))


class VoicesAndAlarm(unittest.TestCase):
    def test_five_selectable_profiles_and_persistence(self):
        with windows_stubs():
            from assistant import speech
            self.assertEqual(len(speech.SELECTABLE_VOICES), 5)
            self.assertEqual(len({speech.VOICE_PROFILES[name]['speaker'] for name in speech.SELECTABLE_VOICES}), 5)
            for name in speech.SELECTABLE_VOICES:
                clean, errors = config.sanitize_settings_update({'voice_profile': name})
                self.assertFalse(errors)
                self.assertEqual(clean['voice_profile'], name)
        html = (ROOT / 'gui' / 'index.html').read_text(encoding='utf-8')
        for name in ('jarvis', 'kseniya', 'xenia', 'aidar', 'eugene'):
            self.assertIn(f'<option value="{name}">', html)
        self.assertIn('voice_profile: document.getElementById', html)

    def test_offline_silero_then_sapi_fallback(self):
        with windows_stubs():
            from assistant import speech, silero
            manager = speech.VoiceManager()
            stopped = threading.Event()
            with patch.object(silero, 'synthesize', return_value=(b'pcm', 24000, 1)) as synth, \
                    patch.object(manager, '_play_pcm') as play, patch.object(manager, '_synthesize_jarvis_pcm') as sapi:
                manager._run_speech('Привет', {'voice_profile': 'kseniya', 'offline_tts': True}, stopped)
            synth.assert_called_once_with('Привет', 'kseniya')
            play.assert_called_once_with(b'pcm', 24000, 1, stopped)
            sapi.assert_not_called()
            with patch.object(silero, 'synthesize', side_effect=RuntimeError('offline')), \
                    patch.object(manager, '_synthesize_jarvis_pcm', return_value=(b'fallback', 22050, 1)) as sapi, \
                    patch.object(manager, '_play_pcm') as play:
                manager._run_speech('Привет', {'voice_profile': 'kseniya', 'offline_tts': True}, threading.Event())
            sapi.assert_called_once()
            play.assert_called_once()

    def test_pyttsx3_fallback_preserves_profile_when_both_russian_voices_exist(self):
        from types import SimpleNamespace
        with windows_stubs():
            from assistant import speech
            irina = SimpleNamespace(name='Microsoft Irina - Russian', languages=['ru-RU'], id='IRINA')
            pavel = SimpleNamespace(name='Microsoft Pavel - Russian', languages=['ru-RU'], id='PAVEL')
            for profile, wanted in (('jarvis', 'PAVEL'), ('kseniya', 'IRINA'), ('xenia', 'IRINA'),
                                    ('aidar', 'PAVEL'), ('eugene', 'PAVEL')):
                engine = MagicMock()
                engine.getProperty.return_value = [irina, pavel]
                settings = {'voice_profile': profile}
                self.assertEqual(speech.VoiceManager._pick_pyttsx3_voice_id(engine, settings), wanted)
                manager = speech.VoiceManager()
                with patch.object(manager, '_setup_pyttsx3_engine', return_value=engine), \
                        patch.object(manager, '_synthesize_jarvis_pcm', side_effect=RuntimeError('SAPI unavailable')):
                    manager._run_speech('Привет', settings, threading.Event())
                engine.setProperty.assert_called_once_with('voice', wanted)
            self.assertEqual(speech.VoiceManager._pick_pyttsx3_voice_id(engine, {'voice_name': 'irina', 'voice_profile': 'aidar'}), 'IRINA')

    def test_alarm_is_long_and_has_three_melodies(self):
        with windows_stubs():
            from assistant import speech
            self.assertEqual(len(speech.ALARM_MELODIES), 3)
            for name, melody in speech.ALARM_MELODIES.items():
                self.assertGreater(sum(duration for _, duration in melody) * 2, 3)
                with patch.object(speech, 'load_settings', return_value={'alarm_sound_profile': name}), \
                        patch.object(speech, '_play_alarm_tone', return_value=True) as tone, patch.object(speech.time, 'sleep'):
                    speech.timer_alarm()
                self.assertEqual(tone.call_count, 10)

    def test_alarm_beep_fallback(self):
        with windows_stubs():
            from assistant import speech
            with patch.object(speech, 'load_settings', return_value={'alarm_sound_profile': 'gentle'}), \
                    patch.object(speech, '_play_alarm_tone', return_value=False), \
                    patch.object(speech, '_beep') as beep, patch.object(speech.time, 'sleep'):
                speech.timer_alarm()
            self.assertEqual(beep.call_count, 10)


class Conversation(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        from assistant import memory
        self.enterContext(patch.object(memory, 'SHORT_TERM_FILE', Path(tmp.name) / 'history.json'))
        self.enterContext(patch.object(memory, 'LONG_TERM_FILE', Path(tmp.name) / 'memory.json'))
        self.enterContext(patch.object(brain, 'load_settings', return_value={'ai_enabled': True, 'ai_provider': 'ollama'}))

    def test_acknowledgment_and_followup_keep_context(self):
        from assistant.memory import memory_manager
        memory_manager.add_message('user', 'почему небо голубое')
        memory_manager.add_message('assistant', 'Из-за рассеяния света.')
        with patch.object(brain.ai_brain, 'process', return_value='Подробнее о рассеянии.') as process:
            self.assertIn('подробнее', brain.get_response('о, прикольно'))
            self.assertEqual(brain.get_response('а почему?'), 'Подробнее о рассеянии.')
            self.assertEqual(brain.get_response('расскажи подробнее'), 'Подробнее о рассеянии.')
        self.assertEqual(process.call_count, 2)
        self.assertEqual(memory_manager.get_short_term_history()[-2]['content'], 'о, прикольно')

    def test_followup_prompt_has_previous_topic_without_tools(self):
        from assistant.memory import memory_manager
        memory_manager.add_message('user', 'почему небо голубое')
        memory_manager.add_message('assistant', 'Из-за рассеяния света.')
        instance = ai_brain.UniversalAIBrain()
        messages = instance._build_openai_messages('а почему?', history_limit=6)
        self.assertIn('предыдущему ответу', messages[0]['content'])
        self.assertTrue(any('рассеяния' in item['content'] for item in messages))
        self.assertTrue(planner.is_followup('а почему?'))
        self.assertFalse(planner.needs_planning('расскажи подробнее'))

    def test_gemini_followup_keeps_prior_topic_without_tools(self):
        from assistant import gemini_ai
        from assistant.memory import memory_manager
        memory_manager.add_message('user', 'почему небо голубое')
        memory_manager.add_message('assistant', 'Из-за рассеяния света.')
        gb = gemini_ai.GeminiBrain.__new__(gemini_ai.GeminiBrain)
        gb.client = MagicMock()
        gb.chat = MagicMock()
        gb.model_name = 'test'
        chat = gb.client.chats.create.return_value
        chat.send_message.return_value = MagicMock(text='Потому что короткие волны рассеиваются сильнее.',
                                                   automatic_function_calling_history=[])
        self.assertIn('волны', gb.process('а почему?', save_history=False))
        request = gb.client.chats.create.call_args.kwargs
        self.assertIsNone(request['config'].tools)
        self.assertIn('предыдущему ответу', request['config'].system_instruction)
        self.assertEqual([turn.role for turn in request['history']], ['user', 'model'])
        self.assertIn('рассеяния', request['history'][1].parts[0].text)
        self.assertTrue(gb._build_config().tools)


if __name__ == '__main__':
    unittest.main()
