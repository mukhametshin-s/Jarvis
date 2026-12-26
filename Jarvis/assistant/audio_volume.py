"""Точный уровень громкости Windows.

Клавиши громкости (keybd_event) умеют только «нажать»: они не показывают текущий
уровень и не позволяют поставить его точно. Поэтому «поставь громкость 39%» и
«прибавь громкость на 20%» через них не работают.

Здесь прямые вызовы COM-интерфейса IAudioEndpointVolume: так можно прочитать
уровень, поставить его и изменить на заданное число процентов.

Порядок методов (индексы vtbl) взят из Windows SDK:
  um/mmdeviceapi.h    — IMMDeviceEnumerator, IMMDevice, IMMDeviceCollection;
  um/endpointvolume.h — IAudioEndpointVolume.
Первые три места в vtbl занимает IUnknown (QueryInterface, AddRef, Release).

Внешних зависимостей нет: только ctypes, поэтому модуль работает и в собранном EXE.
"""
import ctypes
import threading
import uuid

CLSCTX_ALL = 23
E_RENDER = 0
E_CONSOLE = 0
E_MULTIMEDIA = 1
E_COMMUNICATIONS = 2
DEVICE_STATE_ACTIVE = 0x1
S_OK = 0
S_FALSE = 1
RPC_E_CHANGED_MODE = -2147417850  # COM уже инициализирован в другом режиме
E_NOTFOUND = -2147024894          # 0x80070490 — устройство не найдено
CO_E_NOTINITIALIZED = -2147221008  # 0x800401F0 — COM не инициализирован

CLSID_MMDeviceEnumerator = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
IID_IMMDeviceEnumerator = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
IID_IAudioEndpointVolume = "{5CDF2C82-841E-4546-9722-0CF74078229A}"

# Индексы методов в vtbl (три первых занимает IUnknown).
V_ENUM_ENUM_ENDPOINTS = 3   # IMMDeviceEnumerator::EnumAudioEndpoints
V_ENUM_GET_DEFAULT = 4      # IMMDeviceEnumerator::GetDefaultAudioEndpoint
V_DEVICE_ACTIVATE = 3       # IMMDevice::Activate
V_COLLECTION_ITEM = 4       # IMMDeviceCollection::Item
V_VOLUME_SET_SCALAR = 7     # IAudioEndpointVolume::SetMasterVolumeLevelScalar
V_VOLUME_GET_SCALAR = 9     # IAudioEndpointVolume::GetMasterVolumeLevelScalar
V_VOLUME_SET_MUTE = 14      # IAudioEndpointVolume::SetMute
V_VOLUME_GET_MUTE = 15      # IAudioEndpointVolume::GetMute
V_VOLUME_STEP_UP = 17       # IAudioEndpointVolume::VolumeStepUp
V_VOLUME_STEP_DOWN = 18     # IAudioEndpointVolume::VolumeStepDown
V_RELEASE = 2                # IUnknown::Release

# COM-методы вызываются как __stdcall: на 64-битном Windows разницы нет,
# но на 32-битном cdecl сбил бы стек.
_PROTOTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)

_state = threading.local()


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(text):
    """GUID из строки вида {xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx}."""
    value = uuid.UUID(text)
    data4 = (ctypes.c_ubyte * 8).from_buffer_copy(value.bytes[8:])
    return _GUID(value.time_low, value.time_mid, value.time_hi_version, data4)


def _com_call(interface, index, argtypes, restype, *args):
    """Вызывает метод COM-интерфейса по индексу в vtbl."""
    vtbl = ctypes.cast(interface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    prototype = _PROTOTYPE(restype, ctypes.c_void_p, *argtypes)
    return prototype(vtbl[index])(interface, *args)


def _diagnostics():
    """Пошаговый журнал COM-вызовов: путь, где именно всё сломалось.

    Нужен для проверки на настоящей Windows: в CI нет экрана и нельзя
    посмотреть глазами, поэтому каждый шаг пишется с кодом HRESULT.
    """
    return list(getattr(_state, "steps", []))


def _step(name, code=None, detail=""):
    """Записывает шаг проверки в журнал диагностики."""
    steps = getattr(_state, "steps", None)
    if steps is None:
        steps = []
        _state.steps = steps
    entry = {"step": name}
    if code is not None:
        entry["hr"] = _hr_text(code)
        entry["ok"] = (int(code) & 0xFFFFFFFF) == 0
    if detail:
        entry["detail"] = detail
    steps.append(entry)
    return entry


def _release(interface):
    """Отпускает COM-объект (IUnknown::Release)."""
    if not interface:
        return
    try:
        _com_call(interface, V_RELEASE, [], ctypes.c_int32)
    except Exception:
        pass


def _last_error():
    """Причина последней неудачи (пусто, если всё в порядке)."""
    return getattr(_state, "error", "")


def _hr_text(code):
    """HRESULT как в Windows: беззнаковый hex-код (0x80004002, а не -0x7fffbffe)."""
    try:
        value = int(code) & 0xFFFFFFFF
    except (TypeError, ValueError):
        return "неизвестно"
    if value == 0:
        return "0x00000000"
    return f"0x{value:08X}"


def _log(message):
    """Пишет в журнал так, чтобы вывод не сломал саму операцию.

    Консоль Windows по умолчанию cp1252 и не печатает кириллицу: обычный
    print с русским текстом там падает с UnicodeEncodeError. Диагностика
    не должна ломать то, что она диагностирует.
    """
    try:
        print("Громкость:", message)
    except Exception:
        try:
            print("Volume:", message.encode("ascii", "replace").decode("ascii"))
        except Exception:
            pass


def _fail(reason):
    """Запоминает причину неудачи и возвращает её же."""
    _state.error = reason
    _log(reason)
    return reason


def _com_ready():
    """Готовит COM в текущем потоке. Возвращает True, если можно работать.

    COM инициализируется один раз на поток. Идентификаторы потоков в Python
    переиспользуются, поэтому состояние хранится в threading.local: новый поток
    с «тем же» номером получит свою инициализацию, а не чужую.
    """
    if getattr(_state, "com_ready", False):
        return True
    try:
        ole32 = ctypes.windll.ole32
    except AttributeError:
        _fail("это не Windows")
        return False
    try:
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        ole32.CoInitializeEx.restype = ctypes.c_int32
        # COINIT_APARTMENTTHREADED
        hr = ole32.CoInitializeEx(None, 0x2)
    except Exception as error:
        _fail(f"не удалось обратиться к COM: {error}")
        return False
    _step("CoInitializeEx", hr)
    if hr not in (S_OK, S_FALSE, RPC_E_CHANGED_MODE):
        # Не повод отказываться: COM могли инициализировать раньше (например,
        # pywin32). Пробуем работать и смотрим на HRESULT дальше.
        _log(f"COM инициализирован с кодом {_hr_text(hr)}, продолжаем")
    _state.com_ready = True
    return True


def _enumerate_render_devices():
    """Список активных устройств вывода (если уж совсем нестандартная система)."""
    enumerator = _device_enumerator()
    if not enumerator:
        return []
    devices = []
    try:
        collection = ctypes.c_void_p()
        hr = _com_call(
            enumerator, V_ENUM_ENUM_ENDPOINTS,
            [ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.c_int32, E_RENDER, DEVICE_STATE_ACTIVE, ctypes.byref(collection),
        )
        if hr != S_OK or not collection:
            return []
        for index in range(16):
            device = ctypes.c_void_p()
            hr = _com_call(
                collection, V_COLLECTION_ITEM,
                [ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)],
                ctypes.c_int32, index, ctypes.byref(device),
            )
            if hr != S_OK or not device:
                break
            devices.append(device)
        _release(collection)
    finally:
        _release(enumerator)
    return devices


def _device_enumerator():
    """IMMDeviceEnumerator. None — создать не удалось."""
    try:
        ole32 = ctypes.windll.ole32
        ole32.CoCreateInstance.argtypes = [
            ctypes.POINTER(_GUID), ctypes.c_void_p, ctypes.c_uint32,
            ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p),
        ]
        ole32.CoCreateInstance.restype = ctypes.c_int32

        clsid = _guid(CLSID_MMDeviceEnumerator)
        iid_enumerator = _guid(IID_IMMDeviceEnumerator)
        enumerator = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(
            ctypes.byref(clsid), None, CLSCTX_ALL,
            ctypes.byref(iid_enumerator), ctypes.byref(enumerator),
        )
        _step("CoCreateInstance(IMMDeviceEnumerator)", hr)
        if hr != S_OK or not enumerator:
            _fail(f"не удалось получить доступ к звуковым устройствам (код {_hr_text(hr)})")
            return None
        return enumerator
    except Exception as error:
        _fail(f"ошибка доступа к системному звуку: {error}")
        return None


def _default_device():
    """Устройство вывода по умолчанию. None — не нашлось."""
    enumerator = _device_enumerator()
    if not enumerator:
        return None
    device = ctypes.c_void_p()
    try:
        last = S_OK
        # Роли перебираются по очереди: на части систем Multimedia не назначен.
        for role in (E_MULTIMEDIA, E_CONSOLE, E_COMMUNICATIONS):
            hr = _com_call(
                enumerator, V_ENUM_GET_DEFAULT,
                [ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)],
                ctypes.c_int32, E_RENDER, role, ctypes.byref(device),
            )
            last = hr
            _step(f"GetDefaultAudioEndpoint(role={role})", hr)
            if hr == S_OK and device:
                return device
            device = ctypes.c_void_p()
        _fail(f"устройство вывода звука не найдено (код {_hr_text(last)})")
        return None
    finally:
        _release(enumerator)


def _activate_volume(device):
    """IAudioEndpointVolume устройства. None — Activate не удался."""
    volume = ctypes.c_void_p()
    iid_volume = _guid(IID_IAudioEndpointVolume)
    # Activate(iid, dwClsCtx, pActivationParams, ppInterface) — ровно
    # четыре параметра, как в Windows SDK (um/mmdeviceapi.h).
    # Лишний параметр означал бы, что в ppInterface попадал указатель
    # на IID, а выходной указатель не заполнялся вовсе: Windows отвечала
    # бы E_NOINTERFACE, и громкость не менялась бы.
    hr = _com_call(
        device, V_DEVICE_ACTIVATE,
        [ctypes.POINTER(_GUID), ctypes.c_uint32, ctypes.c_void_p,
         ctypes.POINTER(ctypes.c_void_p)],
        ctypes.c_int32, ctypes.byref(iid_volume), CLSCTX_ALL, None,
        ctypes.byref(volume),
    )
    _step("Activate(IAudioEndpointVolume)", hr)
    if hr != S_OK or not volume:
        return None, hr
    return volume, hr


def _endpoint_volume():
    """IAudioEndpointVolume системного устройства вывода. None — доступа нет."""
    if not _com_ready():
        return None
    device = _default_device()
    # Все устройства, которые мы держим, — их нужно отпустить в конце.
    owned = []
    if device:
        owned.append(device)
    if not device:
        # Причина с кодом ошибки уже записана; запоминаем её, чтобы
        # запасной путь не затёрл диагностику.
        reason = _last_error()
        # Запасной путь: берём активные устройства вывода.
        devices = _enumerate_render_devices()
        if not devices:
            if reason:
                _fail(f"{reason}; запасное устройство вывода тоже не найдено")
            else:
                _fail("на компьютере нет устройства вывода звука")
            return None
        device = devices[0]
        owned.extend(devices)
    try:
        volume, hr = _activate_volume(device)
        if volume:
            return volume
        # Устройство по умолчанию не отдало интерфейс громкости: пробуем
        # остальные активные устройства вывода, прежде чем сдаваться.
        first_error = hr
        for candidate in _enumerate_render_devices():
            if candidate.value == device.value:
                continue
            owned.append(candidate)
            volume, hr = _activate_volume(candidate)
            if volume:
                return volume
        _fail(f"не удалось получить доступ к громкости (код {_hr_text(first_error)})")
        return None
    except Exception as error:
        _fail(f"ошибка доступа к громкости: {error}")
        return None
    finally:
        for item in owned:
            _release(item)


def get_volume_scalar():
    """Текущий уровень как доля от 1.0 (0.39 — это 39%). None — не удалось."""
    _state.error = ""
    _state.steps = []
    volume = _endpoint_volume()
    if not volume:
        return None
    try:
        level = ctypes.c_float(0.0)
        hr = _com_call(volume, V_VOLUME_GET_SCALAR, [ctypes.POINTER(ctypes.c_float)],
                       ctypes.c_int32, ctypes.byref(level))
        _release(volume)
        _step("GetMasterVolumeLevelScalar", hr)
        if hr != S_OK:
            _fail(f"Windows не отдала текущую громкость (код {_hr_text(hr)})")
            return None
        return level.value
    except Exception as error:
        _fail(f"ошибка чтения громкости: {error}")
        return None


def get_volume_percent():
    """Текущий уровень громкости в процентах (0–100). None — определить не удалось."""
    scalar = get_volume_scalar()
    if scalar is None:
        return None
    return max(0, min(100, int(round(scalar * 100))))


def apply_volume(percent, unmute=True):
    """Ставит уровень громкости и снимает заглушение.

    Возвращает фактический уровень в процентах после изменения (None — не вышло).
    Всё делается с одним интерфейсом: так уровень и заглушка меняются согласованно.
    """
    _state.error = ""
    _state.steps = []
    volume = _endpoint_volume()
    if not volume:
        return None
    try:
        value = max(0.0, min(1.0, float(percent) / 100.0))
        hr = _com_call(volume, V_VOLUME_SET_SCALAR, [ctypes.c_float, ctypes.c_void_p],
                       ctypes.c_int32, ctypes.c_float(value), None)
        _step("SetMasterVolumeLevelScalar", hr, f"level={value}")
        if hr != S_OK:
            _release(volume)
            _fail(f"Windows не приняла новый уровень (код {_hr_text(hr)})")
            return None
        if unmute and value > 0:
            mute_hr = _com_call(volume, V_VOLUME_SET_MUTE,
                                [ctypes.c_int32, ctypes.c_void_p], ctypes.c_int32, 0, None)
            _step("SetMute(unmute)", mute_hr)
        level = ctypes.c_float(0.0)
        hr = _com_call(volume, V_VOLUME_GET_SCALAR, [ctypes.POINTER(ctypes.c_float)],
                       ctypes.c_int32, ctypes.byref(level))
        _release(volume)
        _step("GetMasterVolumeLevelScalar(readback)", hr)
        if hr != S_OK:
            _fail(f"не удалось проверить установленный уровень (код {_hr_text(hr)})")
            return None
        return max(0, min(100, int(round(level.value * 100))))
    except Exception as error:
        _fail(f"ошибка установки громкости: {error}")
        return None


def set_volume_percent(percent):
    """Ставит уровень громкости в процентах. True — уровень изменён."""
    return apply_volume(percent, unmute=False) is not None


def step_volume(up=True):
    """Один шаг громкости (как нажатие клавиши). True — уровень изменён."""
    _state.error = ""
    _state.steps = []
    volume = _endpoint_volume()
    if not volume:
        return False
    try:
        index = V_VOLUME_STEP_UP if up else V_VOLUME_STEP_DOWN
        hr = _com_call(volume, index, [ctypes.c_void_p], ctypes.c_int32, None)
        _release(volume)
        _step("VolumeStepUp" if up else "VolumeStepDown", hr)
        if hr != S_OK:
            _fail(f"Windows не изменила громкость (код {_hr_text(hr)})")
            return False
        return True
    except Exception as error:
        _fail(f"ошибка изменения громкости: {error}")
        return False


def get_muted():
    """Заглушён ли звук. None — определить не удалось."""
    _state.error = ""
    _state.steps = []
    volume = _endpoint_volume()
    if not volume:
        return None
    try:
        muted = ctypes.c_int32(0)
        hr = _com_call(volume, V_VOLUME_GET_MUTE, [ctypes.POINTER(ctypes.c_int32)],
                       ctypes.c_int32, ctypes.byref(muted))
        _release(volume)
        _step("GetMute", hr)
        if hr != S_OK:
            _fail(f"Windows не отдала состояние звука (код {_hr_text(hr)})")
            return None
        return bool(muted.value)
    except Exception as error:
        _fail(f"ошибка чтения состояния звука: {error}")
        return None


def set_muted(flag):
    """Заглушает (True) или включает (False) звук. True — состояние изменено."""
    _state.error = ""
    _state.steps = []
    volume = _endpoint_volume()
    if not volume:
        return False
    try:
        hr = _com_call(volume, V_VOLUME_SET_MUTE, [ctypes.c_int32, ctypes.c_void_p],
                       ctypes.c_int32, 1 if flag else 0, None)
        _release(volume)
        _step("SetMute", hr)
        if hr != S_OK:
            _fail(f"Windows не переключила звук (код {_hr_text(hr)})")
            return False
        return True
    except Exception as error:
        _fail(f"ошибка переключения звука: {error}")
        return False


def last_error():
    """Причина последней неудачи: пусто, если всё получилось."""
    return _last_error()


def diagnostics():
    """Пошаговый журнал последней операции: где именно всё сломалось."""
    return _diagnostics()


def available():
    """True — системный звук доступен и уровень можно прочитать."""
    return get_volume_percent() is not None
