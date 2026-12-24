"""Ответ ассистента: строка для чата и отдельный текст для озвучки.

Reply — это str, поэтому весь старый код, который сравнивает ответ со строками
(«__HELP_TOPICS__» и т.п.), работает без изменений. Голос читает spoken, если он задан.
"""


class Reply(str):
    spoken: str

    def __new__(cls, text, spoken=None):
        obj = super().__new__(cls, text)
        obj.spoken = spoken if spoken is not None else str(text)
        return obj


def spoken_text(response):
    """Что произнести вслух: spoken у Reply, иначе сам ответ."""
    return getattr(response, "spoken", response)
