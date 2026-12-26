"""Одноразовая проверка модели без инструментов, памяти и записи настроек."""
import os
from functools import partial

from config import load_settings

PROVIDERS = {'gemini': 'Gemini', 'openrouter': 'OpenRouter', 'ollama': 'Ollama'}
FIELDS = ('ai_provider', 'gemini_model', 'gemini_api_key', 'openrouter_model',
          'openrouter_api_key', 'ollama_model', 'ollama_url')
PROMPT = 'Ответь одним словом: OK'


class ModelNotInstalled(Exception):
    """Модель не установлена на сервере (KeyError/IndexError из кода не считаются этой ошибкой)."""


def _probe(name, model, key, url):
    if name == 'gemini':
        from google import genai
        with genai.Client(api_key=key, http_options={'timeout': 20000}) as client:
            return client.models.generate_content(model=model, contents=PROMPT).text

    from openai import OpenAI
    prompt, timeout = PROMPT, 20
    extra = {}
    if name == 'ollama':
        from assistant import ollama_manager
        if not ollama_manager.ensure_running(url):
            raise ConnectionError(ollama_manager.last_error() or 'Ollama не запущена')
        wanted, model = model, ollama_manager.pick_model(url, model, max_age=0)
        if not model:
            raise ModelNotInstalled(wanted)
        timeout = 120  # первая загрузка 8B-модели в память может быть долгой
        if ollama_manager.is_qwen3(model):
            prompt += ' /no_think'
        http_client = ollama_manager.local_http_client(url)  # локальный сервер — мимо системного прокси
        if http_client is not None:
            extra['http_client'] = http_client
    base = 'https://openrouter.ai/api/v1' if name == 'openrouter' else url
    with OpenAI(base_url=base, api_key=key, timeout=timeout, max_retries=0, **extra) as client:
        create = partial(ollama_manager.create_chat, client) if name == 'ollama' else client.chat.completions.create
        response = create(
            model=model, messages=[{'role': 'user', 'content': prompt}], max_tokens=256 if name == 'ollama' else 64)
        text = response.choices[0].message.content
        if name == 'ollama':
            from assistant.ollama_manager import strip_thinking
            text = strip_thinking(text)
        return text


def check_connection(form=None):
    settings = load_settings().copy()
    if isinstance(form, dict):
        settings.update({k: form[k].strip() for k in FIELDS if isinstance(form.get(k), str)})
    provider = settings['ai_provider'].lower()
    if not settings['ai_enabled']:
        return {'success': False, 'error': 'ИИ отключён в настройках.'}
    if provider not in PROVIDERS and provider != 'auto':
        return {'success': False, 'error': 'Неизвестный провайдер.'}

    errors = []
    for name in PROVIDERS if provider == 'auto' else [provider]:
        label = PROVIDERS[name]
        model = settings[name + '_model'].strip()
        if name == 'gemini' and not settings['gemini_enabled']:
            errors.append('Gemini отключён.')
            continue
        key = {'gemini': settings['gemini_api_key'].strip() or os.getenv('GEMINI_API_KEY', ''),
               'openrouter': settings['openrouter_api_key'] or os.getenv('OPENROUTER_API_KEY', ''),
               'ollama': 'ollama'}[name].strip()
        if not key:
            errors.append(f'{label}: укажите API-ключ.')
            continue
        if not model or (name == 'ollama' and not settings['ollama_url']):
            errors.append(f'{label}: проверьте модель и адрес сервера.')
            continue
        try:
            text = _probe(name, model, key, settings['ollama_url'])
            if text and text.strip():
                message = f'{label} · {model}'
                if name == 'ollama':
                    from assistant.ollama_manager import pick_model
                    used = pick_model(settings['ollama_url'], model, max_age=0) or model
                    if used != model:
                        message = f'{label} · {used} (модель {model} не установлена)'
                return {'success': True, 'provider': name, 'message': message}
            errors.append(f'{label}: пустой ответ модели.')
        except ImportError:
            errors.append(f'{label}: установите зависимости из requirements.txt.')
        except ConnectionError as exc:
            errors.append(f'{label}: {str(exc).strip() or "сервер не запущен"}')
        except ModelNotInstalled:
            errors.append(f'{label}: модель {model} не установлена. Выполните: ollama pull {model}')
        except Exception as exc:
            # Ответ сервера и текст исключения могут содержать ключ.
            status = getattr(exc, 'status_code', None) or getattr(exc, 'code', None)
            reason = {400: 'проверьте параметры модели или ключ', 401: 'проверьте ключ',
                      403: 'нет доступа', 404: 'проверьте модель и адрес',
                      429: 'превышен лимит запросов'}.get(status, 'проверьте соединение и модель')
            errors.append(f'{label}: {reason}.')
    return {'success': False, 'error': ' '.join(errors)}
