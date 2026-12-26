"""Проверка боевого COM-кода на подделке Core Audio.

Эмулятор из fake_core_audio повторяет настоящие таблицы vtbl и сигнатуры
методов Windows. Тесты гоняют по нему ровно тот код, который работает на
Windows, — так ошибки в индексах vtbl, GUID и передаче аргументов видны сразу.
"""
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import fake_core_audio

ROOT = Path(__file__).resolve().parents[1]


def _hr_of(code):
    """HRESULT в виде Windows-кода: 0x80070490, а не -2147024894."""
    return f"0x{int(code) & 0xFFFFFFFF:08X}"


class CoreAudioEmulator(unittest.TestCase):
    """Весь путь: CoCreateInstance -> устройство -> Activate -> громкость."""

    def setUp(self):
        import threading

        from assistant import audio_volume
        self.audio_volume = audio_volume
        self.server = fake_core_audio._Server(level=0.45).build()
        self.windll = fake_core_audio.FakeWindll(self.server)
        # Каждый тест — как свежий запуск программы: COM инициализируется заново.
        audio_volume._state = threading.local()

    def _patch_windll(self):
        return patch.object(self.audio_volume.ctypes, "windll", self.windll, create=True)

    def test_reads_current_level(self):
        with self._patch_windll():
            level = self.audio_volume.get_volume_percent()
        self.assertEqual(level, 45)
        self.assertIn(("GetMasterVolumeLevelScalar",), self.server.log)

    def test_sets_exact_level(self):
        with self._patch_windll():
            level = self.audio_volume.apply_volume(39)
        self.assertEqual(level, 39)
        setter = [item for item in self.server.log if item[0] == "SetMasterVolumeLevelScalar"]
        self.assertEqual(len(setter), 1)
        self.assertAlmostEqual(setter[0][1], 0.39, places=5)

    def test_apply_unmutes_and_reads_back(self):
        self.server.muted = True
        with self._patch_windll():
            level = self.audio_volume.apply_volume(60)
        self.assertEqual(level, 60)
        self.assertIn(("SetMute", 0), self.server.log)

    def test_activates_volume_interface(self):
        with self._patch_windll():
            self.audio_volume.get_volume_percent()
        activate = [item for item in self.server.log if item[0] == "Activate"]
        self.assertEqual(len(activate), 1)
        self.assertEqual(activate[0][1], "{5cdf2c82-841e-4546-9722-0cf74078229a}")

    def test_activate_uses_sdk_signature(self):
        """Activate вызывается ровно с четырьмя параметрами, как в SDK.

        Лишний параметр отправлял в ppInterface указатель на IID, выходной
        указатель не заполнялся, и настоящий Windows отвечал E_NOINTERFACE.
        """
        import threading
        from assistant import audio_volume
        self.audio_volume._state = threading.local()
        with self._patch_windll():
            self.assertEqual(self.audio_volume.apply_volume(39), 39)

    def test_creates_device_enumerator(self):
        with self._patch_windll():
            self.audio_volume.get_volume_percent()
        self.assertEqual(len(self.windll.ole32.create_calls), 1)
        clsid, iid, context = self.windll.ole32.create_calls[0]
        self.assertEqual(clsid, "{bcde0395-e52f-467c-8e3d-c4579291692e}")
        self.assertEqual(iid, "{a95664d2-9614-4f35-a746-de8db63617e6}")
        self.assertEqual(context, 23)

    def test_uses_multimedia_role(self):
        with self._patch_windll():
            self.audio_volume.get_volume_percent()
        default = [item for item in self.server.log if item[0] == "GetDefaultAudioEndpoint"]
        self.assertEqual(len(default), 1)
        self.assertEqual(default[0][1], 0)   # eRender
        self.assertEqual(default[0][2], 1)   # eMultimedia

    def test_mute_and_unmute(self):
        with self._patch_windll():
            self.assertTrue(self.audio_volume.set_muted(True))
            self.assertTrue(self.audio_volume.get_muted())
            self.assertTrue(self.audio_volume.set_muted(False))
            self.assertFalse(self.audio_volume.get_muted())

    def test_step_volume(self):
        with self._patch_windll():
            self.assertTrue(self.audio_volume.step_volume(True))
            self.assertTrue(self.audio_volume.step_volume(False))
        self.assertIn(("VolumeStepUp",), self.server.log)
        self.assertIn(("VolumeStepDown",), self.server.log)

    def test_no_decoy_method_called(self):
        with self._patch_windll():
            self.audio_volume.get_volume_percent()
            self.audio_volume.apply_volume(39)
            self.audio_volume.set_muted(True)
            self.audio_volume.get_muted()
            self.audio_volume.step_volume(True)
        decoys = [item for item in self.server.log if item[0] == "DECOY"]
        self.assertEqual(decoys, [])

    def test_missing_device_falls_back_to_device_list(self):
        # Устройства по умолчанию нет, но устройство в системе есть —
        # берём первое активное.
        self.server.default_device = False
        with self._patch_windll():
            self.assertEqual(self.audio_volume.get_volume_percent(), 45)

    def test_no_device_at_all_gives_none(self):
        self.server.default_device = False
        self.server.device_count = 0
        with self._patch_windll():
            self.assertIsNone(self.audio_volume.get_volume_percent())
            self.assertIsNone(self.audio_volume.apply_volume(39))

    def test_error_reason_is_reported(self):
        self.server.default_device = False
        self.server.device_count = 0
        with self._patch_windll():
            self.audio_volume.get_volume_percent()
        self.assertTrue(self.audio_volume.last_error())
        self.assertIn("звука", self.audio_volume.last_error())
        # Код ошибки Windows не должен теряться при запасном пути.
        self.assertIn(_hr_of(fake_core_audio.E_NOTFOUND), self.audio_volume.last_error())

    def test_falls_back_to_console_role(self):
        # Устройство назначено только роли Console — Multimedia не назначен.
        self.server.default_roles = (0,)
        with self._patch_windll():
            self.assertEqual(self.audio_volume.get_volume_percent(), 45)
        roles = [item[2] for item in self.server.log if item[0] == "GetDefaultAudioEndpoint"]
        self.assertEqual(roles, [1, 0])

    def test_falls_back_to_device_list(self):
        # Устройство по умолчанию не назначено, но устройство в системе есть.
        self.server.default_device = False
        self.server.device_count = 1
        with self._patch_windll():
            self.assertEqual(self.audio_volume.get_volume_percent(), 45)
        self.assertIn("EnumAudioEndpoints", [item[0] for item in self.server.log])

    def test_no_devices_at_all(self):
        self.server.default_device = False
        self.server.device_count = 0
        with self._patch_windll():
            self.assertIsNone(self.audio_volume.get_volume_percent())
            self.assertIn("устройство вывода звука не найдено",
                          self.audio_volume.last_error())

    def test_activate_failure_is_reported(self):
        self.server.activate_error = fake_core_audio.E_NOINTERFACE
        with self._patch_windll():
            self.assertIsNone(self.audio_volume.apply_volume(39))
        self.assertIn("0x80004002", self.audio_volume.last_error())

    def test_enumerator_failure_is_reported(self):
        self.server.create_error = fake_core_audio.E_NOINTERFACE
        with self._patch_windll():
            self.assertIsNone(self.audio_volume.get_volume_percent())
        self.assertIn("0x80004002", self.audio_volume.last_error())

    def test_falls_back_to_another_device(self):
        """Если устройство по умолчанию не отдало интерфейс, берём другое."""
        self.server.activate_errors = [fake_core_audio.E_NOINTERFACE]
        self.server.device_count = 2
        self.server.build()
        self.windll = fake_core_audio.FakeWindll(self.server)
        with self._patch_windll():
            level = self.audio_volume.apply_volume(39)
        self.assertEqual(level, 39)

    def test_activate_signature_matches_sdk(self):
        """Activate должен вызываться с четырьмя параметрами, как в SDK.

        Пять параметров отправляли в ppInterface указатель на IID: выходной
        указатель не заполнялся, и настоящий Windows отвечал E_NOINTERFACE.
        """
        import inspect
        from assistant import audio_volume
        source = inspect.getsource(audio_volume._activate_volume)
        self.assertIn("ctypes.byref(volume)", source)
        # Ровно четыре аргумента после this: iid, dwClsCtx, params, ppv.
        self.assertNotIn("ctypes.byref(iid_volume), ctypes.byref(volume)", source)

    def test_new_thread_initializes_com_again(self):
        """Поток без своего COM-инициализирования должен получить своё.

        Windows переиспользует идентификаторы потоков: если хранить признак
        «COM уже готов» в глобальном множестве по номеру потока, новый поток
        с тем же номером решит, что COM готов, и все вызовы упадут.
        """
        import threading

        results = {}

        def work(key):
            with self._patch_windll():
                results[key] = self.audio_volume.get_volume_percent()

        first = threading.Thread(target=work, args=("first",))
        first.start()
        first.join()

        second = threading.Thread(target=work, args=("second",))
        second.start()
        second.join()

        self.assertEqual(results.get("first"), 45)
        self.assertEqual(results.get("second"), 45)
        # CoInitializeEx вызван в каждом потоке, а не только в первом.
        self.assertEqual(len(self.windll.ole32.co_init_calls), 2)

    def test_reused_thread_id_does_not_break_volume(self):
        """Регрессия 1.3.3: новый поток с переиспользованным номером.

        В 1.3.3 признак «COM готов» хранился в общем множестве по номеру
        потока. Windows переиспользует номера завершившихся потоков, поэтому
        новый поток получал чужое состояние, COM не инициализировался, и
        команда громкости отвечала «Не удалось изменить громкость».
        """
        import threading

        from assistant import commands

        results = {}

        def work(key):
            # Потоки видят один и тот же номер — как при переиспользовании.
            # Патч внутри потока: он не задевает механику threading.
            with patch.object(threading, "get_ident", return_value=4242):
                with self._patch_windll():
                    results[key] = commands.handle_command(
                        "поставь громкость до значения 39%")

        for key in ("first", "second"):
            thread = threading.Thread(target=work, args=(key,))
            thread.start()
            thread.join()

        self.assertEqual(results.get("first"), "Громкость 39%.")
        self.assertEqual(results.get("second"), "Громкость 39%.")
        # COM инициализирован в каждом потоке, несмотря на одинаковый номер.
        self.assertEqual(len(self.windll.ole32.co_init_calls), 2)

    def test_commands_work_through_emulator(self):
        from assistant import commands
        with self._patch_windll():
            self.assertEqual(commands.handle_command("поставь громкость до значения 39%"),
                             "Громкость 39%.")
            self.assertEqual(commands.handle_command("прибавь громкость на 20%"),
                             "Громкость увеличена на 20% — теперь 59%.")
            self.assertEqual(commands.handle_command("убавь громкость на 20%"),
                             "Громкость уменьшена на 20% — теперь 39%.")


if __name__ == "__main__":
    unittest.main()
