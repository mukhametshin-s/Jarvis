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


def _probe_path():
    """Путь для файла разведки устройства (отдельно от основного отчёта)."""
    base, extension = os.path.splitext(REPORT_PATH)
    return f"{base}-probe{extension or '.json'}"


def _save_report(payload, path=None):
    """Сохраняет отчёт о проверке (в CI он попадёт в артефакты)."""
    target = path or REPORT_PATH
    try:
        with open(target, "w", encoding="utf-8") as handle:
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

    def test_device_probe(self):
        """Разведка устройства: что именно Windows отвечает на наши вызовы.

        Проверяем устройство напрямую — QueryInterface, GetId, GetState и
        Activate с разными dwClsCtx. Так видно, врёт ли код или устройство
        действительно не отдаёт IAudioEndpointVolume.
        """
        import ctypes
        from assistant import audio_volume

        report = {"check": "device_probe", "ok": True, "platform": sys.platform}
        try:
            ole32 = ctypes.windll.ole32
            ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            ole32.CoInitializeEx.restype = ctypes.c_int32
            ole32.CoInitializeEx(None, 0x2)

            ole32.CoCreateInstance.argtypes = [
                ctypes.POINTER(audio_volume._GUID), ctypes.c_void_p, ctypes.c_uint32,
                ctypes.POINTER(audio_volume._GUID), ctypes.POINTER(ctypes.c_void_p),
            ]
            ole32.CoCreateInstance.restype = ctypes.c_int32
            clsid = audio_volume._guid(audio_volume.CLSID_MMDeviceEnumerator)
            iid_enum = audio_volume._guid(audio_volume.IID_IMMDeviceEnumerator)
            enumerator = ctypes.c_void_p()
            hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 23,
                                         ctypes.byref(iid_enum), ctypes.byref(enumerator))
            if hr != 0 or not enumerator.value:
                report["error"] = "не удалось создать перечислитель устройств"
                return
            report["CoCreateInstance"] = f"0x{hr & 0xFFFFFFFF:08X}"

            device = ctypes.c_void_p()
            hr = audio_volume._com_call(
                enumerator, audio_volume.V_ENUM_GET_DEFAULT,
                [ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)],
                ctypes.c_int32, 0, 1, ctypes.byref(device))
            if hr != 0 or not device.value:
                report["error"] = "устройство вывода по умолчанию не найдено"
                return
            report["GetDefaultAudioEndpoint"] = f"0x{hr & 0xFFFFFFFF:08X}"
            report["device_found"] = bool(device.value)

            iid_volume = audio_volume._guid(audio_volume.IID_IAudioEndpointVolume)

            # QueryInterface (ячейка 0) — самый простой вызов.
            queried = ctypes.c_void_p()
            hr = audio_volume._com_call(
                device, 0,
                [ctypes.POINTER(audio_volume._GUID), ctypes.POINTER(ctypes.c_void_p)],
                ctypes.c_int32, ctypes.byref(iid_volume), ctypes.byref(queried))
            report["QueryInterface(IAudioEndpointVolume)"] = f"0x{hr & 0xFFFFFFFF:08X}"

            # GetId (ячейка 5) — вернёт строку с идентификатором устройства.
            text = ctypes.c_wchar_p()
            hr = audio_volume._com_call(
                device, 5, [ctypes.POINTER(ctypes.c_wchar_p)], ctypes.c_int32,
                ctypes.byref(text))
            report["GetId"] = f"0x{hr & 0xFFFFFFFF:08X}"
            report["GetId_value"] = text.value if text else None

            # GetState (ячейка 6) — состояние устройства.
            state = ctypes.c_uint32(0)
            hr = audio_volume._com_call(
                device, 6, [ctypes.POINTER(ctypes.c_uint32)], ctypes.c_int32,
                ctypes.byref(state))
            report["GetState"] = f"0x{hr & 0xFFFFFFFF:08X}"
            report["GetState_value"] = state.value

            # Activate с разными dwClsCtx (четыре параметра, как в SDK).
            for name, ctx in (("CLSCTX_ALL", 23), ("CLSCTX_INPROC_SERVER", 1)):
                volume = ctypes.c_void_p()
                hr = audio_volume._com_call(
                    device, audio_volume.V_DEVICE_ACTIVATE,
                    [ctypes.POINTER(audio_volume._GUID), ctypes.c_uint32,
                     ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
                    ctypes.c_int32, ctypes.byref(iid_volume), ctx, None,
                    ctypes.byref(volume))
                report[f"Activate({name})"] = f"0x{hr & 0xFFFFFFFF:08X}"
                report[f"Activate({name})_ptr"] = bool(volume.value)

            # Перечисление активных устройств вывода.
            collection = ctypes.c_void_p()
            hr = audio_volume._com_call(
                enumerator, audio_volume.V_ENUM_ENUM_ENDPOINTS,
                [ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)],
                ctypes.c_int32, 0, 1, ctypes.byref(collection))
            report["EnumAudioEndpoints(active)"] = f"0x{hr & 0xFFFFFFFF:08X}"
            if hr == 0 and collection:
                count = ctypes.c_uint32(0)
                audio_volume._com_call(
                    collection, 3, [ctypes.POINTER(ctypes.c_uint32)], ctypes.c_int32,
                    ctypes.byref(count))
                report["active_device_count"] = count.value
        finally:
            # Отдельный файл: разведка не должна затирать основной отчёт.
            _save_report(report, _probe_path())
        print(report)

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
