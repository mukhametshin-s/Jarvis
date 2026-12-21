import ctypes
import re

import psutil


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


def normalize_name(name):
    name = str(name).lower().replace("ё", "е")
    name = re.sub(r"\.exe$", "", name)
    return re.sub(r"[^a-zа-я0-9]", "", name)


def get_process_names(app_name):
    query = normalize_name(app_name)

    if query in APP_PROCESSES:
        return set(APP_PROCESSES[query])

    return {query} if query else set()


def close_app_window(app_name):
    """
    Sends WM_CLOSE to visible windows belonging to the requested app.
    Does not force-terminate processes.
    """

    process_names = get_process_names(app_name)

    if not process_names:
        return "not_found", []

    if process_names & BLOCKED_PROCESSES:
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
