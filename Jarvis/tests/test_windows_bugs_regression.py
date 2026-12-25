"""Регрессионные тесты для 4 реальных Windows-багов:
1. Слишком быстрый уход в режим ожидания (таймауты, статус STT, дедлайн цикла, порог шума).
2. Ложный отчёт о запуске приложений (COMMON_PATHS, _spawn_and_verify, Dota 2, Start Menu).
3. Сайты не ищутся и не открываются (open_url, fallback, русские поисковые/сайтовые команды).
4. Ответы «только словами» (возврат bool в командах, проверки в tools, anti-hallucination в AI).
"""
import importlib
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config
from assistant import ai_brain, app_launcher, commands, gemini_ai, tools
try:
    from test_audit_fixes import windows_stubs
except ImportError:
    from tests.test_audit_fixes import windows_stubs


class SleepAndTimeoutFixes(unittest.TestCase):
    def test_defaults_are_generous_for_real_dialog(self):
        self.assertEqual(config.DEFAULT_SETTINGS['active_timeout'], 15)
        self.assertGreaterEqual(config.DEFAULT_SETTINGS['listen_timeout'], 30)
        self.assertGreaterEqual(config.DEFAULT_SETTINGS['phrase_time_limit'], 15)
        with windows_stubs():
            listener = importlib.import_module('assistant.listener')
            self.assertGreaterEqual(listener.recognizer.pause_threshold, 1.0)
            self.assertLess(listener.MIN_ENERGY_THRESHOLD, listener.MAX_ENERGY_THRESHOLD)

    def test_voice_session_retries_on_unrecognized_and_error_before_deadline(self):
        with windows_stubs():
            app = importlib.import_module('app')
            app.is_running = True
            spoken = []

            def fake_speak(text, block=True):
                spoken.append(text)
                if 'ожидания' in text:
                    app.is_running = False

            listen_returns = ['пятница', '', '', '']
            status_seq = ['ok', 'unrecognized', 'error', 'timeout']
            idx = {'i': 0}

            def next_listen(timeout=None):
                index = idx['i']
                idx['i'] += 1
                if index < len(listen_returns):
                    return listen_returns[index]
                return ''

            def current_status():
                return status_seq[min(idx['i'] - 1, len(status_seq) - 1)]

            clock = [100.0]

            def fake_monotonic():
                clock[0] += 0.5
                return clock[0]

            with patch.object(app, 'get_wake_reply_timeout', return_value=10), \
                    patch.object(app, 'get_active_timeout', return_value=10), \
                    patch.object(app, 'wake_listening', return_value=True), \
                    patch.object(app, 'listen', side_effect=next_listen) as mocked_listen, \
                    patch.object(app, 'last_listen_status', side_effect=current_status), \
                    patch.object(app.time, 'monotonic', side_effect=fake_monotonic), \
                    patch.object(app.time, 'sleep'), \
                    patch.object(app, 'wake_command', return_value=''), \
                    patch.object(app, 'activation_sound'), \
                    patch.object(app, 'update_ui_state'), \
                    patch.object(app, 'speak', side_effect=fake_speak), \
                    patch.object(app, 'stop_speaking'), \
                    patch.object(app, 'beep'), patch.object(app, 'standby_sound'), patch.object(app, 'unrecognized_sound'):
                app._voice_session()

            self.assertGreaterEqual(mocked_listen.call_count, 4)
            self.assertEqual(spoken.count('Возвращаюсь в режим ожидания.'), 1)

    def test_voice_session_breaks_quietly_on_aborted(self):
        with windows_stubs():
            app = importlib.import_module('app')
            app.is_running = True
            spoken = []

            def aborted_status():
                app.is_running = False
                return 'aborted'

            with patch.object(app, 'get_active_timeout', return_value=10), \
                    patch.object(app, 'wake_listening', return_value=True), \
                    patch.object(app, 'listen', side_effect=['пятница', '']), \
                    patch.object(app, 'last_listen_status', side_effect=aborted_status), \
                    patch.object(app, 'wake_command', return_value=''), \
                    patch.object(app, 'activation_sound'), \
                    patch.object(app, 'update_ui_state'), \
                    patch.object(app, 'speak', side_effect=lambda t, block=True: spoken.append(t)), \
                    patch.object(app, 'stop_speaking'), \
                    patch.object(app, 'beep'), patch.object(app, 'standby_sound'), patch.object(app, 'unrecognized_sound'):
                app._voice_session()

            self.assertFalse(any('ожидания' in s for s in spoken))


class AppLaunchVerificationFixes(unittest.TestCase):
    def test_common_paths_cover_english_telegram_and_browsers(self):
        for key in ('telegram', 'телеграм', 'browser', 'yandex', 'yandex browser',
                    'chrome', 'msedge', 'firefox', 'notepad', 'explorer', 'calc'):
            self.assertIn(key, commands.COMMON_PATHS, key)
            self.assertTrue(commands.COMMON_PATHS[key], key)

    def test_find_app_resolves_telegram_alias_path(self):
        tg_path = commands.COMMON_PATHS['telegram'][0]
        with patch.object(commands.os.path, 'exists', side_effect=lambda p: p == tg_path), \
                patch.object(commands, '_find_in_app_paths', return_value=None), \
                patch.object(commands, 'shutil_which', return_value=None):
            self.assertEqual(commands.find_app('телеграм'), tg_path)
            self.assertEqual(commands.find_app('telegram'), tg_path)

    def test_spawn_and_verify_detects_immediate_nonzero_exit(self):
        fake_proc = MagicMock(spec=subprocess.Popen)
        fake_proc.poll.return_value = 1
        with patch.object(commands.subprocess, 'Popen', return_value=fake_proc), \
                patch.object(commands.time, 'sleep'):
            self.assertFalse(commands._spawn_and_verify(['broken.exe']))

        fake_proc.poll.return_value = None
        with patch.object(commands.subprocess, 'Popen', return_value=fake_proc), \
                patch.object(commands.time, 'sleep'):
            self.assertTrue(commands._spawn_and_verify(['ok.exe']))

    def test_launch_dota_returns_false_when_steam_missing(self):
        with patch.object(commands, 'find_app', return_value=None), \
                patch.object(commands, '_protocol_registered', return_value=False), \
                patch.object(commands.subprocess, 'Popen') as popen:
            self.assertFalse(commands.launch_app('dota 2'))
            popen.assert_not_called()

    def test_app_launcher_reports_error_on_immediate_nonzero_exit(self):
        fake_proc = MagicMock(spec=subprocess.Popen)
        fake_proc.poll.return_value = 2
        with patch.object(app_launcher.shutil, 'which', return_value='C:\\Windows\\notepad.exe'), \
                patch.object(app_launcher.subprocess, 'Popen', return_value=fake_proc), \
                patch.object(app_launcher.time, 'sleep'):
            status, name, _ = app_launcher.launch_from_start_menu('блокнот')
        self.assertEqual(status, 'error')
        self.assertIsNone(name)

    def test_universal_open_tries_launch_app_and_known_sites(self):
        with patch.object(commands, 'launch_app', return_value=True) as launch:
            res = commands.handle_command('пожалуйста открой блокнот')
        launch.assert_called_once_with('блокнот')
        self.assertEqual(res, 'Открываю Блокнот.')

        with patch.object(commands, 'launch_app', return_value=False), \
                patch.object(commands, 'open_url', return_value=True) as open_url:
            res = commands.handle_command('открой вк')
        open_url.assert_called_once_with('https://vk.com/')
        self.assertEqual(res, 'Открываю вк.')


class WebOpenAndSearchFixes(unittest.TestCase):
    def test_open_url_checks_webbrowser_and_falls_back(self):
        with patch('webbrowser.open', return_value=False), \
                patch.object(commands.os, 'startfile', create=True) as startfile:
            self.assertTrue(commands.open_url('https://example.com/'))
            startfile.assert_called_once_with('https://example.com/')

        with patch('webbrowser.open', return_value=False), \
                patch.object(commands.os, 'startfile', side_effect=OSError('no assoc'), create=True), \
                patch.object(commands, 'find_app', return_value=None):
            self.assertFalse(commands.open_url('https://example.com/'))

    def test_open_url_rejects_non_http_schemes(self):
        with patch('webbrowser.open') as opened:
            self.assertFalse(commands.open_url('javascript:alert(1)'))
            self.assertFalse(commands.open_url('file:///C:/Windows/System32/calc.exe'))
            opened.assert_not_called()

    def test_handle_command_reports_honest_failure_on_search_and_sites(self):
        with patch.object(commands, 'google_search', return_value=False):
            self.assertIn('Не удалось', commands.handle_command('найди в интернете погода'))
            self.assertIn('Не удалось', commands.handle_command('загугли python'))
        with patch.object(commands, 'youtube_search', return_value=False):
            self.assertIn('Не удалось', commands.handle_command('найди на ютубе котиков'))
        with patch.object(commands, 'open_youtube', return_value=False):
            self.assertIn('Не удалось', commands.handle_command('открой ютуб'))
        with patch.object(commands, 'open_yandex_music', return_value=False):
            self.assertIn('Не удалось', commands.handle_command('включи музыку'))
        with patch.object(commands, 'launch_app', return_value=False), \
                patch.object(commands, 'open_url', return_value=False):
            self.assertIn('Не удалось', commands.handle_command('открой браузер'))

    def test_handle_command_opens_site_and_youtube_search(self):
        with patch.object(commands, 'open_url', return_value=True) as open_url:
            res = commands.handle_command('открой сайт github.com')
        open_url.assert_called_once_with('https://github.com')
        self.assertEqual(res, 'Открываю сайт github.com.')

        with patch.object(commands, 'youtube_search', return_value=True) as yt:
            res = commands.handle_command('найди на ютубе уроки python')
        yt.assert_called_once_with('уроки python')
        self.assertEqual(res, 'Ищу уроки python на YouTube.')


class HonestExecutionAndAntiHallucinationFixes(unittest.TestCase):
    def test_press_key_and_lock_windows_return_bool_on_error(self):
        fake_windll = MagicMock()
        fake_windll.user32.keybd_event.side_effect = OSError('denied')
        fake_windll.user32.LockWorkStation.return_value = 0
        with patch.object(commands.ctypes, 'windll', fake_windll, create=True):
            self.assertFalse(commands.press_key(commands.VK_VOLUME_UP))
            self.assertFalse(commands.lock_windows())

        with patch.object(commands, 'volume_up', return_value=False):
            self.assertIn('Не удалось', commands.handle_command('громче'))
        with patch.object(commands, 'music_play_pause', return_value=False):
            self.assertIn('Не удалось', commands.handle_command('пауза'))

    def test_tools_never_lie_when_backend_fails(self):
        with patch.object(tools, 'internal_google_search', return_value=False):
            self.assertIn('Не удалось', tools.tool_web_search('python'))
        with patch.object(tools, 'internal_open_youtube', return_value=False):
            self.assertIn('Не удалось', tools.tool_open_youtube(''))
        with patch.object(tools, 'internal_open_music', return_value=False):
            self.assertIn('Не удалось', tools.tool_open_music())
        with patch.object(tools, 'internal_open_url', return_value=False):
            self.assertIn('Не удалось', tools.tool_open_website('вк'))
        with patch.object(tools, 'internal_make_screenshot', return_value=None):
            self.assertIn('Не удалось', tools.tool_take_screenshot())
        with patch.object(tools, 'lock_windows', return_value=False):
            self.assertIn('Не удалось', tools.tool_power_control('lock'))
        with patch.object(tools, 'volume_up', return_value=False):
            self.assertIn('Не удалось', tools.tool_volume_control('up'))
        with patch.object(tools, 'music_next', return_value=False):
            self.assertIn('Не удалось', tools.tool_media_control('next'))
        self.assertIn('Не удалось', tools.tool_launch_app(''))
        self.assertIn('tool_open_website', tools.TOOL_DISPATCHER)

    def test_ai_brain_blocks_hallucinated_action_without_tool_call(self):
        brain = ai_brain.UniversalAIBrain()
        fake_msg = MagicMock(tool_calls=None, content='Открываю Telegram для вас!')
        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=fake_msg)]
        )
        res = brain._process_openai_compatible(fake_client, 'm', 'открой телеграм', 100, save_history=False)
        self.assertEqual(res, ai_brain.FAKE_ACTION_FALLBACK)

    def test_ai_brain_does_not_block_normal_chat_or_honest_refusal(self):
        self.assertFalse(ai_brain.looks_like_fake_action_claim('как дела?', 'Всё отлично, готова помочь!'))
        self.assertFalse(ai_brain.looks_like_fake_action_claim('открой телеграм', 'Не удалось найти Telegram на компьютере.'))

    def test_ai_brain_overrides_followup_that_hides_tool_failure(self):
        brain = ai_brain.UniversalAIBrain()
        tc = MagicMock(id='call_1')
        tc.function.name = 'tool_launch_app'
        tc.function.arguments = '{"app_name": "несуществующая"}'
        first_msg = MagicMock(tool_calls=[tc], content='')
        followup_msg = MagicMock(content='Готово, открыла приложение!')
        fake_client = MagicMock()
        fake_client.chat.completions.create.side_effect = [
            MagicMock(choices=[MagicMock(message=first_msg)]),
            MagicMock(choices=[MagicMock(message=followup_msg)]),
        ]
        with patch.dict(ai_brain.TOOL_DISPATCHER, {'tool_launch_app': lambda _: "Не удалось найти или запустить 'несуществующая'."}):
            res = brain._process_openai_compatible(fake_client, 'm', 'открой несуществующая', 100, save_history=False)
        self.assertIn('Не удалось', res)

    def test_gemini_never_returns_fake_success_on_empty_or_uncalled_action(self):
        gb = gemini_ai.GeminiBrain.__new__(gemini_ai.GeminiBrain)
        gb.client = MagicMock()
        gb.chat = MagicMock()

        # Пустой ответ без вызовов инструментов — None: отвечает следующий провайдер, а не «Команда выполнена.»
        gb.chat.send_message.return_value = MagicMock(text='', automatic_function_calling_history=[])
        res = gb.process('открой телеграм', save_history=False)
        self.assertIsNone(res)

        # Галлюцинация без вызова инструмента перехватывается.
        gb.chat.send_message.return_value = MagicMock(text='Открываю браузер!', automatic_function_calling_history=[])
        res = gb.process('открой браузер', save_history=False)
        self.assertEqual(res, ai_brain.FAKE_ACTION_FALLBACK)

        # Если инструмент вернул ошибку, а Gemini приукрасил — возвращаем реальную ошибку.
        fake_part = MagicMock()
        fake_part.function_response.response = {'result': 'Не удалось открыть браузер для поиска.'}
        fake_hist = [MagicMock(parts=[fake_part])]
        gb.chat.send_message.return_value = MagicMock(
            text='Готово, я нашла информацию!',
            automatic_function_calling_history=fake_hist,
        )
        res = gb.process('найди погоду', save_history=False)
        self.assertIn('Не удалось', res)


if __name__ == '__main__':
    unittest.main()
