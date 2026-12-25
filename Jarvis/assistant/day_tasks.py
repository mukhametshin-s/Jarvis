"""Задания по дням и расписание напоминаний.

Задания хранятся в tasks.json (тот же файл, что и раньше). Новые поля:
  id        — короткий идентификатор для чекбокса в окне;
  day       — дата ГГГГ-ММ-ДД; у старых заданий её нет и они считаются сегодняшними;
  remind_at — ГГГГ-ММ-ДДTчч:мм, когда напомнить; после напоминания поле очищается;
  done / done_at — выполненное задание больше не активно и не напоминает.
Функции здесь чистые: они получают список и возвращают новый, сохраняет его вызывающий код.
"""

import uuid
from datetime import date, datetime

MAX_TASK_LEN = 300


def today_iso(now=None):
    return (now or datetime.now()).date().isoformat()


def task_day(task, today):
    """День задания как date. У старых заданий без поля day — сегодня."""
    raw = task.get("day")
    if not raw:
        return today
    try:
        return date.fromisoformat(str(raw))
    except ValueError:
        return today


def is_active(task):
    return not task.get("done", False)


def active_on(tasks, day, today):
    return [task for task in tasks if is_active(task) and task_day(task, today) == day]


def _local_naive(value):
    """Приводит aware datetime к локальному naive, как хранятся задачи приложения."""
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=None)
    try:
        return value.astimezone().replace(tzinfo=None)
    except (OverflowError, ValueError):
        # Крайняя дата с offset может не помещаться в локальную зону.
        # Сохраняем wall time вместо ошибки в фоновом цикле напоминаний.
        return value.replace(tzinfo=None)


def reminder_of(task):
    """Локальный datetime напоминания или None."""
    raw = task.get("remind_at")
    if not raw:
        return None
    try:
        return _local_naive(datetime.fromisoformat(str(raw)))
    except (ValueError, OverflowError):
        return None


def ensure_ids(tasks):
    """Старым заданиям без id выдаёт идентификатор. Возвращает True, если что-то изменилось."""
    changed = False
    for task in tasks:
        if not task.get("id"):
            task["id"] = uuid.uuid4().hex[:12]
            changed = True
    return changed


def new_task(text, day, remind_at=None, now=None):
    now = now or datetime.now()
    task = {
        "id": uuid.uuid4().hex[:12],
        "text": str(text).strip()[:MAX_TASK_LEN],
        "created": now.isoformat(timespec="minutes"),
        "day": day.isoformat(),
        "done": False,
    }
    if remind_at is not None:
        task["remind_at"] = remind_at.isoformat(timespec="minutes")
    return task


def find_by_id(tasks, task_id):
    for task in tasks:
        if task.get("id") == task_id:
            return task
    return None


def complete(task, now=None):
    """Отмечает задание выполненным и очищает его напоминание."""
    task["done"] = True
    task["done_at"] = (now or datetime.now()).isoformat(timespec="minutes")
    task.pop("remind_at", None)
    return task


def due_reminders(tasks, now):
    """Задания, у которых время напоминания уже наступило. Выполненные не напоминают."""
    now = _local_naive(now)
    result = []
    for task in tasks:
        when = reminder_of(task)
        if when is not None and is_active(task) and when <= now:
            result.append(task)
    return result


def clear_fired(tasks, fired_ids):
    """После озвучивания напоминание снимаем: повтор не нужен, задание остаётся активным."""
    for task in tasks:
        if task.get("id") in fired_ids:
            task.pop("remind_at", None)
