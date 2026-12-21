# Jarvis / F.R.I.D.A.Y.

Локальная версия проекта, собранная из архива `fix-jarvis-repository-errors.zip`. В репозитории две части:

- **Корень проекта** — одностраничный сайт-презентация на React + Vite + Tailwind с описанием исправлений, инструкцией по установке и ссылкой на скачивание архива.
- **`Jarvis/`** — голосовой ассистент для Windows на Python: HUD-интерфейс на `pywebview`, распознавание речи, озвучка и поддержка Gemini, OpenRouter и Ollama.

## Быстрый старт

### Сайт-презентация

```powershell
npm install
npm run dev
```

Vite выведет локальный адрес (по умолчанию `http://localhost:5173`). Для production-сборки:

```powershell
npm run build
npm run preview
```

Готовая сборка лежит в `dist/`. Файл `public/Jarvis-fixed.zip` (копия исходного архива) добавлен, чтобы кнопка «Скачать ZIP» работала и в dev-режиме, и в сборке.

### Голосовой ассистент

Зависимости уже установлены в `Jarvis/.venv` (использован установленный Python 3.13; в README ассистента указан Python 3.11). Для повторной установки:

```powershell
cd Jarvis
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

Запуск HUD-виджета:

```powershell
cd Jarvis
.\.venv\Scripts\python.exe app.py
```

Запуск консольного режима:

```powershell
cd Jarvis
.\.venv\Scripts\python.exe main.py
```

Перед использованием ИИ-провайдера укажите API-ключ в `Jarvis/config/settings.json` или в переменной окружения `GEMINI_API_KEY`. Для работы голосового ввода нужны микрофон и доступ в интернет (распознавание Google), для окна — Microsoft Edge WebView2 Runtime.

## Проверка

- `npm run build` — сборка проходит успешно.
- `npm audit` — 0 уязвимостей (Vite обновлён до 7.3.8).
- `Jarvis/.venv/Scripts/python.exe -m unittest discover -s tests` — 8 из 8 тестов пройдены.
- Импорт основных модулей ассистента (`app`, `config`, `assistant.*`) проходит без ошибок.

## Структура

```text
.
├── index.html
├── package.json
├── public/
│   ├── voice.jpg
│   └── Jarvis-fixed.zip
├── src/
│   ├── App.tsx
│   ├── index.css
│   ├── main.tsx
│   └── utils/cn.ts
└── Jarvis/
    ├── app.py
    ├── main.py
    ├── config.py
    ├── requirements.txt
    ├── assistant/
    ├── config/
    ├── gui/
    └── tests/
```
