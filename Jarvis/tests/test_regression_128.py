"""Регрессии 1.2.8: пункты из отчёта пользователя после проверки версии 1.2.7.

Каждый класс соответствует пункту (номер в docstring теста). Тесты не требуют Windows:
модули, доступные только в Windows, подменяются заглушками.
"""

import re
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
GUI_HTML = ROOT / 'gui' / 'index.html'
APP_PY = ROOT / 'app.py'

WINDOWS_ONLY = ('winsound', 'pyaudio', 'pythoncom', 'pyttsx3', 'webview', 'pystray', 'pystray._win32')
PROJECT_MODULES = ('assistant.speech', 'assistant.listener', 'app')


_MISSING = object()


@contextmanager
def windows_stubs():
    """Заглушки для Windows-модулей на время теста. Даже если реальные pywin32/pyaudio установлены
    (как в CI), используем заглушки. При выходе восстанавливаем ровно те записи sys.modules, что меняли,
    чтобы не создавать второй экземпляр commands/ai_brain для следующих тестов."""
    import assistant
    client = MagicMock()
    win32com = MagicMock()
    win32com.client = client
    stubs = {name: MagicMock() for name in WINDOWS_ONLY}
    stubs['win32com'] = win32com
    stubs['win32com.client'] = client
    names = list(stubs) + list(PROJECT_MODULES)
    saved = {name: sys.modules.get(name, _MISSING) for name in names}
    sys.modules.update(stubs)
    for name in PROJECT_MODULES:
        sys.modules.pop(name, None)
    try:
        yield sys.modules
    finally:
        for name, value in saved.items():
            if value is _MISSING:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = value
        for name in PROJECT_MODULES:
            attr = name.split('.')[-1]
            if name.startswith('assistant.') and hasattr(assistant, attr):
                delattr(assistant, attr)


def route(text, ai_reply='<AI>'):
    """Полный путь фразы: локальные команды, а если их нет — ИИ (подменён)."""
    from assistant import brain
    with patch('assistant.ai_brain.ai_brain.process', return_value=ai_reply) as ai, \
            patch('assistant.commands.speak_timer_finished'):
        answer = brain.route_command(text)
    return answer, ai


def route_no_ai(text):
    """То же, но ИИ вызывать нельзя: если вызвали — тест падает."""
    from assistant import brain
    with patch('assistant.ai_brain.ai_brain.process', side_effect=AssertionError('ИИ не должен вызываться')), \
            patch('assistant.commands.speak_timer_finished'):
        return brain.route_command(text)


def gui_text():
    return GUI_HTML.read_text(encoding='utf-8')


def app_text():
    return APP_PY.read_text(encoding='utf-8')


def sphere_modes():
    """Достаёт SPHERE_MODES из GUI: {состояние: spin}."""
    source = gui_text()
    block = re.search(r"const SPHERE_MODES = \{(.*?)\n\s*\};", source, re.S)
    assert block, 'SPHERE_MODES не найден'
    modes = {}
    for name, spin in re.findall(r"(\w+):\s*\{[^}]*?spin:\s*([0-9.]+)", block.group(1)):
        modes[name] = float(spin)
    return modes


# ---------------------------------------------------------------------------
# 1) Сфера ускоряется при слушании, мысли и речи
# ---------------------------------------------------------------------------
class SphereSpeedsUp(unittest.TestCase):
    def test_listening_thinking_speaking_are_faster_than_idle(self):
        modes = sphere_modes()
        idle = modes['idle']
        for state in ('listening', 'thinking', 'speaking'):
            self.assertGreaterEqual(modes[state], idle * 5, f'{state}: {modes[state]} vs idle {idle}')

    def test_thinking_is_clearly_faster_than_before(self):
        # В 1.2.7 «мысль» вращалась со скоростью 0.42; теперь заметно быстрее.
        self.assertGreaterEqual(sphere_modes()['thinking'], 0.9)


# ---------------------------------------------------------------------------
# 2) Звук или «возвращаюсь в режим ожидания» при окончании работы
# ---------------------------------------------------------------------------
class StandbySignal(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)

    def test_standby_sound_is_three_descending_tones(self):
        from assistant import speech
        with patch.object(speech, '_beep') as beep, \
                patch.object(speech, 'load_settings', return_value={'standby_sound': True}):
            speech.standby_sound()
        self.assertEqual([c.args[0] for c in beep.call_args_list], [1500, 1100, 750])

    def test_standby_sound_can_be_disabled(self):
        from assistant import speech
        with patch.object(speech, '_beep') as beep, \
                patch.object(speech, 'load_settings', return_value={'standby_sound': False}):
            speech.standby_sound()
        beep.assert_not_called()

    def test_voice_session_timeout_plays_standby_and_announces(self):
        import app
        source = app_text()
        # Тишина дольше таймаута: звук, возврат в ожидание и голосовое объявление.
        self.assertIn('standby_sound()\n            return_to_idle()\n            speak("Возвращаюсь в режим ожидания."', source)


# ---------------------------------------------------------------------------
# 3) Звук, когда не расслышала речь
# ---------------------------------------------------------------------------
class UnrecognizedSignal(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)

    def test_unrecognized_sound_is_distinct_low_pattern(self):
        from assistant import speech
        with patch.object(speech, '_beep') as beep, \
                patch.object(speech, 'load_settings', return_value={'unrecognized_sound': True}):
            speech.unrecognized_sound()
        freqs = [c.args[0] for c in beep.call_args_list]
        self.assertEqual(len(freqs), 3)
        self.assertNotEqual(freqs, [1500, 1100, 750])  # не путаем с сигналом ожидания

    def test_session_plays_unrecognized_sound_on_unclear_speech(self):
        import app
        lock = MagicMock()
        lock.locked.return_value = False
        with patch.object(app, 'is_running', True), \
                patch.object(app, 'command_lock', lock), \
                patch.object(app, 'pending_action', None), \
                patch.object(app, 'get_active_timeout', return_value=15), \
                patch.object(app, 'listen', side_effect=['', '']), \
                patch.object(app, 'last_listen_status', side_effect=['unrecognized', 'aborted']), \
                patch.object(app.time, 'monotonic', return_value=0), \
                patch.object(app, 'process_command'), \
                patch.object(app, 'activation_sound'), \
                patch.object(app, 'update_ui_state'), \
                patch.object(app, 'speak'), \
                patch.object(app, 'stop_speaking'), \
                patch.object(app, 'standby_sound'), \
                patch.object(app, 'return_to_idle'), \
                patch.object(app, 'unrecognized_sound') as unclear:
            app.stop_dialog.clear()
            self.addCleanup(app.stop_dialog.clear)
            app._voice_dialog('который час')
        unclear.assert_called_once_with()


# ---------------------------------------------------------------------------
# 4) Время до конца таймера — в углу, и обратный отсчёт идёт
# ---------------------------------------------------------------------------
class TimerCornerCountdown(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)
        from assistant import commands
        self.commands = commands
        self.addCleanup(commands.cancel_timer)

    def test_gui_has_corner_badge_polled_from_backend(self):
        source = gui_text()
        self.assertIn('id="timerBadge"', source)
        self.assertIn('get_timer_state', source)
        self.assertRegex(source, r"setInterval\(\s*pollTimer")

    def test_remaining_time_counts_down(self):
        from assistant import commands
        commands.start_timer(300, '')
        first = commands.get_timer_remaining()
        self.assertTrue(299 <= first <= 300)
        with patch('assistant.commands.time.monotonic', return_value=commands.timer_end_time - 280):
            self.assertEqual(commands.get_timer_remaining(), 280)

    def test_backend_state_for_gui(self):
        import app
        from assistant import commands
        commands.start_timer(120, 'чай')
        state = app.JarvisJsApi().get_timer_state()
        self.assertTrue(state['active'])
        self.assertTrue(119 <= state['remaining'] <= 120)
        self.assertEqual(state['label'], 'чай')


# ---------------------------------------------------------------------------
# 5) «удали таймер» реально отменяет, «сколько до конца таймера» не выдумывает
# ---------------------------------------------------------------------------
class TimerDeleteAndQuestion(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)
        from assistant import commands
        self.commands = commands
        commands.cancel_timer()
        self.addCleanup(commands.cancel_timer)

    def test_scenario_from_report_five_minutes_delete_then_question(self):
        self.assertEqual(route_no_ai('включи таймер на 5 минут'), 'Таймер поставлен на 5 минут.')
        self.assertEqual(route_no_ai('удали таймер'), 'Таймер отменён.')
        answer = route_no_ai('сколько до конца таймера')
        self.assertEqual(answer, 'Сейчас активного таймера нет.')
        self.assertNotIn('4 минуты', answer)
        self.assertIsNone(self.commands.get_timer_remaining())

    def test_question_while_active_is_local_and_correct(self):
        route_no_ai('включи таймер на 5 минут')
        self.assertEqual(route_no_ai('сколько до конца таймера'), 'До конца таймера осталось 5 минут.')
        self.assertEqual(route_no_ai('сколько времени до конца таймера'), 'До конца таймера осталось 5 минут.')

    def test_delete_variants_really_cancel(self):
        for phrase in ('удали таймер', 'удалить таймер', 'останови таймер', 'отмени таймер', 'сбрось таймер'):
            with self.subTest(phrase=phrase):
                self.commands.start_timer(300, '')
                self.assertEqual(route_no_ai(phrase), 'Таймер отменён.')
                self.assertIsNone(self.commands.get_timer_remaining())

    def test_question_is_not_taken_for_new_timer(self):
        self.assertIsNone(self.commands.extract_timer_seconds('сколько до конца таймера'))
        self.assertTrue(self.commands._is_timer_question('сколько до конца таймера'))
        self.assertFalse(self.commands._is_timer_question('поставь таймер на 5 минут'))
        self.assertFalse(self.commands._is_timer_question('сколько будет 2 плюс 2'))


# ---------------------------------------------------------------------------
# 6) Надписи «Stark AI HUD» нет в интерфейсе
# ---------------------------------------------------------------------------
class NoStarkCaption(unittest.TestCase):
    def test_no_stark_caption_in_gui_or_app(self):
        for text in (gui_text(), app_text()):
            self.assertNotIn('Stark AI HUD', text)
            self.assertNotIn('Stark HUD', text)


# ---------------------------------------------------------------------------
# 7) Скрытие — в трей, без быстрой панели
# ---------------------------------------------------------------------------
class HideWithoutQuickPanel(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)

    def test_hide_does_not_show_any_other_window(self):
        import app
        main_win = MagicMock()
        app.active_window = main_win
        app.window_visible = True
        app._set_window_visible(False)
        main_win.hide.assert_called_once_with()
        self.assertFalse(app.window_visible)

    def test_tray_menu_has_no_quick_panel_item(self):
        self.assertNotIn('Быстрая панель', app_text())
        self.assertNotIn('show_quick_panel', app_text())


# ---------------------------------------------------------------------------
# 8) 3D-дизайн сферы (объём: градиенты и тень)
# ---------------------------------------------------------------------------
class ThreeDDesign(unittest.TestCase):
    def test_sphere_uses_volumetric_shading(self):
        source = gui_text()
        self.assertIn('createRadialGradient', source)
        self.assertIn('shadow', source.lower())


# ---------------------------------------------------------------------------
# 9) Английские термины озвучиваются одним русским голосом
# ---------------------------------------------------------------------------
class EnglishVoice(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)
        from assistant import speech
        self.speech = speech

    def _speak_ssml(self):
        win32 = sys.modules['win32com.client']
        voice = MagicMock()
        mem = MagicMock()
        mem.GetData.return_value = b'\x00\x00'
        mem.Format.GetWaveFormatEx.return_value.SamplesPerSec = 22050
        mem.Format.GetWaveFormatEx.return_value.Channels = 1
        win32.Dispatch.side_effect = lambda name: {'SAPI.SpVoice': voice, 'SAPI.SpMemoryStream': mem}.get(name, MagicMock())
        with patch.object(self.speech, 'load_settings', return_value={'speech_rate': 210}):
            self.speech.VoiceManager()._synthesize_segment_pcm('Hello world', 'token', {'speech_rate': 210})
        return voice.Speak.call_args.args[0]

    def test_english_segment_never_switches_language_or_voice(self):
        ssml = self._speak_ssml()
        self.assertNotIn("langid='409'", ssml)
        self.assertIn("absmiddle='-4'", ssml)

    def test_russian_segment_keeps_baritone_pitch(self):
        ssml = self._speak_ssml()
        self.assertIn("absmiddle='-4'", ssml)
        self.assertNotIn('langid', ssml)

    def test_english_is_prepared_for_single_russian_voice(self):
        source = (ROOT / 'assistant' / 'speech.py').read_text(encoding='utf-8')
        self.assertIn('prepare_tts_text(text)', source)
        self.assertNotIn('english=True', source)
        self.assertNotIn('_find_english_voice_token_id', source)


# ---------------------------------------------------------------------------
# 10) Одно сообщение после остановки слушания
# ---------------------------------------------------------------------------
class SingleListenHint(unittest.TestCase):
    def test_only_one_hint_variant_remains(self):
        for text in (gui_text(), app_text()):
            self.assertNotIn('или нажмите на сферу', text)
            self.assertNotIn('Не слушаю', text)
        self.assertIn('Скажите «${currentWakeWord}».', gui_text())


# ---------------------------------------------------------------------------
# 11) «Сделай скриншот и открой его» — открывает только что сделанный
# ---------------------------------------------------------------------------
class OpenJustMadeScreenshot(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)
        from assistant import commands
        self.commands = commands
        self.addCleanup(setattr, commands, '_last_screenshot', None)

    def test_make_then_open_it_opens_that_file(self):
        path = Path('C:/Users/u/Pictures/Screenshots/Screenshot_2026-12-24_16-30-00.png')
        with patch.object(self.commands, 'make_screenshot', return_value=path), \
                patch.object(self.commands, 'open_image_file', return_value=True) as viewer:
            answer = route_no_ai('сделай скриншот и открой его')
        viewer.assert_called_once_with(path)
        self.assertIn('открыл', answer)

    def test_open_it_right_after_screenshot(self):
        with TemporaryDirectory() as d:
            path = Path(d) / 'Screenshot_1.png'
            path.write_bytes(b'png')
            with patch.object(self.commands, 'open_image_file', return_value=True) as viewer:
                self.commands._remember_screenshot(path)
                reply = route_no_ai('открой его')
        viewer.assert_called_with(path)
        self.assertIn('Открываю', reply)


# ---------------------------------------------------------------------------
# 12) Папки находятся (стандартные и через поиск)
# ---------------------------------------------------------------------------
class FolderSearch(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)

    def test_standard_folder_aliases_resolve(self):
        from assistant import commands
        for alias in ('документы', 'загрузки', 'рабочий стол', 'изображения', 'музыка', 'видео'):
            with self.subTest(alias=alias):
                index = [i for i, (aliases, _, _) in enumerate(commands._KNOWN_FOLDERS)
                         if commands._stem_words(alias) in [commands._stem_words(a) for a in aliases]]
                self.assertTrue(index, alias)

    def test_screenshots_folder_is_a_search_alias(self):
        from assistant import commands
        with TemporaryDirectory() as d, patch.object(commands, 'SCREENSHOT_DIR', Path(d)):
            self.assertEqual(commands.find_known_folder('скриншоты'), Path(d))


# ---------------------------------------------------------------------------
# 13) Контекст «открой его» после «найди файл»
# ---------------------------------------------------------------------------
class ContextAfterSearch(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)
        from assistant import commands
        self.commands = commands
        self.addCleanup(setattr, commands, '_last_found', None)

    def test_find_then_open_it(self):
        with TemporaryDirectory() as d:
            found = Path(d) / 'Пятница.docx'
            found.write_text('x', encoding='utf-8')
            with patch.object(self.commands, 'search_files', return_value=[found]):
                answer = self.commands.format_file_search_results('Пятница')
            self.assertIn('Нашёл', answer)
            with patch.object(self.commands, '_startfile', return_value=True) as start:
                reply = route_no_ai('открой его')
        start.assert_called_once_with(str(found.resolve()))
        self.assertNotIn('не могу', reply.lower())


# ---------------------------------------------------------------------------
# 14) Прочие баги, найденные при проверке
# ---------------------------------------------------------------------------
class OtherBugs(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)

    def test_underscore_inside_file_name_is_kept_for_speech(self):
        # Раньше «Screenshot_2026» читалось как «Screenshot2026»: подчёркивание стирала очистка markdown.
        from assistant import ai_brain
        self.assertEqual(ai_brain._clean_tts_text('Файл Screenshot_2026-12-24.png'),
                         'Файл Screenshot_2026-12-24.png')
        self.assertEqual(ai_brain._clean_tts_text('_курсив_ текст'), 'курсив текст')

    def test_division_by_zero_gets_honest_answer_not_ai(self):
        self.assertEqual(route_no_ai('сколько будет 5 делить на 0'), 'На ноль делить нельзя.')


# ---------------------------------------------------------------------------
# 15) Скриншоты — в общей папке скриншотов Windows
# ---------------------------------------------------------------------------
class WindowsScreenshotFolder(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)
        from assistant import commands
        self.commands = commands

    def test_not_a_private_folder(self):
        self.assertNotIn('Friday', str(self.commands.SCREENSHOT_DIR))
        self.assertNotIn('Friday', self.commands._SCREENSHOTS_FOLDER_ID)

    def test_uses_windows_known_folder_screenshots(self):
        # FOLDERID_Screenshots = {b7bede81-df94-4682-a7d8-57a52620b86f} (документация Microsoft).
        self.assertEqual(self.commands._SCREENSHOTS_FOLDER_ID, 'B7BEDE81-DF94-4682-A7D8-57A52620B86F')
        with patch.object(self.commands, '_shell_known_folder', return_value='D:/Pics/Screenshots') as shell:
            self.assertEqual(self.commands._resolve_screenshot_dir(), Path('D:/Pics/Screenshots'))
        shell.assert_called_once_with('B7BEDE81-DF94-4682-A7D8-57A52620B86F')

    def test_fallback_to_pictures_screenshots_or_russian_name(self):
        with TemporaryDirectory() as home, patch.object(self.commands, '_shell_known_folder', return_value=None), \
                patch.object(self.commands.Path, 'home', return_value=Path(home)):
            (Path(home) / 'Pictures' / 'Снимки экрана').mkdir(parents=True)
            self.assertEqual(self.commands._resolve_screenshot_dir().name, 'Снимки экрана')

    def test_screenshot_saved_there(self):
        def fake_save(target):
            Path(target).write_bytes(b'png')

        with TemporaryDirectory() as d, patch.object(self.commands, 'SCREENSHOT_DIR', Path(d)), \
                patch.object(self.commands, 'ImageGrab') as grab:
            grab.grab.return_value.save.side_effect = fake_save
            path = self.commands.make_screenshot()
        self.assertEqual(path.parent, Path(d))
        grab.grab.return_value.save.assert_called_once()


# ---------------------------------------------------------------------------
# 16) Калькулятор: выражения без «сколько будет», порядок операций, степени, корни
# ---------------------------------------------------------------------------
class Calculator(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)

    def test_report_example_15_times_15_minus_200_is_25_not_minus_125(self):
        self.assertEqual(route_no_ai('15*15-200'), '25')
        self.assertEqual(route_no_ai('сколько будет 15*15-200'), '25')
        self.assertEqual(route_no_ai('сколько будет 15 умножить на 15 минус 200'), '25')

    def test_precedence_and_brackets(self):
        self.assertEqual(route_no_ai('2+3*4'), '14')
        self.assertEqual(route_no_ai('(2+3)*4'), '20')
        self.assertEqual(route_no_ai('сколько будет (2 плюс 3) умножить на 4'), '20')

    def test_percent(self):
        self.assertEqual(route_no_ai('сколько будет 20 процентов от 500'), '100')
        self.assertEqual(route_no_ai('сколько 15 процентов от 2400'), '360')

    def test_powers_and_roots(self):
        self.assertEqual(route_no_ai('2^10'), '1024')
        self.assertEqual(route_no_ai('посчитай 2 в степени 10'), '1024')
        self.assertEqual(route_no_ai('посчитай 9 в квадрате плюс 1'), '82')
        self.assertEqual(route_no_ai('сколько будет корень из 144'), '12')
        self.assertEqual(route_no_ai('сколько будет квадратный корень из 81 плюс 1'), '10')

    def test_x_as_multiplication_and_decimals(self):
        self.assertEqual(route_no_ai('сколько будет 3 x 4'), '12')
        self.assertEqual(route_no_ai('сколько будет 0.1 плюс 0.2'), '0.3')

    def test_division_words(self):
        self.assertEqual(route_no_ai('сколько будет 100 разделить на 4'), '25')
        self.assertEqual(route_no_ai('сколько будет 100 делить на 4'), '25')

    def test_not_arithmetic_goes_to_ai(self):
        for phrase in ('15-16', '8-900-123-45-67', '12.05.2026', 'сколько будет стоить айфон 15-16'):
            with self.subTest(phrase=phrase):
                answer, ai = route(phrase)
                self.assertEqual(answer, '<AI>')
                ai.assert_called()


# ---------------------------------------------------------------------------
# 17) Быстрые ответы без ИИ
# ---------------------------------------------------------------------------
class FastLocalAnswers(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)
        from assistant import commands
        self.commands = commands
        self.addCleanup(commands.cancel_timer)

    def test_common_requests_never_reach_ai(self):
        self.commands.start_timer(60, '')
        for phrase in ('который час', 'сколько будет 2 плюс 2', 'сколько до конца таймера',
                       'удали таймер', '15*15-200', 'открой скриншот'):
            with self.subTest(phrase=phrase):
                self.assertIsNotNone(route_no_ai(phrase))


# ---------------------------------------------------------------------------
# 18) Скриншот открывается в программе просмотра, а не в браузере
# ---------------------------------------------------------------------------
class ScreenshotInImageViewer(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)
        from assistant import commands
        self.commands = commands

    def test_photos_app_used_when_installed(self):
        path = Path('C:/Users/u/Pictures/Screenshots/a.png')
        with patch.object(self.commands, '_photos_app_installed', return_value=True), \
                patch.object(self.commands.subprocess, 'Popen') as popen, \
                patch.object(self.commands, '_startfile', return_value=False) as start:
            self.assertTrue(self.commands.open_image_file(path))
        args = popen.call_args.args[0]
        self.assertEqual(args[0], 'explorer.exe')
        self.assertIn('Microsoft.Windows.Photos_8wekyb3d8bbwe!App', args[1])
        self.assertTrue(args[2].endswith('a.png'))
        self.assertTrue(start.called)

    def test_default_image_handler_used_first(self):
        path = Path('C:/x/a.png')
        with patch.object(self.commands, '_photos_app_installed', return_value=True), \
                patch.object(self.commands.subprocess, 'Popen') as popen, \
                patch.object(self.commands, '_startfile', return_value=True) as start:
            self.assertTrue(self.commands.open_image_file(path))
        self.assertTrue(start.call_args.args[0].endswith('a.png'))
        popen.assert_not_called()

    def test_classic_viewer_when_photos_missing(self):
        with patch.object(self.commands, '_photos_app_installed', return_value=False), \
                patch.object(self.commands, '_startfile', return_value=False), \
                patch.object(self.commands.subprocess, 'Popen') as popen:
            self.commands.open_image_file(Path('C:/x/a.png'))
        self.assertEqual(popen.call_args.args[0][0], 'rundll32.exe')
        self.assertIn('shimgvw.dll', popen.call_args.args[0][1])

    def test_last_screenshot_never_opens_in_browser(self):
        path = Path('C:/x/Screenshot_1.png')
        with patch.object(self.commands, 'find_last_screenshot', return_value=path), \
                patch.object(self.commands, 'open_image_file', return_value=True) as viewer, \
                patch.object(self.commands, 'webbrowser') as browser:
            status, _ = self.commands.open_last_screenshot()
        self.assertEqual(status, 'opened')
        viewer.assert_called_once_with(path)
        browser.open.assert_not_called()

    def test_images_found_by_search_open_in_viewer(self):
        path = Path('C:/x/photo.jpg')
        with patch.object(self.commands, 'get_last_found', return_value=path), \
                patch.object(self.commands, 'open_image_file', return_value=True) as viewer:
            self.commands.open_last_found_reply()
        viewer.assert_called_once_with(path)


# ---------------------------------------------------------------------------
# 19) Голос читает только имя файла, а не полный путь
# ---------------------------------------------------------------------------
class SpeakFileNameOnly(unittest.TestCase):
    def setUp(self):
        self.stack = windows_stubs()
        self.stack.__enter__()
        self.addCleanup(self.stack.__exit__, None, None, None)
        from assistant import ai_brain, tools
        self.ai_brain = ai_brain
        self.tools = tools

    def test_windows_path_is_shortened_to_file_name(self):
        spoken = self.ai_brain._clean_tts_text(
            r'Файл лежит в C:\Users\Вася\Pictures\Screenshots\Screenshot_2026-12-24_16-30-00.png')
        self.assertEqual(spoken, 'Файл лежит в Screenshot_2026-12-24_16-30-00.png')

    def test_screenshot_tool_result_has_no_full_path(self):
        path = Path('C:/Users/u/Pictures/Screenshots/Screenshot_2026-12-24_16-30-00.png')
        with patch.object(self.tools, 'internal_make_screenshot', return_value=path):
            result = self.tools.tool_take_screenshot()
        self.assertNotIn('C:', result)
        self.assertNotIn('Users', result)
        self.assertNotIn('Screenshot_2026', result)
        self.assertIn('Screenshots', result)

    def test_screenshot_reply_does_not_read_long_name(self):
        from assistant import commands
        path = Path('C:/Users/u/Pictures/Screenshots/Screenshot_2026-12-24_16-30-00.png')
        with patch.object(commands, 'make_screenshot', return_value=path):
            answer = commands.handle_command('сделай скриншот')
        self.assertNotIn('Screenshot_2026', answer)
        self.assertNotIn('Имя файла', answer)


class VersionConsistency(unittest.TestCase):
    """Версия одинакова во всех artifact и инструкциях по релизу."""

    def test_versions_match(self):
        import json
        import app_version
        version = app_version.__version__
        self.assertEqual(app_version.__version__, version)
        self.assertIn(f'#define AppVersion "{version}"', (ROOT / 'Windows.iss').read_text(encoding='utf-8'))
        package = json.loads((ROOT.parent / 'package.json').read_text(encoding='utf-8'))
        self.assertEqual(package['version'], version)
        lock = json.loads((ROOT.parent / 'package-lock.json').read_text(encoding='utf-8'))
        self.assertEqual(lock['version'], version)
        self.assertEqual(lock['packages']['']['version'], version)
        self.assertEqual(lock['name'], package['name'])
        self.assertIn(f'git tag v{version}', (ROOT.parent / 'WINDOWS.md').read_text(encoding='utf-8'))
        self.assertIn(f'**{version}**', (ROOT.parent / 'README.md').read_text(encoding='utf-8'))
        self.assertIn(f'**{version}**', (ROOT / 'README.md').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
