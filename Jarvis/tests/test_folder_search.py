import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from assistant import commands, file_ops


class FolderSearch(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name in ('Проекты/Jarvis', 'Документы', 'Загрузки', 'Отчёты 2024', 'node_modules/Проекты'):
            (self.root / name).mkdir(parents=True)
        for target, value in (
            ('SEARCH_ROOTS', [self.root]),
            ('_top_level_candidates', lambda: iter(())),
        ):
            patcher = patch.object(commands, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # Не даём тесту зависеть от реальных файлов в домашней папке sandbox.
        patcher = patch.object(file_ops, 'wide_search_roots', lambda: [])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_search_files_finds_folders_too(self):
        found = commands.search_files('отчёты')
        self.assertEqual([p.name for p in found], ['Отчёты 2024'])
        self.assertTrue(found[0].is_dir())
        self.assertIn('папку', commands.format_file_search_results('отчёты'))

    def test_find_folders_matches_declension_and_skips_junk(self):
        found = commands.find_folders('проекты')
        self.assertEqual(found[0], self.root / 'Проекты')
        self.assertNotIn(self.root / 'node_modules' / 'Проекты', found)
        self.assertEqual(commands.find_folders('отчеты')[0].name, 'Отчёты 2024')

    def test_open_folder_command(self):
        with patch.object(commands, '_startfile', return_value=True) as start:
            answer = commands.handle_command('открой папку проекты')
        start.assert_called_once_with(str(self.root / 'Проекты'))
        self.assertEqual(answer, 'Открываю папку Проекты.')

    def test_open_folder_with_place_tail_and_missing(self):
        with patch.object(commands, '_startfile', return_value=True) as start:
            self.assertIn('Открываю', commands.handle_command('найди папку jarvis на компьютере'))
        start.assert_called_once_with(str(self.root / 'Проекты' / 'Jarvis'))
        with patch.object(commands, '_startfile', return_value=True) as start:
            self.assertIn('Не нашла', commands.handle_command('открой папку несуществующая'))
        start.assert_not_called()

    def test_open_folder_error(self):
        with patch.object(commands, '_startfile', return_value=False):
            self.assertIn('Не получилось', commands.handle_command('открой папку загрузки'))

    def test_bare_name_opens_folder_after_app_not_found(self):
        with patch.object(commands, 'launch_from_start_menu', return_value=('not_found', None, [])), \
                patch.object(commands, 'launch_app', return_value=False), \
                patch.object(commands, '_startfile', return_value=True) as start:
            answer = commands.handle_command('открой проекты')
        start.assert_called_once_with(str(self.root / 'Проекты'))
        self.assertIn('Открываю папку', answer)

    def test_standard_folders_resolve_by_name(self):
        std = self.root / 'Музыка'
        std.mkdir()
        with patch.object(commands, 'known_folder_paths', lambda i: [std] if i == 4 else []):
            self.assertEqual(commands.find_known_folder('музыку'), std)
            self.assertEqual(commands.find_known_folder('Music'), std)
            self.assertIsNone(commands.find_known_folder('документы'))

    def test_onedrive_is_included_in_search_roots(self):
        onedrive = self.root / 'OneDrive'
        onedrive.mkdir()
        with patch.object(commands, '_shell_known_folder', return_value=None), patch.object(commands, '_onedrive_paths', return_value=[onedrive]):
            self.assertEqual(commands.known_folder_paths(6), [onedrive])
        with patch.object(commands, 'known_folder_paths', side_effect=lambda i: [onedrive] if i == 6 else []):
            self.assertIn(onedrive, commands._default_search_roots())


if __name__ == '__main__':
    unittest.main()
