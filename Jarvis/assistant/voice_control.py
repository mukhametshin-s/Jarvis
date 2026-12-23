"""Слова управления самим голосовым вводом: «остановись», «отбой», «выключись».

Общий модуль для окна (app.py) и консольного режима (main.py), чтобы списки не расходились.
"""
import re

from config import wake_command

_FILLERS = {"все", "ну", "так", "ладно", "окей", "ок", "пожалуйста", "уже", "сейчас", "эй", "а"}

_EXIT_RE = re.compile(r"выключись|закройся|заверши (?:свою )?работу|выход из программы|закрой программу jarvis")
_SLEEP_RE = re.compile(r"отбой|пока|до свидания|спасибо пока|спи|усни|иди спать|заверши диалог")
_STOP_RE = re.compile(
    r"стоп|стой|stop|остановись|остановитесь|остановиться|замолчи|замолчите|замолкни|молчи|помолчи|заткнись|тихо|тишина|"
    r"погоди|достаточно|довольно|прервись|"
    r"(?:хватит|прекрати|прекратите|перестань|перестаньте|стоп|закончи)"
    r"(?: меня)?(?: (?:слушать|слушание|прослушивание|говорить|болтать|запись))?(?: меня)?|"
    r"не слушай(?: меня)?(?: больше)?|больше не слушай(?: меня)?|"
    r"(?:выключи|отключи|останови|выруби) (?:микрофон|прослушивание|прослушку|голосовой ввод)"
)


def normalize_phrase(text: str) -> str:
    cleaned = re.sub(r"[.,!?;:—\-]+", " ", str(text or "").lower().replace("ё", "е"))
    return " ".join(cleaned.split())


def control_action(text: str):
    """'exit' — закрыть программу, 'sleep' — попрощаться, 'stop' — замолчать и выключить микрофон, None — команда.

    Фраза должна совпасть целиком: «стоп музыка» и «останови видео» — обычные команды.
    """
    stripped = wake_command(str(text or ""))
    words = []
    for word in normalize_phrase(text if stripped is None else stripped).split():
        if word not in _FILLERS and word not in words[-1:]:  # «стоп, стоп» -> «стоп»
            words.append(word)
    phrase = " ".join(words)
    if not phrase:
        return None
    for action, pattern in (("exit", _EXIT_RE), ("stop", _STOP_RE), ("sleep", _SLEEP_RE)):
        if pattern.fullmatch(phrase):
            return action
    return None
