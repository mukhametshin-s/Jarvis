# Jarvis / F.R.I.D.A.Y. — установщик Windows x64

Основа: mukhametshin-s/Jarvis, c1a9ec97c443303a01ed51d6632aa2fbabf4376a. Архив содержит каталог Jarvis с исходниками ассистента, эту инструкцию и .github/workflows/windows.yml. Распакуйте его в отдельную папку. Для переноса в свой клон достаточно скопировать WINDOWS.md, .github/workflows/windows.yml, Jarvis/Windows.spec, Jarvis/Windows.iss и Jarvis/build_windows.py, сохраняя структуру. Не заменяйте собственные настройки и изменения кода.

## Вариант 1. GitHub Actions

Отправьте файлы в основную ветку своего репозитория с включёнными Actions. Откройте Actions → Windows installer → Run workflow. После успешного завершения в разделе Artifacts скачайте Jarvis-Windows-x64 и распакуйте. Внутри — Jarvis-Setup-x64.exe и контрольная сумма. Workflow проверяет тихую установку, наличие файлов и удаление на чистом runner, но не работу микрофона или окна.

## Вариант 2. Локально в PowerShell

Windows 10/11 x64, интернет, [Python 3.11 x64 с py launcher](https://www.python.org/downloads/release/python-3119/), [Inno Setup 6.3 или новее в линейке 6.x](https://jrsoftware.org/isdl.php) с Languages/Russian.isl. Закройте ранее запущенный Jarvis, включая значок в трее. Из папки, где лежит WINDOWS.md:

```powershell
py -3.11 .\Jarvis\build_windows.py
```

Если компилятор не найден, перед запуском задайте `$env:ISCC = 'D:\Inno Setup 6\ISCC.exe'`. При отсутствии py замените `py -3.11` на полный путь к python.exe 3.11 x64. Скрипт пересоздаёт только окружение Jarvis/build/windows-venv, ставит зависимости, проверяет pip, тесты и импорты, запускает PyInstaller 6 в режиме onedir для app.py и компилирует Windows.iss. Версии зависимостей исходного requirements.txt плавающие. При ошибке проверьте первый сбой в журнале. Не используйте результат старой сборки.

- Установщик: `Jarvis\dist\installer\Jarvis-Setup-x64.exe`
- SHA-256: рядом, расширение `.exe.sha256`. Сравните с `Get-FileHash .\Jarvis\dist\installer\Jarvis-Setup-x64.exe`. Сумма проверяет целостность, а не авторство. Цифровая подпись не добавляется.
- Для проверки до установки: `Jarvis\dist\Jarvis\Jarvis.exe` (нужна вся папка с `_internal`). Это не консольный Jarvis.spec. Node.js и сборка сайта не нужны.

## Установка и проверка на компьютере пользователя

1. Установите [Microsoft Edge WebView2 Runtime Evergreen](https://developer.microsoft.com/microsoft-edge/webview2/) при его отсутствии. Нужны актуальная Windows с .NET Framework 4.8, разрешение микрофона для классических приложений и аудиоустройства. Для распознавания Google нужен интернет. Python и Inno Setup пользователю не нужны.
2. Запустите проверенный установщик. Каталог: `%LOCALAPPDATA%\Programs\Jarvis`, без прав администратора. Ярлык — в меню Пуск, на рабочем столе по выбору. Запустите Jarvis, проверьте окно и трей. Скажите «Пятница, который час?», проверьте звук и выход из трея.
3. Настройте провайдера через интерфейс. Для Ollama нужен отдельно запущенный сервер с моделью. Не распространяйте папку config: там хранятся ключи, история и задачи. Эти данные не включаются в установщик.
4. Для обновления завершите Jarvis и запустите новый установщик. Удаление: Параметры → Приложения → Jarvis. Папка config остаётся рядом с бывшим EXE. Для полного удаления данных удалите её вручную после резервного копирования.
