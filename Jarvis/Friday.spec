# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

binaries = []
datas = [
    ('gui', 'gui'),
]
hiddenimports = [
    'speech_recognition',
    'pyttsx3',
    'pyttsx3.drivers',
    'pyttsx3.drivers.sapi5',
    'audioop',
    'win32com',
    'win32com.client',
    'pythoncom',
    'psutil',
    'PIL',
    'PIL.ImageGrab',
    'webview',
    'webview.platforms.winforms',
    'webview.platforms.edgechromium',
    'pythonnet',
    'clr',
    'clr_loader',
    'assistant.ai_brain',
    'assistant.gemini_ai',
    'assistant.memory',
    'assistant.tools',
    'pystray',
    'pyaudio',
    'xml.sax.saxutils',
    'openai',
]

# Сбор зависимостей для сложных пакетов (google-genai, pywebview, openai)
for pkg in ['google.genai', 'webview', 'pythonnet', 'clr_loader', 'openai']:
    try:
        pkg_datas, pkg_binaries, pkg_hidden = collect_all(pkg)
        binaries.extend(pkg_binaries)
        datas.extend(pkg_datas)
        hiddenimports.extend(pkg_hidden)
    except Exception:
        pass

a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Friday_Jarvis',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
