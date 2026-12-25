"""Jarvis 1.2.9: файлы и папки по имени, задания по дням, напоминания о заданиях."""

import json
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import config
from assistant import commands, day_tasks, file_ops, ru_time
from assistant.reply import Reply, spoken_text

T = date(2026, 12, 24)  # «сегодня» во всех тестах времени


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.tasks_dir = self.root / "config"
        self.tasks_dir.mkdir()
        self.started = []
        self.recycled = []
        patches = [
            patch.object(config, "TASKS_FILE", self.tasks_dir / "tasks.json"),
            patch.object(config, "CONFIG_DIR", self.tasks_dir),
            patch.object(commands, "SEARCH_ROOTS", [self.root / "search"]),
            patch.object(file_ops, "wide_search_roots", lambda: []),
            patch.object(commands, "_startfile", lambda path: self.started.append(path) or True),
            patch.object(commands, "_move_to_recycle_bin", lambda path: self.recycled.append(path) or True),
            patch.object(commands, "_last_found", None),
            patch.object(commands, "_last_found_time", 0.0),
            patch.object(commands, "_pending_delete", None),
            patch.object(commands, "_last_list", []),
            patch.object(commands, "_last_list_time", 0.0),
            patch.object(commands, "_pending_rename", None),
            patch.object(commands, "_pending_rename_time", 0.0),
            patch.object(commands, "_pending_reminder", None),
            patch.object(commands, "_pending_reminder_time", 0.0),
            patch.object(commands, "_last_screenshot", None),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        (self.root / "search").mkdir()
        self.search = self.root / "search"

    def make_dirs(self, *relative):
        paths = []
        for rel in relative:
            path = self.search / rel
            path.mkdir(parents=True, exist_ok=True)
            paths.append(path)
        return paths

    def make_file(self, relative, text="x"):
        path = self.search / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def stored_tasks(self):
        return json.loads((self.tasks_dir / "tasks.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- парсинг времени и дат

class RuTime(unittest.TestCase):
    def test_time_phrases(self):
        cases = {
            "в 3 вечера": (15, 0), "в 3 дня": (15, 0), "в 3 утра": (3, 0), "в 12 ночи": (0, 0),
            "в 12 дня": (12, 0), "в 15": (15, 0), "в 15:00": (15, 0), "в 15:30": (15, 30),
            "в половине четвёртого": (15, 30), "в половине четвертого вечера": (15, 30),
            "в девять вечера": (21, 0), "в восемь тридцать вечера": (20, 30), "в 7 утра": (7, 0),
            "в полдень": (12, 0), "в полночь": (0, 0), "в час дня": (13, 0), "в 3 часа дня": (15, 0),
            "в 18.45": (18, 45), "в пятнадцать ноль ноль": (15, 0), "в 8": (8, 0),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(ru_time.parse_time_ru(text), expected)

    def test_not_a_time(self):
        for text in ("привет", "в 25", "купить хлеб", ""):
            self.assertIsNone(ru_time.parse_time_ru(text), text)

    def test_invalid_numeric_minutes_are_rejected(self):
        for text in ("в 15:75", "в 3:75 вечера", "в 15:5", "в 15:005", "в 15:30:45", "в 15:-1", "в 15:abc",
                     "abc15:30", "abc15", "x15:30", "15:30abc"):
            with self.subTest(text=text):
                self.assertIsNone(ru_time.parse_time_ru(text))

    def test_bare_numeric_clock_is_24h(self):
        for text in ("03:00", "3:00", "03.00", "3.00", "03:00 на завтра"):
            with self.subTest(text=text):
                self.assertEqual(ru_time.parse_time_ru(text), (3, 0))
        self.assertEqual(ru_time.parse_time_ru("в 3:00"), (15, 0))
        self.assertEqual(ru_time.parse_time_ru("в 3:00", literal_24h=True), (3, 0))
        self.assertEqual(ru_time.parse_time_ru("03:00 вечера"), (15, 0))

    def test_half_first_uses_morning_evening_context(self):
        cases = {
            "в половине первого": (12, 30),
            "в половине первого дня": (12, 30),
            "в половине первого вечера": (12, 30),
            "в половине первого утра": (0, 30),
            "в половине первого ночи": (0, 30),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(ru_time.parse_time_ru(text), expected)

    def test_time_before_date_is_not_confused_with_date(self):
        self.assertEqual(ru_time.parse_time_ru("в 15:30 на 25 декабря"), (15, 30))
        self.assertEqual(ru_time.parse_time_ru("в 15:30 в пятницу"), (15, 30))
        self.assertEqual(ru_time.parse_time_ru("в 15 на 25 декабря"), (15, 0))

    def test_date_phrases_and_task_text_kept(self):
        self.assertEqual(ru_time.parse_date_ru("Купить хлеб на завтра", T), (T + timedelta(1), "Купить хлеб"))
        self.assertEqual(ru_time.parse_date_ru("на 25 декабря Позвонить Ивану", T),
                         (date(2026, 12, 25), "Позвонить Ивану"))
        self.assertEqual(ru_time.parse_date_ru("В пятницу Позвонить", T), (date(2026, 12, 25), "Позвонить"))
        self.assertEqual(ru_time.parse_date_ru("25.12.2027 Отчёт", T), (date(2027, 12, 25), "Отчёт"))
        self.assertEqual(ru_time.parse_date_ru("на 3 января", T)[0], date(2027, 1, 3))
        self.assertEqual(ru_time.parse_date_ru("Отчёт", T), (None, "Отчёт"))

    def test_describe_date(self):
        self.assertEqual(ru_time.describe_date(T, T), "на сегодня")
        self.assertEqual(ru_time.describe_date(T + timedelta(1), T), "на завтра")
        self.assertEqual(ru_time.describe_date(date(2026, 12, 30), T), "в среду")
        self.assertEqual(ru_time.describe_date(date(2027, 1, 3), T), "на 3 января")
        self.assertEqual(ru_time.day_label(T + timedelta(1), T), "Завтра")


# ---------------------------------------------------------------- Reply и поиск

class ReplyAndSearch(Base):
    def test_reply_is_str_with_separate_spoken_text(self):
        reply = Reply("Показано", spoken="Озвучено")
        self.assertEqual(reply, "Показано")
        self.assertEqual(spoken_text(reply), "Озвучено")
        self.assertEqual(spoken_text("обычный"), "обычный")

    def test_find_folder_lists_all_matches_numbered(self):
        self.make_dirs("A/minecraft", "B/minecraft", "C/minecraft")
        reply = commands.handle_command("найди папку minecraft")
        self.assertIn("1. minecraft — в папке A", reply)
        self.assertIn("3. minecraft — в папке C", reply)
        self.assertIn("Нашла 3 папки", reply)

    def test_spoken_list_has_names_and_numbers_only(self):
        self.make_dirs(*[f"d{i}/minecraft" for i in range(10)])
        reply = commands.handle_command("найди папку minecraft")
        spoken = spoken_text(reply)
        self.assertIn("1. minecraft.", spoken)
        self.assertIn("10. minecraft.", spoken)
        self.assertNotIn(str(self.search), spoken)
        self.assertNotIn("/", spoken)
        self.assertIn("Нашла 10 папок", spoken)

    def test_spoken_list_is_capped_with_rest_notice(self):
        self.make_dirs(*[f"d{i}/minecraft" for i in range(12)])
        spoken = spoken_text(commands.handle_command("найди папку minecraft"))
        self.assertIn("И ещё 2", spoken)
        self.assertNotIn("12. minecraft.", spoken)

    def test_single_folder_still_opens(self):
        (folder,) = self.make_dirs("Проекты/jarvis")
        self.assertIn("Открываю", commands.handle_command("найди папку jarvis"))
        self.assertEqual(self.started, [str(folder)])

    def test_standard_place_tail_is_not_part_of_name(self):
        (folder,) = self.make_dirs("Документы/minecraft")
        reply = commands.handle_command("найди папку minecraft в документах")
        self.assertIn("Открываю", reply)
        self.assertEqual(self.started, [str(folder)])

    def test_find_file_single_and_all_kinds(self):
        self.make_file("Документы/Пятница.txt")
        self.assertIn("Нашёл", commands.handle_command("найди файл Пятница"))
        self.make_dirs("Пятница папка")
        everything = commands.handle_command("найди все Пятница")
        self.assertIn("Нашла 2 объекта", everything)

    def test_plural_file_kind_is_not_split_into_name(self):
        self.make_file("A/minecraft.txt")
        self.make_file("B/minecraft.doc")
        reply = commands.handle_command("найди файлы minecraft")
        self.assertIn("Нашла 2 файла", reply)
        self.assertNotIn("ы minecraft", reply)

    def test_generic_local_search_also_has_numbered_list(self):
        self.make_dirs("A/minecraft")
        wide = self.root / "wide"
        (wide / "B" / "minecraft").mkdir(parents=True)
        with patch.object(file_ops, "wide_search_roots", lambda: [wide]):
            reply = commands.handle_command("найди мой minecraft")
        self.assertIn("Нашла 2 папки", reply)
        self.assertIn("1. minecraft", reply)
        self.assertIn("2. minecraft", reply)

    def test_not_found(self):
        self.assertIn("Не нашла папку", commands.handle_command("найди папку несуществующая"))

    def test_skip_dirs_and_depth_limit(self):
        self.make_dirs("node_modules/minecraft")
        self.assertEqual(commands.handle_command("найди папку minecraft"), "Не нашла папку minecraft.")
        deep = "/".join(["x"] * (file_ops.MAX_DEPTH + 2)) + "/minecraft"
        self.make_dirs(deep)
        self.assertEqual(file_ops.find_by_name("minecraft", [self.search]), [])

    def test_wide_search_runs_only_when_standard_places_empty(self):
        wide = self.root / "wide"
        (wide / "deep").mkdir(parents=True)
        (wide / "deep" / "minecraft").mkdir()
        with patch.object(file_ops, "wide_search_roots", lambda: [wide]):
            reply = commands.handle_command("найди папку minecraft")
        self.assertIn("Открываю", reply)

    def test_wide_search_combines_standard_matches_and_substrings(self):
        self.make_dirs("standard/minecraft launcher")
        wide = self.root / "wide"
        (wide / "deep" / "minecraft").mkdir(parents=True)
        with patch.object(file_ops, "wide_search_roots", lambda: [wide]):
            reply = commands.handle_command("найди папку minecraft")
        self.assertIn("Нашла 2 папки", reply)
        self.assertIn("1. minecraft", reply)
        self.assertIn("2. minecraft", reply)


# ---------------------------------------------------------------- выбор по номеру

class SelectionByNumber(Base):
    def setUp(self):
        super().setUp()
        self.folders = self.make_dirs("A/minecraft", "B/minecraft", "C/minecraft")
        commands.handle_command("найди папку minecraft")

    def test_open_second_word_and_digit_forms(self):
        self.assertIn("Открываю папку minecraft", commands.handle_command("открой вторую"))
        self.assertEqual(self.started[-1], str(self.folders[1]))
        commands.handle_command("открой папку номер 3")
        self.assertEqual(self.started[-1], str(self.folders[2]))

    def test_number_out_of_range(self):
        self.assertIn("В списке всего 3", commands.handle_command("открой десятую"))

    def test_delete_first_needs_confirmation(self):
        reply = commands.handle_command("удали первую")
        self.assertIn("в корзину", reply)
        self.assertEqual(self.recycled, [])
        self.assertIn("Готово", commands.handle_command("да"))
        self.assertEqual(self.recycled, [self.folders[0]])

    def test_delete_cancelled(self):
        commands.handle_command("удали первую")
        self.assertEqual(commands.handle_command("нет"), "Хорошо, не удаляю.")
        self.assertEqual(self.recycled, [])
        self.assertTrue(self.folders[0].exists())

    def test_rename_second(self):
        reply = commands.handle_command("переименуй вторую в Отчёты")
        self.assertIn("Переименовала", reply)
        self.assertFalse(self.folders[1].exists())
        self.assertTrue((self.folders[1].parent / "Отчёты").is_dir())
        # список обновлён: «открой вторую» открывает новую папку
        commands.handle_command("открой вторую")
        self.assertEqual(self.started[-1], str(self.folders[1].parent / "Отчёты"))

    def test_rename_second_without_name_asks_then_renames(self):
        reply = commands.handle_command("переименуй вторую")
        self.assertIn("новое имя", reply.lower())
        self.assertTrue(self.folders[1].exists())
        reply = commands.handle_command("в Отчёты 15")
        self.assertIn("Переименовала", reply)
        self.assertTrue((self.folders[1].parent / "Отчёты 15").is_dir())
        commands.handle_command("открой вторую")
        self.assertEqual(self.started[-1], str(self.folders[1].parent / "Отчёты 15"))

    def test_rename_selection_can_be_cancelled(self):
        commands.handle_command("переименуй вторую")
        self.assertEqual(commands.handle_command("отмена"), "Хорошо, не переименовываю.")
        self.assertTrue(self.folders[1].exists())
        self.assertIsNone(commands._pending_rename)

    def test_missing_item_reports_gone(self):
        self.folders[0].rmdir()
        self.assertIn("уже нет", commands.handle_command("открой первую"))


class CaseAndKinds(Base):
    def test_new_name_keeps_case(self):
        old = self.make_file("Док/старый.txt")
        commands.handle_command("Переименуй Файл Старый в Отчёт 2024.txt")
        self.assertTrue((old.parent / "Отчёт 2024.txt").exists())

    def test_uppercase_command_words_and_kind(self):
        self.make_dirs("Проекты/Minecraft")
        self.assertIn("Открываю папку Minecraft", commands.handle_command("Найди Папку minecraft"))
        path = self.make_file("Док/Пятница.txt")
        commands.handle_command("Удали Файл Пятница.txt")
        commands.handle_command("да")
        self.assertEqual(self.recycled, [path])


class DeleteAndRenameByName(Base):
    def test_delete_file_by_name_with_confirmation(self):
        path = self.make_file("Док/Пятница.txt")
        self.assertIn("Удалить файл Пятница.txt", commands.handle_command("удали файл Пятница.txt"))
        self.assertEqual(self.recycled, [])
        commands.handle_command("да")
        self.assertEqual(self.recycled, [path])

    def test_delete_missing_name(self):
        self.assertIn("Не нашла", commands.handle_command("удали файл ничего"))

    def test_rename_by_name(self):
        old = self.make_file("Док/старый.txt")
        reply = commands.handle_command("переименуй файл старый в новый.txt")
        self.assertIn("Переименовала", reply)
        self.assertFalse(old.exists())
        self.assertTrue((old.parent / "новый.txt").exists())

    def test_rename_target_busy(self):
        old = self.make_file("Док/a.txt")
        self.make_file("Док/b.txt")
        reply = commands.handle_command("переименуй файл a.txt в b.txt")
        self.assertIn("уже есть", reply)
        self.assertTrue(old.exists())

    def test_rename_invalid_characters(self):
        old = self.make_file("Док/a.txt")
        self.assertIn("недопустимые символы", commands.handle_command("переименуй файл a.txt в б/в"))
        self.assertTrue(old.exists())

    def test_rename_case_only_is_allowed(self):
        old = self.make_file("Док/Отчет.txt")
        ok, target, message = file_ops.rename_path(old, "отчет.txt")
        self.assertTrue(ok, message)

    def test_path_request_full_path_only_when_asked(self):
        path = self.make_file("Проекты/Пятница.txt")
        reply = commands.handle_command("где лежит пятница")
        self.assertIn(str(path), reply)
        self.assertIn(str(path), spoken_text(reply))
        self.make_file("Другое/Пятница.doc")
        many = commands.handle_command("найди путь к файлу пятница")
        self.assertIn(str(self.search), str(many))
        self.assertNotIn(str(self.search), spoken_text(many))
        with_kind = commands.handle_command("где лежит файл пятница")
        self.assertIn(str(self.search), str(with_kind))


# ---------------------------------------------------------------- задания по дням

class DayTasks(Base):
    def test_add_for_tomorrow_and_lists_by_day(self):
        reply = commands.handle_command("добавь задачу купить молоко на завтра")
        self.assertIn("на завтра", reply)
        self.assertIn("Во сколько напомнить", reply)
        commands.handle_command("без напоминания")
        today = commands.list_day_tasks(0)
        tomorrow = commands.list_day_tasks(1)
        self.assertEqual(today["tasks"], [])
        self.assertEqual([t["text"] for t in tomorrow["tasks"]], ["купить молоко"])
        self.assertEqual(tomorrow["label"], "Завтра")
        self.assertEqual(tomorrow["day"], (datetime.now().date() + timedelta(1)).isoformat())

    def test_day_offset_is_normalized(self):
        today = commands.list_day_tasks(0)
        negative = commands.list_day_tasks(-5)
        self.assertEqual(negative["offset"], 0)
        self.assertEqual(negative["day"], today["day"])
        invalid = commands.list_day_tasks("not-a-number")
        self.assertEqual(invalid["offset"], 0)
        self.assertEqual(invalid["day"], today["day"])
        for value in (True, 1.5, float("inf")):
            with self.subTest(value=value):
                normalized = commands.list_day_tasks(value)
                self.assertEqual(normalized["offset"], 0)
                self.assertEqual(normalized["day"], today["day"])
        for value in (10 ** 1000, 1000):
            with self.subTest(value=value):
                self.assertEqual(commands.list_day_tasks(value)["offset"], 30)

    def test_timezone_aware_reminder_does_not_break_due_check(self):
        task = {"id": "aware", "text": "тест", "done": False,
                "remind_at": "2026-01-01T10:00:00+03:00"}
        when = day_tasks.reminder_of(task)
        self.assertIsNone(when.tzinfo)
        self.assertEqual(day_tasks.due_reminders([task], when), [task])
        self.assertEqual(day_tasks.due_reminders([task], when - timedelta(seconds=1)), [])

    def test_legacy_tasks_without_day_are_today(self):
        (self.tasks_dir / "tasks.json").write_text(
            json.dumps([{"text": "старая", "created": "2026-01-01T10:00", "done": False}]), encoding="utf-8")
        data = commands.list_day_tasks(0)
        self.assertEqual([t["text"] for t in data["tasks"]], ["старая"])
        self.assertTrue(data["tasks"][0]["id"])  # id выдан и сохранён

    def test_voice_task_keeps_original_case(self):
        commands.handle_command("добавь задачу Позвонить Ивану на завтра")
        commands.handle_command("без напоминания")
        self.assertEqual(self.stored_tasks()[0]["text"], "Позвонить Ивану")

    def test_checkbox_completes_and_speaks_phrase(self):
        commands.handle_command("добавь задачу полить цветы на завтра")
        commands.handle_command("без напоминания")
        task_id = commands.list_day_tasks(1)["tasks"][0]["id"]
        reply = commands.complete_task_by_id(task_id)
        self.assertEqual(reply, "Задание полить цветы выполнено.")
        self.assertEqual(spoken_text(reply), "Задание полить цветы выполнено.")
        self.assertEqual(commands.list_day_tasks(1)["tasks"], [])
        self.assertIsNone(commands.complete_task_by_id(task_id))  # повторная отметка — ничего

    def test_voice_completion_uses_same_phrase(self):
        commands.handle_command("добавь задачу купить хлеб")
        commands.handle_command("без напоминания")
        self.assertEqual(commands.handle_command("отметь задачу купить хлеб выполненной"),
                         "Задание купить хлеб выполнено.")

    def test_manual_add_from_panel(self):
        result = commands.add_task_from_panel("сходить в банк", (T + timedelta(1)).isoformat(), "15:00")
        self.assertTrue(result["ok"])
        self.assertEqual(commands.add_task_from_panel("   ", "", "")["ok"], False)
        self.assertEqual(commands.add_task_from_panel("x", "", "25 часов")["ok"], False)
        self.assertEqual(commands.add_task_from_panel("x", "", "15:75")["ok"], False)
        self.assertEqual(commands.add_task_from_panel("x", "", "15:5")["ok"], False)
        stored = self.stored_tasks()[0]
        self.assertEqual(stored["text"], "сходить в банк")
        self.assertTrue(stored["remind_at"].endswith("T15:00"))

    def test_panel_time_is_literal_24h(self):
        result = commands.add_task_from_panel("ночная задача", T.isoformat(), "03:00")
        self.assertTrue(result["ok"])
        self.assertTrue(self.stored_tasks()[0]["remind_at"].endswith("T03:00"))

    def test_today_list_text_unchanged(self):
        commands.add_task("сегодняшняя задача")
        with patch.object(commands, "_pending_reminder", None):
            text = commands.get_today_tasks()
        self.assertTrue(text.startswith("У тебя 1 активная задача."), text)
        self.assertIn("сегодняшняя задача", text)

    def test_tasks_survive_restart(self):
        commands.add_task_from_panel("сохранить", T.isoformat(), "")
        loaded = config.load_tasks()  # «перезапуск»: читаем файл заново
        self.assertEqual(loaded[0]["text"], "сохранить")


# ---------------------------------------------------------------- напоминания

class Reminders(Base):
    def test_question_after_add_and_time_answer(self):
        commands.handle_command("добавь задачу позвонить маме на завтра")
        reply = commands.handle_command("в 3 вечера")
        self.assertEqual(reply, "Хорошо, напомню на завтра в 15:00.")
        task = self.stored_tasks()[0]
        self.assertEqual(task["day"], (datetime.now().date() + timedelta(1)).isoformat())
        self.assertTrue(task["remind_at"].endswith("T15:00"))

    def test_reminder_answer_half_past_and_minutes(self):
        commands.handle_command("добавь задачу тест на завтра")
        commands.handle_command("в половине четвёртого")
        self.assertTrue(self.stored_tasks()[0]["remind_at"].endswith("T15:30"))

    def test_no_reminder_answer(self):
        commands.handle_command("добавь задачу без времени на завтра")
        self.assertEqual(commands.handle_command("нет"), "Хорошо, без напоминания.")
        self.assertNotIn("remind_at", self.stored_tasks()[0])

    def test_invalid_time_keeps_question_and_does_not_save(self):
        commands.handle_command("добавь задачу тест на завтра")
        reply = commands.handle_command("в 15:75")
        self.assertIn("Не поняла время", reply)
        self.assertNotIn("remind_at", self.stored_tasks()[0])
        self.assertIsNotNone(commands._pending_reminder)
        self.assertEqual(commands.handle_command("в 15:30"), "Хорошо, напомню на завтра в 15:30.")

    def test_other_command_cancels_question(self):
        commands.handle_command("добавь задачу что-то на завтра")
        self.assertIsNone(commands.handle_command("открой их"))  # уходит дальше, вопрос снят
        self.assertIsNone(commands._pending_reminder)

    def test_before_and_after_reminder_time(self):
        when = datetime(2026, 12, 25, 15, 0)
        task = day_tasks.new_task("позвонить", date(2026, 12, 25), remind_at=when)
        tasks = [task]
        self.assertEqual(day_tasks.due_reminders(tasks, datetime(2026, 12, 25, 14, 59)), [])
        self.assertEqual([t["id"] for t in day_tasks.due_reminders(tasks, when)], [task["id"]])
        # приложение открыто позже: напоминание сразу при проверке
        self.assertEqual(len(day_tasks.due_reminders(tasks, datetime(2026, 12, 25, 18, 40))), 1)

    def test_pop_delivers_once_and_clears_schedule(self):
        commands.add_task_from_panel("ответить", "2026-12-25", "15:00")
        past = datetime(2026, 12, 25, 16, 0)
        due = commands.pop_due_reminders(past)
        self.assertEqual([t["text"] for t in due], ["ответить"])
        self.assertEqual(spoken_text(commands.reminder_message(due[0])), "Напоминаю: ответить.")
        self.assertEqual(commands.pop_due_reminders(past), [])  # второй раз не напоминает
        stored = self.stored_tasks()[0]
        self.assertNotIn("remind_at", stored)
        self.assertFalse(stored["done"])  # задание осталось активным

    def test_completed_task_does_not_remind(self):
        commands.add_task_from_panel("сделано", "2026-12-25", "15:00")
        task_id = self.stored_tasks()[0]["id"]
        commands.complete_task_by_id(task_id)
        self.assertEqual(commands.pop_due_reminders(datetime(2026, 12, 25, 16, 0)), [])
        self.assertNotIn("remind_at", self.stored_tasks()[0])

    def test_reminder_survives_restart(self):
        commands.add_task_from_panel("после перезапуска", "2026-12-25", "15:00")
        # новый запуск: данные читаются из файла заново
        due = commands.pop_due_reminders(datetime(2026, 12, 25, 15, 30))
        self.assertEqual([t["text"] for t in due], ["после перезапуска"])

    def test_completed_task_clears_reminder_field(self):
        task = day_tasks.new_task("x", date(2026, 12, 25), remind_at=datetime(2026, 12, 25, 15))
        day_tasks.complete(task)
        self.assertNotIn("remind_at", task)

    def test_legacy_due_task_does_not_clear_future_schedule(self):
        past = datetime(2026, 12, 25, 16, 0)
        future = datetime(2026, 12, 26, 16, 0)
        (self.tasks_dir / "tasks.json").write_text(json.dumps([
            {"text": "due", "remind_at": past.isoformat(timespec="minutes"), "done": False},
            {"text": "future", "remind_at": future.isoformat(timespec="minutes"), "done": False},
        ]), encoding="utf-8")
        due = commands.pop_due_reminders(past)
        self.assertEqual([task["text"] for task in due], ["due"])
        stored = self.stored_tasks()
        self.assertNotIn("remind_at", stored[0])
        self.assertEqual(stored[1]["remind_at"], future.isoformat(timespec="minutes"))
        self.assertTrue(all(task.get("id") for task in stored))


class GuiWiring(unittest.TestCase):
    def test_tasks_button_and_api_names(self):
        html = (Path(__file__).resolve().parent.parent / "gui" / "index.html").read_text(encoding="utf-8")
        for needle in ('id="tasksBtn"', 'title="Задания"', 'id="tasksModal"', "toggle_day_task",
                       "get_day_tasks", "add_day_task", "Сегодня", "Завтра", '<svg viewBox="0 0 24 24"'):
            self.assertIn(needle, html)


if __name__ == "__main__":
    unittest.main()
