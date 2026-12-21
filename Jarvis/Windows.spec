from PyInstaller.utils.hooks import collect_all, copy_metadata

datas = [('gui/index.html', 'gui')]
binaries = []
imports = ['pyttsx3.drivers.sapi5', 'pystray._win32', 'win32com.client',
           'pythoncom', 'webview.platforms.winforms', 'webview.platforms.edgechromium', 'clr']
for package in ['google.genai', 'openai', 'webview', 'pythonnet', 'clr_loader', 'speech_recognition']:
    data, libs, modules = collect_all(package)
    datas.extend(data)
    binaries.extend(libs)
    imports.extend(modules)
for dist in ['google-genai', 'openai', 'pywebview', 'SpeechRecognition']:
    datas.extend(copy_metadata(dist))

a = Analysis(['app.py'], datas=datas, binaries=binaries, hiddenimports=imports)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='Jarvis', console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name='Jarvis', upx=False)
