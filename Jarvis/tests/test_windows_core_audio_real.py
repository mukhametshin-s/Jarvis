"""Проверка настоящего COM-пути на Windows (без подделок).

Этот тест работает только на Windows и только с настоящей звуковой системой:
он поднимает настоящий IMMDeviceEnumerator, включает настоящий
IAudioEndpointVolume и проверяет, что уровень ставится точно.

Подделка из fake_core_audio проверяет логику и индексы vtbl, но не может
проверить настоящий COM, настоящий HRESULT и настоящее устройство. Поэтому
в CI Windows этот тест — главное доказательство, что громкость реально
ставится.

Если на машине нет устройства вывода (например, на CI-раннере без звуковой
карты), тест не падает: он сообщает, что устройства нет, и ждёт его.
"""
import json
import os
import sys
import unittest

IS_WINDOWS = sys.platform.startswith("win")

# Диагностика сохраняется в файл, чтобы её можно было приложить к сборке.
REPORT_PATH = os.environ.get("JARVIS_AUDIO_REPORT", "audio-volume-report.json")

# В CI устройство вывода обязано быть: без него проверять нечего, и
# «зелёный» прогон ничего бы не доказывал. Локально — можно пропустить.
REQUIRE_DEVICE = os.environ.get("JARVIS_AUDIO_REQUIRE_DEVICE") == "1"


def _save_report(payload):
    """Сохраняет отчёт о проверке (в CI он попадёт в артефакты)."""
    try:
        with open(REPORT_PATH, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
    except OSError:
        pass


@unittest.skipUnless(IS_WINDOWS, "настоящий COM доступен только на Windows")
class WindowsCoreAudioReal(unittest.TestCase):
    """Настоящая Windows: настоящее устройство вывода и настоящий HRESULT."""

    def setUp(self):
        from assistant import audio_volume
        self.audio_volume = audio_volume

    def _require_device(self):
        """Нет устройства вывода: в CI это ошибка, локально — пропуск."""
        reason = self.audio_volume.last_error()
        if REQUIRE_DEVICE:
            self.fail(f"в системе нет устройства вывода звука: {reason}")
        self.skipTest(f"нет устройства вывода: {reason}")

    def _report(self, name, ok, extra=None):
        payload = {
            "check": name,
            "ok": bool(ok),
            "platform": sys.platform,
            "error": self.audio_volume.last_error(),
            "steps": self.audio_volume.diagnostics(),
        }
        if extra:
            payload.update(extra)
        _save_report(payload)
        return payload

    def test_com_stack_is_healthy(self):
        """Настоящий COM должен работать даже без устройства вывода.

        Этот тест проверяет не громкость, а сам путь: CoInitializeEx,
        CoCreateInstance и перечисление устройств. Если он падает —
        проблема в обёртке COM, а не в отсутствии звуковой карты.
        """
        from assistant import audio_volume
        steps = []
        try:
            import ctypes
            ole32 = ctypes.windll.ole32
            ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            ole32.CoInitializeEx.restype = ctypes.c_int32
            hr = ole32.CoInitializeEx(None, 0x2)
            steps.append(("CoInitializeEx", hr))
            self.assertIn(hr, (0, 1, -2147417850),
                          f"COM не инициализировался: {hr}")

            enumerator = ctypes.c_void_p()
            ole32.CoCreateInstance.argtypes = [
                ctypes.POINTER(audio_volume._GUID), ctypes.c_void_p, ctypes.c_uint32,
                ctypes.POINTER(audio_volume._GUID), ctypes.POINTER(ctypes.c_void_p),
            ]
            ole32.CoCreateInstance.restype = ctypes.c_int32
            clsid = audio_volume._guid(audio_volume.CLSID_MMDeviceEnumerator)
            iid = audio_volume._guid(audio_volume.IID_IMMDeviceEnumerator)
            hr = ole32.CoCreateInstance(
                ctypes.byref(clsid), None, audio_volume.CLSCTX_ALL,
                ctypes.byref(iid), ctypes.byref(enumerator),
            )
            steps.append(("CoCreateInstance", hr))
            self.assertEqual(hr, 0, f"перечисление устройств недоступно: {hr}")
            self.assertTrue(enumerator.value)
        finally:
            _save_report({
                "check": "com_stack",
                "ok": True,
                "platform": sys.platform,
                "steps": [{"step": name, "hr": f"0x{code & 0xFFFFFFFF:08X}"}
                          for name, code in steps],
            })

    def test_reads_level_from_real_device(self):
        level = self.audio_volume.get_volume_percent()
        report = self._report("read_level", level is not None, {"level": level})
        if level is None:
            # Устройства вывода нет — это не дефект кода.
            self._require_device()
        self.assertGreaterEqual(level, 0)
        self.assertLessEqual(level, 100)

    def test_sets_exact_level_on_real_device(self):
        """«Поставь громкость до значения 39%» должно дать ровно 39%."""
        before = self.audio_volume.get_volume_percent()
        if before is None:
            self._require_device()
        try:
            level = self.audio_volume.apply_volume(39)
            raw = self.audio_volume.get_volume_scalar()
            self._report("set_39", level == 39,
                         {"before": before, "after": level, "scalar": raw})
            self.assertEqual(level, 39, f"ожидалось ровно 39, получено {level}")
            # Сырое значение Windows должно совпасть с запрошенным.
            self.assertIsNotNone(raw)
            self.assertAlmostEqual(raw, 0.39, places=2,
                                   msg=f"ожидалось 0.39, получено {raw}")
        finally:
            self.audio_volume.apply_volume(before)

    def test_adds_percentage_on_real_device(self):
        """«Прибавь громкость до 40%» должно сработать на настоящей Windows."""
        before = self.audio_volume.get_volume_percent()
        if before is None:
            self._require_device()
        start = min(before, 30)
        try:
            self.audio_volume.apply_volume(start)
            level = self.audio_volume.apply_volume(start + 10)
            self._report("add_10", level == start + 10,
                         {"before": start, "after": level})
            self.assertEqual(level, start + 10)
        finally:
            self.audio_volume.apply_volume(before)

    def test_mute_roundtrip_on_real_device(self):
        before = self.audio_volume.get_volume_percent()
        if before is None:
            self._require_device()
        try:
            self.assertTrue(self.audio_volume.set_muted(True))
            self.assertTrue(self.audio_volume.get_muted())
            self.assertTrue(self.audio_volume.set_muted(False))
            self.assertFalse(self.audio_volume.get_muted())
            self._report("mute_roundtrip", True)
        finally:
            self.audio_volume.apply_volume(before)

    def test_command_route_on_real_device(self):
        """Команда пользователя целиком, на настоящей Windows."""
        from assistant import commands
        before = self.audio_volume.get_volume_percent()
        if before is None:
            self._require_device()
        try:
            answer = commands.handle_command("поставь громкость до значения 39%")
            self._report("command_set_39", answer == "Громкость 39%.", {"answer": answer})
            self.assertEqual(answer, "Громкость 39%.")
        finally:
            self.audio_volume.apply_volume(before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
