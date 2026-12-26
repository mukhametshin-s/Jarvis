"""Точный уровень громкости Windows.

Клавиши громкости (keybd_event) умеют только «нажать»: они не показывают текущий
уровень и не позволяют поставить его точно. Поэтому «поставь громкость 39%» и
«прибавь громкость на 20%» через них не работают.

Здесь прямые вызовы COM-интерфейса IAudioEndpointVolume: так можно прочитать
уровень, поставить его и изменить на заданное число процентов.

Порядок методов (индексы vtbl) взят из Windows SDK:
  um/mmdeviceapi.h   — IMMDeviceEnumerator, IMMDevice;
  um/endpointvolume.h — IAudioEndpointVolume.
Первые три места в vtbl занимает IUnknown (QueryInterface, AddRef, Release).

Внешних зависимостей нет: только ctypes, поэтому модуль работает и в собранном EXE.
"""
import ctypes
import threading
import uuid

CLSCTX_ALL = 23
E_RENDER = 0
E_MULTIMEDIA = 1
S_OK = 0
S_FALSE = 1
RPC_E_CHANGED_MODE = -2147417850  # COM уже инициализирован в другом режиме

CLSID_MMDeviceEnumerator = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
IID_IMMDeviceEnumerator = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
IID_IAudioEndpointVolume = "{5CDF2C82-841E-4546-9722-0CF74078229A}"

# Индексы методов в vtbl (три первых занимает IUnknown).
V_ENUM_GET_DEFAULT = 4      # IMMDeviceEnumerator::GetDefaultAudioEndpoint
V_DEVICE_ACTIVATE = 3       # IMMDevice::Activate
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


def _release(interface):
    """Отпускает COM-объект (IUnknown::Release)."""
    if not interface:
        return
    try:
        _com_call(interface, V_RELEASE, [], ctypes.c_int32)
    except Exception:
        pass


_com_threads = set()


def _com_ready():
    """COM должен быть инициализирован в текущем потоке. False — это не Windows."""
    try:
        ole32 = ctypes.windll.ole32
    except AttributeError:
        return False
    thread = threading.get_ident()
    if thread in _com_threads:
        return True
    try:
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        ole32.CoInitializeEx.restype = ctypes.c_int32
        # COINIT_APARTMENTTHREADED
        hr = ole32.CoInitializeEx(None, 0x2)
    except Exception:
        return False
    # S_OK / S_FALSE — COM готов; RPC_E_CHANGED_MODE — инициализирован иначе, это тоже годится.
    if hr not in (S_OK, S_FALSE, RPC_E_CHANGED_MODE):
        return False
    _com_threads.add(thread)
    return True


def _endpoint_volume():
    """IAudioEndpointVolume системного устройства вывода. None — доступа нет."""
    if not _com_ready():
        return None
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
        if hr != S_OK or not enumerator:
            return None

        device = ctypes.c_void_p()
        hr = _com_call(
            enumerator, V_ENUM_GET_DEFAULT,
            [ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.c_int32, E_RENDER, E_MULTIMEDIA, ctypes.byref(device),
        )
        _release(enumerator)
        if hr != S_OK or not device:
            return None

        volume = ctypes.c_void_p()
        iid_volume = _guid(IID_IAudioEndpointVolume)
        # Activate(iid, dwClsCtx, pActivationParams, iidInterface, ppInterface)
        hr = _com_call(
            device, V_DEVICE_ACTIVATE,
            [ctypes.POINTER(_GUID), ctypes.c_uint32, ctypes.c_void_p,
             ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)],
            ctypes.c_int32, ctypes.byref(iid_volume), CLSCTX_ALL, None,
            ctypes.byref(iid_volume), ctypes.byref(volume),
        )
        _release(device)
        if hr != S_OK or not volume:
            return None
        return volume
    except Exception as error:
        print("Ошибка доступа к системному звуку:", error)
        return None


def get_volume_percent():
    """Текущий уровень громкости в процентах (0–100). None — определить не удалось."""
    volume = _endpoint_volume()
    if not volume:
        return None
    try:
        level = ctypes.c_float(0.0)
        hr = _com_call(volume, V_VOLUME_GET_SCALAR, [ctypes.POINTER(ctypes.c_float)],
                       ctypes.c_int32, ctypes.byref(level))
        _release(volume)
        if hr != S_OK:
            return None
        return max(0, min(100, int(round(level.value * 100))))
    except Exception as error:
        print("Ошибка чтения громкости:", error)
        return None


def set_volume_percent(percent):
    """Ставит уровень громкости в процентах. True — уровень изменён."""
    volume = _endpoint_volume()
    if not volume:
        return False
    try:
        value = max(0.0, min(1.0, float(percent) / 100.0))
        hr = _com_call(volume, V_VOLUME_SET_SCALAR, [ctypes.c_float, ctypes.c_void_p],
                       ctypes.c_int32, ctypes.c_float(value), None)
        _release(volume)
        return hr == S_OK
    except Exception as error:
        print("Ошибка установки громкости:", error)
        return False


def apply_volume(percent, unmute=True):
    """Ставит уровень громкости и снимает заглушение.

    Возвращает фактический уровень в процентах после изменения (None — не вышло).
    Всё делается с одним интерфейсом: так уровень и заглушка меняются согласованно.
    """
    volume = _endpoint_volume()
    if not volume:
        return None
    try:
        value = max(0.0, min(1.0, float(percent) / 100.0))
        hr = _com_call(volume, V_VOLUME_SET_SCALAR, [ctypes.c_float, ctypes.c_void_p],
                       ctypes.c_int32, ctypes.c_float(value), None)
        if hr != S_OK:
            _release(volume)
            return None
        if unmute and value > 0:
            _com_call(volume, V_VOLUME_SET_MUTE, [ctypes.c_int32, ctypes.c_void_p],
                      ctypes.c_int32, 0, None)
        level = ctypes.c_float(0.0)
        hr = _com_call(volume, V_VOLUME_GET_SCALAR, [ctypes.POINTER(ctypes.c_float)],
                       ctypes.c_int32, ctypes.byref(level))
        _release(volume)
        if hr != S_OK:
            return None
        return max(0, min(100, int(round(level.value * 100))))
    except Exception as error:
        print("Ошибка установки громкости:", error)
        return None


def step_volume(up=True):
    """Один шаг громкости (как нажатие клавиши). True — уровень изменён."""
    volume = _endpoint_volume()
    if not volume:
        return False
    try:
        index = V_VOLUME_STEP_UP if up else V_VOLUME_STEP_DOWN
        hr = _com_call(volume, index, [ctypes.c_void_p], ctypes.c_int32, None)
        _release(volume)
        return hr == S_OK
    except Exception as error:
        print("Ошибка изменения громкости:", error)
        return False


def get_muted():
    """Заглушён ли звук. None — определить не удалось."""
    volume = _endpoint_volume()
    if not volume:
        return None
    try:
        muted = ctypes.c_int32(0)
        hr = _com_call(volume, V_VOLUME_GET_MUTE, [ctypes.POINTER(ctypes.c_int32)],
                       ctypes.c_int32, ctypes.byref(muted))
        _release(volume)
        if hr != S_OK:
            return None
        return bool(muted.value)
    except Exception as error:
        print("Ошибка чтения состояния звука:", error)
        return None


def set_muted(flag):
    """Заглушает (True) или включает (False) звук. True — состояние изменено."""
    volume = _endpoint_volume()
    if not volume:
        return False
    try:
        hr = _com_call(volume, V_VOLUME_SET_MUTE, [ctypes.c_int32, ctypes.c_void_p],
                       ctypes.c_int32, 1 if flag else 0, None)
        _release(volume)
        return hr == S_OK
    except Exception as error:
        print("Ошибка переключения звука:", error)
        return False


def available():
    """True — системный звук доступен и уровень можно прочитать."""
    return get_volume_percent() is not None
