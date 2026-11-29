"""
Acceso a la base de datos de la plataforma: PostgreSQL (producción) o SQLite (pruebas locales rápidas).

Qué base se usa depende de la variable de entorno DATABASE_URL:
  - DATABASE_URL=postgresql://usuario:clave@servidor:5432/lia   -> PostgreSQL (la base profesional, para AWS).
  - sin DATABASE_URL                                              -> SQLite en data/plataforma.db (solo desarrollo local).

El resto del sistema escribe sus consultas una sola vez; este módulo las adapta al motor en uso
(marcadores de parámetros, mayúsculas/minúsculas, tipos de columna, identificador de la fila recién creada).
"""
import os
import re
import sqlite3
import sys
from decimal import Decimal

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()


def es_postgres() -> bool:
    return DATABASE_URL.startswith(("postgres://", "postgresql://"))


# ---------------------------------------------------------------- controlador de PostgreSQL
_pg = None


def _driver():
    """psycopg2 en producción. LIA_PG_DRIVER=pgmini usa el controlador mínimo de pruebas (tests/pgmini.py)."""
    global _pg
    if _pg is None:
        if os.environ.get("LIA_PG_DRIVER") == "pgmini":
            sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests"))
            import pgmini as modulo
        else:
            import psycopg2 as modulo
        _pg = modulo
    return _pg


def _errores():
    if es_postgres():
        d = _driver()
        return d.IntegrityError, d.Error
    return sqlite3.IntegrityError, sqlite3.Error


class _Errores:
    """Clases de error del motor activo (se resuelven al usarlas, cuando ya se sabe qué motor hay)."""

    @property
    def IntegrityError(self):
        return _errores()[0]

    @property
    def Error(self):
        return _errores()[1]


errores = _Errores()


def error_de_integridad(exc) -> bool:
    return isinstance(exc, _errores()[0])


# ---------------------------------------------------------------- traducción de SQL (SQLite -> PostgreSQL)
_RE_AUTO = re.compile(r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT", re.I)
_RE_CITEXT = re.compile(r"\bTEXT((?:\s+NOT\s+NULL)?(?:\s+UNIQUE)?(?:\s+DEFAULT\s+'[^']*')?)\s+COLLATE\s+NOCASE", re.I)
_RE_COLLATE = re.compile(r"\s+COLLATE\s+NOCASE", re.I)
_RE_LIKE = re.compile(r"\bLIKE\b", re.I)
_RE_BLOB = re.compile(r"\bBLOB\b", re.I)
_RE_REAL = re.compile(r"\bREAL\b", re.I)
_RE_INSERT = re.compile(r"^\s*INSERT\s+INTO\s+\"?(\w+)\"?", re.I)


def traducir(sql: str) -> str:
    """Convierte una consulta escrita al estilo SQLite en una válida para PostgreSQL."""
    sql = _RE_CITEXT.sub(lambda m: "CITEXT" + m.group(1), sql)       # columnas sin distinción de mayúsculas
    partes = re.split(r"('(?:[^']|'')*')", sql)       # los textos entre comillas simples no se tocan
    salida = []
    for i, p in enumerate(partes):
        if i % 2:                                      # literal: solo se protege el %
            salida.append(p.replace("%", "%%"))
            continue
        p = p.replace("%", "%%").replace("?", "%s")
        p = _RE_AUTO.sub("SERIAL PRIMARY KEY", p)
        p = _RE_COLLATE.sub("", p)
        p = _RE_LIKE.sub("ILIKE", p)
        p = _RE_BLOB.sub("BYTEA", p)
        p = _RE_REAL.sub("DOUBLE PRECISION", p)
        salida.append(p)
    return "".join(salida)


def sql_semana(col: str) -> str:
    """Expresión SQL que agrupa por semana (AAAA-Sxx) en el motor activo."""
    if es_postgres():
        return f"to_char(({col})::date, 'YYYY-\"S\"WW')"
    return f"strftime('%Y-S%W', {col})"


def _separar_sentencias(script: str) -> list:
    """Divide un script en sentencias por ';' respetando textos entre comillas y bloques $$ ... $$."""
    out, actual, en_texto, en_bloque = [], [], False, False
    i = 0
    while i < len(script):
        ch = script[i]
        if not en_texto and script.startswith("$$", i):
            en_bloque = not en_bloque
            actual.append("$$")
            i += 2
            continue
        if ch == "'" and not en_bloque:
            en_texto = not en_texto
        if ch == ";" and not en_texto and not en_bloque:
            s = "".join(actual).strip()
            if s:
                out.append(s)
            actual = []
        else:
            actual.append(ch)
        i += 1
    s = "".join(actual).strip()
    if s:
        out.append(s)
    return out


# ---------------------------------------------------------------- filas
class Fila(tuple):
    """Fila de resultados: se lee por posición (fila[0]) o por nombre (fila['id']), igual que sqlite3.Row."""
    __slots__ = ()
    _cols = ()

    def __getitem__(self, k):
        if isinstance(k, str):
            try:
                return tuple.__getitem__(self, self._cols.index(k))
            except ValueError:
                raise IndexError("No such column: " + k) from None
        return tuple.__getitem__(self, k)

    def keys(self):
        return list(self._cols)


_clases_fila = {}


def _clase_fila(columnas):
    clave = tuple(columnas)
    cls = _clases_fila.get(clave)
    if cls is None:
        cls = type("Fila", (Fila,), {"__slots__": (), "_cols": clave})
        _clases_fila[clave] = cls
    return cls


def _valor(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, memoryview):
        return bytes(v)
    return v


# ---------------------------------------------------------------- conexión PostgreSQL con la interfaz de sqlite3
_pk_cache = {}


class CursorPG:
    def __init__(self, raw):
        self._cur = raw
        self.lastrowid = None
        self._cls = None

    def _envolver(self, filas):
        if not filas:
            return filas
        if self._cls is None:
            self._cls = _clase_fila([d[0] for d in self._cur.description])
        cls = self._cls
        return [cls(tuple(_valor(v) for v in f)) for f in filas]

    def fetchone(self):
        f = self._cur.fetchone()
        return self._envolver([f])[0] if f is not None else None

    def fetchall(self):
        return self._envolver(self._cur.fetchall())

    def __iter__(self):
        return iter(self.fetchall())

    @property
    def rowcount(self):
        return self._cur.rowcount

    @property
    def description(self):
        return self._cur.description


class ConexionPG:
    """Imita lo que el sistema usa de sqlite3.Connection: execute, executemany, executescript, commit, with, close."""

    def __init__(self, raw):
        self._c = raw

    def _clave_primaria(self, tabla: str):
        if tabla not in _pk_cache:
            cur = self._c.cursor()
            cur.execute(
                "SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attnum = ANY(i.indkey) "
                "WHERE i.indrelid = %s::regclass AND i.indisprimary", (tabla,))
            cols = [r[0] for r in cur.fetchall()]
            _pk_cache[tabla] = cols[0] if len(cols) == 1 else None
        return _pk_cache[tabla]

    def execute(self, sql, params=()):
        pg = traducir(sql)
        cur = CursorPG(self._c.cursor())
        m = _RE_INSERT.match(sql)
        devolver = None
        if m and "RETURNING" not in sql.upper():
            devolver = self._clave_primaria(m.group(1))
            if devolver:
                pg += f" RETURNING {devolver}"
        if not params:
            pg = pg.replace("%%", "%")       # sin parámetros el controlador no interpreta el %: se deja tal cual
        cur._cur.execute(pg, tuple(params) if params else None)
        if devolver:
            fila = cur._cur.fetchone()
            cur.lastrowid = fila[0] if fila else None
        return cur

    def executemany(self, sql, lote):
        for params in lote:
            self.execute(sql, params)

    def executescript(self, script):
        for s in _separar_sentencias(script):
            self.execute(s)

    def cursor(self):
        return self

    def commit(self):
        self._c.commit()

    def rollback(self):
        self._c.rollback()

    def close(self):
        self._c.close()

    def __enter__(self):
        return self

    def __exit__(self, tipo, valor, tb):
        if tipo is None:
            self._c.commit()
        else:
            self._c.rollback()
        return False


# ---------------------------------------------------------------- apertura de conexiones
def conectar(ruta_sqlite: str, timeout: float = 10, isolation_level="")  :
    """Abre una conexión al motor activo. 'ruta_sqlite' solo se usa en modo SQLite."""
    if es_postgres():
        raw = _driver().connect(DATABASE_URL)
        return ConexionPG(raw)
    os.makedirs(os.path.dirname(ruta_sqlite), exist_ok=True)
    c = sqlite3.connect(ruta_sqlite, timeout=timeout, isolation_level=isolation_level)
    c.row_factory = sqlite3.Row
    return c


def iniciar_escritura(c):
    """Abre una transacción de escritura que serializa a los demás escritores (evita vender el mismo stock dos veces)."""
    if es_postgres():
        c.execute("SELECT pg_advisory_xact_lock(727001)")
    else:
        c.execute("BEGIN IMMEDIATE")


def terminar(c, ok: bool):
    """Confirma o deshace la transacción abierta con iniciar_escritura."""
    if es_postgres():
        c.commit() if ok else c.rollback()
    else:
        c.execute("COMMIT" if ok else "ROLLBACK")


def columnas_de(c, tabla: str) -> set:
    if es_postgres():
        return {f[0] for f in c.execute("SELECT column_name FROM information_schema.columns WHERE table_schema=current_schema() AND table_name=?", (tabla,))}
    return {f["name"] for f in c.execute(f'PRAGMA table_info("{tabla}")').fetchall()}


def existe_tabla(c, tabla: str) -> bool:
    if es_postgres():
        return c.execute("SELECT 1 FROM information_schema.tables WHERE table_schema=current_schema() AND table_name=?", (tabla,)).fetchone() is not None
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tabla,)).fetchone() is not None
