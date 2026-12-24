"""Регрессии аудита 1.2.7: None-безопасность, каналы голоса, остановка речи,
проверка типов в настройках, быстрая панель при скрытии окна."""
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import config
from assistant import brain, commands

WINDOWS_ONLY_MODULES = ('winsound', 'pyaudio', 'pythoncom', 'pyttsx3', 'win32com', 'win32com.client')


class ConfigRobustness(unittest.TestCase):
    def test_wake_command_accepts_none_and_empty(self):
        with patch.object(config, 'load_settings', return_value={'wake_word': 'Пятница'}):
            self.assertIsNone(config.wake_command(None))
            self.assertIsNone(config.wake_command(''))
            self.assertIsNone(config.wake_command('открой хром'))
            self.assertEqual(config.wake_command('Пятница'), '')
            self.assertEqual(config.wake_command('Пятница, открой хром'), 'открой хром')

    def test_load_settings_resets_bad_microphone_index(self):
        with TemporaryDirectory() as tmp:
            settings_file = Path(tmp) / 'settings.json'
            for bad in ('abc', 1.5, True, [1]):
                data = dict(config.DEFAULT_SETTINGS)
                data['microphone_index'] = bad
                settings_file.write_text(json.dumps(data), encoding='utf-8')
                with patch.object(config, 'CONFIG_DIR', Path(tmp)), \
                        patch.object(config, 'SETTINGS_FILE', settings_file):
                    self.assertIsNone(config.load_settings()['microphone_index'], bad)
            data = dict(config.DEFAULT_SETTINGS)
            data['microphone_index'] = 3
            settings_file.write_text(json.dumps(data), encoding='utf-8')
            with patch.object(config, 'CONFIG_DIR', Path(tmp)), \
                    patch.object(config, 'SETTINGS_FILE', settings_file):
                self.assertEqual(config.load_settings()['microphone_index'], 3)


class CommandsRobustness(unittest.TestCase):
    def test_normalize_text_accepts_none(self):
        self.assertEqual(commands.normalize_text(None), '')
        self.assertEqual(commands.normalize_text('  Привет Ёлка '), 'привет елка')

    def test_handle_command_accepts_none_and_empty(self):
        self.assertIsNone(commands.handle_command(None))
        self.assertIsNone(commands.handle_command(''))


class BrainRobustness(unittest.TestCase):
    def test_route_command_accepts_none(self):
        fake_ai = MagicMock()
        fake_ai.process.return_value = None
        with patch.object(brain, 'ai_brain', fake_ai), \
                patch.object(brain, 'load_settings', return_value={'ai_enabled': True}):
            self.assertIsNone(brain.route_command(None))
            self.assertIsNone(brain.route_command(''))


class SpeechChannels(unittest.TestCase):
    def setUp(self):
        stubs = {name: MagicMock() for name in WINDOWS_ONLY_MODULES}
        patcher = patch.dict(sys.modules, stubs)
        patcher.start()
        self.addCleanup(patcher.stop)
        sys.modules.pop('assistant.speech', None)
        self.addCleanup(sys.modules.pop, 'assistant.speech', None)
        from assistant import speech
        self.speech = speech

    def test_downmix_stereo_to_mono(self):
        import array
        stereo = array.array('h', [1000, -1000, 2000, 1000, 300, 301]).tobytes()
        mono = array.array('h')
        mono.frombytes(self.speech._downmix_to_mono(stereo, 2))
        self.assertEqual(list(mono), [0, 1500, 300])

    def test_downmix_leaves_mono_unchanged(self):
        pcm = b'\x01\x00\x02\x00'
        self.assertEqual(self.speech._downmix_to_mono(pcm, 1), pcm)

    def test_mixed_channel_chunks_are_kept_not_dropped(self):
        # Русский фрагмент — моно, английский голос вернул стерео: раньше стерео-фрагмент
        # молча выбрасывался, теперь он сводится к моно и остаётся в речи.
        import array
        calls = []

        def fake_segment(text, token_id, settings, english=False):
            calls.append(text.strip())
            if token_id == 'EN_TOKEN':
                return array.array('h', [2, 4] * 10).tobytes(), 22050, 2
            return array.array('h', [1] * 10).tobytes(), 22050, 1

        mgr = self.speech.VoiceManager()
        with patch.object(self.speech, '_find_english_voice_token_id', return_value='EN_TOKEN'), \
                patch.object(mgr, '_synthesize_segment_pcm', side_effect=fake_segment):
            pcm, rate, channels = mgr._synthesize_jarvis_pcm('Открой Chrome сейчас', {}, with_effect=False)
        self.assertEqual(channels, 1)
        samples = array.array('h')
        samples.frombytes(pcm)
        self.assertEqual(len(samples), 30)
        self.assertEqual(list(samples[:10]), [1] * 10)
        self.assertEqual(list(samples[10:20]), [3] * 10)  # (2+4)//2
        self.assertEqual(list(samples[20:]), [1] * 10)

    def test_speak_stops_current_speech_when_voice_responses_off(self):
        mgr = self.speech.VoiceManager()
        with patch.object(self.speech, 'load_settings', return_value={'voice_responses': False}), \
                patch.object(mgr, 'stop') as stop:
            mgr.speak('привет')
        stop.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
