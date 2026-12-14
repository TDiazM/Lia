"""Base común de las pruebas: crea una base de datos temporal y aislada para cada prueba."""
import os
import shutil
import sys
import tempfile
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))

try:
    import fastapi  # noqa: F401
except ImportError:           # sin FastAPI instalado: se usa el sustituto mínimo de pruebas
    sys.path.append(os.path.join(AQUI, "_fastapi_shim"))

import base  # noqa: E402
import db  # noqa: E402
import atencion  # noqa: E402

import errores  # noqa: E402
errores.SINCRONO = True
atencion.SINCRONO = True      # en las pruebas los avisos por correo se procesan en el mismo hilo


def _reiniciar_postgres():
    """En modo PostgreSQL cada prueba empieza con un esquema vacío (equivale a la base temporal de SQLite)."""
    c = db.conectar("")
    try:
        c.execute("DROP SCHEMA IF EXISTS public CASCADE")
        c.execute("CREATE SCHEMA public")
        c.commit()
    finally:
        c.close()
    from db import _pk_cache
    _pk_cache.clear()


class BaseTest(unittest.TestCase):
    """Cada prueba usa su propia base temporal (nunca toca data/plataforma.db)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="lia_test_")
        self._db, self._pits = base.DB_PATH, base.PITS_DB_PATH
        base.DB_PATH = os.path.join(self.dir, "plataforma.db")
        base.PITS_DB_PATH = os.path.join(self.dir, "no_existe.db")   # sin catálogo base: la prueba arma sus productos
        self._parchar_modulos()
        import plataforma
        if db.es_postgres():
            _reiniciar_postgres()
        plataforma.iniciar()
        atencion._LIMITES.clear()
        base._LIMITES.clear()

    def _parchar_modulos(self):
        """auth.py y plataforma.py guardan su propia ruta a la base: se apuntan a la temporal."""
        import auth
        import plataforma
        self._otros = [(auth, auth.DB_PATH), (plataforma, plataforma.DB_PATH)]
        auth.DB_PATH = base.DB_PATH
        plataforma.DB_PATH = base.DB_PATH

    def tearDown(self):
        base.DB_PATH, base.PITS_DB_PATH = self._db, self._pits
        for modulo, ruta in self._otros:
            modulo.DB_PATH = ruta
        shutil.rmtree(self.dir, ignore_errors=True)

    # --- atajos
    def usuario(self, nombre="ana", rol="cliente", empresa_id=1, **extra):
        import auth
        uid = auth.crear_usuario(nombre, "clave-segura-123", rol, empresa_id=empresa_id if rol != "admin" else None)
        return {"id": uid, "usuario": nombre, "rol": rol, "empresa_id": empresa_id if rol != "admin" else None,
                "permisos_extra": [], "permisos_quitar": [], **extra}
