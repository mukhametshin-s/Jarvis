import ctypes
import os
import re

import psutil

from assistant import intent


WM_CLOSE = 0x0010

# Known application names and their process names.
APP_PROCESSES = {
    "wordpad": ["wordpad", "write"],
    "write": ["wordpad", "write"],
    "telegram": ["telegram", "telegramdesktop"],
    "discord": ["discord"],
    "steam": ["steam"],
    "chrome": ["chrome"],
    "googlechrome": ["chrome"],
    "msedge": ["msedge"],
    "edge": ["msedge"],
    "firefox": ["firefox"],
    "code": ["code"],
    "vscode": ["code"],
    "calculator": ["calculator", "calc"],
    "notepad": ["notepad"],
    "paint": ["mspaint"],
    "word": ["winword"],
    "excel": ["excel"],
    "powerpoint": ["powerpnt"],
    "dota": ["dota2"],
    "dota2": ["dota2"],
}

# Never attempt to close these system processes.
BLOCKED_PROCESSES = {
    "explorer",
    "winlogon",
    "csrss",
    "services",
    "lsass",
    "smss",
    "system",
}


# Процессы самого ассистента и интерпретатора: закрытие «python» убило бы и Jarvis.
SELF_PROCESSES = {
    "jarvis",
    "python",
    "pythonw",
}

PROTECTED_PROCESSES = BLOCKED_PROCESSES | SELF_PROCESSES


def normalize_name(name):
    name = str(name).lower().replace("ё", "е")
    name = re.sub(r"\.exe$", "", name)
    return re.sub(r"[^a-zа-я0-9]", "", name)


def is_blocked_process(name):
    """True для системных процессов, Jarvis и любого python (python3, python311, pythonw...)."""
    normalized = normalize_name(name)

    if not normalized:
        return False

    return (
        normalized in PROTECTED_PROCESSES
        or normalized.startswith(("python", "jarvis"))
    )


def get_process_names(app_name):
    query = normalize_name(app_name)

    if query in APP_PROCESSES:
        return set(APP_PROCESSES[query])

    # Русские названия, синонимы и опечатки: «телеграм», «пеинт», «хром».
    app = intent.resolve_app(app_name)
    if app and app.processes:
        return {normalize_name(name) for name in app.processes}

    return {query} if query else set()


def _configure_user32(user32):
    """Задаёт argtypes/restype для корректной работы с 64-битными HWND."""
    hwnd_t = ctypes.c_void_p
    try:
        user32.IsWindowVisible.argtypes = [hwnd_t]
        user32.IsWindowVisible.restype = ctypes.c_bool
        user32.GetWindowThreadProcessId.argtypes = [hwnd_t, ctypes.POINTER(ctypes.c_ulong)]
        user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
        user32.GetWindowTextLengthW.argtypes = [hwnd_t]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [hwnd_t, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.PostMessageW.argtypes = [hwnd_t, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.PostMessageW.restype = ctypes.c_bool
    except (AttributeError, TypeError):
        pass


def close_app_window(app_name):
    """
    Sends WM_CLOSE to visible windows belonging to the requested app.
    Does not force-terminate processes.
    """

    process_names = get_process_names(app_name)

    if not process_names:
        return "not_found", []

    if any(is_blocked_process(name) for name in process_names):
        return "blocked", []

    matching_pids = set()

    for process in psutil.process_iter(["pid", "name"]):
        try:
            process_name = normalize_name(process.info["name"] or "")

            if process_name in process_names:
                matching_pids.add(process.info["pid"])

        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    if not matching_pids:
        return "not_found", []

    user32 = ctypes.windll.user32
    _configure_user32(user32)
    closed_windows = []

    EnumWindows = user32.EnumWindows
    EnumWindowsProc = ctypes.WINFUNCTYPE(
        ctypes.c_bool,
        ctypes.c_void_p,
        ctypes.c_void_p
    )

    def callback(hwnd, lparam):
        if not user32.IsWindowVisible(hwnd):
            return True

        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(
            hwnd,
            ctypes.byref(pid)
        )

        if pid.value not in matching_pids:
            return True

        length = user32.GetWindowTextLengthW(hwnd)

        if length <= 0:
            return True

        title_buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title_buffer, length + 1)

        if user32.PostMessageW(hwnd, WM_CLOSE, 0, 0):
            closed_windows.append(title_buffer.value)

        return True

    callback_ref = EnumWindowsProc(callback)
    EnumWindows(callback_ref, 0)

    if closed_windows:
        return "closed", closed_windows

    return "no_window", []


def get_visible_window_pids():
    """PID процессов, у которых есть хотя бы одно видимое окно верхнего уровня."""
    user32 = ctypes.windll.user32
    _configure_user32(user32)
    pids = set()

    EnumWindowsProc = ctypes.WINFUNCTYPE(
        ctypes.c_bool,
        ctypes.c_void_p,
        ctypes.c_void_p
    )

    def callback(hwnd, lparam):
        if user32.IsWindowVisible(hwnd):
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(
                hwnd,
                ctypes.byref(pid)
            )
            pids.add(pid.value)

        return True

    callback_ref = EnumWindowsProc(callback)
    user32.EnumWindows(callback_ref, 0)

    return pids


def terminate_windowless_processes(app_name):
    """
    Завершает процессы приложения, у которых нет видимых окон
    (свёрнутые в трей и фоновые). Процессы с окнами не трогает:
    их закрывает close_app_window через WM_CLOSE.
    Возвращает количество завершённых процессов.
    """

    process_names = get_process_names(app_name)

    if not process_names:
        return 0

    if any(is_blocked_process(name) for name in process_names):
        return 0

    visible_pids = get_visible_window_pids()
    own_pid = os.getpid()
    terminated = 0

    for process in psutil.process_iter(["pid", "name"]):
        try:
            process_name = process.info["name"] or ""

            if normalize_name(process_name) not in process_names:
                continue

            if is_blocked_process(process_name):
                continue

            pid = process.info["pid"]

            if pid == own_pid or pid in visible_pids:
                continue

            process.terminate()
            terminated += 1

        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    return terminated
