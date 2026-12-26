"""Подделка Core Audio для тестов: настоящие vtbl, как в Windows.

Зачем: без настоящей Windows нельзя проверить, что COM-вызовы уходят в нужные
ячейки таблицы vtbl и что указатели/GUID передаются правильно. Здесь собран
мини-сервер: перечислятель устройств, устройство и интерфейс громкости — с
реальными таблицами vtbl из ctypes-функций.

Все неиспользуемые ячейки — «заглушки»: если код ошибётся с индексом, тест
упадёт сразу, а не молча вызовет чужой метод.
"""
import ctypes
import threading

S_OK = 0
E_NOTFOUND = -2147024894        # 0x80070490 — устройство не найдено
E_NOINTERFACE = -2147467262     # 0x80004002
E_POINTER = -2147467261         # 0x80004003
E_UNEXPECTED = -2147467263      # 0x80004004
CO_E_NOTINITIALIZED = -2147221008  # 0x800401F0 — COM не инициализирован

PROTO = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)



class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    def key(self):
        """Строковое представление GUID — как в Windows."""
        data4 = bytes(self.Data4).hex()
        return "{%08x-%04x-%04x-%s-%s}" % (
            self.Data1, self.Data2, self.Data3, data4[0:4], data4[4:16],
        )

# Прототип Activate в точности как в Windows SDK (um/mmdeviceapi.h):
# HRESULT Activate(IMMDevice*, REFIID, DWORD, PROPVARIANT*, void**).
# this + четыре аргумента. Лишний аргумент здесь означал бы, что в
# ppInterface уходит указатель на IID, а выходной указатель пуст.
ACTIVATE_PROTO = PROTO(
    ctypes.c_int32, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.c_uint32,
    ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
)


class _Interface(ctypes.Structure):
    """COM-объект: первое поле — указатель на таблицу vtbl."""

    _fields_ = [("lpvtbl", ctypes.POINTER(ctypes.c_void_p))]


class _Server:
    """Общее состояние подделки: уровень, заглушение и журнал вызовов."""

    def __init__(self, level=0.45, muted=False, default_device=True,
                 default_roles=(1,), device_count=1, activate_error=S_OK,
                 create_error=S_OK, activate_errors=None):
        self.level = level
        self.muted = muted
        self.default_device = default_device
        self.default_roles = tuple(default_roles)   # роли, где есть устройство
        self.device_count = device_count             # сколько устройств в коллекции
        self.activate_error = activate_error
        # Коды для последовательных вызовов Activate (запасной путь).
        self.activate_errors = list(activate_errors or [])
        self.create_error = create_error
        self.log = []
        self._keep = []

    # --- сборка таблицы vtbl -------------------------------------------

    def _vtable(self, entries):
        """entries: список (прототип, обработчик). Пустая ячейка — заглушка."""
        size = len(entries)
        vtable = (ctypes.c_void_p * size)()
        for index, item in enumerate(entries):
            if item is None:
                continue
            prototype, handler = item
            # У каждой ячейки свой тип функции — структуру создаём на лету.
            slot_type = type("_Slot", (ctypes.Structure,), {"_fields_": [("fn", prototype)]})
            slot = slot_type()
            slot.fn = prototype(handler)
            self._keep.append(slot)
            # Адрес функции достаём из сырых байтов указателя: сам объект
            # указателя ctypes отдавать адрес не умеет.
            raw = ctypes.string_at(ctypes.addressof(slot), ctypes.sizeof(ctypes.c_void_p))
            vtable[index] = int.from_bytes(raw, "little")
        return vtable

    def _unknown(self, name):
        """Три первые ячейки: QueryInterface, AddRef, Release."""
        def query_interface(this, iid, out):
            self.log.append(("QueryInterface", name))
            out[0] = ctypes.c_void_p(0)
            return E_NOINTERFACE

        def add_ref(this):
            self.log.append(("AddRef", name))
            return 1

        def release(this):
            self.log.append(("Release", name))
            return 0

        return [
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.POINTER(GUID),
                   ctypes.POINTER(ctypes.c_void_p)), query_interface),
            (PROTO(ctypes.c_uint32, ctypes.c_void_p), add_ref),
            (PROTO(ctypes.c_uint32, ctypes.c_void_p), release),
        ]

    def _decoy(self, name):
        def wrong(this, *args):
            self.log.append(("DECOY", name))
            raise AssertionError(f"вызван не тот метод: {name}")

        return wrong

    # --- интерфейсы ----------------------------------------------------

    def make_volume(self):
        """IAudioEndpointVolume — порядок методов как в endpointvolume.h."""
        server = self

        def set_master_db(this, level, context):
            server.log.append(("SetMasterVolumeLevel", level))
            return E_UNEXPECTED

        def set_scalar(this, level, context):
            server.log.append(("SetMasterVolumeLevelScalar", level))
            server.level = level
            return S_OK

        def get_master_db(this, out):
            server.log.append(("GetMasterVolumeLevel",))
            out[0] = ctypes.c_float(0.0)
            return E_UNEXPECTED

        def get_scalar(this, out):
            server.log.append(("GetMasterVolumeLevelScalar",))
            out[0] = ctypes.c_float(server.level)
            return S_OK

        def set_channel_db(this, channel, level, context):
            return E_UNEXPECTED

        def set_channel_scalar(this, channel, level, context):
            return E_UNEXPECTED

        def get_channel_db(this, channel, out):
            return E_UNEXPECTED

        def get_channel_scalar(this, channel, out):
            return E_UNEXPECTED

        def set_mute(this, flag, context):
            server.log.append(("SetMute", flag))
            server.muted = bool(flag)
            return S_OK

        def get_mute(this, out):
            server.log.append(("GetMute",))
            out[0] = ctypes.c_int32(1 if server.muted else 0)
            return S_OK

        def get_step_info(this, step, count):
            return E_UNEXPECTED

        def step_up(this, context):
            server.log.append(("VolumeStepUp",))
            server.level = min(1.0, server.level + 0.02)
            return S_OK

        def step_down(this, context):
            server.log.append(("VolumeStepDown",))
            server.level = max(0.0, server.level - 0.02)
            return S_OK

        def query_hardware(this, mask):
            return E_UNEXPECTED

        def get_range(this, minimum, maximum, increment):
            return E_UNEXPECTED

        decoy = self._decoy("IAudioEndpointVolume")
        entries = self._unknown("IAudioEndpointVolume") + [
            # 3 RegisterControlChangeNotify
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p), decoy),
            # 4 UnregisterControlChangeNotify
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p), decoy),
            # 5 GetChannelCount
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)), decoy),
            # 6 SetMasterVolumeLevel
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.c_float, ctypes.c_void_p), set_master_db),
            # 7 SetMasterVolumeLevelScalar
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.c_float, ctypes.c_void_p), set_scalar),
            # 8 GetMasterVolumeLevel
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_float)), get_master_db),
            # 9 GetMasterVolumeLevelScalar
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_float)), get_scalar),
            # 10 SetChannelVolumeLevel
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_float,
                   ctypes.c_void_p), set_channel_db),
            # 11 SetChannelVolumeLevelScalar
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_float,
                   ctypes.c_void_p), set_channel_scalar),
            # 12 GetChannelVolumeLevel
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.c_uint32,
                   ctypes.POINTER(ctypes.c_float)), get_channel_db),
            # 13 GetChannelVolumeLevelScalar
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.c_uint32,
                   ctypes.POINTER(ctypes.c_float)), get_channel_scalar),
            # 14 SetMute
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.c_int32, ctypes.c_void_p), set_mute),
            # 15 GetMute
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int32)), get_mute),
            # 16 GetVolumeStepInfo
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32),
                   ctypes.POINTER(ctypes.c_uint32)), get_step_info),
            # 17 VolumeStepUp
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p), step_up),
            # 18 VolumeStepDown
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p), step_down),
            # 19 QueryHardwareSupport
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)),
             query_hardware),
            # 20 GetVolumeRange
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_float),
                   ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_float)), get_range),
        ]
        return self._make_object(entries)

    def make_device(self, index=0):
        """IMMDevice: Activate — третья ячейка после IUnknown."""
        server = self

        def activate(this, iid, clsctx, params, out):
            server.log.append(("Activate", iid.contents.key()))
            # activate_errors — список кодов для последовательных вызовов:
            # так проверяется запасной путь по другим устройствам.
            if server.activate_errors:
                error = server.activate_errors.pop(0)
                if error != S_OK:
                    return error
            elif server.activate_error != S_OK:
                return server.activate_error
            out[0] = ctypes.c_void_p(server._volume_address)
            return S_OK

        decoy = self._decoy("IMMDevice")
        entries = self._unknown("IMMDevice") + [
            # 3 Activate
            (ACTIVATE_PROTO, activate),
            # 4 OpenPropertyStore
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p), decoy),
            # 5 GetId
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)), decoy),
            # 6 GetState
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)), decoy),
        ]
        return self._make_object(entries)

    def make_collection(self):
        """IMMDeviceCollection: GetCount — третья ячейка, Item — четвёртая."""
        server = self

        def get_count(this, out):
            server.log.append(("GetCount",))
            out[0] = ctypes.c_uint32(server.device_count)
            return S_OK

        def item(this, index, out):
            server.log.append(("Item", index))
            if index >= server.device_count:
                return E_NOTFOUND
            out[0] = ctypes.c_void_p(server._devices[index])
            return S_OK

        decoy = self._decoy("IMMDeviceCollection")
        entries = self._unknown("IMMDeviceCollection") + [
            # 3 GetCount
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)), get_count),
            # 4 Item
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.c_uint32,
                   ctypes.POINTER(ctypes.c_void_p)), item),
        ]
        return self._make_object(entries)

    def make_enumerator(self):
        """IMMDeviceEnumerator: GetDefaultAudioEndpoint — пятая ячейка."""
        server = self

        def enum_endpoints(this, flow, state, collection):
            server.log.append(("EnumAudioEndpoints", flow))
            if not server.device_count:
                return E_NOTFOUND
            collection[0] = ctypes.c_void_p(server._collection_address)
            return S_OK

        def get_default(this, flow, role, out):
            server.log.append(("GetDefaultAudioEndpoint", flow, role))
            if not server.default_device or role not in server.default_roles:
                return E_NOTFOUND
            out[0] = ctypes.c_void_p(server._device_address)
            return S_OK

        def get_device(this, device_id, out):
            server.log.append(("GetDevice",))
            return E_UNEXPECTED

        decoy = self._decoy("IMMDeviceEnumerator")
        entries = self._unknown("IMMDeviceEnumerator") + [
            # 3 EnumAudioEndpoints
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                   ctypes.POINTER(ctypes.c_void_p)), enum_endpoints),
            # 4 GetDefaultAudioEndpoint
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                   ctypes.POINTER(ctypes.c_void_p)), get_default),
            # 5 GetDevice
            (PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.POINTER(GUID),
                   ctypes.POINTER(ctypes.c_void_p)), get_device),
        ]
        return self._make_object(entries)

    def _make_object(self, entries):
        vtable = self._vtable(entries)
        interface = _Interface()
        interface.lpvtbl = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))
        self._keep.append((vtable, interface))
        return ctypes.cast(ctypes.byref(interface), ctypes.c_void_p).value

    def build(self):
        """Готовит подделку: возвращает объект с адресами интерфейсов."""
        self._volume_address = self.make_volume()
        # Каждое устройство в коллекции — отдельный объект, чтобы запасной
        # путь по устройствам можно было отличить от устройства по умолчанию.
        count = max(1, self.device_count)
        self._devices = [self.make_device(index) for index in range(count)]
        self._device_address = self._devices[0]
        self._collection_address = self.make_collection()
        self._enumerator_address = self.make_enumerator()
        return self


class _Slot(ctypes.Structure):
    """Ячейка таблицы vtbl: хранит указатель на функцию (тип создаётся на лету)."""

    _fields_ = [("fn", PROTO(ctypes.c_int32, ctypes.c_void_p))]


class FakeOle32:
    """Подделка ole32.dll: CoInitializeEx и CoCreateInstance."""

    def __init__(self, server):
        self.server = server
        self.co_init_calls = []
        self.create_calls = []
        # Потоки, для которых COM уже инициализирован.
        self.com_threads = set()

        def co_initialize_ex(reserved, flags):
            self.co_init_calls.append(flags)
            self.com_threads.add(threading.get_ident())
            return S_OK

        def co_create_instance(clsid, outer, context, iid, out):
            clsid_key = clsid.contents.key()
            iid_key = iid.contents.key()
            self.create_calls.append((clsid_key, iid_key, context))
            # Настоящий Windows требует инициализированный COM в этом потоке.
            if threading.get_ident() not in self.com_threads:
                return CO_E_NOTINITIALIZED
            if self.server.create_error != S_OK:
                return self.server.create_error
            if clsid_key != "{bcde0395-e52f-467c-8e3d-c4579291692e}":
                return E_NOINTERFACE
            if iid_key != "{a95664d2-9614-4f35-a746-de8db63617e6}":
                return E_NOINTERFACE
            out[0] = ctypes.c_void_p(self.server._enumerator_address)
            return S_OK

        self.CoInitializeEx = PROTO(ctypes.c_int32, ctypes.c_void_p, ctypes.c_uint32)(
            co_initialize_ex)
        self.CoCreateInstance = PROTO(
            ctypes.c_int32, ctypes.POINTER(GUID), ctypes.c_void_p, ctypes.c_uint32,
            ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))(co_create_instance)


class FakeWindll:
    """Подделка ctypes.windll: только ole32."""

    def __init__(self, server):
        self.ole32 = FakeOle32(server)
