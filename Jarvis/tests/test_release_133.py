"""Регрессии релиза 1.3.3.

Главное — честная работа с системной громкостью:
- «поставь громкость до значения 39%» ставит ровно 39%;
- «прибавь громкость на 20%» берёт текущий уровень и прибавляет 20 процентных пунктов;
- уменьшение на процент работает симметрично;
- границы 0% и 100% не выходят за пределы;
- ответ содержит фактический уровень, а при неудаче — честную ошибку;
- точные команды не эмулируются клавишами громкости;
- старые команды (громче, тише, выключить звук, включить звук) продолжают работать.
"""
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class VolumeParsing(unittest.TestCase):
    """Формулировки распознаются и различаются."""

    def setUp(self):
        from assistant import commands
        self.commands = commands

    def test_absolute_set(self):
        cases = {
            "поставь громкость до значения 39%": 39,
            "поставь громкость 39 процентов": 39,
            "установи громкость до 75 процентов": 75,
            "выставь громкость на 10%": 10,
            "громкость 50%": 50,
        }
        for phrase, expected in cases.items():
            self.assertEqual(self.commands.volume_command(phrase), ("set", expected), phrase)

    def test_relative_add_and_sub(self):
        cases = {
            "прибавь громкость на 20%": ("add", 20),
            "увеличь громкость на 20 процентов": ("add", 20),
            "добавь 20% к громкости": ("add", 20),
            "сделай громкость больше на 10%": ("add", 10),
            "убавь громкость на 20%": ("sub", 20),
            "уменьши громкость на 20 процентов": ("sub", 20),
            "вычти 20% из громкости": ("sub", 20),
            "сделай громкость меньше на 10%": ("sub", 10),
        }
        for phrase, expected in cases.items():
            self.assertEqual(self.commands.volume_command(phrase), expected, phrase)

    def test_plain_commands_still_recognised(self):
        cases = {
            "сделай громче": ("up", 0),
            "погромче": ("up", 0),
            "увеличь громкость на компьютере": ("up", 0),
            "громкость больше": ("up", 0),
            "сделай тише": ("down", 0),
            "уменьши звук": ("down", 0),
            "выключи звук": ("mute", 0),
            "включи звук": ("unmute", 0),
        }
        for phrase, expected in cases.items():
            self.assertEqual(self.commands.volume_command(phrase), expected, phrase)

    def test_unrelated_phrases_ignored(self):
        for phrase in ("найди файл на компьютере", "открой звук", "запусти браузер"):
            self.assertIsNone(self.commands.volume_command(phrase), phrase)

    def test_volume_action_keeps_old_contract(self):
        self.assertEqual(self.commands.volume_action("сделай громче"), "up")
        self.assertEqual(self.commands.volume_action("выключи звук"), "mute")
        self.assertIsNone(self.commands.volume_action("найди файл на компьютере"))


class VolumeBackend(unittest.TestCase):
    """Точный backend обращается к Core Audio, а не имитирует клавиши."""

    def setUp(self):
        from assistant import audio_volume
        self.audio_volume = audio_volume

    def test_com_indexes_match_sdk(self):
        # Порядок методов в vtbl: три первых места занимает IUnknown.
        self.assertEqual(self.audio_volume.V_VOLUME_SET_SCALAR, 7)
        self.assertEqual(self.audio_volume.V_VOLUME_GET_SCALAR, 9)
        self.assertEqual(self.audio_volume.V_VOLUME_SET_MUTE, 14)
        self.assertEqual(self.audio_volume.V_VOLUME_GET_MUTE, 15)
        self.assertEqual(self.audio_volume.V_ENUM_GET_DEFAULT, 4)
        self.assertEqual(self.audio_volume.V_DEVICE_ACTIVATE, 3)

    def test_guids_match_windows_sdk(self):
        self.assertEqual(self.audio_volume.CLSID_MMDeviceEnumerator.upper(),
                         "{BCDE0395-E52F-467C-8E3D-C4579291692E}")
        self.assertEqual(self.audio_volume.IID_IMMDeviceEnumerator.upper(),
                         "{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        self.assertEqual(self.audio_volume.IID_IAudioEndpointVolume.upper(),
                         "{5CDF2C82-841E-4546-9722-0CF74078229A}")

    def test_percent_conversion(self):
        import ctypes
        with patch.object(self.audio_volume, "_endpoint_volume", return_value=object()):
            with patch.object(self.audio_volume, "_com_call", return_value=0) as call:
                self.assertTrue(self.audio_volume.set_volume_percent(39))
        setter = [item for item in call.call_args_list if item[0][1] == 7]
        self.assertEqual(len(setter), 1)
        self.assertEqual(setter[0][0][2], [ctypes.c_float, ctypes.c_void_p])
        self.assertAlmostEqual(setter[0][0][4].value, 0.39, places=5)

    def test_percent_is_clamped(self):
        import ctypes
        with patch.object(self.audio_volume, "_endpoint_volume", return_value=object()):
            with patch.object(self.audio_volume, "_com_call", return_value=0) as call:
                self.audio_volume.set_volume_percent(500)
                self.audio_volume.set_volume_percent(-20)
        values = [item[0][4].value for item in call.call_args_list if item[0][1] == 7]
        self.assertAlmostEqual(values[0], 1.0, places=5)
        self.assertAlmostEqual(values[1], 0.0, places=5)

    def test_read_returns_percent(self):
        import ctypes
        with patch.object(self.audio_volume, "_endpoint_volume", return_value=object()):
            with patch.object(self.audio_volume, "_com_call", return_value=0) as call:
                def fake_call(interface, index, argtypes, restype, *args):
                    if index == 9:
                        args[0]._obj.value = 0.39
                    return 0
                call.side_effect = fake_call
                self.assertEqual(self.audio_volume.get_volume_percent(), 39)


class FakeComEndpoint(unittest.TestCase):
    """Настоящая таблица vtbl: видно, что индекс попадает в нужный слот."""

    def _build(self):
        """Создаёт COM-объект с настоящей vtbl из ctypes-функций."""
        import ctypes

        proto = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
        method_type = proto(ctypes.c_int32, ctypes.c_void_p)
        self.log = []

        def recorder(index):
            def method(interface):
                self.log.append(index)
                return 0
            return method

        # Настоящая таблица vtbl: массив указателей на функции.
        vtable = (method_type * 16)()
        for index in range(16):
            vtable[index] = method_type(recorder(index))

        class Endpoint(ctypes.Structure):
            _fields_ = [("lpvtbl", ctypes.POINTER(ctypes.c_void_p))]

        endpoint = Endpoint()
        endpoint.lpvtbl = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))
        self._keep = (vtable, endpoint)
        return ctypes.cast(ctypes.byref(endpoint), ctypes.c_void_p).value

    def test_call_reaches_exact_slot(self):
        import ctypes
        from assistant import audio_volume

        pointer = self._build()
        for index in (0, 3, 7, 9, 14, 15):
            audio_volume._com_call(pointer, index, [], ctypes.c_int32)
        self.assertEqual(self.log, [0, 3, 7, 9, 14, 15])

    def test_index_constants_point_to_declared_slots(self):
        from assistant import audio_volume

        # Порядок в IAudioEndpointVolume (после трёх методов IUnknown):
        # 7 — SetMasterVolumeLevelScalar, 9 — GetMasterVolumeLevelScalar,
        # 14 — SetMute, 15 — GetMute.
        self.assertEqual(audio_volume.V_VOLUME_SET_SCALAR, 7)
        self.assertEqual(audio_volume.V_VOLUME_GET_SCALAR, 9)
        self.assertEqual(audio_volume.V_VOLUME_SET_MUTE, 14)
        self.assertEqual(audio_volume.V_VOLUME_GET_MUTE, 15)


class VolumeBehaviour(unittest.TestCase):
    """Команды меняют уровень на самом деле и отвечают правдой."""

    def setUp(self):
        from assistant import commands
        self.commands = commands

    def _fake_volume(self, level):
        """Подмена Core Audio: уровень меняется по-настоящему, как в Windows."""
        from contextlib import contextmanager
        from assistant import audio_volume

        @contextmanager
        def fake():
            state = {"level": level, "written": None}

            def get_percent():
                return state["level"]

            def apply_volume(value, unmute=True):
                state["written"] = value
                state["level"] = value
                return value

            with patch.object(audio_volume, "get_volume_percent", side_effect=get_percent):
                with patch.object(audio_volume, "apply_volume", side_effect=apply_volume):
                    with patch.object(audio_volume, "set_muted", return_value=True):
                        yield state

        return fake()

    def test_set_uses_exact_value(self):
        with patch.object(self.commands, "volume_set", return_value=(True, 39)) as setter:
            reply = self.commands.handle_command("поставь громкость до значения 39%")
        self.assertTrue(setter.called)
        self.assertEqual(setter.call_args[0][0], 39)
        self.assertIn("39%", reply)

    def test_add_reads_current_level(self):
        with self._fake_volume(45) as state:
            done, level, moved = self.commands.volume_change(20)
        self.assertTrue(done)
        self.assertEqual(state["written"], 65)
        self.assertEqual(level, 65)
        self.assertEqual(moved, 20)

    def test_sub_reads_current_level(self):
        with self._fake_volume(45) as state:
            done, level, moved = self.commands.volume_change(-20)
        self.assertTrue(done)
        self.assertEqual(state["written"], 25)
        self.assertEqual(level, 25)
        self.assertEqual(moved, -20)

    def test_relative_is_clamped_to_bounds(self):
        with self._fake_volume(90) as state:
            self.commands.volume_change(20)
        self.assertEqual(state["written"], 100)

        with self._fake_volume(10) as state:
            self.commands.volume_change(-20)
        self.assertEqual(state["written"], 0)

    def test_reply_reports_actual_level(self):
        with self._fake_volume(45):
            reply = self.commands.handle_command("прибавь громкость на 20%")
        self.assertIn("65%", reply)

    def test_failure_is_honest(self):
        from assistant import audio_volume
        with patch.object(audio_volume, "get_volume_percent", return_value=None):
            reply = self.commands.handle_command("прибавь громкость на 20%")
        self.assertIn("Не удалось", reply)

    def test_set_failure_is_honest(self):
        from assistant import audio_volume
        # Мокается именно apply_volume: иначе на Windows- CI тест изменил бы громкость по-настоящему.
        with patch.object(audio_volume, "apply_volume", return_value=None):
            reply = self.commands.handle_command("поставь громкость до значения 39%")
        self.assertIn("Не удалось", reply)

    def test_exact_commands_do_not_press_keys(self):
        with patch.object(self.commands, "press_key") as key:
            with patch.object(self.commands, "volume_set", return_value=(True, 39)):
                self.commands.handle_command("поставь громкость до значения 39%")
            with patch.object(self.commands, "volume_change", return_value=(True, 60, 20)):
                self.commands.handle_command("прибавь громкость на 20%")
                self.commands.handle_command("убавь громкость на 20%")
        key.assert_not_called()

    def test_set_unmutes_sound(self):
        import ctypes
        from assistant import audio_volume

        def fake_call(interface, index, argtypes, restype, *args):
            if index == 9:
                args[0]._obj.value = 0.39
            return 0

        with patch.object(audio_volume, "_endpoint_volume", return_value=object()):
            with patch.object(audio_volume, "_com_call", side_effect=fake_call) as call:
                level = audio_volume.apply_volume(39)
        self.assertEqual(level, 39)
        mute_calls = [item for item in call.call_args_list if item[0][1] == 14]
        self.assertEqual(len(mute_calls), 1)
        self.assertEqual(mute_calls[0][0][4], 0)

    def test_reply_shows_real_change_when_clamped(self):
        # Уровень 95%, просят прибавить 20%: выше 100% не выйти.
        with self._fake_volume(95):
            reply = self.commands.handle_command("прибавь громкость на 20%")
        self.assertIn("100%", reply)
        self.assertIn("5%", reply)
        self.assertNotIn("на 20%", reply)

    def test_current_level_is_reported(self):
        from assistant import audio_volume
        with patch.object(audio_volume, "get_volume_percent", return_value=42):
            reply = self.commands.handle_command("какая сейчас громкость")
        self.assertIn("42%", reply)

    def test_step_up_uses_api_first(self):
        from assistant import audio_volume
        with patch.object(audio_volume, "step_volume", return_value=True) as step:
            with patch.object(self.commands, "press_key") as key:
                self.assertTrue(self.commands.volume_up())
        step.assert_called_once_with(True)
        key.assert_not_called()

    def test_step_up_falls_back_to_key(self):
        from assistant import audio_volume
        with patch.object(audio_volume, "step_volume", return_value=False):
            with patch.object(self.commands, "press_key", return_value=True) as key:
                self.assertTrue(self.commands.volume_up())
        key.assert_called_once()

    def test_mute_uses_api(self):
        from assistant import audio_volume
        with patch.object(audio_volume, "set_muted", return_value=True) as mute:
            with patch.object(self.commands, "press_key") as key:
                self.assertTrue(self.commands.volume_mute())
                self.assertTrue(self.commands.volume_unmute())
        self.assertEqual([call.args[0] for call in mute.call_args_list], [True, False])
        key.assert_not_called()

    def test_mute_falls_back_to_key(self):
        from assistant import audio_volume
        with patch.object(audio_volume, "set_muted", return_value=False):
            with patch.object(self.commands, "press_key", return_value=True) as key:
                self.assertTrue(self.commands.volume_mute())
        key.assert_called_once()


class VolumeTool(unittest.TestCase):
    """Инструмент для модели тоже умеет точные проценты."""

    def setUp(self):
        from assistant import tools
        self.tools = tools

    def test_tool_schema_has_percent(self):
        for schema in self.tools.OPENAI_TOOLS_SCHEMA:
            if schema["function"]["name"] == "tool_volume_control":
                properties = schema["function"]["parameters"]["properties"]
                self.assertIn("percent", properties)
                self.assertIn("set", properties["action"]["enum"])
                self.assertIn("add", properties["action"]["enum"])
                self.assertIn("sub", properties["action"]["enum"])
                return
        self.fail("Инструмент громкости не найден в схеме")

    def test_tool_sets_exact_value(self):
        with patch.object(self.tools, "volume_set", return_value=(True, 39)) as setter:
            result = self.tools.tool_volume_control("set", 39)
        self.assertEqual(setter.call_args[0][0], 39)
        self.assertIn("39%", result)

    def test_tool_adds_and_subs(self):
        with patch.object(self.tools, "volume_change", return_value=(True, 65, 20)) as change:
            result = self.tools.tool_volume_control("add", 20)
        self.assertEqual(change.call_args[0][0], 20)
        self.assertIn("65%", result)

        with patch.object(self.tools, "volume_change", return_value=(True, 25, -20)) as change:
            self.tools.tool_volume_control("sub", 20)
        self.assertEqual(change.call_args[0][0], -20)

    def test_tool_without_percent_reports_error(self):
        result = self.tools.tool_volume_control("set")
        self.assertIn("Не указан процент", result)

    def test_dispatcher_passes_percent(self):
        with patch.object(self.tools, "tool_volume_control", return_value="ok") as tool:
            self.tools.TOOL_DISPATCHER["tool_volume_control"](
                {"action": "set", "percent": 39}
            )
        self.assertEqual(tool.call_args[0][1], 39)


class PlannerVolume(unittest.TestCase):
    """Планировщик передаёт проценты в инструмент."""

    def test_volume_action_carries_percent(self):
        from assistant import planner
        action = planner.Action('volume', '39', mode='set')
        self.assertEqual(planner._volume_percent(action), 39)
        self.assertEqual(planner._volume_mode(action), 'set')

    def test_volume_percent_from_delta(self):
        from assistant import planner
        action = planner.Action('volume', '', delta=20, mode='add')
        self.assertEqual(planner._volume_percent(action), 20)

    def test_volume_percent_absent(self):
        from assistant import planner
        action = planner.Action('volume', '', mode='up')
        self.assertIsNone(planner._volume_percent(action))
        self.assertEqual(planner._volume_mode(action), 'up')

    def test_target_with_percent_means_exact_set(self):
        from assistant import planner
        action = planner.Action('volume', '39%')
        self.assertEqual(planner._volume_mode(action), 'set')
        self.assertEqual(planner._volume_percent(action), 39)

    def test_execute_passes_percent_to_tool(self):
        from assistant import planner, tools
        action = planner.Action('volume', '39', mode='set')
        with patch.object(tools, "tool_volume_control", return_value="Громкость 39%.") as tool:
            result = planner.execute([action])
        self.assertEqual(tool.call_args[0][0], 'set')
        self.assertEqual(tool.call_args[0][1], 39)
        self.assertIn("39%", result)


class Version(unittest.TestCase):
    """Версия релиза."""

    def test_version_is_at_least_133(self):
        import app_version
        self.assertEqual(app_version.__version__, "1.3.4")


if __name__ == "__main__":
    unittest.main()
