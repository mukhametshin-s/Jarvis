import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from assistant import ollama_manager as om


class OllamaManager(unittest.TestCase):
    def setUp(self):
        # Журнал `ollama serve` не должен попадать в настоящий профиль пользователя.
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = Path(tmp.name) / 'ollama-serve.log'
        self.enterContext(patch.object(om, '_log_path', return_value=self.log))

    def test_root_url(self):
        self.assertEqual(om._root_url('http://localhost:11434/v1'), 'http://localhost:11434')
        self.assertEqual(om._root_url('http://192.168.1.5:9999/v1/'), 'http://192.168.1.5:9999')

    def test_is_local(self):
        self.assertTrue(om.is_local('http://localhost:11434/v1'))
        self.assertTrue(om.is_local('http://127.0.0.1:11434/v1'))
        self.assertFalse(om.is_local('http://192.168.1.5:11434/v1'))

    def test_strip_thinking(self):
        self.assertEqual(om.strip_thinking('<think>\nхм\n</think>\n\nПривет!'), 'Привет!')
        self.assertEqual(om.strip_thinking('хм</think> Ответ'), 'Ответ')
        self.assertEqual(om.strip_thinking('Просто ответ'), 'Просто ответ')

    def test_is_qwen3(self):
        self.assertTrue(om.is_qwen3('qwen3:8b'))
        self.assertFalse(om.is_qwen3('qwen2.5:3b'))

    def test_has_model(self):
        with patch.object(om, 'installed_models', return_value=['qwen3:8b', 'llama3:latest']):
            self.assertTrue(om.has_model('u', 'qwen3:8b'))
            self.assertTrue(om.has_model('u', 'llama3'))
            self.assertFalse(om.has_model('u', 'qwen3:14b'))

    def test_already_running_does_not_spawn(self):
        with patch.object(om, 'is_running', return_value=True), patch('subprocess.Popen') as popen:
            self.assertTrue(om.ensure_running('http://localhost:11434/v1'))
        popen.assert_not_called()

    def test_remote_is_never_started(self):
        with patch.object(om, 'is_running', return_value=False), patch('subprocess.Popen') as popen:
            self.assertFalse(om.ensure_running('http://10.0.0.2:11434/v1'))
        popen.assert_not_called()

    def test_not_installed(self):
        with patch.object(om, 'is_running', return_value=False), \
                patch.object(om, 'find_executable', return_value=None), patch('subprocess.Popen') as popen:
            self.assertFalse(om.ensure_running('http://localhost:11434/v1'))
        popen.assert_not_called()

    def test_starts_server(self):
        states = iter([False, False, False, True])
        with patch.object(om, 'is_running', side_effect=lambda u: next(states)), \
                patch.object(om, 'find_executable', return_value='ollama.exe'), \
                patch.object(om, 'find_tray_executable', return_value=None), \
                patch('subprocess.Popen') as popen, patch('time.sleep'):
            self.assertTrue(om.ensure_running('http://localhost:11434/v1'))
        self.assertEqual(popen.call_args.args[0], ['ollama.exe', 'serve'])

    def test_probe_root_replaces_unconnectable_hosts(self):
        self.assertEqual(om._probe_root('http://localhost:11434/v1'), 'http://127.0.0.1:11434')
        self.assertEqual(om._probe_root('http://0.0.0.0:8080/v1'), 'http://127.0.0.1:8080')
        self.assertEqual(om._probe_root('http://[::1]:11434/v1'), 'http://127.0.0.1:11434')
        self.assertEqual(om._probe_root('http://10.0.0.2:11434/v1'), 'http://10.0.0.2:11434')

    def test_waits_for_tray_server_after_serve_exits(self):
        """`ollama serve` вышел (порт занят треем), но сервер поднялся чуть позже."""
        class Dead:
            def poll(self):
                return 1
        answers = iter([False, False, False] + [False] * 3 + [True])
        with patch.object(om, 'is_running', side_effect=lambda u: next(answers)), \
                patch.object(om, 'find_executable', return_value='ollama.exe'), \
                patch.object(om, 'find_tray_executable', return_value=None), \
                patch.object(om, '_spawn', return_value=Dead()) as spawn, patch('time.sleep'):
            self.assertTrue(om.ensure_running('http://localhost:11434/v1'))
        self.assertEqual(spawn.call_count, 1)

    def test_failure_reports_reason(self):
        class Dead:
            def poll(self):
                return 1
        with patch.object(om, 'is_running', return_value=False), \
                patch.object(om, 'find_executable', return_value='ollama.exe'), \
                patch.object(om, 'find_tray_executable', return_value=None), \
                patch.object(om, '_spawn', return_value=Dead()), \
                patch.object(om, '_wait_for_server', return_value='exited'), patch('time.sleep'):
            self.assertFalse(om.ensure_running('http://localhost:11434/v1'))
        self.assertIn('ollama.exe', om.last_error())

    def test_failure_keeps_reasons_of_all_attempts(self):
        """Причины ранних неудач не теряются, когда последняя попытка падает иначе."""
        class Dead:
            def poll(self):
                return 3
        spawn = [OSError('отказано в доступе'), Dead(), OSError('нет файла')]

        def fake_spawn(cmd, url, log, variant=0):
            item = spawn.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        with patch.object(om.sys, 'platform', 'win32'), \
                patch.object(om, 'is_running', return_value=False), \
                patch.object(om, 'find_executable', return_value='C:/Ollama/ollama.exe'), \
                patch.object(om, 'find_tray_executable', return_value='C:/Ollama/ollama app.exe'), \
                patch.object(om, '_spawn', side_effect=fake_spawn) as spawn_mock, \
                patch.object(om, '_wait_for_server', return_value='exited'), patch('time.sleep'):
            self.assertFalse(om.ensure_running('http://localhost:11434/v1'))
        self.assertEqual(spawn_mock.call_count, 3)
        error = om.last_error()
        self.assertIn('отказано в доступе', error)
        self.assertIn('завершился с кодом 3', error)
        self.assertIn('нет файла', error)

    def test_not_installed_sets_reason(self):
        with patch.object(om, 'is_running', return_value=False), \
                patch.object(om, 'find_executable', return_value=None):
            self.assertFalse(om.ensure_running('http://localhost:11434/v1'))
        self.assertIn('не найдена', om.last_error())


if __name__ == '__main__':
    unittest.main()
