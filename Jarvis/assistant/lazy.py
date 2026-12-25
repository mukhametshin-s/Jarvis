"""Ленивые внешние зависимости: импорт не должен задерживать показ HUD."""
import importlib
import sys


class LazyModule:
    def __init__(self, name):
        object.__setattr__(self, '_name', name)

    def __getattr__(self, name):
        module_name = object.__getattribute__(self, '_name')
        if module_name == 'win32com' and name == 'client':
            # В Windows win32com.client не всегда появляется как атрибут после import win32com.
            module = sys.modules.get('win32com.client')
            if module is not None:
                return module
            return importlib.import_module('win32com.client')
        module = importlib.import_module(module_name)
        return getattr(module, name)

    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)

    def __delattr__(self, name):
        if name in self.__dict__:
            object.__delattr__(self, name)
        else:
            raise AttributeError(name)

    def __repr__(self):
        return f'<lazy {object.__getattribute__(self, "_name")}>'


def loaded(name):
    """Уже импортированный модуль (без побочных эффектов при старте)."""
    return sys.modules.get(name)
