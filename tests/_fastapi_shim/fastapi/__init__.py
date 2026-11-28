"""
Sustituto MÍNIMO de FastAPI, solo para ejecutar las pruebas en equipos donde FastAPI no está instalado.
Si FastAPI está instalado, las pruebas usan el real y este archivo no se carga (ver helpers.py).
No levanta un servidor: registra las rutas para que las pruebas llamen a cada función con sus argumentos.
"""
from starlette.exceptions import HTTPException  # noqa: F401
from starlette.requests import Request  # noqa: F401
from starlette.responses import Response  # noqa: F401


def Body(*a, **k):  # noqa: N802
    return None


def Query(default=None, *a, **k):  # noqa: N802
    return default


class FastAPI:
    def __init__(self, *a, **k):
        self.rutas = {}
        self.montajes = {}

    def add_middleware(self, *a, **k):
        pass

    def mount(self, ruta, app, name=None):
        self.montajes[ruta] = app

    def _registrar(self, metodo):
        def decorador(ruta, **k):
            def f(func):
                self.rutas[(metodo, ruta)] = func
                return func
            return f
        return decorador

    def __getattr__(self, nombre):
        if nombre in ("get", "post", "put", "delete", "patch"):
            return self._registrar(nombre.upper())
        raise AttributeError(nombre)
