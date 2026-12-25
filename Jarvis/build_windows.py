"""Run using Python 3.11 x64 on Windows. No activation required."""
import hashlib
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


def run(*args):
    subprocess.run(args, check=True, cwd=ROOT)


def app_version():
    match = re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / 'app_version.py').read_text(encoding='utf-8'))
    if not match:
        sys.exit('Cannot read __version__ from app_version.py')
    return match.group(1)


def main():
    if sys.platform != 'win32' or sys.version_info[:2] != (3, 11) or platform.machine().upper() not in ('AMD64', 'X86_64') or sys.maxsize < 2**32:
        sys.exit('Requires Windows x64 and 64-bit Python 3.11')
    iscc = os.getenv('ISCC') or shutil.which('ISCC.exe')
    if not iscc:
        for folder in [Path(os.environ['LOCALAPPDATA']) / 'Programs', Path(os.environ['ProgramFiles(x86)']), Path(os.environ['ProgramFiles'])]:
            candidate = folder / 'Inno Setup 6' / 'ISCC.exe'
            if candidate.is_file():
                iscc = candidate
                break
    if not iscc or not Path(iscc).is_file():
        sys.exit('Install Inno Setup 6.3+ with Russian language or set ISCC to its ISCC.exe path')
    version = app_version()
    print('Jarvis version:', version)
    # Старые результаты не должны попасть в новый установщик.
    shutil.rmtree(ROOT / 'dist', ignore_errors=True)
    env = ROOT / 'build' / 'windows-venv'
    run(sys.executable, '-m', 'venv', '--clear', env)
    py = env / 'Scripts' / 'python.exe'
    run(py, '-m', 'pip', 'install', '-r', 'requirements.txt', '--extra-index-url', 'https://download.pytorch.org/whl/cpu')
    run(py, '-m', 'pip', 'check')
    run(py, '-m', 'unittest', 'discover', '-s', 'tests')
    run(py, '-c', 'import app, openai, google.genai, pystray')
    run(py, 'make_icon.py', 'build/jarvis.ico')
    run(py, '-m', 'PyInstaller', '--clean', '--noconfirm', 'Windows.spec')
    for file in ['Jarvis.exe', '_internal/gui/index.html']:
        if not (ROOT / 'dist' / 'Jarvis' / file).is_file():
            sys.exit('Missing output: ' + file)
    run(iscc, f'/DAppVersion={version}', 'Windows.iss')
    setup = ROOT / 'dist/installer/Jarvis-Setup-x64.exe'
    if not setup.is_file():
        sys.exit('Installer was not created')
    with setup.open('rb') as f:
        digest = hashlib.file_digest(f, 'sha256').hexdigest()
    setup.with_suffix('.exe.sha256').write_text(f'{digest}  {setup.name}\n', encoding='ascii')
    print('Installer:', setup, f'({setup.stat().st_size / 1048576:.1f} MB)', '\nSHA256:', digest)


if __name__ == '__main__':
    main()
