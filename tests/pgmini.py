"""
Controlador mínimo de PostgreSQL SOLO PARA PRUEBAS (no se usa en producción: allí va psycopg2).

Habla el protocolo de PostgreSQL directamente, con autenticación 'trust' o contraseña en texto/md5, y ofrece
la parte de la interfaz de psycopg2 que usa db.py: connect, cursor().execute/fetch*, commit, rollback, close.
Sirve para ejecutar toda la batería de pruebas contra un PostgreSQL real aunque no haya psycopg2 instalado.
"""
import hashlib
import socket
import struct
from decimal import Decimal
from urllib.parse import unquote, urlparse


class Error(Exception):
    pass


class IntegrityError(Error):
    pass


class OperationalError(Error):
    pass


class ProgrammingError(Error):
    pass


def _literal(v):
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float, Decimal)):
        return repr(v) if isinstance(v, float) else str(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return "'\\x" + bytes(v).hex() + "'::bytea"
    return "'" + str(v).replace("'", "''") + "'"


def _interpolar(sql, params):
    """Reemplaza %s por los valores (con comillas) y %% por %, como hace psycopg2."""
    salida, i, n = [], 0, 0
    while i < len(sql):
        if sql[i] == "%" and i + 1 < len(sql):
            if sql[i + 1] == "s":
                salida.append(_literal(params[n]))
                n += 1
                i += 2
                continue
            if sql[i + 1] == "%":
                salida.append("%")
                i += 2
                continue
        salida.append(sql[i])
        i += 1
    if n != len(params):
        raise ProgrammingError("La cantidad de parámetros no coincide con los %s de la consulta")
    return "".join(salida)


_ENTEROS = {20, 21, 23, 26}
_FLOTANTES = {700, 701}


def _convertir(oid, b):
    if b is None:
        return None
    t = b.decode("utf-8")
    if oid in _ENTEROS:
        return int(t)
    if oid in _FLOTANTES:
        return float(t)
    if oid == 1700:
        return Decimal(t)
    if oid == 16:
        return t == "t"
    if oid == 17:
        return memoryview(bytes.fromhex(t[2:]))
    return t


class Cursor:
    def __init__(self, con):
        self._con = con
        self.description = None
        self._filas = []
        self._pos = 0
        self.rowcount = -1

    def execute(self, sql, params=None):
        if params is not None:
            sql = _interpolar(sql, params)
        self._con._asegurar_transaccion()
        cols, filas, tag = self._con._consulta(sql)
        self.description = [(c, o) for c, o in cols] if cols else None
        self._filas = [tuple(_convertir(cols[i][1], v) for i, v in enumerate(f)) for f in filas]
        self._pos = 0
        partes = (tag or "").split()
        self.rowcount = int(partes[-1]) if partes and partes[-1].isdigit() else -1

    def fetchone(self):
        if self._pos >= len(self._filas):
            return None
        f = self._filas[self._pos]
        self._pos += 1
        return f

    def fetchall(self):
        r = self._filas[self._pos:]
        self._pos = len(self._filas)
        return r


class Conexion:
    def __init__(self, url):
        u = urlparse(url)
        self._sock = socket.create_connection((u.hostname or "localhost", u.port or 5432), timeout=30)
        self._en_tx = False
        usuario = unquote(u.username or "postgres")
        clave = unquote(u.password or "")
        db = (u.path or "/postgres").lstrip("/") or usuario
        cuerpo = b"user\0" + usuario.encode() + b"\0database\0" + db.encode() + b"\0client_encoding\0UTF8\0\0"
        self._sock.sendall(struct.pack("!II", len(cuerpo) + 8, 196608) + cuerpo)
        while True:
            t, datos = self._leer()
            if t == b"R":
                codigo = struct.unpack("!I", datos[:4])[0]
                if codigo == 0:
                    continue
                if codigo == 3:
                    self._enviar(b"p", clave.encode() + b"\0")
                elif codigo == 5:
                    sal = datos[4:8]
                    h = hashlib.md5(hashlib.md5(clave.encode() + usuario.encode()).hexdigest().encode() + sal).hexdigest()
                    self._enviar(b"p", b"md5" + h.encode() + b"\0")
                else:
                    raise OperationalError("Autenticación no soportada por el controlador de pruebas (código %d)" % codigo)
            elif t == b"E":
                raise OperationalError(self._mensaje_error(datos))
            elif t == b"Z":
                break

    # --- protocolo
    def _enviar(self, tipo, cuerpo):
        self._sock.sendall(tipo + struct.pack("!I", len(cuerpo) + 4) + cuerpo)

    def _leer_n(self, n):
        buf = b""
        while len(buf) < n:
            parte = self._sock.recv(n - len(buf))
            if not parte:
                raise OperationalError("Conexión cerrada por el servidor")
            buf += parte
        return buf

    def _leer(self):
        t = self._leer_n(1)
        (n,) = struct.unpack("!I", self._leer_n(4))
        return t, self._leer_n(n - 4)

    @staticmethod
    def _campos_error(datos):
        campos = {}
        for p in datos.split(b"\0"):
            if p:
                campos[chr(p[0])] = p[1:].decode("utf-8", "replace")
        return campos

    def _mensaje_error(self, datos):
        c = self._campos_error(datos)
        return f"{c.get('M', 'error')} [{c.get('C', '')}]"

    def _consulta(self, sql):
        self._enviar(b"Q", sql.encode("utf-8") + b"\0")
        cols, filas, tag, error = [], [], None, None
        while True:
            t, d = self._leer()
            if t == b"T":
                (n,) = struct.unpack("!H", d[:2])
                pos, cols = 2, []
                for _ in range(n):
                    fin = d.index(b"\0", pos)
                    nombre = d[pos:fin].decode()
                    oid = struct.unpack("!I", d[fin + 7:fin + 11])[0]
                    cols.append((nombre, oid))
                    pos = fin + 19
            elif t == b"D":
                (n,) = struct.unpack("!H", d[:2])
                pos, fila = 2, []
                for _ in range(n):
                    (ln,) = struct.unpack("!i", d[pos:pos + 4])
                    pos += 4
                    if ln == -1:
                        fila.append(None)
                    else:
                        fila.append(d[pos:pos + ln])
                        pos += ln
                filas.append(fila)
            elif t == b"C":
                tag = d.rstrip(b"\0").decode()
            elif t == b"E":
                error = d
            elif t == b"Z":
                break
        if error is not None:
            c = self._campos_error(error)
            self._en_tx = self._en_tx and d[:1] != b"I"
            msg = f"{c.get('M', 'error')} [{c.get('C', '')}]"
            if c.get("C", "").startswith("23"):
                raise IntegrityError(msg)
            raise ProgrammingError(msg)
        return cols, filas, tag

    # --- interfaz estilo psycopg2
    def _asegurar_transaccion(self):
        if not self._en_tx:
            self._consulta("BEGIN")
            self._en_tx = True

    def cursor(self):
        return Cursor(self)

    def commit(self):
        if self._en_tx:
            self._consulta("COMMIT")
            self._en_tx = False

    def rollback(self):
        if self._en_tx:
            try:
                self._consulta("ROLLBACK")
            finally:
                self._en_tx = False

    def close(self):
        try:
            if self._en_tx:
                self.rollback()
            self._enviar(b"X", b"")
        finally:
            self._sock.close()


def connect(url):
    return Conexion(url)
