import sys
import unittest
from unittest.mock import MagicMock, patch

WINDOWS_ONLY_MODULES = ('winsound', 'pyaudio', 'pythoncom', 'pyttsx3', 'win32com', 'win32com.client')


class EnglishSpeech(unittest.TestCase):
    def setUp(self):
        stubs = {name: MagicMock() for name in WINDOWS_ONLY_MODULES}
        patcher = patch.dict(sys.modules, stubs)
        patcher.start()
        self.addCleanup(patcher.stop)
        sys.modules.pop('assistant.speech', None)
        self.addCleanup(sys.modules.pop, 'assistant.speech', None)
        from assistant import speech
        self.speech = speech

    def test_russian_text_is_single_russian_segment(self):
        self.assertEqual(self.speech.split_by_language('Привет, как дела? Сейчас 12:30.'),
                         [('ru', 'Привет, как дела? Сейчас 12:30.')])

    def test_english_text_is_single_english_segment(self):
        self.assertEqual(self.speech.split_by_language('Hello, how are you?'),
                         [('en', 'Hello, how are you?')])

    def test_mixed_text_is_split_by_language(self):
        segs = self.speech.split_by_language('Включаю песню Hello world для тебя')
        self.assertEqual([l for l, _ in segs], ['ru', 'en', 'ru'])
        self.assertEqual(''.join(t for _, t in segs), 'Включаю песню Hello world для тебя')
        self.assertEqual(segs[1][1].strip(), 'Hello world')

    def test_empty_and_punctuation_only(self):
        self.assertEqual(self.speech.split_by_language(''), [])
        self.assertFalse(self.speech._is_speakable(' ... '))

    def test_resample_changes_length(self):
        import array
        pcm = array.array('h', [0, 1000] * 100).tobytes()
        out = self.speech._resample_mono16(pcm, 16000, 22050)
        self.assertGreater(len(out), len(pcm))
        self.assertEqual(self.speech._resample_mono16(pcm, 22050, 22050), pcm)

    def test_mixed_text_uses_one_pavel_voice(self):
        speech = self.speech
        calls = []

        def fake_segment(text, token_id, settings):
            calls.append((text.strip(), token_id))
            return b'\x00\x00' * 10, 22050, 1

        mgr = speech.VoiceManager()
        with patch.object(mgr, '_synthesize_segment_pcm', side_effect=fake_segment):
            mgr._synthesize_jarvis_pcm('Открой Chrome сейчас', {}, with_effect=False)
        self.assertEqual(calls, [('Открой Хром сейчас', speech._ONECORE_PAVEL_TOKEN)])

    def test_english_text_is_transliterated_for_pavel(self):
        speech = self.speech
        mgr = speech.VoiceManager()
        with patch.object(mgr, '_synthesize_segment_pcm', return_value=(b'\x00\x00', 22050, 1)) as seg:
            mgr._synthesize_jarvis_pcm('Hello', {}, with_effect=False)
        self.assertEqual(seg.call_args.args[0], 'Хеллоу')
        self.assertEqual(seg.call_args.args[1], speech._ONECORE_PAVEL_TOKEN)

    def test_transliteration_preserves_russian_and_spells_acronyms(self):
        self.assertEqual(self.speech.prepare_tts_text('Открой API и CPU'), 'Открой ей-пи-ай и си-пи-ю')
        self.assertEqual(self.speech.prepare_tts_text('HELLO world'), 'Хеллоу Ворлд')
        self.assertEqual(self.speech.prepare_tts_text('Привет, Chrome!'), 'Привет, Хром!')


if __name__ == '__main__':
    unittest.main()
