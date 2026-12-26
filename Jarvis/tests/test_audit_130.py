"""Регрессии аудита 1.2.10: wake reply timeout и служебный сигнал клика."""
import queue
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import config

try:
    from test_audit_fixes import windows_stubs
except ImportError:
    from tests.test_audit_fixes import windows_stubs

ROOT = Path(__file__).resolve().parent.parent


class WakeReplyConfigRegression(unittest.TestCase):
    def test_default_validation_and_payload(self):
        self.assertEqual(config.DEFAULT_SETTINGS['wake_reply_timeout'], 15)
        self.assertEqual(config.normalize_wake_reply_timeout(1), config.MIN_WAKE_REPLY_TIMEOUT)
        clean, errors = config.sanitize_settings_update({'wake_reply_timeout': '15.5'})
        self.assertEqual(errors, {})
        self.assertEqual(clean, {'wake_reply_timeout': 15.5})
        for value in (True, 0, 4, 301, float('nan')):
            with self.subTest(value=value):
                clean, errors = config.sanitize_settings_update({'wake_reply_timeout': value})
                self.assertEqual(clean, {})
                self.assertTrue(errors)

    def test_app_and_console_read_the_same_setting(self):
        with windows_stubs():
            import app
            import main
            for module in (app, main):
                with patch.object(module, 'load_settings', return_value={'wake_reply_timeout': 17}):
                    self.assertEqual(module.get_wake_reply_timeout(), 17)
                # Совместимость с частичными конфигами старых тестов/пользователей.
                with patch.object(module, 'load_settings', return_value={'active_timeout': 12}):
                    self.assertEqual(module.get_wake_reply_timeout(), 12)
        sys.modules.pop('main', None)


class WakeReplyFlowRegression(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)
        import app
        self.app = app
        app.is_running = True
        app.stop_dialog.clear()
        self.addCleanup(setattr, app, 'is_running', False)
        self.addCleanup(app.stop_dialog.clear)

    def test_early_timeout_does_not_end_initial_wake_wait(self):
        app = self.app
        clock = [0.0]
        calls = []
        spoken = []

        def fake_listen(timeout=None):
            calls.append(timeout)
            clock[0] += 1
            return ''

        def fake_speak(text, block=True):
            spoken.append(text)
            app.is_running = False

        with patch.object(app, 'get_wake_reply_timeout', return_value=15), \
                patch.object(app, 'get_active_timeout', return_value=10), \
                patch.object(app, 'listen', side_effect=fake_listen), \
                patch.object(app, 'last_listen_status', return_value='timeout'), \
                patch.object(app.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(app.time, 'sleep'), \
                patch.object(app, 'activation_sound'), patch.object(app, 'update_ui_state'), \
                patch.object(app, 'speak', side_effect=fake_speak), \
                patch.object(app, 'stop_speaking'), patch.object(app, 'standby_sound'), \
                patch.object(app, 'return_to_idle'):
            app._voice_dialog('')

        self.assertGreater(len(calls), 1)
        self.assertEqual(calls[0], 15)
        self.assertLess(calls[1], 15)
        self.assertEqual(spoken, ['Возвращаюсь в режим ожидания.'])

    def test_initial_unrecognized_speech_does_not_answer_before_deadline(self):
        app = self.app
        lock = MagicMock()
        lock.locked.return_value = False
        with patch.object(app, 'command_lock', lock), \
                patch.object(app, 'get_wake_reply_timeout', return_value=15), \
                patch.object(app, 'listen', side_effect=['', '']), \
                patch.object(app, 'last_listen_status', side_effect=['unrecognized', 'aborted']), \
                patch.object(app.time, 'monotonic', return_value=0), \
                patch.object(app.time, 'sleep'), \
                patch.object(app, 'activation_sound'), patch.object(app, 'update_ui_state'), \
                patch.object(app, 'speak'), patch.object(app, 'stop_speaking'), \
                patch.object(app, 'standby_sound'), patch.object(app, 'return_to_idle'), \
                patch.object(app, 'unrecognized_sound') as unclear:
            app.stop_dialog.clear()
            app._voice_dialog('')

        unclear.assert_not_called()

    def test_forced_wake_sentinel_is_not_processed_as_a_command(self):
        app = self.app
        old_queue = app.command_queue
        app.command_queue = queue.Queue()
        app.command_queue.put('__FORCE_WAKE__')
        self.addCleanup(setattr, app, 'command_queue', old_queue)
        app.pending_action = None
        calls = []

        def fake_listen(timeout=None):
            calls.append(timeout)
            if len(calls) == 1:
                return 'который час'
            app.is_running = False
            return ''

        def status():
            return 'ok' if len(calls) == 1 else 'aborted'

        with patch.object(app, 'get_wake_reply_timeout', return_value=15), \
                patch.object(app, 'get_active_timeout', return_value=15), \
                patch.object(app, 'wake_listening', return_value=True), \
                patch.object(app, 'listen', side_effect=fake_listen), \
                patch.object(app, 'last_listen_status', side_effect=status), \
                patch.object(app.time, 'sleep'), \
                patch.object(app, 'activation_sound'), patch.object(app, 'update_ui_state'), \
                patch.object(app, 'speak'), patch.object(app, 'stop_speaking'), \
                patch.object(app, 'standby_sound'), patch.object(app, 'unrecognized_sound'), \
                patch.object(app, 'process_command') as process:
            app._voice_session()

        process.assert_called_once_with('который час', is_voice=True)
        self.assertNotIn('__FORCE_WAKE__', [c.args[0] for c in process.call_args_list])

    def test_console_first_wait_uses_wake_reply_timeout(self):
        with windows_stubs():
            import main
            clock = [0.0]
            calls = []

            def fake_listen(timeout=None):
                calls.append(timeout)
                clock[0] += 20
                return ''

            with patch.object(main, 'get_wake_reply_timeout', return_value=15), \
                    patch.object(main, 'listen', side_effect=fake_listen), \
                    patch.object(main, 'last_listen_status', return_value='timeout'), \
                    patch.object(main.time, 'monotonic', side_effect=lambda: clock[0]), \
                    patch.object(main.time, 'sleep'):
                self.assertEqual(main.listen_for_command(wake_reply=True), '')
            self.assertEqual(calls, [15])
        sys.modules.pop('main', None)


class WakeReplyGuiRegression(unittest.TestCase):
    def test_setting_is_wired_through_gui_and_api_payload(self):
        html = (ROOT / 'gui' / 'index.html').read_text(encoding='utf-8')
        self.assertIn('id="cfgWakeReplyTimeout"', html)
        self.assertIn('wake_reply_timeout: parseFloat', html)
        app_source = (ROOT / 'app.py').read_text(encoding='utf-8')
        self.assertIn('"wake_reply_timeout"', app_source)


class TasksRaceRegression(unittest.TestCase):
    def test_stale_task_errors_cannot_overwrite_a_new_day(self):
        html = (ROOT / 'gui' / 'index.html').read_text(encoding='utf-8')
        self.assertIn('const isCurrent = () => request === tasksRequestSerial', html)
        self.assertIn(
            'if (request !== tasksRequestSerial || offset !== tasksOffset || day !== tasksDay) return;',
            html,
        )
        self.assertIn(
            'if (request === tasksRequestSerial && offset === tasksOffset && day === tasksDay) {',
            html,
        )
        inline = re.findall(r'<script>(.*?)</script>', html, re.S)
        self.assertTrue(inline)
        node = shutil.which('node')
        if node:
            with TemporaryDirectory() as tmp:
                script = Path(tmp) / 'jarvis-inline.js'
                script.write_text('\n'.join(inline), encoding='utf-8')
                result = subprocess.run([node, '--check', str(script)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)


class ReleaseWorkflowRegression(unittest.TestCase):
    def test_release_waits_for_web_and_windows_checks(self):
        workflow = (ROOT.parent / '.github' / 'workflows' / 'windows.yml').read_text(encoding='utf-8')
        self.assertIn('needs: [web, package, volume]', workflow)


class DialogCancellationRegression(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)
        import app
        self.app = app

    def test_stop_button_cancels_pending_confirmation_and_queued_wake(self):
        app = self.app
        commands = queue.Queue()
        commands.put('__FORCE_WAKE__')
        with patch.object(app, 'pending_action', 'shutdown'), \
                patch.object(app, 'command_queue', commands), \
                patch.object(app, 'stop_speaking'), patch.object(app, 'stop_listening'), \
                patch.object(app, 'return_to_idle'):
            app.JarvisJsApi().stop_speech()
            self.assertIsNone(app.pending_action)
            self.assertTrue(commands.empty())

    def test_second_sphere_click_cancels_pending_confirmation(self):
        app = self.app
        lock = MagicMock()
        lock.locked.return_value = False
        commands = queue.Queue()
        commands.put('__FORCE_WAKE__')
        with patch.object(app, 'pending_action', 'shutdown'), \
                patch.object(app, 'command_queue', commands), \
                patch.object(app, 'dialog_active', True), \
                patch.object(app, 'command_lock', lock), \
                patch.object(app, 'is_speaking', return_value=False), \
                patch.object(app, 'stop_listening'), patch.object(app, 'return_to_idle'):
            app.JarvisJsApi().on_sphere_clicked()
            self.assertIsNone(app.pending_action)
            self.assertTrue(commands.empty())


class FileCommandCaseRegression(unittest.TestCase):
    def test_uppercase_selection_verbs_keep_the_requested_action(self):
        from assistant import file_ops
        self.assertEqual(file_ops.parse_selection('УДАЛИ ПЕРВУЮ'), ('delete', 1, None))
        self.assertEqual(
            file_ops.parse_selection('ПЕРЕИМЕНУЙ ВТОРУЮ В ОТЧЁТ'),
            ('rename', 2, 'ОТЧЁТ'),
        )


if __name__ == '__main__':
    unittest.main()
