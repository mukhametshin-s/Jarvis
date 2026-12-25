"""Необязательный офлайн Silero v4: загрузка по явному запросу, без сети при синтезе."""
import array
import hashlib
import os
import shutil
import threading
from pathlib import Path
from urllib.request import Request, urlopen


MODEL_URL = 'https://models.silero.ai/models/tts/ru/v4_ru.pt'
MODEL_SHA256 = '896ab96347d5bd781ab97959d4fd6885620e5aab52405d3445626eb7c1414b00'
MODEL_SIZE = 40107184
SPEAKERS = ('baya', 'kseniya', 'xenia', 'aidar', 'eugene')
_model = None
_lock = threading.Lock()
_download_lock = threading.Lock()
_downloading = False


def model_path():
    base = Path(os.environ.get('APPDATA', str(Path.home()))) / 'Jarvis' / 'models'
    override = os.environ.get('JARVIS_SILERO_MODEL')
    return Path(override) if override else base / 'silero_v4_ru.pt'


def _valid(path):
    if not path.is_file() or path.stat().st_size != MODEL_SIZE:
        return False
    digest = hashlib.sha256()
    with path.open('rb') as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest() == MODEL_SHA256


def available():
    return _valid(model_path())


def download():
    """Однократная загрузка с SHA256; частичный файл не используется."""
    global _downloading
    if not _download_lock.acquire(blocking=False):
        return False
    _downloading = True
    try:
        target = model_path()
        if _valid(target):
            return True
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix('.part')
        request = Request(MODEL_URL, headers={'User-Agent': 'Jarvis/1.2'})
        with urlopen(request, timeout=15) as response, temp.open('wb') as output:
            shutil.copyfileobj(response, output)
        if not _valid(temp):
            temp.unlink(missing_ok=True)
            return False
        temp.replace(target)
        return True
    except (OSError, ValueError) as error:
        print(f'⚠️ Не удалось загрузить Silero: {error}')
        return False
    finally:
        _downloading = False
        _download_lock.release()


def download_async():
    global _downloading
    if _downloading:
        return
    def worker():
        if not available():
            download()
    threading.Thread(target=worker, name='Silero download', daemon=True).start()


def _load():
    global _model
    if _model is not None:
        return _model
    with _lock:
        if _model is None:
            import torch
            from torch.package import PackageImporter
            target = model_path()
            if not _valid(target):
                raise FileNotFoundError('Модель Silero не установлена')
            torch.set_num_threads(min(2, os.cpu_count() or 1))
            _model = PackageImporter(str(target)).load_pickle('tts_models', 'model')
            _model.to(torch.device('cpu'))
        return _model


def synthesize(text, speaker='baya'):
    if speaker not in SPEAKERS:
        speaker = 'baya'
    model = _load()
    with _lock:
        output = model.apply_tts(text=str(text), speaker=speaker, sample_rate=24000)
    if not len(output):
        return b'', 24000, 1
    import torch
    samples = (output.clamp(-1, 1) * 32767).to(torch.int16).cpu().tolist()
    return array.array('h', samples).tobytes(), 24000, 1
