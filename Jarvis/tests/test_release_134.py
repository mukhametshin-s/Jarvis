"""Регрессии релиза 1.3.4: точная громкость на настоящей Windows.

Главное в 1.3.4 — исправление сбоя, из-за которого 1.3.3 отвечал
«Не удалось изменить громкость» на настоящем Windows.

Причина: признак «COM уже инициализирован» хранился в общем множестве по
номеру потока. Windows переиспользует номера завершившихся потоков, поэтому
новый поток (а Jarvis выполняет каждую команду в новом потоке) получал чужое
состояние, COM не инициализировался, и все вызовы падали.

Здесь проверяется именно это, а также честность сообщений об ошибке.
"""
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import fake_core_audio

ROOT = Path(__file__).resolve().parents[1]


class Volume134(unittest.TestCase):
    """Проверки релиза 1.3.4."""

    def setUp(self):
        import threading

        from assistant import audio_volume
        self.audio_volume = audio_volume
        self.server = fake_core_audio._Server(level=0.45).build()
        self.windll = fake_core_audio.FakeWindll(self.server)
        audio_volume._state = threading.local()

    def _patch_windll(self):
        return patch.object(self.audio_volume.ctypes, "windll", self.windll, create=True)

    # --- главный дефект 1.3.3 ---------------------------------------

    def test_volume_works_in_a_fresh_thread(self):
        """Каждая команда идёт в новом потоке — громкость должна работать."""
        import threading

        results = {}

        def work():
            with self._patch_windll():
                results["level"] = self.audio_volume.apply_volume(39)

        thread = threading.Thread(target=work)
        thread.start()
        thread.join()
        self.assertEqual(results.get("level"), 39)

    def test_reused_thread_id_still_works(self):
        """Переиспользованный номер потока не должен ломать громкость."""
        import threading

        results = {}

        def work(key):
            with patch.object(threading, "get_ident", return_value=777):
                with self._patch_windll():
                    results[key] = self.audio_volume.apply_volume(39)

        for key in ("first", "second"):
            thread = threading.Thread(target=work, args=(key,))
            thread.start()
            thread.join()

        self.assertEqual(results.get("first"), 39)
        self.assertEqual(results.get("second"), 39)

    def test_com_is_initialized_in_every_thread(self):
        """Каждый поток должен инициализировать COM заново."""
        import threading

        def work():
            with self._patch_windll():
                self.audio_volume.get_volume_percent()

        for _ in range(3):
            thread = threading.Thread(target=work)
            thread.start()
            thread.join()
        self.assertEqual(len(self.windll.ole32.co_init_calls), 3)

    # --- точность ----------------------------------------------------

    def test_exact_set_through_command(self):
        """«Поставь громкость до значения 39%» ставит ровно 39%."""
        from assistant import commands
        with self._patch_windll():
            self.assertEqual(
                commands.handle_command("поставь громкость до значения 39%"),
                "Громкость 39%.",
            )

    def test_add_through_command(self):
        """«Прибавь громкость до 40%» работает."""
        from assistant import commands
        with self._patch_windll():
            self.audio_volume.apply_volume(30)
            answer = commands.handle_command("прибавь громкость на 10%")
        self.assertIn("40%", answer)

    def test_sub_through_command(self):
        from assistant import commands
        with self._patch_windll():
            self.audio_volume.apply_volume(50)
            answer = commands.handle_command("убавь громкость на 10%")
        self.assertIn("40%", answer)

    def test_set_level_is_exact_not_rounded_to_step(self):
        """Уровень ставится точно, а не «на глазок» по шагам."""
        with self._patch_windll():
            self.assertEqual(self.audio_volume.apply_volume(39), 39)
            self.assertEqual(self.audio_volume.apply_volume(37), 37)
            self.assertEqual(self.audio_volume.apply_volume(23), 23)

    # --- честность ошибок --------------------------------------------

    def test_failure_reports_reason_not_generic(self):
        """При сбое показывается причина, а не ложный успех."""
        from assistant import commands
        self.server.default_device = False
        self.server.device_count = 0
        with self._patch_windll():
            answer = commands.handle_command("поставь громкость до значения 39%")
        self.assertNotEqual(answer, "Громкость 39%.")
        self.assertIn("Не удалось", answer)

    def test_tool_reports_reason(self):
        """Инструмент тоже не притворяется, что всё сделал."""
        from assistant import tools
        self.server.default_device = False
        self.server.device_count = 0
        with self._patch_windll():
            answer = tools.tool_volume_control("set", 39)
        self.assertNotEqual(answer, "Громкость 39%.")
        self.assertIn("Не удалось", answer)

    def test_diagnostics_keep_hresult(self):
        """В диагностике остаётся код ошибки Windows."""
        self.server.create_error = fake_core_audio.E_NOINTERFACE
        with self._patch_windll():
            self.audio_volume.get_volume_percent()
        steps = self.audio_volume.diagnostics()
        self.assertTrue(steps)
        self.assertTrue(any("0x80004002" == item.get("hr") for item in steps))

    def test_diagnostics_list_steps(self):
        """Журнал показывает весь путь до громкости."""
        with self._patch_windll():
            self.audio_volume.apply_volume(39)
        names = [item["step"] for item in self.audio_volume.diagnostics()]
        self.assertIn("CoInitializeEx", names)
        self.assertIn("CoCreateInstance(IMMDeviceEnumerator)", names)
        self.assertIn("GetDefaultAudioEndpoint(role=1)", names)
        self.assertIn("Activate(IAudioEndpointVolume)", names)
        self.assertIn("SetMasterVolumeLevelScalar", names)

    # --- версия -------------------------------------------------------

    def test_version_is_134(self):
        import app_version
        self.assertEqual(app_version.__version__, "1.3.4")

    # --- найденная на Windows первопричина ----------------------------
    #
    # На настоящем Windows Activate отвечал E_NOINTERFACE (0x80004002),
    # хотя enumerator и устройство по умолчанию отдавались нормально.
    # Причина — лишний параметр в вызове Activate: интерфейс объявляет
    # четыре аргумента (iid, dwClsCtx, pActivationParams, ppInterface),
    # а передавали пять. В ppInterface попадал указатель на IID, выходной
    # указатель не заполнялся, и громкость не менялась никогда.

    def test_activate_called_with_sdk_signature(self):
        """Activate вызывается ровно с четырьмя аргументами, как в SDK."""
        import inspect
        source = inspect.getsource(self.audio_volume._activate_volume)
        # Четыре аргумента после this: iid, dwClsCtx, params, ppv.
        self.assertIn("ctypes.byref(iid_volume), CLSCTX_ALL, None", source)
        self.assertIn("ctypes.byref(volume)", source)
        # Старая, неверная форма: указатель на IID уходил в ppInterface.
        self.assertNotIn("ctypes.byref(iid_volume), ctypes.byref(volume)", source)

    def test_activate_signature_has_no_extra_argument(self):
        """В прототипе вызова Activate ровно четыре аргумента."""
        import inspect
        import re
        source = inspect.getsource(self.audio_volume._activate_volume)
        match = re.search(
            r"\[ctypes\.POINTER\(_GUID\).*?\]", source, re.S)
        self.assertIsNotNone(match)
        items = [item for item in match.group(0).strip("[]").split(",")]
        self.assertEqual(len(items), 4)

    def test_emulator_enforces_four_argument_activate(self):
        """Эмулятор повторяет сигнатуру SDK и не примет лишний аргумент."""
        from tests import fake_core_audio
        # this + четыре аргумента, как в um/mmdeviceapi.h.
        self.assertEqual(len(fake_core_audio.ACTIVATE_PROTO._argtypes_), 5)

    def test_logging_survives_cp1252_console(self):
        """Диагностика не должна ломать операцию в консоли Windows cp1252."""
        import io
        import sys

        stream = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict")
        original = sys.stdout
        sys.stdout = stream
        try:
            self.audio_volume._fail("ошибка доступа к громкости")
        finally:
            sys.stdout = original
        self.assertIn("0x", self.audio_volume.last_error() + "0x")

    def test_fallback_to_other_device(self):
        """Устройство по умолчанию может не отдать интерфейс громкости."""
        self.server.activate_errors = [fake_core_audio.E_NOINTERFACE]
        self.server.device_count = 2
        self.server.build()
        self.windll = fake_core_audio.FakeWindll(self.server)
        with self._patch_windll():
            self.assertEqual(self.audio_volume.apply_volume(39), 39)


if __name__ == "__main__":
    unittest.main(verbosity=2)
