import json
from datetime import datetime

from config import CONFIG_DIR, atomic_write_json, backup_broken_file, locked


SHORT_TERM_FILE = CONFIG_DIR / "dialog_history.json"
LONG_TERM_FILE = CONFIG_DIR / "user_memory.json"

DEFAULT_LONG_TERM_MEMORY = {
    "profile": {},
    "preferences": {},
    "important_facts": {},
    "last_updated": ""
}

MAX_FACTS_PER_CATEGORY = 50
MAX_FACT_KEY_LEN = 200
MAX_FACT_VALUE_LEN = 500


class MemoryManager:
    """
    Менеджер двухуровневой памяти голосового ассистента:
    1. Краткосрочная память (Short-Term): скользящая история последних N реплик диалога.
    2. Долгосрочная память (Long-Term): только важные и проверенные факты о пользователе
       (предпочтения, профиль, важные заметки), защищенная от переполнения и шума.
    """

    def __init__(self, max_short_term_turns: int = 12):
        self.max_short_term_turns = max_short_term_turns

    @locked
    def _ensure_memory_files(self):
        if not LONG_TERM_FILE.exists():
            self._save_json(LONG_TERM_FILE, DEFAULT_LONG_TERM_MEMORY)
        if not SHORT_TERM_FILE.exists():
            self._save_json(SHORT_TERM_FILE, [])

    @locked
    def _load_json(self, file_path, default):
        try:
            if file_path.exists():
                with open(file_path, "r", encoding="utf-8-sig") as f:
                    return json.load(f)
        except ValueError as e:
            # Битый JSON: следующее сохранение иначе затёрло бы его бесследно.
            print(f"⚠️ Ошибка чтения {file_path.name}: {e}")
            backup_broken_file(file_path)
        except Exception as e:
            print(f"⚠️ Ошибка чтения {file_path.name}: {e}")
        return default

    def _save_json(self, file_path, data):
        try:
            atomic_write_json(file_path, data, indent=2)
        except Exception as e:
            print(f"⚠️ Ошибка сохранения {file_path.name}: {e}")

    # =================================================================
    # КРАТКОСРОЧНАЯ ПАМЯТЬ (SHORT-TERM)
    # =================================================================

    def get_short_term_history(self) -> list:
        """Возвращает историю недавних сообщений диалога."""
        history = self._load_json(SHORT_TERM_FILE, [])
        if not isinstance(history, list):
            if SHORT_TERM_FILE.exists():
                backup_broken_file(SHORT_TERM_FILE)
            return []
        return [m for m in history if isinstance(m, dict)
                and m.get("role") in ("assistant", "user") and isinstance(m.get("content"), str)]

    @locked
    def add_message(self, role: str, content: str):
        """Добавляет реплику пользователя или ассистента в краткосрочную память."""
        content = str(content or "").strip()
        if not content:
            return

        history = self.get_short_term_history()
        history.append({
            "role": role,
            "content": content,
            "timestamp": datetime.now().strftime("%H:%M:%S")
        })

        # Скользящее окно: сохраняем только последние N сообщений
        limit = self.max_short_term_turns * 2
        if len(history) > limit:
            history = history[-limit:]

        self._save_json(SHORT_TERM_FILE, history)

    @locked
    def clear_short_term(self):
        """Очищает контекст текущей беседы (краткосрочную память).

        Долгосрочная память о пользователе (профиль, предпочтения, факты)
        намеренно не трогаем — это не история переписки.
        """
        self._save_json(SHORT_TERM_FILE, [])
        print("🧹 Краткосрочная память очищена.")

    # =================================================================
    # ДОЛГОСРОЧНАЯ ПАМЯТЬ (LONG-TERM)
    # =================================================================

    def get_long_term_data(self) -> dict:
        """Возвращает всю структуру долгосрочной памяти."""
        data = self._load_json(LONG_TERM_FILE, {})
        if not isinstance(data, dict):
            if LONG_TERM_FILE.exists():
                backup_broken_file(LONG_TERM_FILE)
            data = {}
        for section in ["profile", "preferences", "important_facts"]:
            if not isinstance(data.get(section), dict):
                data[section] = {}
        return data

    @locked
    def remember_fact(self, category: str, key: str, value: str) -> str:
        """
        Сохраняет или обновляет важный факт о пользователе.
        Категории: 'profile', 'preferences', 'important_facts'.
        """
        category = str(category if category is not None else "").lower().strip()
        if category not in ["profile", "preferences", "important_facts"]:
            category = "important_facts"

        key = str(key if key is not None else "").strip()[:MAX_FACT_KEY_LEN]
        value = str(value if value is not None else "").strip()[:MAX_FACT_VALUE_LEN]
        if not key or not value:
            return "Не удалось сохранить: пустой ключ или значение."

        data = self.get_long_term_data()
        section = data[category]
        if key not in section and len(section) >= MAX_FACTS_PER_CATEGORY:
            oldest_key = next(iter(section))
            del section[oldest_key]
        section[key] = value
        data["last_updated"] = datetime.now().strftime("%d.%m.%Y %H:%M")
        self._save_json(LONG_TERM_FILE, data)

        print(f"🧠 Запомнен факт [{category}] -> {key}: {value}")
        return f"Я запомнила: {key} — {value}."

    @locked
    def forget_fact(self, key_query: str) -> str:
        """Удаляет факт из долгосрочной памяти по названию или части слова."""
        key_query = str(key_query if key_query is not None else "").lower().strip()
        if not key_query:
            return "Укажите, какой факт нужно забыть."

        data = self.get_long_term_data()
        deleted = []

        for category in ["profile", "preferences", "important_facts"]:
            keys_to_del = [k for k in data.get(category, {}) if key_query in k.lower()]
            for k in keys_to_del:
                del data[category][k]
                deleted.append(k)

        if deleted:
            data["last_updated"] = datetime.now().strftime("%d.%m.%Y %H:%M")
            self._save_json(LONG_TERM_FILE, data)
            return f"Забыла информацию: {', '.join(deleted)}."
        return f"Я не нашла в памяти сведений о '{key_query}'."

    def get_all_facts_summary(self) -> str:
        """Возвращает текстовое представление всех сохраненных фактов о пользователе."""
        data = self.get_long_term_data()
        lines = []

        profile = data.get("profile", {})
        if profile:
            lines.append("Профиль: " + ", ".join(f"{k}: {v}" for k, v in profile.items()))

        prefs = data.get("preferences", {})
        if prefs:
            lines.append("Предпочтения: " + ", ".join(f"{k}: {v}" for k, v in prefs.items()))

        facts = data.get("important_facts", {})
        if facts:
            lines.append("Важные факты: " + ", ".join(f"{k}: {v}" for k, v in facts.items()))

        if not lines:
            return "Долгосрочная память пока пуста. Вы можете попросить меня запомнить что-нибудь важное."
        return ". ".join(lines)

    def get_system_prompt_context(self) -> str:
        """
        Формирует компактный блок долгосрочной памяти для инъекции в системный промпт нейросети.
        Занимает минимум токенов и содержит только проверенные факты.
        """
        data = self.get_long_term_data()
        items = []

        for category, label in [
            ("profile", "Профиль пользователя"),
            ("preferences", "Предпочтения"),
            ("important_facts", "Важные сведения")
        ]:
            section = data.get(category, {})
            if section:
                formatted = "; ".join(f"{k}: {v}" for k, v in section.items() if v)
                if formatted:
                    items.append(f"- {label}: {formatted}")

        if not items:
            return ""

        return "\nДОЛГОСРОЧНАЯ ПАМЯТЬ О ПОЛЬЗОВАТЕЛЕ (учитывай это во всех ответах):\n" + "\n".join(items) + "\n"


memory_manager = MemoryManager()
