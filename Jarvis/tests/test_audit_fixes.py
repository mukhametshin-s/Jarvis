"""Тесты исправлений по результатам аудита (закрытие приложений, устойчивость потоков,
атомарная запись JSON, белый список настроек, запуск приложений и т.д.)."""
import ast
import json
import os
import re
import subprocess
import sys
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, call, patch

import config
from assistant import app_closer, app_launcher, commands, memory, ollama_manager

ROOT = Path(__file__).resolve().parent.parent

WINDOWS_ONLY_MODULES = ('winsound', 'pyaudio', 'pythoncom', 'pyttsx3', 'win32com', 'win32com.client',
                        'msvcrt', 'webview')
STUBBED_PROJECT_MODULES = ('assistant.speech', 'assistant.listener', 'app')


@contextmanager
def windows_stubs():
    """Подменяет модули, доступные только в Windows, и даёт импортировать speech/listener/app."""
    import assistant
    stubs = {name: MagicMock() for name in WINDOWS_ONLY_MODULES}
    with patch.dict(sys.modules, stubs):
        for name in STUBBED_PROJECT_MODULES:
            sys.modules.pop(name, None)
        try:
            yield stubs
        finally:
            for name in STUBBED_PROJECT_MODULES:
                sys.modules.pop(name, None)
                attr = name.split('.')[-1]
                if name.startswith('assistant.') and hasattr(assistant, attr):
                    delattr(assistant, attr)


def fake_process(pid, name):
    process = MagicMock()
    process.info = {'pid': pid, 'name': name}
    return process


# ---------------------------------------------------------------------------
# 1. Безопасное закрытие приложений
# ---------------------------------------------------------------------------

class CloseApp(unittest.TestCase):
    def test_blocked_names(self):
        for name in ('explorer', 'winlogon', 'system', 'jarvis', 'Jarvis.exe', 'python', 'pythonw',
                     'python3.11', 'PythonW.exe'):
            self.assertTrue(app_closer.is_blocked_process(name), name)
        for name in ('chrome', 'discord', 'notepad', ''):
            self.assertFalse(app_closer.is_blocked_process(name), name)

    def test_close_app_window_refuses_protected_processes(self):
        for name in ('explorer', 'jarvis', 'python', 'pythonw'):
            self.assertEqual(app_closer.close_app_window(name), ('blocked', []), name)

    def test_protected_apps_are_never_touched(self):
        for name in ('explorer', 'python', 'pythonw', 'jarvis'):
            process = fake_process(1, name + '.exe')
            with patch.object(commands, 'close_app_window') as close, \
                    patch.object(commands, 'terminate_windowless_processes') as terminate, \
                    patch('psutil.process_iter', return_value=[process]):
                self.assertFalse(commands.close_app(name), name)
            close.assert_not_called()
            terminate.assert_not_called()
            process.terminate.assert_not_called()

    def test_window_is_closed_softly_without_terminate(self):
        process = fake_process(5, 'chrome.exe')
        with patch.object(commands, 'close_app_window', return_value=('closed', ['Chrome'])) as close, \
                patch.object(commands, 'terminate_windowless_processes') as terminate, \
                patch('psutil.process_iter', return_value=[process]):
            self.assertTrue(commands.close_app('chrome'))
        close.assert_called_once_with('chrome')
        terminate.assert_not_called()
        process.terminate.assert_not_called()

    def test_terminate_only_when_no_visible_windows(self):
        with patch.object(commands, 'close_app_window', return_value=('no_window', [])), \
                patch.object(commands, 'terminate_windowless_processes', return_value=2) as terminate:
            self.assertTrue(commands.close_app('discord'))
        terminate.assert_called_once_with('discord')

        with patch.object(commands, 'close_app_window', return_value=('not_found', [])), \
                patch.object(commands, 'terminate_windowless_processes') as terminate:
            self.assertFalse(commands.close_app('discord'))
        terminate.assert_not_called()

    def test_terminate_skips_processes_with_windows_and_protected(self):
        background = fake_process(10, 'Discord.exe')
        with_window = fake_process(20, 'discord.exe')
        protected = [fake_process(30, 'explorer.exe'), fake_process(31, 'python.exe')]
        processes = [background, with_window] + protected
        with patch.object(app_closer, 'get_visible_window_pids', return_value={20}), \
                patch('psutil.process_iter', return_value=processes):
            self.assertEqual(app_closer.terminate_windowless_processes('discord'), 1)
            self.assertEqual(app_closer.terminate_windowless_processes('explorer'), 0)
            self.assertEqual(app_closer.terminate_windowless_processes('python'), 0)
        background.terminate.assert_called_once()
        with_window.terminate.assert_not_called()
        for process in protected:
            process.terminate.assert_not_called()

    def test_terminate_never_kills_own_process(self):
        own = fake_process(os.getpid(), 'discord.exe')
        with patch.object(app_closer, 'get_visible_window_pids', return_value=set()), \
                patch('psutil.process_iter', return_value=[own]):
            self.assertEqual(app_closer.terminate_windowless_processes('discord'), 0)
        own.terminate.assert_not_called()

    def test_browser_closes_a_single_browser(self):
        running = [fake_process(1, 'firefox.exe'), fake_process(2, 'chrome.exe'), fake_process(3, 'chrome.exe')]
        with patch.object(commands, 'close_app_window', return_value=('closed', ['w'])) as close, \
                patch('psutil.process_iter', return_value=running):
            self.assertTrue(commands.close_app('браузер'))
        # chrome стоит в списке раньше firefox; остальные браузеры не трогаем.
        self.assertEqual(close.call_args_list, [call('chrome')])

    def test_browser_not_running(self):
        with patch.object(commands, 'close_app_window') as close, \
                patch('psutil.process_iter', return_value=[fake_process(1, 'notepad.exe')]):
            self.assertFalse(commands.close_app('браузер'))
        close.assert_not_called()

    def test_missing_windows_api_is_not_fatal(self):
        with patch.object(commands, 'close_app_window', side_effect=AttributeError('windll')):
            self.assertFalse(commands.close_app('chrome'))

    def test_close_app_does_not_terminate_directly(self):
        source = (ROOT / 'assistant' / 'commands.py').read_text(encoding='utf-8')
        start = source.index('def close_app(')
        end = source.index('def lock_windows')
        self.assertNotIn('.terminate()', source[start:end])

    def test_broken_comment_header_is_restored(self):
        source = (ROOT / 'assistant' / 'commands.py').read_text(encoding='utf-8')
        self.assertNotIn('????', source)
        self.assertIsNone(re.search(r'ЗАПУСК ПРИЛОЖЕНИЙ\s*\ndef ', source))


# ---------------------------------------------------------------------------
# 2. Устойчивость потоков app.py и speech.py
# ---------------------------------------------------------------------------

class AppTestCase(unittest.TestCase):
    def setUp(self):
        stack = windows_stubs()
        stack.__enter__()
        self.addCleanup(stack.__exit__, None, None, None)
        import app
        self.app = app
        self.addCleanup(setattr, app, 'is_running', True)
        self.addCleanup(setattr, app, 'pending_action', None)


class AppResilience(AppTestCase):
    def test_process_command_exception_returns_sphere_to_idle(self):
        app = self.app
        app.pending_action = 'shutdown'
        app.pending_until = 0
        with patch.object(app, 'wake_command', return_value=None), \
                patch.object(app, 'route_command', side_effect=RuntimeError('boom')), \
                patch.object(app, 'update_ui_state') as ui, \
                patch.object(app, 'error_sound') as error, \
                patch.object(app, 'set_ui_dialog'), patch.object(app, 'speak'):
            app.process_command('сделай что-нибудь', is_voice=True)   # не должно бросать
        self.assertIn(ui.call_args_list[-1].args[0], ('idle', 'muted'))
        error.assert_called_once()
        self.assertIsNone(app.pending_action)

    def test_process_command_survives_failing_error_sound(self):
        app = self.app
        with patch.object(app, 'wake_command', return_value=None), \
                patch.object(app, 'route_command', side_effect=RuntimeError('boom')), \
                patch.object(app, 'update_ui_state') as ui, \
                patch.object(app, 'error_sound', side_effect=RuntimeError('no sound')):
            app.process_command('команда')
        self.assertIn(ui.call_args_list[-1].args[0], ('idle', 'muted'))

    def test_execute_text_command_exception_returns_to_idle(self):
        app = self.app
        with patch.object(app, 'process_command', side_effect=ValueError('boom')), \
                patch.object(app, 'wake_listening', return_value=True), \
                patch.object(app, 'update_ui_state') as ui:
            app.JarvisJsApi()._execute_text_command('привет')
        self.assertEqual(ui.call_args_list[-1].args[0], 'idle')
        self.assertFalse(app.command_lock.locked())

    def test_voice_loop_survives_exceptions(self):
        app = self.app
        attempts = []

        def session():
            attempts.append(1)
            if len(attempts) == 1:
                raise RuntimeError('boom')
            app.is_running = False

        with patch.object(app, '_voice_session', side_effect=session), \
                patch.object(app, 'wake_listening', return_value=True), \
                patch.object(app.time, 'sleep'), \
                patch.object(app, 'update_ui_state') as ui:
            app.voice_loop()
        self.assertEqual(len(attempts), 2)
        self.assertEqual(ui.call_args_list[-1].args[0], 'idle')

    def test_command_failure_does_not_kill_voice_thread(self):
        app = self.app
        app.is_running = True
        phrases = iter(['пятница включи свет', 'пятница включи свет'])
        calls = []

        def next_phrase(timeout=None):
            try:
                return next(phrases)
            except StopIteration:
                # Даже при неожиданном состоянии глобального потока тест не
                # должен превращаться в бесконечный цикл с traceback.
                app.is_running = False
                return ''

        def process(command, is_voice=False):
            calls.append(command)
            if len(calls) == 1:
                raise RuntimeError('boom')
            app.is_running = False

        app.stop_dialog.clear()
        self.addCleanup(app.stop_dialog.clear)
        with patch.object(app, 'command_lock', threading.Lock()), \
                patch.object(app, 'listen', side_effect=next_phrase), \
                patch.object(app, 'wake_listening', return_value=True), \
                patch.object(app.time, 'sleep'), patch.object(app, 'activation_sound'), \
                patch.object(app, 'update_ui_state') as ui, patch.object(app, 'speak'), \
                patch.object(app, 'wake_command', side_effect=lambda t: 'включи свет'), \
                patch.object(app, 'process_command', side_effect=process):
            app.voice_loop()      # первое исключение перехвачено, поток продолжил работу
        self.assertEqual(len(calls), 2)
        self.assertIn('idle', [item.args[0] for item in ui.call_args_list])
        self.assertFalse(app.command_lock.locked())

    def test_voice_session_returns_on_shutdown_word(self):
        app = self.app
        with patch.object(app, 'listen', side_effect=['пятница', 'выключись']), \
                patch.object(app, 'wake_listening', return_value=True), \
                patch.object(app.time, 'sleep'), patch.object(app, 'wake_command', return_value=''), \
                patch.object(app, 'activation_sound'), patch.object(app, 'update_ui_state'), \
                patch.object(app, 'speak'), patch.object(app, 'stop_speaking'), \
                patch.object(app, 'shutdown_sound'), patch.object(app, 'shutdown_app') as shutdown:
            app._voice_session()
        shutdown.assert_called_once()

    def test_active_timeout_is_read_on_every_wait(self):
        app = self.app
        with patch.object(app, 'load_settings', return_value={'active_timeout': 7}):
            self.assertEqual(app.get_active_timeout(), 10)
        with patch.object(app, 'load_settings', return_value={'active_timeout': 20}):
            self.assertEqual(app.get_active_timeout(), 15)
        with patch.object(app, 'load_settings', return_value={'active_timeout': 12}):
            self.assertEqual(app.get_active_timeout(), 12)
        with patch.object(app, 'load_settings', return_value={'active_timeout': 'abc'}):
            self.assertEqual(app.get_active_timeout(), app.DEFAULT_ACTIVE_TIMEOUT)
        self.assertFalse(hasattr(app, 'ACTIVE_TIMEOUT'))

    def test_voice_session_passes_fresh_timeout_to_listen(self):
        app = self.app
        app.is_running = True
        app.stop_dialog.clear()
        calls = {'count': 0}

        def fake_listen(timeout=None):
            calls['count'] += 1
            if calls['count'] == 1:
                return 'пятница'
            app.is_running = False
            return ''

        with patch.object(app, 'get_wake_reply_timeout', return_value=12), \
                patch.object(app, 'get_active_timeout', return_value=10), \
                patch.object(app, 'wake_listening', return_value=True), \
                patch.object(app, 'listen', side_effect=fake_listen) as listen, \
                patch.object(app, 'last_listen_status', return_value='aborted'), \
                patch.object(app.time, 'sleep'), patch.object(app, 'wake_command', return_value=''), \
                patch.object(app, 'activation_sound'), patch.object(app, 'update_ui_state'), \
                patch.object(app, 'speak'), patch.object(app, 'stop_speaking'), \
                patch.object(app, 'beep'), patch.object(app, 'standby_sound'), patch.object(app, 'unrecognized_sound'):
            app._voice_session()
        self.assertEqual(listen.call_args_list, [call(timeout=0.5), call(timeout=12)])


class ReminderUi(AppTestCase):
    def setUp(self):
        super().setUp()
        self.old_window = self.app.active_window
        self.old_loaded = self.app.window_loaded
        self.old_pending = self.app._pending_ui_dialogs
        self.app.active_window = MagicMock()
        self.app.window_loaded = False
        self.app._pending_ui_dialogs = []
        self.addCleanup(setattr, self.app, 'active_window', self.old_window)
        self.addCleanup(setattr, self.app, 'window_loaded', self.old_loaded)
        self.addCleanup(setattr, self.app, '_pending_ui_dialogs', self.old_pending)

    def test_early_reminder_is_flushed_when_window_loads(self):
        self.app.set_ui_dialog('ПЯТНИЦА ⚡', 'Напоминаю: пропущенное.')
        self.app.active_window.evaluate_js.assert_not_called()
        self.assertEqual(len(self.app._pending_ui_dialogs), 1)
        self.app._on_window_loaded()
        self.app.active_window.evaluate_js.assert_called_once()
        self.assertIn('Напоминаю: пропущенное.', self.app.active_window.evaluate_js.call_args.args[0])
        self.assertEqual(self.app._pending_ui_dialogs, [])


class SaveApiSettings(AppTestCase):
    def save(self, payload, current=None):
        current = dict(config.DEFAULT_SETTINGS if current is None else current)
        with patch('config.load_settings', return_value=current), \
                patch('config.save_settings') as save, \
                patch.dict(sys.modules, {'assistant.gemini_ai': MagicMock()}):
            result = self.app.JarvisJsApi().save_api_settings(payload)
        return result, save

    def test_unknown_keys_are_dropped(self):
        result, save = self.save({'ai_provider': 'gemini', 'evil': 'x', 'assistant_name': 'Hacker',
                                  '__proto__': {}})
        self.assertTrue(result['success'])
        saved = save.call_args.args[0]
        self.assertEqual(saved['ai_provider'], 'gemini')
        self.assertNotIn('evil', saved)
        self.assertNotIn('__proto__', saved)
        self.assertEqual(saved['assistant_name'], config.DEFAULT_SETTINGS['assistant_name'])
        self.assertEqual(saved['active_timeout'], config.DEFAULT_SETTINGS['active_timeout'])

    def test_types_are_coerced_and_validated(self):
        result, save = self.save({'speech_rate': '200', 'microphone_index': '2', 'voice_responses': False,
                                  'wake_word': '  Джарвис ', 'ollama_url': 'http://localhost:11434/v1'})
        self.assertTrue(result['success'])
        saved = save.call_args.args[0]
        self.assertEqual((saved['speech_rate'], saved['microphone_index']), (200, 2))
        self.assertIs(saved['voice_responses'], False)
        self.assertEqual(saved['wake_word'], 'Джарвис')

    def test_invalid_values_are_rejected_and_nothing_is_saved(self):
        bad_payloads = [
            {'ai_provider': 'evil'},
            {'ai_provider': ['gemini']},
            {'speech_rate': 'fast'},
            {'speech_rate': 10_000},
            {'speech_rate': True},
            {'voice_responses': 'yes'},
            {'voice_profile': 'robot'},
            {'ollama_url': 'file:///etc/passwd'},
            {'ollama_url': 'localhost'},
            {'wake_word': ''},
            {'gemini_api_key': 123},
            {'microphone_index': -1},
            {'microphone_index': 'abc'},
            {'gemini_model': 'a' * 1000},
        ]
        for payload in bad_payloads:
            result, save = self.save(payload)
            self.assertFalse(result['success'], payload)
            save.assert_not_called()

    def test_non_dict_is_rejected(self):
        for payload in (None, 'text', ['a'], 5):
            result, save = self.save(payload)
            self.assertFalse(result['success'])
            save.assert_not_called()

    def test_empty_microphone_means_default(self):
        result, save = self.save({'microphone_index': ''}, current={**config.DEFAULT_SETTINGS, 'microphone_index': 3})
        self.assertTrue(result['success'])
        self.assertIsNone(save.call_args.args[0]['microphone_index'])

    def test_payload_is_not_mutated(self):
        payload = {'speech_rate': '200'}
        self.save(payload)
        self.assertEqual(payload, {'speech_rate': '200'})

    def test_gui_payload_passes(self):
        payload = {'ai_provider': 'auto', 'gemini_api_key': '', 'gemini_model': 'gemini-3.5-flash-lite',
                   'openrouter_api_key': '', 'openrouter_model': 'meta-llama/llama-3.3-70b-instruct',
                   'ollama_url': 'http://localhost:11434/v1', 'ollama_model': 'qwen3:8b',
                   'microphone_index': None, 'wake_word': 'Пятница', 'voice_profile': 'jarvis',
                   'speech_rate': 210, 'voice_responses': True}
        clean, errors = config.sanitize_settings_update(payload)
        self.assertEqual(errors, {})
        self.assertEqual(clean, payload)


class Beep(unittest.TestCase):
    def test_beep_survives_runtime_error(self):
        with windows_stubs() as stubs:
            from assistant import speech
            stubs['winsound'].Beep.side_effect = RuntimeError('Failed to beep')
            with patch.object(speech, 'load_settings', return_value={
                    'command_sound': True, 'startup_sound': True, 'error_sound': True, 'shutdown_sound': True}):
                speech.beep()
                speech.activation_sound()
                speech.error_sound()
                speech.shutdown_sound()
            self.assertEqual(stubs['winsound'].Beep.call_count, 1 + 2 + 1 + 2)

    def test_beep_respects_settings(self):
        with windows_stubs() as stubs:
            from assistant import speech
            with patch.object(speech, 'load_settings', return_value={'command_sound': False}):
                speech.beep()
            stubs['winsound'].Beep.assert_not_called()

    def test_standby_sound_plays_and_respects_settings(self):
        with windows_stubs() as stubs:
            from assistant import speech
            with patch.object(speech, 'load_settings', return_value={'standby_sound': True}):
                speech.standby_sound()
            self.assertEqual(stubs['winsound'].Beep.call_count, 3)
            stubs['winsound'].Beep.reset_mock()
            with patch.object(speech, 'load_settings', return_value={'standby_sound': False}):
                speech.standby_sound()
            stubs['winsound'].Beep.assert_not_called()

    def test_unrecognized_sound_plays_and_respects_settings(self):
        with windows_stubs() as stubs:
            from assistant import speech
            with patch.object(speech, 'load_settings', return_value={'unrecognized_sound': True}):
                speech.unrecognized_sound()
            self.assertEqual(stubs['winsound'].Beep.call_count, 3)
            stubs['winsound'].Beep.reset_mock()
            with patch.object(speech, 'load_settings', return_value={'unrecognized_sound': False}):
                speech.unrecognized_sound()
            stubs['winsound'].Beep.assert_not_called()

    def test_all_beeps_go_through_safe_wrapper(self):
        source = (ROOT / 'assistant' / 'speech.py').read_text(encoding='utf-8')
        self.assertEqual(source.count('winsound.Beep('), 1)


# ---------------------------------------------------------------------------
# 3. Клиенты OpenAI
# ---------------------------------------------------------------------------

class OpenAIClients(unittest.TestCase):
    def setUp(self):
        from assistant.ai_brain import UniversalAIBrain
        self.brain = UniversalAIBrain()
        self.factory = MagicMock()
        self.client = self.factory.return_value.__enter__.return_value
        self.enterContext(patch('openai.OpenAI', self.factory))

    def test_openrouter_uses_context_manager_timeout_and_retries(self):
        with patch.object(self.brain, '_process_openai_compatible', return_value='ok') as process:
            result = self.brain._process_with_openrouter('привет', {'openrouter_api_key': 'k'})
        self.assertEqual(result, 'ok')
        kwargs = self.factory.call_args.kwargs
        self.assertEqual((kwargs['timeout'], kwargs['max_retries']), (30, 1))
        self.assertEqual(process.call_args.args[0], self.client)
        self.factory.return_value.__exit__.assert_called_once()

    def test_openrouter_closes_client_on_error(self):
        with patch.object(self.brain, '_process_openai_compatible', side_effect=RuntimeError('x')):
            self.assertIsNone(self.brain._process_with_openrouter('привет', {'openrouter_api_key': 'k'}))
        self.factory.return_value.__exit__.assert_called_once()

    def test_ollama_uses_context_manager_timeout_and_retries(self):
        with patch.object(ollama_manager, 'ensure_running', return_value=True), \
                patch.object(ollama_manager, 'has_model', return_value=True), \
                patch.object(ollama_manager, 'local_http_client', return_value=None), \
                patch.object(self.brain, '_process_openai_compatible', return_value='ok') as process:
            result = self.brain._process_with_ollama('привет', {'ollama_model': 'qwen3:8b'})
        self.assertEqual(result, 'ok')
        kwargs = self.factory.call_args.kwargs
        # Без повторов: повтор после таймаута заставлял ждать ответа до шести минут.
        self.assertEqual((kwargs['timeout'], kwargs['max_retries']), (180, 0))
        self.assertEqual(process.call_args.args[0], self.client)
        self.factory.return_value.__exit__.assert_called_once()

    def test_ollama_closes_client_on_error(self):
        with patch.object(ollama_manager, 'ensure_running', return_value=True), \
                patch.object(ollama_manager, 'has_model', return_value=True), \
                patch.object(ollama_manager, 'local_http_client', return_value=None), \
                patch.object(self.brain, '_process_openai_compatible', side_effect=RuntimeError('x')):
            self.assertIsNone(self.brain._process_with_ollama('привет', {}))
        self.factory.return_value.__exit__.assert_called_once()


# ---------------------------------------------------------------------------
# 4. Атомарная запись JSON
# ---------------------------------------------------------------------------

class AtomicJson(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_writes_via_mkstemp_in_same_dir_and_os_replace(self):
        target = self.dir / 'data.json'
        real_mkstemp, real_replace = config.tempfile.mkstemp, os.replace
        seen = {}

        def mkstemp(*args, **kwargs):
            seen['dir'] = kwargs.get('dir')
            fd, name = real_mkstemp(*args, **kwargs)
            seen['tmp'] = name
            return fd, name

        def replace(src, dst):
            seen['replace'] = (src, dst)
            return real_replace(src, dst)

        with patch.object(config.tempfile, 'mkstemp', mkstemp), patch.object(config.os, 'replace', replace):
            config.atomic_write_json(target, {'a': 'я'})
        self.assertEqual(Path(seen['dir']), self.dir)
        self.assertEqual(seen['replace'], (seen['tmp'], target))
        self.assertEqual(json.loads(target.read_text(encoding='utf-8')), {'a': 'я'})
        self.assertEqual([p.name for p in self.dir.iterdir()], ['data.json'])

    def test_replace_retries_when_windows_reader_holds_file(self):
        target = self.dir / 'data.json'
        config.atomic_write_json(target, {'v': 1})
        attempts = {'n': 0}

        def flaky_replace(src, dst):
            attempts['n'] += 1
            if attempts['n'] <= 2:
                raise PermissionError(13, 'Permission denied')  # WinError 5 в Windows
            return real_replace(src, dst)

        real_replace = config.os.replace
        with patch.object(config.os, 'replace', flaky_replace):
            config.atomic_write_json(target, {'v': 2})
        self.assertEqual(attempts['n'], 3)
        self.assertEqual(json.loads(target.read_text(encoding='utf-8')), {'v': 2})
        self.assertEqual([p.name for p in self.dir.iterdir()], ['data.json'])

    def test_failed_write_keeps_old_file_and_removes_temp(self):
        target = self.dir / 'data.json'
        config.atomic_write_json(target, {'v': 1})
        with self.assertRaises(TypeError):
            config.atomic_write_json(target, {'v': object()})
        self.assertEqual(json.loads(target.read_text(encoding='utf-8')), {'v': 1})
        self.assertEqual([p.name for p in self.dir.iterdir()], ['data.json'])

    def test_lock_is_shared_and_reentrant(self):
        self.assertIsInstance(config.FILE_LOCK, type(threading.RLock()))
        with config.FILE_LOCK:
            config.atomic_write_json(self.dir / 'x.json', [])   # вложенный захват не зависает

    def test_memory_uses_the_same_lock_as_config(self):
        manager = self.make_memory()
        finished = threading.Event()

        def add():
            manager.add_message('user', 'x')
            finished.set()

        thread = threading.Thread(target=add)
        with config.FILE_LOCK:
            thread.start()
            self.assertFalse(finished.wait(0.3))      # запись памяти ждёт общий замок
        self.assertTrue(finished.wait(5))
        thread.join()

    def test_readers_never_see_partial_file(self):
        target = self.dir / 'data.json'
        config.atomic_write_json(target, {'n': 0})
        errors, stop = [], threading.Event()

        def writer(seed):
            for i in range(60):
                config.atomic_write_json(target, {'n': seed * 1000 + i, 'pad': 'я' * 2000})

        def reader():
            while not stop.is_set():
                try:
                    json.loads(target.read_text(encoding='utf-8'))
                except PermissionError:
                    # Windows: в момент подстановки os.replace файл нельзя открыть
                    # (WinError 5) — транзиентно, не «половинчатый» JSON. Читаем ещё раз.
                    # В проде читатели держат FILE_LOCK, здесь ретрай имитирует это.
                    continue
                except Exception as exc:    # noqa: BLE001
                    errors.append(exc)

        readers = [threading.Thread(target=reader) for _ in range(2)]
        writers = [threading.Thread(target=writer, args=(s,)) for s in range(3)]
        for thread in readers + writers:
            thread.start()
        for thread in writers:
            thread.join()
        stop.set()
        for thread in readers:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual([p.name for p in self.dir.iterdir()], ['data.json'])

    def test_settings_roundtrip_and_backup_of_broken_file(self):
        with patch.object(config, 'CONFIG_DIR', self.dir), \
                patch.object(config, 'SETTINGS_FILE', self.dir / 'settings.json'):
            settings = config.load_settings()
            settings['wake_word'] = 'Тест'
            config.save_settings(settings)
            self.assertEqual(config.load_settings()['wake_word'], 'Тест')
            (self.dir / 'settings.json').write_text('{broken', encoding='utf-8')
            self.assertEqual(config.load_settings(), config.DEFAULT_SETTINGS)
            self.assertEqual((self.dir / 'settings.json.bak').read_text(encoding='utf-8'), '{broken')
            self.assertTrue((self.dir / 'settings.json').exists())

    def test_tasks_are_written_atomically_and_broken_file_is_kept(self):
        with patch.object(config, 'CONFIG_DIR', self.dir), patch.object(config, 'TASKS_FILE', self.dir / 't.json'):
            config.save_tasks([{'text': 'молоко'}])
            self.assertEqual(config.load_tasks(), [{'text': 'молоко'}])
            (self.dir / 't.json').write_text('[{', encoding='utf-8')
            self.assertEqual(config.load_tasks(), [])
            self.assertEqual((self.dir / 't.json.bak').read_text(encoding='utf-8'), '[{')

    def make_memory(self):
        patches = [patch.object(memory, 'CONFIG_DIR', self.dir),
                   patch.object(memory, 'SHORT_TERM_FILE', self.dir / 'short.json'),
                   patch.object(memory, 'LONG_TERM_FILE', self.dir / 'long.json')]
        for item in patches:
            self.enterContext(item)
        return memory.MemoryManager()

    def test_memory_saves_atomically(self):
        manager = self.make_memory()
        with patch.object(memory, 'atomic_write_json', wraps=config.atomic_write_json) as write:
            manager.add_message('user', 'привет')
            manager.remember_fact('profile', 'имя', 'Аня')
        self.assertEqual(write.call_count, 2)
        self.assertEqual(manager.get_short_term_history()[0]['content'], 'привет')
        self.assertEqual(manager.get_long_term_data()['profile'], {'имя': 'Аня'})
        self.assertFalse([p for p in self.dir.iterdir() if p.suffix == '.tmp'])

    def test_memory_backs_up_broken_file(self):
        manager = self.make_memory()
        (self.dir / 'short.json').write_text('[{"role"', encoding='utf-8')
        self.assertEqual(manager.get_short_term_history(), [])
        self.assertEqual((self.dir / 'short.json.bak').read_text(encoding='utf-8'), '[{"role"')
        manager.add_message('user', 'новая реплика')
        self.assertEqual(len(manager.get_short_term_history()), 1)

    def test_memory_concurrent_add_message_loses_nothing(self):
        manager = self.make_memory()
        manager.max_short_term_turns = 1000

        def add(prefix):
            for i in range(15):
                manager.add_message('user', f'{prefix}-{i}')

        threads = [threading.Thread(target=add, args=(n,)) for n in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(manager.get_short_term_history()), 60)


# ---------------------------------------------------------------------------
# 5. Gemini
# ---------------------------------------------------------------------------

class GeminiErrors(unittest.TestCase):
    def setUp(self):
        from assistant import gemini_ai
        self.gemini_ai = gemini_ai
        self.brain = gemini_ai.GeminiBrain.__new__(gemini_ai.GeminiBrain)
        self.brain.client = MagicMock()
        self.brain.chat = MagicMock()
        self.chat = self.brain.chat
        self.init = self.enterContext(patch.object(gemini_ai.GeminiBrain, '_initialize'))

    @staticmethod
    def error(code=None, status=None):
        exc = RuntimeError('api error')
        exc.code, exc.status = code, status
        return exc

    def test_auth_errors_recreate_client(self):
        for code, status in ((401, None), (403, None), (None, 'PERMISSION_DENIED'), (None, 'UNAUTHENTICATED')):
            self.init.reset_mock()
            self.chat.send_message.side_effect = self.error(code, status)
            self.assertIsNone(self.brain.process('привет'))
            self.init.assert_called_once()

    def test_other_errors_keep_chat_history(self):
        for code, status in ((429, 'RESOURCE_EXHAUSTED'), (500, 'INTERNAL'), (503, None), (400, None), (404, None),
                             (None, None)):
            self.init.reset_mock()
            self.chat.send_message.side_effect = self.error(code, status)
            self.assertIsNone(self.brain.process('привет'))
            self.init.assert_not_called()
            self.assertIs(self.brain.chat, self.chat)

    def test_network_exceptions_keep_chat(self):
        self.chat.send_message.side_effect = ConnectionError('down')
        self.assertIsNone(self.brain.process('привет'))
        self.init.assert_not_called()

    def test_is_auth_error_helper(self):
        self.assertTrue(self.gemini_ai.is_auth_error(self.error(401)))
        self.assertFalse(self.gemini_ai.is_auth_error(self.error(500)))
        self.assertFalse(self.gemini_ai.is_auth_error(ValueError('x')))

    def test_success_saves_history(self):
        self.chat.send_message.return_value = MagicMock(text='Привет!')
        with patch.object(self.gemini_ai.memory_manager, 'add_message') as add:
            self.assertEqual(self.brain.process('здравствуй'), 'Привет!')
        self.assertEqual(add.call_count, 2)


# ---------------------------------------------------------------------------
# 7. Запуск приложений
# ---------------------------------------------------------------------------

class AppLauncher(unittest.TestCase):
    def test_find_system_command_rejects_paths(self):
        with patch.object(app_launcher.shutil, 'which', return_value='X') as which:
            for name in ('C:\\Windows\\System32\\calc.exe', '..\\evil', 'dir/evil.exe', 'c:calc', '/bin/sh',
                         '\\\\server\\share\\x.exe', '', '   ', None):
                self.assertIsNone(app_launcher.find_system_command(name), name)
            which.assert_not_called()
            self.assertEqual(app_launcher.find_system_command('notepad'), 'X')

    def test_find_system_command_adds_exe_suffix(self):
        with patch.object(app_launcher.shutil, 'which', side_effect=[None, 'C:\\Windows\\notepad.exe']) as which:
            self.assertEqual(app_launcher.find_system_command('notepad'), 'C:\\Windows\\notepad.exe')
        self.assertEqual(which.call_args_list, [call('notepad'), call('notepad.exe')])

    def launch(self, name, which=None, shortcuts=()):
        with patch.object(app_launcher, 'find_app_shortcuts', return_value=list(shortcuts)), \
                patch.object(app_launcher.shutil, 'which', return_value=which), \
                patch.object(app_launcher.subprocess, 'Popen') as popen, \
                patch.object(app_launcher.os, 'startfile', create=True) as startfile:
            result = app_launcher.launch_from_start_menu(name)
        return result, popen, startfile

    def test_known_alias_runs_system_command(self):
        result, popen, startfile = self.launch('блокнот', which='C:\\Windows\\notepad.exe')
        self.assertEqual(result[0], 'launched')
        popen.assert_called_once_with(['C:\\Windows\\notepad.exe'])
        startfile.assert_not_called()

    def test_unknown_name_is_not_run_as_system_command(self):
        for name in ('powershell', 'cmd /c calc', 'C:\\Windows\\System32\\cmd.exe', 'regedit', 'evil.exe'):
            result, popen, startfile = self.launch(name, which='C:\\anything.exe')
            self.assertEqual(result[0], 'not_found', name)
            popen.assert_not_called()
            startfile.assert_not_called()

    def test_unknown_name_launches_start_menu_shortcut(self):
        shortcut = Path('Programs/Blender.lnk')
        result, popen, startfile = self.launch('blender', shortcuts=[shortcut])
        self.assertEqual(result, ('launched', 'Blender', []))
        startfile.assert_called_once_with(str(shortcut))
        popen.assert_not_called()

    def test_ambiguous_shortcuts(self):
        result, popen, _ = self.launch('office', shortcuts=[Path('Word.lnk'), Path('Excel.lnk')])
        self.assertEqual(result[0], 'ambiguous')
        popen.assert_not_called()

    def test_shell_uri_only_for_known_aliases(self):
        result, _, startfile = self.launch('telegram')
        self.assertEqual(result[0], 'launched')
        self.assertTrue(startfile.call_args.args[0].startswith('shell:AppsFolder'))
        result, popen, startfile = self.launch('shell:AppsFolder\\Evil!App')
        self.assertEqual(result[0], 'not_found')
        startfile.assert_not_called()


# ---------------------------------------------------------------------------
# 8. Прочее
# ---------------------------------------------------------------------------

class Listener(unittest.TestCase):
    def setUp(self):
        stack = windows_stubs()
        stack.__enter__()
        self.addCleanup(stack.__exit__, None, None, None)
        from assistant import listener
        self.listener = listener
        listener.reset_microphone()
        listener.listen_abort_event.clear()

    def test_abort_while_idle_does_not_cancel_next_listen(self):
        listener = self.listener
        listener.abort_listening()
        self.assertFalse(listener.listen_abort_event.is_set())
        seen = {}

        def fake_listen(timeout=None, phrase_time_limit=None):
            seen['aborted'] = listener.listen_abort_event.is_set()
            return 'текст'

        with patch.object(listener, '_listen', fake_listen):
            self.assertEqual(listener.listen(), 'текст')
        self.assertFalse(seen['aborted'])

    def test_abort_during_listen_is_delivered_and_cleared(self):
        listener = self.listener
        seen = {}

        def fake_listen(timeout=None, phrase_time_limit=None):
            listener.abort_listening()
            seen['aborted'] = listener.listen_abort_event.is_set()
            return ''

        with patch.object(listener, '_listen', fake_listen):
            listener.listen()
        self.assertTrue(seen['aborted'])
        self.assertFalse(listener.listen_abort_event.is_set())
        listener.abort_listening()          # слушания уже нет
        self.assertFalse(listener.listen_abort_event.is_set())

    def test_listen_flag_is_released_on_exception(self):
        listener = self.listener
        with patch.object(listener, '_listen', side_effect=RuntimeError('x')):
            with self.assertRaises(RuntimeError):
                listener.listen()
        listener.abort_listening()
        self.assertFalse(listener.listen_abort_event.is_set())

    def test_microphone_is_cached(self):
        listener = self.listener
        with patch.object(listener.sr, 'Microphone') as microphone:
            first = listener.get_microphone(None)
            self.assertIs(listener.get_microphone(None), first)
            microphone.assert_called_once_with(device_index=None)
            listener.get_microphone(2)
            self.assertEqual(microphone.call_count, 2)
            listener.reset_microphone()
            listener.get_microphone(None)
            self.assertEqual(microphone.call_count, 3)

    def test_microphone_falls_back_to_default_device(self):
        listener = self.listener
        default = MagicMock()
        with patch.object(listener.sr, 'Microphone', side_effect=[OSError('no device'), default]) as microphone:
            self.assertIs(listener.get_microphone(5), default)
            self.assertIs(listener.get_microphone(5), default)
        self.assertEqual(microphone.call_count, 2)

    def test_no_dead_expressions_left(self):
        tree = ast.parse((ROOT / 'assistant' / 'listener.py').read_text(encoding='utf-8'))
        dead = [node for node in ast.walk(tree)
                if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name) and node.value.func.id == 'int']
        self.assertEqual(dead, [])


class OllamaManager(unittest.TestCase):
    def test_rotate_log(self):
        with TemporaryDirectory() as tmp:
            log = Path(tmp) / 'ollama-serve.log'
            log.write_bytes(b'x' * 100)
            ollama_manager._rotate_log(log, max_bytes=1000)
            self.assertTrue(log.exists())
            log.write_bytes(b'y' * 2000)
            ollama_manager._rotate_log(log, max_bytes=1000)
            self.assertFalse(log.exists())
            self.assertEqual((Path(tmp) / 'ollama-serve.log.old').read_bytes(), b'y' * 2000)
            ollama_manager._rotate_log(log, max_bytes=1000)      # файла нет — не падает
            ollama_manager._rotate_log(None)

    def test_ensure_running_rotates_log(self):
        with TemporaryDirectory() as tmp:
            log = Path(tmp) / 'ollama-serve.log'
            log.write_bytes(b'z' * (ollama_manager.LOG_MAX_BYTES + 1))
            with patch.object(ollama_manager, '_log_path', return_value=log), \
                    patch.object(ollama_manager, 'is_running', return_value=False), \
                    patch.object(ollama_manager, 'find_executable', return_value='ollama.exe'), \
                    patch.object(ollama_manager, '_spawn', side_effect=OSError('нет')):
                self.assertFalse(ollama_manager.ensure_running('http://localhost:11434/v1'))
            self.assertTrue((Path(tmp) / 'ollama-serve.log.old').exists())

    def test_import_does_not_change_process_environment(self):
        code = ("import os, sys\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "for k in ('NO_PROXY', 'no_proxy'): os.environ.pop(k, None)\n"
                "from assistant import ollama_manager\n"
                "print('NO_PROXY' in os.environ or 'no_proxy' in os.environ)")
        result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), 'False')

    def test_child_env_gets_no_proxy_without_touching_os_environ(self):
        with patch.dict(os.environ, {'NO_PROXY': 'corp.local', 'no_proxy': 'corp.local'}):
            env = ollama_manager._child_env('http://localhost:11434/v1')
            self.assertEqual(os.environ['NO_PROXY'], 'corp.local')
        self.assertIn('corp.local', env['NO_PROXY'])
        self.assertIn('127.0.0.1', env['NO_PROXY'])
        self.assertEqual(env['NO_PROXY'], env['no_proxy'])

    def test_local_http_client_ignores_system_proxy_only_for_local_hosts(self):
        client = ollama_manager.local_http_client('http://localhost:11434/v1')
        try:
            self.assertFalse(client._trust_env)
        finally:
            client.close()
        self.assertIsNone(ollama_manager.local_http_client('https://ollama.example.com/v1'))


class RepositoryHygiene(unittest.TestCase):
    def test_obsolete_spec_files_are_removed(self):
        for name in ('Jarvis.spec', 'JarvisDebug.spec', 'Friday.spec'):
            self.assertFalse((ROOT / name).exists(), name)
        self.assertTrue((ROOT / 'Windows.spec').exists())

    def test_requirements_are_pinned(self):
        lines = [line.strip() for line in (ROOT / 'requirements.txt').read_text(encoding='utf-8').splitlines()
                 if line.strip() and not line.startswith('#')]
        self.assertTrue(lines)
        for line in lines:
            self.assertRegex(line, r'^[A-Za-z0-9_.\-]+==\d[\w.]*(\s*;.*)?$', line)

    def test_installer_verifies_authenticode_before_running_downloads(self):
        script = (ROOT / 'Windows.iss').read_text(encoding='utf-8')
        self.assertIn('Get-AuthenticodeSignature', script)
        self.assertIn("''Valid''", script)
        for installer, publisher in (('MicrosoftEdgeWebview2Setup.exe', 'Microsoft Corporation'),
                                     ('OllamaSetup.exe', 'Ollama Inc.')):
            self.assertIn("IsSignedBy(ExpandConstant('{tmp}\\" + installer + "'), '" + publisher + "')", script)
            self.assertIn("VerifyDownloaded('" + installer + "', '" + publisher + "')", script)
        # Запуск скачанных файлов идёт только после проверки подписи.
        run_section = script[script.index('procedure CurStepChanged'):]
        self.assertLess(run_section.index('IsSignedBy'), run_section.index("Exec(ExpandConstant('{tmp}"))


if __name__ == '__main__':
    unittest.main()
