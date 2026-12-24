import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from assistant import commands, file_ops


class LastFoundContext(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        for target, value in (
            ('SEARCH_ROOTS', [self.dir]),
            ('_last_found', None),
            ('_last_found_time', 0.0),
            ('_last_screenshot', None),
            ('_pending_delete', None),
        ):
            patcher = patch.object(commands, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(file_ops, 'wide_search_roots', lambda: [])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.file = self.dir / 'Пятница.txt'
        self.file.write_text('x')

    def test_open_it_after_file_search(self):
        answer = commands.handle_command('Найди файл Пятница')
        self.assertIn('Нашёл', answer)
        for phrase in ('открой его', 'Открой последний', 'открой найденный файл',
                       'открой этот файл', 'покажи его', 'а теперь открой его, пожалуйста'):
            with patch('assistant.commands._startfile', return_value=True) as start:
                self.assertIn('Открываю', commands.handle_command(phrase), phrase)
            start.assert_called_once_with(str(self.file.resolve()))

    def test_open_it_after_folder_search(self):
        folder = self.dir / 'Проекты'
        folder.mkdir()
        with patch('assistant.commands._startfile', return_value=True) as start:
            commands.handle_command('найди папку проекты на компьютере')
            start.reset_mock()
            self.assertIn('Открываю', commands.handle_command('открой его'))
        start.assert_called_once_with(str(folder.resolve()))

    def test_open_containing_folder(self):
        commands.handle_command('найди файл Пятница')
        with patch('assistant.commands._startfile', return_value=True) as start:
            commands.handle_command('открой папку с ним')
        start.assert_called_once_with(str(self.dir.resolve()))

    def test_latest_search_wins(self):
        other = self.dir / 'Отчёт.txt'
        other.write_text('x')
        commands.handle_command('найди файл Пятница')
        commands.handle_command('найди файл Отчёт')
        with patch('assistant.commands._startfile', return_value=True) as start:
            commands.handle_command('открой его')
        start.assert_called_once_with(str(other.resolve()))

    def test_without_context_falls_through(self):
        with patch('assistant.commands._startfile') as start:
            self.assertIsNone(commands.handle_command('открой его'))
        start.assert_not_called()

    def test_context_expires(self):
        commands.handle_command('найди файл Пятница')
        commands._last_found_time = time.time() - 10_000
        with patch('assistant.commands._startfile') as start:
            self.assertIn('ничего не находила', commands.handle_command('открой его'))
        start.assert_not_called()

    def test_delete_needs_confirmation(self):
        commands.handle_command('найди файл Пятница')
        with patch('assistant.commands._move_to_recycle_bin', return_value=True) as trash:
            self.assertIn('Удалить', commands.handle_command('удали его'))
            trash.assert_not_called()
            self.assertIn('Готово', commands.handle_command('да'))
        trash.assert_called_once_with(self.file)

    def test_delete_can_be_cancelled(self):
        commands.handle_command('найди файл Пятница')
        with patch('assistant.commands._move_to_recycle_bin') as trash:
            commands.handle_command('удали его')
            self.assertIn('не удаляю', commands.handle_command('нет'))
            commands.handle_command('да')
        trash.assert_not_called()

    def test_delete_without_context(self):
        with patch('assistant.commands._move_to_recycle_bin') as trash:
            self.assertIn('ничего не находила', commands.handle_command('удали его'))
        trash.assert_not_called()


if __name__ == '__main__':
    unittest.main()
