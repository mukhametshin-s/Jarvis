import datetime

import psutil
import requests

from assistant import intent
from assistant.commands import (
    add_task as internal_add_task,
    cancel_timer as internal_cancel_timer,
    close_app as internal_close_app,
    complete_task as internal_complete_task,
    delete_task as internal_delete_task,
    format_file_search_results,
    get_open_apps as internal_get_open_apps,
    get_timer_remaining,
    timer_paused,
    get_today_tasks,
    get_tomorrow_tasks,
    google_search as internal_google_search,
    lock_windows,
    make_screenshot as internal_make_screenshot,
    music_next,
    music_play_pause,
    is_screenshot_name,
    music_previous,
    open_application,
    open_folder_reply,
    open_last_found_reply,
    open_last_screenshot_reply,
    open_url as internal_open_url,
    open_yandex_music as internal_open_music,
    open_youtube as internal_open_youtube,
    resolve_website_url,
    format_duration,
    start_timer,
    volume_change,
    volume_down,
    volume_error,
    volume_reason,
    volume_mute,
    volume_set,
    volume_unmute,
    volume_up,
    youtube_search as internal_youtube_search,
)
from assistant.memory import memory_manager

_WEATHER_CODES = {
    0: "ясно",
    1: "преимущественно ясно",
    2: "переменная облачность",
    3: "пасмурно",
    45: "туман",
    48: "изморозь",
    51: "лёгкая морось",
    53: "морось",
    55: "сильная морось",
    56: "лёгкая ледяная морось",
    57: "сильная ледяная морось",
    61: "небольшой дождь",
    63: "дождь",
    65: "сильный дождь",
    66: "лёгкий ледяной дождь",
    67: "сильный ледяной дождь",
    71: "небольшой снег",
    73: "снег",
    75: "сильный снег",
    77: "снежные зёрна",
    80: "ливень",
    81: "сильный ливень",
    82: "очень сильный ливень",
    85: "снегопад",
    86: "сильный снегопад",
    95: "гроза",
    96: "гроза с градом",
    99: "сильная гроза с градом",
}


def _sync_gemini_session(reset_chat: bool = False):
    """Синхронизирует системный промпт Gemini после изменения памяти."""
    try:
        from assistant.gemini_ai import gemini_brain
        if gemini_brain.is_available():
            gemini_brain.sync_memory(reset_chat=reset_chat)
    except Exception:
        pass


def tool_launch_app(app_name: str) -> str:
    """
    Запускает программу, игру или приложение на компьютере (например: блокнот, хром, телеграм, dota 2, discord, калькулятор, проводник и др.)
    или раздел параметров Windows (например: настройки, настройки звука, настройки экрана).
    Параметр app_name: название программы или приложения.
    """
    app_name = str(app_name or "").strip()
    if not app_name:
        return "Не удалось запустить приложение: не указано название."
    if is_screenshot_name(app_name):
        return tool_open_screenshot()
    try:
        status, launched_name, choices = open_application(app_name)
        if status == "launched":
            return f"Приложение '{launched_name or app_name}' успешно запущено."
        if status == "ambiguous":
            return f"Найдено несколько вариантов для '{app_name}': {', '.join(choices[:5])}."
        if status == "error":
            return f"Не удалось запустить '{app_name}' из-за ошибки запуска."
        return f"Не удалось найти или запустить '{app_name}'. Попробуйте уточнить название."
    except Exception as e:
        return f"Ошибка запуска {app_name}: {str(e)}"


def tool_close_app(app_name: str) -> str:
    """
    Закрывает программу или окно приложения (например: хром, браузер, телеграм, блокнот, игра и др.).
    Параметр app_name: название программы для закрытия.
    """
    try:
        closed = internal_close_app(app_name)
        if isinstance(closed, str):
            return closed
        if closed:
            return f"Приложение '{app_name}' закрыто."
        return f"Приложение '{app_name}' не найдено среди запущенных процессов."
    except Exception as e:
        return f"Ошибка закрытия {app_name}: {str(e)}"


def tool_get_running_apps() -> str:
    """Возвращает список запущенных приложений и открытых окон на компьютере."""
    try:
        apps = internal_get_open_apps()
        if not apps:
            return "Нет активных открытых окон."
        return "Открытые окна: " + ", ".join(apps[:15])
    except Exception as e:
        return f"Ошибка получения списка окон: {str(e)}"


def tool_search_files(query: str) -> str:
    """
    Ищет файлы и папки на компьютере по названию в пользовательских папках (Рабочий стол, Документы, Загрузки и др.).
    Параметр query: имя файла или папки либо его часть.
    """
    try:
        return format_file_search_results(query)
    except Exception as e:
        return f"Ошибка поиска файлов: {str(e)}"


def _tomorrow_forecast(daily) -> str:
    """« Завтра: …» из суточного прогноза; пустая строка, если сервис его не прислал."""
    try:
        code = daily["weather_code"][1]
        low, high = daily["temperature_2m_min"][1], daily["temperature_2m_max"][1]
    except (KeyError, IndexError, TypeError):
        return ""
    if low is None or high is None:
        return ""
    return f" Завтра: {_WEATHER_CODES.get(code, 'без существенных осадков')}, от {low} до {high} градусов."


def tool_get_weather(city: str = "") -> str:
    """
    Возвращает погоду в городе сейчас и прогноз на завтра (температура, ветер, осадки).
    Параметр city: название города (если пусто — используется город из памяти пользователя или Москва).
    """
    try:
        city = str(city if city is not None else "").strip()
        if not city:
            data = memory_manager.get_long_term_data()
            for section in ("profile", "important_facts", "preferences"):
                for k, v in data.get(section, {}).items():
                    if "город" in k.lower() or "city" in k.lower():
                        city = str(v).strip()
                        break
                if city:
                    break
        if not city:
            city = "Москва"

        geo = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city, "count": 1, "language": "ru", "format": "json"},
            timeout=5,
        )
        geo.raise_for_status()
        results = geo.json().get("results") or []
        if not results:
            return f"Не удалось найти город '{city}'."

        loc = results[0]
        weather = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": loc["latitude"],
                "longitude": loc["longitude"],
                "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
                "daily": "weather_code,temperature_2m_min,temperature_2m_max",
                "forecast_days": 2,
                "timezone": "auto",
            },
            timeout=5,
        )
        weather.raise_for_status()
        data = weather.json()
        cur = data.get("current") or {}
        temp = cur.get("temperature_2m")
        feels = cur.get("apparent_temperature")
        wind = cur.get("wind_speed_10m")
        if temp is None or feels is None or wind is None:
            return f"Не удалось получить актуальные данные о погоде для '{city}'."
        desc = _WEATHER_CODES.get(cur.get("weather_code"), "без существенных осадков")
        city_name = loc.get("name", city)
        return (
            f"Сейчас в городе {city_name}: {desc}, температура {temp} градусов, "
            f"ощущается как {feels}, ветер {wind} км/ч."
            + _tomorrow_forecast(data.get("daily"))
        )
    except Exception as e:
        return f"Не удалось получить погоду для '{city}': {str(e)}"


def tool_web_search(query: str) -> str:
    """
    Открывает браузер и выполняет поиск в интернете по запросу пользователя.
    Параметр query: поисковый запрос.
    """
    query = intent.strip_search_words(query)
    if not query:
        return "Не удалось выполнить поиск: пустой запрос."
    try:
        if internal_google_search(query):
            return f"Поиск в интернете по запросу '{query}' открыт в браузере."
        return f"Не удалось открыть браузер для поиска '{query}'."
    except Exception as e:
        return f"Ошибка при открытии поиска: {str(e)}"


def tool_open_website(site: str) -> str:
    """
    Открывает сайт в браузере по названию (например: вк, ютуб, википедия, гитхаб) или домену/URL.
    Параметр site: название сайта, домен или https-адрес.
    """
    site = str(site or "").strip()
    if not site:
        return "Не удалось открыть сайт: не указан адрес."
    try:
        url = resolve_website_url(site)
        if not url:
            return f"Не удалось распознать адрес сайта '{site}'."
        if internal_open_url(url):
            return f"Сайт '{site}' ({url}) открыт в браузере."
        return f"Не удалось открыть сайт '{site}' в браузере."
    except Exception as e:
        return f"Ошибка открытия сайта: {str(e)}"


def tool_open_youtube(query: str = "") -> str:
    """
    Открывает видеохостинг YouTube в браузере или ищет видео по запросу.
    Параметр query: если указан, ищет видео по этой теме, если пустой — открывает главную страницу YouTube.
    """
    query = str(query or "").strip()
    try:
        if query:
            if internal_youtube_search(query):
                return f"Поиск видео '{query}' открыт на YouTube."
            return "Не удалось открыть YouTube в браузере."
        if internal_open_youtube():
            return "YouTube открыт."
        return "Не удалось открыть YouTube в браузере."
    except Exception as e:
        return f"Ошибка открытия YouTube: {str(e)}"


def tool_open_music() -> str:
    """Открывает музыкальный сервис (Яндекс.Музыка)."""
    try:
        if internal_open_music():
            return "Яндекс Музыка открыта."
        return "Не удалось открыть Яндекс Музыку: приложение не найдено на компьютере."
    except Exception as e:
        return f"Ошибка открытия музыки: {str(e)}"


def tool_media_control(action: str) -> str:
    """
    Управляет воспроизведением музыки и видео на компьютере.
    Параметр action: 'play_pause' (воспроизведение/пауза), 'next' (следующий трек), 'previous' (предыдущий трек).
    """
    try:
        action = str(action if action is not None else "").lower().strip()
        if action in ["play_pause", "pause", "play", "стоп", "пауза", "пуск"]:
            if music_play_pause():
                return "Воспроизведение переключено."
            return "Не удалось отправить команду воспроизведения."
        if action in ["next", "следующий", "вперед"]:
            if music_next():
                return "Включен следующий трек."
            return "Не удалось переключить на следующий трек."
        if action in ["previous", "prev", "предыдущий", "назад"]:
            if music_previous():
                return "Включен предыдущий трек."
            return "Не удалось переключить на предыдущий трек."
        return f"Неизвестное действие воспроизведения: {action}"
    except Exception as e:
        return f"Ошибка управления мультимедиа: {str(e)}"


def tool_volume_control(action: str, percent: int = None) -> str:
    """
    Управляет системной громкостью звука на компьютере.
    Параметр action: 'up' (сделать громче), 'down' (сделать тише),
    'mute' (выключить звук), 'unmute' (включить звук),
    'set' (поставить уровень в процентах), 'add' (прибавить проценты),
    'sub' (убавить проценты).
    Параметр percent: число процентов для set/add/sub (0–100).
    """
    try:
        action = str(action if action is not None else "").lower().strip()
        if action in ["up", "громче", "прибавить", "увеличить", "громче_на_компьютере"]:
            if volume_up():
                return "Громкость увеличена."
            return _volume_failure("увеличить")
        if action in ["down", "тише", "убавить", "уменьшить"]:
            if volume_down():
                return "Громкость уменьшена."
            return _volume_failure("уменьшить")
        if action in ["mute", "без_звука", "выключить_звук", "мут", "отключить", "выключить"]:
            if volume_mute():
                return "Звук выключен."
            return _volume_failure("выключить")
        if action in ["unmute", "включить", "включить_звук", "включить_громкость", "вернуть_звук"]:
            if volume_unmute():
                return "Звук включён."
            return _volume_failure("включить")
        if action in ["set", "установить", "поставить", "положь"]:
            value = _volume_number(percent)
            if value is None:
                return "Не указан процент громкости."
            done, level = volume_set(value)
            if done:
                return f"Громкость {level}%."
            return volume_error()
        if action in ["add", "прибавить_на", "увеличить_на"]:
            value = _volume_number(percent)
            if value is None:
                return "Не указан процент громкости."
            done, level, moved = volume_change(value)
            if done:
                return f"Громкость увеличена на {abs(moved)}% — теперь {level}%."
            return volume_error()
        if action in ["sub", "убавить_на", "уменьшить_на"]:
            value = _volume_number(percent)
            if value is None:
                return "Не указан процент громкости."
            done, level, moved = volume_change(-value)
            if done:
                return f"Громкость уменьшена на {abs(moved)}% — теперь {level}%."
            return volume_error()
        return f"Неизвестная команда громкости: {action}"
    except Exception as e:
        return f"Ошибка управления громкостью: {str(e)}"


def _volume_failure(action):
    """Сообщение о сбое громкости с честной причиной из Windows."""
    reason = volume_reason()
    if not reason:
        return f"Не удалось {action} громкость."
    return f"Не удалось {action} громкость: {reason}."


def _volume_number(percent):
    """Процент из аргумента инструмента (None, если число не задано)."""
    if percent is None or isinstance(percent, bool):
        return None
    try:
        return max(0, min(100, int(percent)))
    except (TypeError, ValueError):
        return None


def tool_take_screenshot() -> str:
    """Делает снимок экрана (скриншот) и сохраняет его."""
    try:
        res = internal_make_screenshot()
        if res:
            # Полный путь не отдаём: модель прочитала бы его вслух целиком.
            return (
                f"Скриншот экрана сохранён в папке {res.parent.name}. "
                "Чтобы открыть его, используй tool_open_screenshot."
            )
        return "Не удалось сохранить скриншот экрана."
    except Exception as e:
        return f"Ошибка создания скриншота: {str(e)}"


def tool_open_folder(name: str) -> str:
    """
    Находит папку по названию и открывает её в Проводнике (Документы, Загрузки, Рабочий стол, Изображения, любая другая папка).
    Параметр name: название папки.
    """
    name = str(name or "").strip()
    if not name:
        return "Не указано название папки."
    try:
        return open_folder_reply(name)
    except Exception as e:
        return f"Ошибка открытия папки: {str(e)}"


def tool_open_last_found() -> str:
    """
    Открывает последний найденный или открытый файл либо папку.
    Используй для «открой его», «открой последний», «открой найденный файл».
    """
    try:
        return open_last_found_reply()
    except Exception as e:
        return f"Ошибка открытия: {str(e)}"


def tool_open_screenshot() -> str:
    """Открывает последний сделанный скриншот в программе просмотра изображений."""
    try:
        return open_last_screenshot_reply()
    except Exception as e:
        return f"Ошибка открытия скриншота: {str(e)}"


MAX_TIMER_SECONDS = 7 * 24 * 3600


def tool_set_timer(seconds: int, label: str = "") -> str:
    """
    Устанавливает таймер на указанное количество секунд.
    Параметр seconds: количество секунд (например, 300 для 5 минут, 60 для 1 минуты).
    Параметр label: текстовое напоминание или причина таймера.
    """
    try:
        if isinstance(seconds, bool):
            return "Длительность таймера должна быть числом секунд."
        try:
            seconds = int(seconds)
        except (TypeError, ValueError, OverflowError):
            return "Длительность таймера должна быть числом секунд."
        if seconds <= 0:
            return "Длительность таймера должна быть положительной."
        if seconds > MAX_TIMER_SECONDS:
            return "Длительность таймера не должна превышать 7 суток."
        ok = start_timer(seconds, label)
        if ok:
            minutes = seconds // 60
            secs = seconds % 60
            parts = []
            if minutes > 0:
                parts.append(f"{minutes} мин")
            if secs > 0:
                parts.append(f"{secs} сек")
            dur_str = " ".join(parts) or f"{seconds} секунд"
            return f"Таймер на {dur_str} запущен."
        return "Не удалось запустить таймер."
    except Exception as e:
        return f"Ошибка установки таймера: {str(e)}"


def tool_cancel_timer() -> str:
    """Отменяет текущий активный таймер."""
    try:
        if internal_cancel_timer():
            return "Таймер успешно отменён."
        return "Нет активного таймера для отмены."
    except Exception as e:
        return f"Ошибка отмены таймера: {str(e)}"


def tool_get_timer_status() -> str:
    """Сообщает, сколько времени осталось до срабатывания активного таймера."""
    try:
        res = get_timer_remaining()
        if res is None:
            return "Активный таймер сейчас не запущен."
        return f"Таймер на паузе. Осталось {format_duration(res)}." if timer_paused() else f"Осталось {format_duration(res)}."
    except Exception as e:
        return f"Ошибка получения статуса таймера: {str(e)}"


def tool_manage_tasks(action: str, task_text: str = "") -> str:
    """
    Управляет списком задач и дел пользователя.
    Параметр action: 'add' (добавить дело), 'list_today', 'list_tomorrow', 'complete' (отметить существующее), 'delete' (удалить существующее).
    Параметр task_text: текст задачи (для add, complete и delete).
    """
    try:
        action = str(action if action is not None else "").lower().strip()
        if action == "add":
            return internal_add_task(task_text) if task_text else "Не указан текст задачи."
        if action in ["list_today", "today"]:
            return get_today_tasks()
        if action in ["list_tomorrow", "tomorrow"]:
            return get_tomorrow_tasks()
        if action == "complete":
            return internal_complete_task(task_text) if task_text else "Не указана задача."
        if action == "delete":
            return internal_delete_task(task_text) if task_text else "Не указана задача."
        return f"Неизвестное действие с задачами: {action}"
    except Exception as e:
        return f"Ошибка при работе со списком задач: {str(e)}"


def tool_get_system_info() -> str:
    """Возвращает статус ПК: время, процессор, ОЗУ, батарею."""
    try:
        cpu = psutil.cpu_percent(interval=0.1)
        mem = psutil.virtual_memory()
        battery = psutil.sensors_battery()
        now = datetime.datetime.now().strftime("%H:%M, %d.%m.%Y")
        info = [
            f"Текущее время: {now}",
            f"Загрузка процессора: {cpu}%",
            f"Использование памяти: {mem.percent}% (свободно {round(mem.available / (1024**3), 1)} ГБ)",
        ]
        if battery:
            plugged = "подключен к сети" if battery.power_plugged else "работает от батареи"
            info.append(f"Батарея: {battery.percent}% ({plugged})")
        return ". ".join(info)
    except Exception as e:
        return f"Ошибка получения системной информации: {str(e)}"


def tool_power_control(action: str) -> str:
    """
    Управление питанием компьютера.
    Параметр action: 'lock' (заблокировать экран).
    """
    try:
        action = str(action if action is not None else "").lower().strip()
        if action in ["lock", "заблокировать"]:
            if lock_windows():
                return "Компьютер заблокирован."
            return "Не удалось заблокировать компьютер."
        if action in ("shutdown", "restart", "выключить", "перезагрузить"):
            return "Не выполнено. Нужна прямая команда пользователя и подтверждение."
        return f"Неизвестное действие питания: {action}"
    except Exception as e:
        return f"Ошибка управления питанием: {str(e)}"


def tool_save_user_memory(category: str, key: str, value: str) -> str:
    """
    Сохраняет важный проверенный факт о пользователе в долговременную память (профиль, предпочтения, важные заметки).
    Параметр category: 'profile', 'preferences', 'important_facts'.
    """
    try:
        res = memory_manager.remember_fact(category, key, value)
        _sync_gemini_session(reset_chat=False)
        return res
    except Exception as e:
        return f"Не удалось сохранить факт: {str(e)}"


def tool_recall_user_memory(query: str = "") -> str:
    """Возвращает всё, что ассистент помнит о пользователе из долговременной памяти."""
    return memory_manager.get_all_facts_summary()


def tool_forget_user_memory(key: str) -> str:
    """Удаляет факт о пользователе из долговременной памяти."""
    try:
        res = memory_manager.forget_fact(key)
        _sync_gemini_session(reset_chat=False)
        return res
    except Exception as e:
        return f"Не удалось удалить факт: {str(e)}"


def tool_clear_dialog_history() -> str:
    """Очищает краткосрочную память текущего диалога (забывает недавнюю беседу)."""
    memory_manager.clear_short_term()
    _sync_gemini_session(reset_chat=True)
    return "Краткосрочная история текущей беседы очищена."


ALL_TOOLS = [
    tool_launch_app,
    tool_close_app,
    tool_get_running_apps,
    tool_search_files,
    tool_open_folder,
    tool_open_last_found,
    tool_get_weather,
    tool_web_search,
    tool_open_website,
    tool_open_youtube,
    tool_open_music,
    tool_media_control,
    tool_volume_control,
    tool_take_screenshot,
    tool_open_screenshot,
    tool_set_timer,
    tool_cancel_timer,
    tool_get_timer_status,
    tool_manage_tasks,
    tool_get_system_info,
    tool_power_control,
    tool_save_user_memory,
    tool_recall_user_memory,
    tool_forget_user_memory,
    tool_clear_dialog_history,
]

TOOL_DISPATCHER = {
    "tool_launch_app": lambda args: tool_launch_app(args.get("app_name", "")),
    "tool_close_app": lambda args: tool_close_app(args.get("app_name", "")),
    "tool_get_running_apps": lambda args: tool_get_running_apps(),
    "tool_search_files": lambda args: tool_search_files(args.get("query", "")),
    "tool_open_folder": lambda args: tool_open_folder(args.get("name", "")),
    "tool_open_last_found": lambda args: tool_open_last_found(),
    "tool_get_weather": lambda args: tool_get_weather(args.get("city", "")),
    "tool_web_search": lambda args: tool_web_search(args.get("query", "")),
    "tool_open_website": lambda args: tool_open_website(args.get("site", "")),
    "tool_open_youtube": lambda args: tool_open_youtube(args.get("query", "")),
    "tool_open_music": lambda args: tool_open_music(),
    "tool_media_control": lambda args: tool_media_control(args.get("action", "")),
    "tool_volume_control": lambda args: tool_volume_control(
        args.get("action", ""), args.get("percent")
    ),
    "tool_take_screenshot": lambda args: tool_take_screenshot(),
    "tool_open_screenshot": lambda args: tool_open_screenshot(),
    "tool_set_timer": lambda args: tool_set_timer(args.get("seconds", 60), args.get("label", "")),
    "tool_cancel_timer": lambda args: tool_cancel_timer(),
    "tool_get_timer_status": lambda args: tool_get_timer_status(),
    "tool_manage_tasks": lambda args: tool_manage_tasks(args.get("action", ""), args.get("task_text", "")),
    "tool_get_system_info": lambda args: tool_get_system_info(),
    "tool_power_control": lambda args: tool_power_control(args.get("action", "")),
    "tool_save_user_memory": lambda args: tool_save_user_memory(
        args.get("category", "important_facts"), args.get("key", ""), args.get("value", "")
    ),
    "tool_recall_user_memory": lambda args: tool_recall_user_memory(args.get("query", "")),
    "tool_forget_user_memory": lambda args: tool_forget_user_memory(args.get("key", "")),
    "tool_clear_dialog_history": lambda args: tool_clear_dialog_history(),
}

OPENAI_TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "tool_launch_app",
            "description": "Запускает программу, игру или приложение (блокнот, браузер, paint, телеграм, steam и др.) либо открывает параметры Windows (настройки, настройки звука).",
            "parameters": {
                "type": "object",
                "properties": {"app_name": {"type": "string", "description": "Название приложения"}},
                "required": ["app_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_close_app",
            "description": "Закрывает программу или окно приложения.",
            "parameters": {
                "type": "object",
                "properties": {"app_name": {"type": "string", "description": "Название программы для закрытия"}},
                "required": ["app_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_get_running_apps",
            "description": "Возвращает список запущенных программ и открытых окон.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_search_files",
            "description": "Ищет файлы и папки на компьютере по имени в пользовательских папках.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Имя файла или папки либо его часть"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_open_folder",
            "description": "Открывает папку в Проводнике по названию: Документы, Загрузки, Рабочий стол, Изображения или любая другая папка.",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string", "description": "Название папки"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_open_last_found",
            "description": "Открывает последний найденный (через поиск) или открытый файл либо папку. Вызывай, когда пользователь говорит «открой его», «открой последний», «открой найденный файл» после поиска.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_get_weather",
            "description": "Возвращает погоду в указанном городе сейчас и прогноз на завтра.",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string", "description": "Название города"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_web_search",
            "description": "Ищет информацию в интернете через браузер.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Поисковый запрос"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_open_website",
            "description": "Открывает сайт в браузере по названию (вк, ютуб, википедия, гитхаб и т.д.) или домену/URL.",
            "parameters": {
                "type": "object",
                "properties": {"site": {"type": "string", "description": "Название сайта, домен или https-адрес"}},
                "required": ["site"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_open_youtube",
            "description": "Открывает YouTube или ищет видео.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Тема или название видео"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_open_music",
            "description": "Открывает музыкальный сервис.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_media_control",
            "description": "Управление музыкой: 'play_pause', 'next', 'previous'.",
            "parameters": {
                "type": "object",
                "properties": {"action": {"type": "string", "enum": ["play_pause", "next", "previous"]}},
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_volume_control",
            "description": (
                "Управление громкостью звука: 'up' (громче), 'down' (тише), 'mute' (выключить звук), "
                "'unmute' (включить звук), 'set' (поставить уровень в процентах), "
                "'add' (прибавить проценты), 'sub' (убавить проценты)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["up", "down", "mute", "unmute", "set", "add", "sub"],
                    },
                    "percent": {
                        "type": "integer",
                        "description": "Проценты громкости (0–100) для set, add и sub.",
                    },
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_take_screenshot",
            "description": "Делает снимок экрана (скриншот).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_open_screenshot",
            "description": "Открывает последний сделанный скриншот (когда просят открыть или показать скриншот).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_set_timer",
            "description": "Устанавливает таймер на указанное количество секунд.",
            "parameters": {
                "type": "object",
                "properties": {
                    "seconds": {"type": "integer", "description": "Количество секунд"},
                    "label": {"type": "string", "description": "Заметка к таймеру"},
                },
                "required": ["seconds"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_cancel_timer",
            "description": "Отменяет активный таймер.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_get_timer_status",
            "description": "Сообщает оставшееся время таймера.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_manage_tasks",
            "description": "Управление списком задач: 'add', 'list_today', 'list_tomorrow', 'complete', 'delete'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["add", "list_today", "list_tomorrow", "complete", "delete"]},
                    "task_text": {"type": "string", "description": "Текст задачи"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_get_system_info",
            "description": "Возвращает статус компьютера: время, процессор, ОЗУ, батарею.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_power_control",
            "description": "Управление питанием: 'lock'.",
            "parameters": {
                "type": "object",
                "properties": {"action": {"type": "string", "enum": ["lock"]}},
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_save_user_memory",
            "description": "Сохраняет важный проверенный факт о пользователе в долговременную память.",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "enum": ["profile", "preferences", "important_facts"]},
                    "key": {"type": "string", "description": "Название факта"},
                    "value": {"type": "string", "description": "Значение факта"},
                },
                "required": ["key", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_recall_user_memory",
            "description": "Возвращает всё, что ассистент помнит о пользователе из долговременной памяти.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_forget_user_memory",
            "description": "Удаляет факт о пользователе из долговременной памяти.",
            "parameters": {
                "type": "object",
                "properties": {"key": {"type": "string", "description": "Название или ключевое слово факта"}},
                "required": ["key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_clear_dialog_history",
            "description": "Очищает краткосрочную память текущего диалога.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]
