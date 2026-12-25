import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from assistant import commands, tools


class OpenScreenshot(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        for target, value in (
            ('SCREENSHOT_DIR', self.dir),
            ('_last_screenshot', None),
            ('_last_screenshot_time', 0.0),
            ('_last_found', None),
            ('_last_found_time', 0.0),
            # 1.2.8: скриншот открывается через open_image_file. Здесь фиксируем путь «просмотрщика
            # недоступен» — тогда открывается через _startfile, так же на любой ОС и в CI.
            ('_photos_app_installed', lambda: False),
        ):
            patcher = patch.object(commands, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        popen = patch.object(commands.subprocess, 'Popen', side_effect=OSError('нет просмотрщика'))
        popen.start()
        self.addCleanup(popen.stop)

    def _shot(self, name):
        path = self.dir / name
        path.write_bytes(b'png')
        return path

    def test_open_last_made_screenshot(self):
        first = self._shot('Screenshot_2026-01-01_10-00-00.png')
        second = self._shot('Screenshot_2026-01-01_11-00-00.png')
        commands._remember_screenshot(first)
        with patch('assistant.commands._startfile', return_value=True) as start:
            answer = commands.handle_command('открой скриншот')
        start.assert_called_once_with(str(first.resolve()))
        self.assertIn('Открываю', answer)
        self.assertNotIn(str(second), answer)

    def test_make_screenshot_remembers_path(self):
        def fake_save(target):
            Path(target).write_bytes(b'png')

        image = patch('assistant.commands.ImageGrab.grab')
        with image as grab:
            grab.return_value.save.side_effect = fake_save
            path = commands.make_screenshot()
        grab.return_value.save.assert_called_once_with(path)
        self.assertEqual(commands._last_screenshot, path)
        path.write_bytes(b'png')
        with patch('assistant.commands._startfile', return_value=True) as start:
            commands.handle_command('Открой последний скриншот, пожалуйста')
        start.assert_called_once_with(str(path.resolve()))

    def test_falls_back_to_newest_file_after_restart(self):
        self._shot('Screenshot_2026-01-01_10-00-00.png')
        newest = self._shot('Screenshot_2026-01-02_09-00-00.png')
        with patch('assistant.commands._startfile', return_value=True) as start:
            commands.handle_command('покажи скриншот')
        start.assert_called_once_with(str(newest.resolve()))

    def test_phrases(self):
        self._shot('Screenshot_2026-01-01_10-00-00.png')
        for phrase in ('открой скриншот', 'Открой последний скриншот', 'открой снимок экрана',
                       'покажи скриншот который ты только что сделала', 'открой скрин'):
            with patch('assistant.commands._startfile', return_value=True) as start:
                self.assertIn('Открываю', commands.handle_command(phrase), phrase)
                start.assert_called_once()

    def test_no_screenshots(self):
        with patch('assistant.commands._startfile') as start:
            answer = commands.handle_command('открой скриншот')
        start.assert_not_called()
        self.assertIn('Скриншотов пока нет', answer)

    def test_open_failure_is_reported(self):
        self._shot('Screenshot_2026-01-01_10-00-00.png')
        with patch('assistant.commands._startfile', return_value=False):
            self.assertIn('Не получилось', commands.handle_command('открой скриншот'))

    def test_open_it_only_right_after_screenshot(self):
        path = self._shot('Screenshot_2026-01-01_10-00-00.png')
        with patch('assistant.commands._startfile', return_value=True) as start:
            commands.handle_command('открой его')
            start.assert_not_called()
            commands._remember_screenshot(path)
            commands.handle_command('открой его')
            start.assert_called_once_with(str(path.resolve()))
            start.reset_mock()
            commands._last_found_time = time.time() - 10_000
            commands.handle_command('открой его')
            start.assert_not_called()

    def test_screenshot_and_open(self):
        path = self._shot('Screenshot_x.png')
        with patch('assistant.commands.make_screenshot', return_value=path), \
                patch('assistant.commands._startfile', return_value=True) as start:
            self.assertIn('открыл', commands.handle_command('сделай скриншот и открой его'))
        start.assert_called_once_with(str(path.resolve()))

    def test_folder(self):
        with patch('assistant.commands._startfile', return_value=True) as start:
            commands.handle_command('открой папку со скриншотами')
        start.assert_called_once_with(str(self.dir))

    def test_ai_tools(self):
        path = self._shot('Screenshot_2026-01-01_10-00-00.png')
        self.assertIn('tool_open_screenshot', tools.TOOL_DISPATCHER)
        with patch('assistant.commands._startfile', return_value=True) as start:
            self.assertIn('Открываю', tools.TOOL_DISPATCHER['tool_open_screenshot']({}))
            self.assertIn('Открываю', tools.tool_launch_app('скриншот'))
        self.assertEqual(start.call_count, 2)
        start.assert_called_with(str(path.resolve()))

    def test_screenshot_name_detection(self):
        self.assertTrue(commands.is_screenshot_name('скриншот'))
        self.assertTrue(commands.is_screenshot_name('последний скриншот'))
        self.assertFalse(commands.is_screenshot_name('блокнот'))


if __name__ == '__main__':
    unittest.main()
