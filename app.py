import difflib
import json
import os
import math
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from datetime import datetime
from typing import List
from xml.sax.saxutils import escape as xml_escape

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from api_logger import registrar_api
import db
import atencion
import auth
import cotizaciones
import base as _base
from base import ErrorNegocio
import derivaciones
import empresas
import erp
import errores
import ia
import plataforma
import rutas_panel
import sesiones_chat
import tienda

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "data", "pits.db")
PDF_DIR = os.path.join(BASE_DIR, "cotizaciones")
INDEX_PATH = os.path.join(BASE_DIR, "index.html")
WIDGET_PATH = os.path.join(BASE_DIR, "widget.js")
DEMO_PATH = os.path.join(BASE_DIR, "demo-tienda.html")
WHATSAPP_PATH = os.path.join(BASE_DIR, "whatsapp.html")
NAV_PATH = os.path.join(BASE_DIR, "nav.js")
CUENTA_PATH = os.path.join(BASE_DIR, "cuenta.js")
LOGIN_PATH = os.path.join(BASE_DIR, "login.html")
ADMIN_PATH = os.path.join(BASE_DIR, "admin.html")
CLIENTE_PATH = os.path.join(BASE_DIR, "cliente.html")
TOTEM_DIR = os.path.join(BASE_DIR, "totem")

PANEL_PATH = os.path.join(BASE_DIR, "panel.html")
PANEL_ASSETS_DIR = os.path.join(BASE_DIR, "panel_assets")      # estilos y scripts del panel, uno por sección

PDF_NOMBRE_RE = re.compile(r"(?:Cotizacion|Ticket)_[0-9a-f]{32}\.pdf")           # el nombre es la "llave": 128 bits al azar
PDF_NOMBRE_ANTIGUO_RE = re.compile(r"(?:Cotizacion|Ticket)_\w{1,20}_\d{8}_\d{6}\.pdf")   # solo para limpiar los PDF antiguos
PDF_MAX_EDAD_SEG = 24 * 3600
SESIONES_MAX = 1000
LIMITE_RESULTADOS = 5

# ---------------------------------------------------------------- configuración
with open(os.path.join(BASE_DIR, "config.json"), "r", encoding="utf-8") as f:
    config = json.load(f)

SIMBOLO = config.get("moneda", "$")
EMPRESA = config.get("nombre_empresa", "PITS DETAILING")


def plegar(texto: str) -> str:
    """Minúsculas y sin tildes, para comparar 'Neumáticos' con 'neumaticos'."""
    texto = unicodedata.normalize("NFKD", str(texto).lower())
    return "".join(c for c in texto if not unicodedata.combining(c))


# Grupos de sinónimos: cada grupo es [clave] + sus sinónimos, ya plegados
grupos_sinonimos = []
kw_path = os.path.join(BASE_DIR, "keywords.json")
if os.path.exists(kw_path):
    with open(kw_path, "r", encoding="utf-8") as f:
        for clave, sinonimos in json.load(f).get("sinonimos", {}).items():
            grupos_sinonimos.append([plegar(clave)] + [plegar(s) for s in sinonimos])

COMPLEMENTOS, ICONOS = {}, {}
if os.path.exists(kw_path):
    with open(kw_path, "r", encoding="utf-8") as f:
        _kw = json.load(f)
    COMPLEMENTOS = {plegar(k): [plegar(x) for x in v] for k, v in _kw.get("complementos", {}).items()}
    ICONOS = {plegar(k): v for k, v in _kw.get("iconos", {}).items()}

PALABRAS_VACIAS = {
    "para", "los", "las", "con", "del", "una", "uno", "unos", "unas", "por", "que",
    "de", "la", "el", "en", "un", "y", "al", "es", "lo", "me", "no", "se", "si", "sin", "ayuda", "ayudame", "recomendacion", "recomiendas", "recomiendan", "recomienda", "sugerencia",
    "quiero", "busco", "necesito", "hola", "favor", "algo", "mi", "mis", "tu", "sus",
    # relleno en inglés («i want wash the car»): se ignora para que no se «corrija» a una palabra del catálogo
    "i", "want", "the", "to", "my", "for", "with", "and", "need", "please", "some", "you", "have", "do", "can", "looking",
}
# Palabras corrientes que nunca son un producto («ahora», «hoy», «gracias»…). No se buscan ni se usan para corregir errores de tipeo:
# así «ahoira» no se convierte en «ahora» y trae productos que solo mencionan esa palabra en su descripción.
NO_PRODUCTO = {
    "ahora", "ahorita", "hoy", "manana", "ayer", "siempre", "nunca", "tambien", "todavia", "luego", "despues", "antes", "pronto",
    "buenas", "buenos", "dias", "tardes", "noches", "gracias", "chao", "adios", "perdon", "disculpa", "bueno", "vale", "okey", "ok",
    "como", "donde", "cuando", "cual", "cuales", "quien", "porque", "pero", "aqui", "alla", "esto", "eso", "esta", "este", "ese", "esa",
    "tienen", "tiene", "tienes", "hay", "puedo", "puede", "puedes", "estoy", "estas", "esta", "soy", "eres", "mucho", "muy", "bien", "mal",
    "nada", "todo", "todos", "cosa", "cosas", "ayuda", "ayudar", "ayudarme", "ayudarte", "nombre", "llamo", "quieres", "quisiera", "queria",
}

# ---------------------------------------------------------------- aplicación
app = FastAPI(title="Asistente Pits Detailing")

app.add_middleware(
    CORSMiddleware,
    allow_origins=_base.origenes_cors(config),     # solo los dominios configurados (LIA_ORIGENES o config.json); "*" se ignora en producción
    allow_credentials=False,  # "*" con credenciales no es válido ni seguro
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

class _Sesiones(dict):
    """Copia en memoria de las sesiones activas (para ir rápido). La verdad está en la base de datos (sesiones_chat.py):
    si el servicio se reinicia, la sesión se vuelve a leer de ahí. Vaciar la copia también vacía la base."""

    def clear(self):
        super().clear()
        try:
            sesiones_chat.borrar_todas()
        except Exception as e:  # noqa: BLE001 - p. ej. la base aún no existe
            print(f"[sesiones] no se pudieron borrar: {type(e).__name__}")


sesiones = _Sesiones()
lock = threading.Lock()


def _registrar(funcion, *args):
    """Guarda datos en la plataforma (data/plataforma.db). Si falla, el chat sigue funcionando igual."""
    try:
        funcion(*args)
    except Exception as e:  # noqa: BLE001 - el registro nunca debe afectar al cliente
        print(f"[plataforma] no se pudo registrar: {e}")


_registrar(plataforma.iniciar)

async def _error_inesperado(request: Request, exc: Exception):
    """Cualquier error no previsto: se registra sin datos personales (errores.py) y el cliente recibe un mensaje genérico."""
    ruta = getattr(request.scope.get("route"), "path", None) or request.url.path
    errores.registrar(exc, ruta, request.method)
    return JSONResponse(status_code=500, content={"detail": "Ocurrió un error inesperado. El equipo ya fue avisado."})


_manejador = getattr(app, "exception_handler", None)      # el sustituto de pruebas no lo tiene
if _manejador:
    _manejador(Exception)(_error_inesperado)

_al_iniciar = getattr(app, "on_event", None)      # el sustituto de pruebas no tiene on_event
if _al_iniciar:
    @app.on_event("startup")
    def _iniciar_vigilante():
        """Cada 30 s revisa las solicitudes que nadie ha tomado en 5 minutos y avisa a los trabajadores."""
        atencion.iniciar_vigilante()


def _vida_sesion() -> float:
    return sesiones_chat.vida_segundos(config)


def obtener_sesion(session_id: str, empresa_id: int = 1):
    """La sesión del cliente (carrito, conversación). Si el servicio se reinició, se recupera de la base de datos."""
    clave = plataforma.clave_sesion(empresa_id, session_id)
    ahora = time.time()
    vida = _vida_sesion()
    sesion = sesiones.get(clave)
    if sesion is not None and ahora - sesion["visto"] > vida:
        del sesiones[clave]                  # venció: se empieza de cero
        sesion = None
    if sesion is None:
        try:
            sesiones_chat.limpiar(vida, ahora)
            sesion = sesiones_chat.cargar(clave, vida, ahora)
        except Exception as e:  # noqa: BLE001 - si la base falla, el chat sigue con la memoria
            print(f"[sesiones] no se pudo leer: {type(e).__name__}")
        if sesion is None:
            sesion = {"carrito": [], "ultimas_opciones": {}, "visto": ahora}
        sesion["_clave"] = clave
        sesion["_guardada"] = sesion.get("visto", ahora)
        while len(sesiones) >= SESIONES_MAX:                     # la copia en memoria no crece sin límite
            del sesiones[min(sesiones, key=lambda s: sesiones[s]["visto"])]
        dict.__setitem__(sesiones, clave, sesion)
    sesion["visto"] = ahora
    sesion["_clave"] = clave
    return sesion


def guardar_sesion(sesion, forzar: bool = True):
    """Guarda la sesión en la base de datos. Con forzar=False solo si pasaron 5 minutos desde el último guardado."""
    ahora = time.time()
    if not forzar and ahora - sesion.get("_guardada", 0) < 300:
        return
    try:
        sesiones_chat.guardar(sesion["_clave"], sesion, ahora)
    except Exception as e:  # noqa: BLE001 - guardar nunca debe romper la respuesta al cliente
        print(f"[sesiones] no se pudo guardar: {type(e).__name__}")


def fmt_precio(valor: int) -> str:
    return f"{SIMBOLO}{valor:,}".replace(",", ".")


# ---------------------------------------------------------------- catálogo y búsqueda
_catalogo = {"mtime": None, "items": []}
_catalogo_erp = {}   # empresa_id -> {"version": ..., "items": [...]}


def _catalogo_pits_db():
    """Catálogo original (data/pits.db). Se usa solo mientras la empresa no tenga productos en el ERP."""
    if not os.path.exists(DB_PATH):
        return []
    mtime = os.path.getmtime(DB_PATH)
    if _catalogo["mtime"] != mtime:
        conn = sqlite3.connect(DB_PATH)
        try:
            filas = conn.execute("SELECT id, nombre, precio, detalle FROM productos").fetchall()
        finally:
            conn.close()
        _catalogo["items"] = [
            {"id": prod_id, "nombre": nombre, "precio": precio, "nombre_n": plegar(nombre), "detalle_n": plegar(detalle or ""), "stock": None}
            for prod_id, nombre, precio, detalle in filas
        ]
        _catalogo["mtime"] = mtime
    return _catalogo["items"]


def cargar_catalogo(empresa_id: int = 1):
    """Catálogo de una empresa para el chatbot. Viene del ERP (precios y stock al día); se recarga solo cuando cambia.
    Si la empresa 1 aún no tiene productos en el ERP, usa el catálogo original de pits.db."""
    try:
        version = erp.version_catalogo(empresa_id)
        if version[0] > 0:
            cache = _catalogo_erp.get(empresa_id)
            if cache is None or cache["version"] != version:
                _catalogo_erp[empresa_id] = cache = {"version": version, "items": erp.catalogo_para_chatbot(empresa_id)}
            return cache["items"]
    except Exception as e:  # noqa: BLE001 - si el ERP falla, el chatbot sigue con el catálogo original
        print(f"[chatbot] no se pudo leer el catálogo del ERP: {e}")
    return _catalogo_pits_db() if (empresa_id == 1 and not db.es_postgres()) else []


def _equivalentes(a: str, b: str) -> bool:
    if a == b:
        return True
    return min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a))


def expandir_terminos(consulta: str):
    """Devuelve (términos originales, sinónimos). Los originales pesan más al ordenar."""
    tokens = re.findall(r"\w+", plegar(consulta))
    originales = [t for t in tokens if len(t) >= 2 and t not in PALABRAS_VACIAS and t not in NO_PRODUCTO]
    if not originales:
        originales = [t for t in tokens if t and t not in NO_PRODUCTO]
    originales = list(dict.fromkeys(originales))

    sinonimos = []
    for grupo in grupos_sinonimos:
        if any(_equivalentes(t, g) for t in originales for g in grupo):
            sinonimos.extend(g for g in grupo if g not in originales and g not in sinonimos)
    return originales, sinonimos


def _puntaje_termino(termino: str, texto: str, peso_nombre: float, peso_detalle: float) -> float:
    """Puntaje de un término contra un texto; coincide al inicio de palabra, no a mitad."""
    # Palabras cortas («moto», «cera») solo coinciden completas o en plural: así «moto» no encuentra la marca «Motorlife»
    # ni «cera» encuentra «cerámico». Las largas siguen coincidiendo por el inicio de la palabra.
    patron = re.escape(termino) + (r"(?:e?s)?(?!\w)" if len(termino) <= 4 else "")
    if not re.search(r"(?<!\w)" + patron, texto):
        return 0.0
    exacta = re.search(r"(?<!\w)" + re.escape(termino) + r"(?!\w)", texto) is not None
    return peso_nombre * (2.0 if exacta else 1.0) if peso_nombre else peso_detalle


_vocab_cache = {}


def _vocabulario(catalogo) -> list:
    """Palabras que aparecen en el catálogo (y en los grupos de sinónimos); sirve para corregir errores de tipeo."""
    clave = (id(catalogo), len(catalogo))
    if _vocab_cache.get("clave") != clave:
        palabras, frec = set(), {}
        for prod in catalogo:
            for w in set(re.findall(r"\w+", prod["nombre_n"])):
                if len(w) >= 4 and w not in NO_PRODUCTO:
                    palabras.add(w)
                    frec[w] = frec.get(w, 0) + 1
        for grupo in grupos_sinonimos:
            palabras.update(w for w in grupo if len(w) >= 4)
        _vocab_cache["clave"], _vocab_cache["palabras"], _vocab_cache["frec"] = clave, sorted(palabras), frec
    return _vocab_cache["palabras"]


_SUENAN_IGUAL = ({"s", "c", "z"}, {"b", "v"}, {"k", "c", "q"}, {"g", "j"}, {"y", "l"}, {"h", "j"})


def _inicio_parecido(a: str, b: str) -> bool:
    """Un tipeo puede cambiar la primera letra solo por otra que suena igual («sera» -> «cera»); «want» no pasa a «anti»."""
    return a == b or any(a in g and b in g for g in _SUENAN_IGUAL)


def corregir_terminos(originales: list, catalogo) -> dict:
    """Para cada palabra que no existe en el catálogo, busca la más parecida («aseite» -> «aceite»). Devuelve {escrita: corregida}."""
    vocab, vocab_set, fix = _vocabulario(catalogo), None, {}
    vocab_set = set(vocab)
    for t in originales:
        if len(t) < 4 or t.isdigit() or t in vocab_set or any(_equivalentes(t, v) for v in vocab if v[0] == t[0]):
            continue
        cerca = difflib.get_close_matches(t, [v for v in vocab if _inicio_parecido(t[0], v[0])], n=5, cutoff=0.74 if len(t) <= 5 else 0.78)
        if cerca:
            # a igual parecido gana la palabra más usada en el catálogo («sera» -> «cera», no «seal»)
            frec = _vocab_cache.get("frec", {})
            mejor = difflib.SequenceMatcher(None, t, cerca[0]).ratio()
            cerca = [max((c for c in cerca if abs(difflib.SequenceMatcher(None, t, c).ratio() - mejor) < 0.005),
                         key=lambda c: frec.get(c, 0))]                                           # la primera letra solo puede cambiar por una que suena igual
            fix[t] = cerca[0]
    return fix


def correcciones_de(consulta: str, empresa_id: int = 1) -> dict:
    originales, _ = expandir_terminos(consulta)
    return corregir_terminos(originales, cargar_catalogo(empresa_id))


@registrar_api("Catálogo de productos")
def _sinonimos_de(termino: str) -> set:
    """Palabras equivalentes a `termino` según los grupos de sinónimos («llantas» ~ «neumaticos»)."""
    out = set()
    for grupo in grupos_sinonimos:
        if any(_equivalentes(termino, g) for g in grupo):
            out.update(g for g in grupo if g != termino)
    return out


def _coincide(termino: str, prod) -> bool:
    return _puntaje_termino(termino, prod["nombre_n"], 1.0, 0) > 0 or _puntaje_termino(termino, prod["detalle_n"], 0, 1.0) > 0


def buscar_productos(consulta: str, limite: int = LIMITE_RESULTADOS, empresa_id: int = 1):
    """Recuperación de productos para el chatbot (la «R» de un sistema RAG): puntaje por palabra, sinónimos y corrección de tipeos,
    más dos ajustes que ordenan mejor: las palabras poco comunes valen más (IDF) y los productos que cumplen todas
    las palabras de la búsqueda van antes que los que cumplen solo algunas."""
    catalogo = cargar_catalogo(empresa_id)
    originales, sinonimos = expandir_terminos(consulta)
    if not originales:
        return []

    corregidas = corregir_terminos(originales, catalogo)      # errores de tipeo: se buscan también con la palabra corregida
    sinonimos = list(sinonimos) + [c for c in corregidas.values() if c not in sinonimos and c not in originales]

    # Peso por palabra: cuántos productos la contienen. Una palabra rara («carnauba») pesa más que una común («cera»).
    n = max(len(catalogo), 1)
    pesos = {}
    if len(originales) > 1:
        idf = {}
        for t in originales:
            df = sum(1 for prod in catalogo if _coincide(t, prod))
            idf[t] = math.log(1 + n / (1 + df))
        media = sum(idf.values()) / len(idf) or 1.0
        pesos = {t: min(max(v / media, 0.6), 1.8) for t, v in idf.items()}
    cercanos = {t: _sinonimos_de(t) | ({corregidas[t]} if t in corregidas else set()) for t in originales} if len(originales) > 1 else {}

    puntuados = []
    for prod in catalogo:
        score, cubiertas = 0.0, 0.0
        for t in originales:
            w = pesos.get(t, 1.0)
            pt = w * (_puntaje_termino(t, prod["nombre_n"], 3.0, 0) + _puntaje_termino(t, prod["detalle_n"], 0, 1.0))
            score += pt
            if pesos:
                if pt > 0:
                    cubiertas += 1.0
                elif any(_coincide(x, prod) for x in cercanos[t]):
                    cubiertas += 0.7                      # lo cumple con un sinónimo o una corrección
        for t in sinonimos:
            score += _puntaje_termino(t, prod["nombre_n"], 2.5 if t in corregidas.values() else 1.0, 0)
            score += _puntaje_termino(t, prod["detalle_n"], 0, 0.3)
        if score > 0:
            if pesos:
                score *= 0.4 + 0.6 * (cubiertas / len(originales))
            puntuados.append((score, prod))

    puntuados.sort(key=lambda x: (-x[0], x[1]["id"]))
    return [
        {"id": p["id"], "nombre": p["nombre"], "precio": p["precio"], "stock": p.get("stock"),
         "categoria": p.get("categoria", ""), "marca": p.get("marca", ""), "nombre_n": p["nombre_n"]}
        for _, p in puntuados[:limite]
    ]


def _comparable_con(consulta: str):
    """Función que dice si un producto es del mismo tipo que lo pedido: su NOMBRE debe contener al menos la mitad de las palabras
    de la búsqueda (sin contar sinónimos). Así la alternativa más barata de un shampoo no es una esponja."""
    originales, _ = expandir_terminos(consulta)
    if not originales:
        return lambda h: True
    minimo = (len(originales) + 1) // 2

    def comparable(h):
        nombre = plegar(h["nombre"])
        return sum(1 for t in originales if _puntaje_termino(t, nombre, 1.0, 0) > 0) >= minimo
    return comparable


def contexto_para_ia(consulta: str, limite: int = 5, empresa_id: int = 1) -> list:
    """Hechos de los productos más relevantes, listos para entregárselos a un modelo de lenguaje si algún día se conecta uno
    (la «A» de RAG). Precio y stock salen siempre de la base de datos; el modelo nunca los inventa."""
    detalle = {p["id"]: p for p in cargar_catalogo(empresa_id)}
    hechos = []
    for r in buscar_productos(consulta, limite, empresa_id):
        p = detalle.get(r["id"], {})
        hechos.append({"id": r["id"], "nombre": r["nombre"], "precio": r["precio"], "stock": r["stock"], "marca": r["marca"],
                       "categoria": r["categoria"], "descripcion": (p.get("detalle_n") or "")[:300]})
    return hechos


# ---------------------------------------------------------------- PDF
REEMPLAZOS_PDF = {
    "‑": "-", "‐": "-", "‒": "-",
    " ": " ", " ": " ", " ": " ", "​": "",
    "“": '"', "”": '"', "‘": "'", "’": "'",
}


def texto_pdf(texto: str) -> str:
    """Deja el texto seguro para Helvetica y para el mini-XML de Paragraph."""
    for origen, destino in REEMPLAZOS_PDF.items():
        texto = texto.replace(origen, destino)
    return xml_escape(texto)


def limpiar_pdfs_viejos():
    """Los tickets se borran a las 24 h. Las cotizaciones duran más (cotizacion_dias en config.json o LIA_COTIZACION_DIAS, por
    defecto 7 días) para que el cliente pueda volver a descargarlas y el equipo darles seguimiento; la cotización guardada en la base no se borra."""
    ahora = time.time()
    vida_cotizacion = cotizaciones.dias_de_vida_pdf(config) * 86400
    for archivo in os.listdir(PDF_DIR):
        ruta = os.path.join(PDF_DIR, archivo)
        if not (PDF_NOMBRE_RE.fullmatch(archivo) or PDF_NOMBRE_ANTIGUO_RE.fullmatch(archivo)):
            continue
        vida = vida_cotizacion if archivo.startswith("Cotizacion_") else PDF_MAX_EDAD_SEG
        if ahora - os.path.getmtime(ruta) > vida:
            try:
                os.remove(ruta)
            except OSError:
                pass


@registrar_api("ReportLab (Generación de PDF)")
def generar_pdf_cotizacion(items_carrito, identificador, nombre_empresa=None):
    os.makedirs(PDF_DIR, exist_ok=True)
    limpiar_pdfs_viejos()

    nombre_archivo = f"Cotizacion_{secrets.token_hex(16)}.pdf"      # nombre aleatorio: no revela la sesión ni se puede adivinar
    ruta_pdf = os.path.join(PDF_DIR, nombre_archivo)

    doc = SimpleDocTemplate(
        ruta_pdf, pagesize=letter, rightMargin=40, leftMargin=40, topMargin=40, bottomMargin=40
    )
    styles = getSampleStyleSheet()
    titulo_style = ParagraphStyle(
        "Titulo", parent=styles["Heading1"], fontSize=20,
        textColor=colors.HexColor("#283627"), spaceAfter=4,
    )
    subtitulo_style = ParagraphStyle(
        "Sub", parent=styles["Normal"], fontSize=10,
        textColor=colors.HexColor("#6FA074"), spaceAfter=20,
    )
    celda_style = ParagraphStyle("Celda", parent=styles["Normal"], fontSize=9, leading=11)
    total_style = ParagraphStyle(
        "Total", parent=celda_style, fontName="Helvetica-Bold", textColor=colors.white
    )

    elements = [
        Paragraph(f"<b>{texto_pdf(nombre_empresa or EMPRESA)}</b>", titulo_style),
        Paragraph(
            f"COMPROBANTE DE COTIZACIÓN &bull; {datetime.now().strftime('%d/%m/%Y %H:%M')}",
            subtitulo_style,
        ),
        Spacer(1, 10),
    ]

    data = [["N°", "Producto / Descripción", "Precio Unitario"]]
    total = 0
    for idx, item in enumerate(items_carrito, 1):
        data.append([
            str(idx),
            Paragraph(texto_pdf(item["nombre"]), celda_style),  # se ajusta al ancho de la celda
            fmt_precio(item["precio"]),
        ])
        total += item["precio"]
    data.append(["", Paragraph("TOTAL COTIZADO", total_style), fmt_precio(total)])

    tabla = Table(data, colWidths=[35, 375, 120], repeatRows=1)
    tabla.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#283627")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#FAF7EE")),
        ("ALIGN", (2, 0), (2, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("BACKGROUND", (0, 1), (-1, -2), colors.HexColor("#FAF7EE")),
        ("GRID", (0, 0), (-1, -2), 0.5, colors.HexColor("#EBDCB4")),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#C9796A")),
        ("TEXTCOLOR", (0, -1), (-1, -1), colors.white),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
    ]))
    elements.append(tabla)
    doc.build(elements)
    return nombre_archivo


# ---------------------------------------------------------------- lógica del chat
# Solo números y conectores: "1", "1,2", "1 y 3", "el 2", "agrega 1 2". No "aro 14", "3m", "v80".
_PREFIJO_SEL = r"(?:(?:el|la|los|las|numero|n|opcion|opciones|agrega|agregar|anade|anadir|quiero|item|y)(?:\s+|(?=\d)))*"
_TOKEN_SEL = r"(?:\d+|[a-e])"
_SEP_SEL = r"(?:\s*[,;]\s*|\s+y\s+|\s+)"
SELECCION_RE = re.compile(_PREFIJO_SEL + _TOKEN_SEL + "(?:" + _SEP_SEL + _TOKEN_SEL + ")*")
LETRAS = "abcdefghij"


def _indice_opcion(token: str) -> int:
    """'a' -> 1, 'b' -> 2 ... ; un número se respeta tal cual."""
    return int(token) if token.isdigit() else LETRAS.index(token) + 1


def _token_opcion(indice: int) -> str:
    return LETRAS[indice - 1] if 1 <= indice <= len(LETRAS) else str(indice)


SALUDOS = {"hola", "ayuda", "help", "menu", "buenas", "buenos dias", "buenas tardes"}
VER_CARRITO = {"carrito", "ver carrito", "mi carrito"}
VACIAR_CARRITO = {"vaciar", "vaciar carrito", "limpiar carrito", "borrar carrito"}

AYUDA = (
    "👋 ¡Hola! Escribe el producto que buscas (ej: shampoo, cera, microfibra).\n"
    "Luego escribe la letra de la opción (a, b, c…) o toca su botón + para agregarla al carrito.\n"
    "Comandos: 'carrito' para verlo, 'vaciar' para limpiarlo y 'cotizar' para generar tu PDF.\n"
    "Si prefieres que te atienda una persona, escribe 'hablar con una persona'."
)

# ---- derivación a una persona del equipo
_DESTINO_PERSONA = re.compile(r"\b(persona|humano|humana|ejecutivo|ejecutiva|asesor|asesora|vendedor|vendedora|encargado|encargada|agente|trabajador|trabajadora|alguien del equipo)\b")
_PIDE_PERSONA = re.compile(r"\b(hablar|conversar|comunicar|comunicarme|contactar|contactarme|atienda|atender|atencion|llamen|llamar|derivar|pasar|pasame|necesito|quiero|prefiero|puedo)\b")
_SI = {"si", "sii", "ok", "dale", "claro", "por favor", "si por favor", "si gracias", "yes", "de acuerdo", "bueno"}
_NO = {"no", "no gracias", "nop", "nada"}
_RE_CORREO = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_RE_TEL = re.compile(r"\+?\d[\d\s().-]{6,18}\d")
# Preguntas que el asistente no puede responder (no están en el catálogo): se ofrece pasar con una persona
_FUERA_DE_TEMA = re.compile(
    r"\b(clima|temperatura|pronostico|llueve|lluvia|llover|lloviendo|nublado|"
    r"que tiempo (?:hace|hara|esta|hay)|como esta el tiempo|"
    r"fecha|que dia|dia es (?:hoy|manana)|dia de la semana|que hora|hora es|hora|horas|horario|horarios|horoscopo|"
    r"(?:uqe|qeu|ke|qe)\s+(?:hora|dia)|"
    r"noticias|chiste|cancion|resultado del partido|quien gano|dolar|euro|bitcoin|"
    r"receta|traduce|traduccion|capital de|presidente|"
    r"cuanto es \d)\b"
)
# Pedidos de enviar la cotización por correo / WhatsApp: el chat solo la entrega como PDF descargable
_PIDE_ENVIO = re.compile(r"\b(mand\w*|envi\w*|reenvi\w*|compart\w*|pasar\w*)\b")
_MEDIO_ENVIO = re.compile(r"\b(correo|mail|email|e mail|whatsapp|wasap|wsp|mensaje|celular|telefono)\b")
_POR_MEDIO = re.compile(r"\b(?:por|al|a mi|via|en)\s+(?:el\s+|mi\s+)?(?:correo|mail|email|e mail|whatsapp|wasap|wsp)\b")
MENSAJE_ENVIO = (
    "Por ahora no puedo enviar la cotización por correo desde el chat. 📄\n"
    "Puedes escribir 'cotizar' y descargar tu PDF aquí mismo, para guardarlo o reenviarlo tú.\n"
    "Si quieres que una persona del equipo te la envíe, responde 'sí' o escribe tu nombre y un correo o teléfono."
)
MENSAJE_FUERA_DE_TEMA = (
    "Eso no lo tengo en mi información: solo puedo ayudarte con productos, cotizaciones y pedidos.\n"
    "¿Quieres que una persona del equipo te ayude con tu consulta? Responde 'sí' o 'no', "
    "o escribe directamente tu nombre y un teléfono o correo para que te contacten."
)
MENSAJE_PEDIR_NOMBRE = (
    "Claro, aviso al equipo para que una persona te atienda aquí mismo. 🙋\n"
    "¿Cómo te llamas? Si quieres, agrega también un teléfono o correo por si no alcanzamos a responderte por este chat."
)
MENSAJE_PERSONA_REGISTRADA = (
    "📨 Gracias, {nombre}. Avisé al equipo y quedó pendiente de revisión: si alguien te atiende, lo verás en este mismo chat. "
    "No puedo asegurar cuándo responderán. Mientras tanto puedo seguir ayudándote con productos."
)
MENSAJE_DERIVADA = (
    "📨 Registré tu solicitud para que una persona del equipo la revise. Quedó pendiente de revisión.\n"
    "Si quieres, escribe tu nombre y un teléfono o correo para que puedan contactarte. "
    "Mientras tanto puedo seguir ayudándote a buscar productos."
)


def pide_persona(texto_n: str) -> bool:
    return bool(_DESTINO_PERSONA.search(texto_n)) and (bool(_PIDE_PERSONA.search(texto_n)) or len(texto_n.split()) <= 3)


def _derivar(session_id: str, empresa_id: int, motivo: str, detalle: str, sesion: dict, contacto=None):
    try:
        contexto = list(sesion.get("historial", []))[-10:]
        r = derivaciones.crear(empresa_id, "web", session_id, motivo, detalle, contacto, contexto)
    except Exception as e:  # noqa: BLE001
        print(f"[derivaciones] no se pudo registrar: {e}")
        return "No pude registrar tu solicitud en este momento. Inténtalo de nuevo en unos minutos."
    sesion["esperando_contacto"] = not (contacto and any(contacto.values()))
    if r.get("ya_existia") and not contacto:
        return "Tu solicitud ya está registrada y pendiente de revisión por el equipo. Si quieres, escribe tu nombre y un teléfono o correo."
    if contacto and contacto.get("nombre") and motivo == "usuario_solicita_persona":
        return MENSAJE_PERSONA_REGISTRADA.format(nombre=contacto["nombre"].split()[0])
    return MENSAJE_DERIVADA if not contacto else "✅ Listo, agregué tus datos de contacto a la solicitud. El equipo la revisará."


# Palabras que el cliente escribe como comando o búsqueda y que nunca son un nombre («carrito», «cotizar», «shampoo»…).
_NO_NOMBRE = (SALUDOS | VER_CARRITO | VACIAR_CARRITO | _SI | _NO | NO_PRODUCTO | PALABRAS_VACIAS | {
    "cotizar", "cotizacion", "cotizaciones", "cotiza", "carrito", "vaciar", "pdf", "enviar", "envio", "correo", "ver", "menu", "producto",
    "productos", "precio", "precios", "stock", "shampoo", "champu", "cera", "microfibra", "esponja", "pulidor", "detailing", "tienda",
    "persona", "humano", "cancelar", "cancela", "agregar", "quitar", "listo", "dale", "si", "no", "hablar", "atencion",
})


def _nombre_plausible(nombre: str) -> bool:
    """Un nombre de persona: sin signos de pregunta ni números, y ninguna palabra que sea comando o producto."""
    if "?" in nombre or "¿" in nombre:
        return False
    plano = "".join(ch for ch in unicodedata.normalize("NFD", nombre.lower()) if unicodedata.category(ch) != "Mn")
    palabras = re.findall(r"[a-zñ']+", plano)
    return bool(palabras) and not any(p in _NO_NOMBRE for p in palabras)


def _datos_para_persona(texto: str):
    """Nombre (obligatorio) y, si los escribió, teléfono o correo. None si no se entiende un nombre."""
    c = _contacto_desde_texto(texto)
    if c:
        nombre, tel, correo = c["nombre"], c["telefono"], c["correo"]
    else:
        nombre, tel, correo = texto, "", ""
        nombre = re.sub(r"\b(mi nombre es|me llamo|soy)\b", " ", nombre, flags=re.I)
        nombre = " ".join(re.sub(r"[^\w\sáéíóúñÁÉÍÓÚÑ'-]", " ", nombre).split())
    if len(nombre) < 2 or len(nombre.split()) > 6 or any(ch.isdigit() for ch in nombre) or not _nombre_plausible(nombre):
        return None
    return {"nombre": nombre[:100], "telefono": tel, "correo": correo}


def _contacto_desde_texto(texto: str):
    correo = _RE_CORREO.search(texto)
    tel = _RE_TEL.search(texto)
    if not correo and not tel:
        return None
    resto = texto
    for m in (correo, tel):
        if m:
            resto = resto.replace(m.group(0), " ")
    nombre = re.sub(r"\b(mi nombre es|me llamo|soy|telefono|fono|celular|correo|email|mail|y)\b", " ", resto, flags=re.I)
    nombre = re.sub(r"[^\w\sáéíóúñÁÉÍÓÚÑ]", " ", nombre).strip()
    return {"nombre": " ".join(nombre.split())[:100], "telefono": tel.group(0).strip() if tel else "", "correo": correo.group(0) if correo else ""}


def _texto_stock(prod) -> str:
    """Solo se muestra disponibilidad cuando el stock está registrado en el inventario."""
    st = prod.get("stock")
    if st is None:
        return ""
    if st <= 0:
        return " · sin stock"
    return f" · quedan {st}" if st <= 5 else " · disponible"


def _icono(prod) -> str:
    """Ícono de la tarjeta según la categoría o el nombre del producto (editable en keywords.json)."""
    texto = plegar(f"{prod.get('categoria', '')} {prod.get('nombre_n') or prod.get('nombre', '')}")
    for clave, ico in ICONOS.items():
        if clave in texto:
            return ico
    return "📦"


def _tarjetas(resultados, opciones_letras) -> dict:
    """Datos para que el widget dibuje tarjetas de producto y sugerencias («también te puede servir»)."""
    productos = []
    for idx, prod in enumerate(resultados, 1):
        st = prod.get("stock")
        productos.append({
            "letra": _token_opcion(idx), "nombre": prod["nombre"], "precio": fmt_precio(prod["precio"]),
            "icono": _icono(prod), "marca": prod.get("marca") or "", "categoria": prod.get("categoria") or "",
            "disponibilidad": "" if st is None else ("agotado" if st <= 0 else ("bajo" if st <= 5 else "disponible")),
            "stock_texto": _texto_stock(prod).replace(" · ", "") if st is not None else "",
        })
    texto = " ".join(p.get("nombre_n", "") for p in resultados[:3])
    sugerencias = []
    for clave, otros in COMPLEMENTOS.items():
        if clave in texto:
            sugerencias.extend(o for o in otros if o not in sugerencias and o not in texto)
    return {"productos": productos, "sugerencias": sugerencias[:3]}


def _lineas_carrito(carrito):
    lineas = [f"{i}. {p['nombre']} - {fmt_precio(p['precio'])}" for i, p in enumerate(carrito, 1)]
    lineas.append(f"TOTAL: {fmt_precio(sum(p['precio'] for p in carrito))}")
    return lineas


# ---------------------------------------------------------------- cotización por correo desde el chat
_RE_MEDIO_CORREO = re.compile(r"\b(correo|mail|email|e mail)\b")
MAX_COT_CORREO_SESION = 3         # por hora y sesión
MAX_COT_CORREO_DIRECCION = 3      # por día y dirección (nadie puede llenar de correos a un tercero)
MAX_COT_CORREO_IP = 10            # por hora y dirección IP
MAX_COT_CORREO_EMPRESA = 150      # por día y empresa


def _correo_en_texto(texto: str):
    """El correo que escribió el cliente, solo si es una dirección válida y de largo razonable; si no, None."""
    m = _RE_CORREO.search(texto or "")
    if not m:
        return None
    c = m.group(0).strip(".")
    usuario, _, dominio = c.rpartition("@")
    if len(c) > 120 or len(usuario) > 64 or not usuario or ".." in c or not plataforma._RE_CORREO.match(c):
        return None
    return c.lower()


def _enmascarar_correo(c: str) -> str:
    usuario, _, dominio = c.rpartition("@")
    return usuario[:2] + "***@" + dominio


def _enviar_cotizacion(session_id: str, empresa_id: int, sesion: dict, correo: str, ip: str = ""):
    """Genera (o reutiliza) la cotización y la envía al correo indicado. Devuelve (respuesta, pdf)."""
    carrito = sesion["carrito"]
    ultima = sesion.get("ultima_cotizacion") or {}
    if not carrito and not (ultima.get("archivo") and os.path.isfile(os.path.join(PDF_DIR, ultima["archivo"]))):
        return "⚠️ Tu carrito está vacío. Agrega productos y luego pídeme enviar la cotización por correo.", None
    try:
        _base.limitar("cotmail:s:" + session_id, MAX_COT_CORREO_SESION, 3600)
        _base.limitar("cotmail:d:" + correo, MAX_COT_CORREO_DIRECCION, 86400)
        _base.limitar("cotmail:e:%d" % empresa_id, MAX_COT_CORREO_EMPRESA, 86400)
        if ip:
            _base.limitar("cotmail:ip:" + ip, MAX_COT_CORREO_IP, 3600)
    except ErrorNegocio:
        return ("Por seguridad, ya se enviaron varias cotizaciones por correo. Espera un rato o escribe 'cotizar' para descargar tu PDF aquí mismo.", None)
    nombre_empresa = None if empresa_id == 1 else (empresas.obtener(empresa_id) or {}).get("nombre")
    if carrito:
        items = list(carrito)
        archivo = generar_pdf_cotizacion(items, session_id, nombre_empresa)
        cot_id = None
        try:
            cot_id = plataforma.registrar_cotizacion("web", session_id, archivo, items, empresa_id)
        except Exception as e:  # noqa: BLE001 - el registro nunca debe impedir el envío
            print(f"[plataforma] no se pudo registrar: {type(e).__name__}")
        carrito.clear()
        sesion["ultima_cotizacion"] = {"archivo": archivo, "id": cot_id}
    else:
        archivo, cot_id = ultima["archivo"], ultima.get("id")
        items = []
    try:
        with open(os.path.join(PDF_DIR, archivo), "rb") as f:
            pdf = f.read()
    except OSError:
        return "No pude preparar el archivo. Escribe 'cotizar' para generarlo de nuevo.", None
    total, nombre = 0, (nombre_empresa or config.get("nombre_empresa") or "nuestra tienda")
    if cot_id:
        with _base.lectura() as c:
            fila = c.execute("SELECT items_json, total FROM cotizaciones WHERE id=?", (cot_id,)).fetchone()
        if fila:
            total, items = fila["total"], json.loads(fila["items_json"])
    detalle = "\n".join(f"- {i['nombre']}: {fmt_precio(i['precio'])}" for i in items[:30])
    texto = (f"Hola,\n\nAdjuntamos la cotización que armaste en el chat de {nombre}.\n\n{detalle}\n\n"
             + (f"Total: {fmt_precio(total)}\n\n" if total else "")
             + "Los precios y la disponibilidad pueden cambiar; esta cotización no es una reserva.\n"
             "Si no la pediste tú, puedes ignorar este mensaje: no te enviaremos nada más.")
    estado = plataforma.enviar_correo([correo], f"Tu cotización de {nombre}", texto, adjuntos=[("Cotizacion.pdf", pdf)])
    if cot_id:
        try:
            plataforma.anotar_envio_cotizacion(cot_id, correo if estado == "enviado" else "", estado)
        except Exception as e:  # noqa: BLE001
            print(f"[plataforma] no se pudo anotar el envío: {type(e).__name__}")
    if estado == "enviado":
        return (f"✅ Te envié la cotización a {_enmascarar_correo(correo)}. Revisa también la carpeta de spam.\n"
                "Guardé ese correo solo para esta cotización y su seguimiento. También puedes descargar el PDF aquí.", archivo)
    return ("No pude enviar el correo en este momento. 😕 Puedes descargar tu cotización aquí mismo y reenviarla tú.", archivo)


def procesar_mensaje(session_id: str, texto: str, empresa_id: int = 1, ip: str = ""):
    """Devuelve (respuesta, nombre_pdf_o_None). Al terminar guarda la sesión en la base de datos."""
    try:
        return _procesar_mensaje(session_id, texto, empresa_id, ip)
    finally:
        guardar_sesion(obtener_sesion(session_id, empresa_id))


def _procesar_mensaje(session_id: str, texto: str, empresa_id: int = 1, ip: str = ""):
    sesion = obtener_sesion(session_id, empresa_id)
    carrito = sesion["carrito"]
    opciones = sesion["ultimas_opciones"]
    texto_n = plegar(texto).strip()
    palabras = re.findall(r"\w+", texto_n)

    sesion.pop("_tarjetas", None)       # solo la búsqueda de este mensaje puede dejar tarjetas
    hist = sesion.setdefault("historial", [])
    hist.append(texto[:200])
    del hist[:-20]

    # Correo para enviarle la cotización
    intento_correo = sesion.pop("esperando_correo_cot", 0)
    if intento_correo:
        if texto_n in _NO or texto_n in {"cancelar", "cancela", "nada"}:
            return "Está bien. Puedes descargar tu cotización con 'cotizar' cuando quieras.", None
        correo = _correo_en_texto(texto)
        if correo:
            return _enviar_cotizacion(session_id, empresa_id, sesion, correo, ip)
        if intento_correo < 2:
            sesion["esperando_correo_cot"] = intento_correo + 1
            return "No reconocí un correo válido. Escríbelo así: nombre@dominio.cl (o 'cancelar').", None
        return "No pude leer un correo válido. Cuando quieras, pídeme de nuevo «enviar la cotización por correo».", None

    # Nombre (obligatorio) de quien pidió hablar con una persona
    intento = sesion.pop("esperando_nombre", 0)
    if intento:
        if texto_n in _NO or texto_n in {"cancelar", "cancela", "nada"}:
            return "Está bien. Puedes seguir buscando productos cuando quieras.", None
        if pide_persona(texto_n):               # repitió el pedido en vez de dar su nombre
            sesion["esperando_nombre"] = intento
            return MENSAJE_PEDIR_NOMBRE, None
        contacto = _datos_para_persona(texto)
        if contacto:
            return _derivar(session_id, empresa_id, "usuario_solicita_persona", "", sesion, contacto), None
        if intento < 2:
            sesion["esperando_nombre"] = intento + 1
            return "Necesito tu nombre para avisar al equipo. ¿Cómo te llamas? (o escribe 'cancelar')", None
        return "No pude entender tu nombre. Escribe 'hablar con una persona' cuando quieras intentarlo de nuevo.", None
    # Datos de contacto después de haber pedido una persona
    if sesion.pop("esperando_contacto", False):
        contacto = _contacto_desde_texto(texto)
        if contacto:
            return _derivar(session_id, empresa_id, "usuario_solicita_persona", "", sesion, contacto), None
    # Respuesta a «¿quieres que una persona te ayude?» (producto no encontrado o pregunta fuera de tema)
    if sesion.pop("ofrecer_derivar", None) is not None:
        consulta = sesion.pop("consulta_sin_resultado", "")
        motivo = sesion.pop("motivo_derivar", "producto_no_encontrado")
        detalle = f"Producto buscado: {consulta}" if motivo == "producto_no_encontrado" else f"Consulta: {consulta}"
        contacto = _contacto_desde_texto(texto)
        if contacto:                      # dejó su teléfono o correo en vez de responder sí/no
            return _derivar(session_id, empresa_id, motivo, detalle, sesion, contacto), None
        if texto_n in _SI:
            return _derivar(session_id, empresa_id, motivo, detalle, sesion), None
        if texto_n in _NO:
            return "Está bien. Puedes buscar otro producto cuando quieras.", None

    if pide_persona(texto_n):
        if atencion.abierta(empresa_id, session_id):          # ya tiene una solicitud abierta: no se pide el nombre otra vez
            return _derivar(session_id, empresa_id, "usuario_solicita_persona", "", sesion), None
        sesion["esperando_nombre"] = 1
        return MENSAJE_PEDIR_NOMBRE, None

    if texto_n in SALUDOS:
        return AYUDA, None

    if texto_n in VER_CARRITO:
        if not carrito:
            return "🛒 Tu carrito está vacío.", None
        return "🛒 Tu carrito:\n" + "\n".join(_lineas_carrito(carrito)), None

    if texto_n in VACIAR_CARRITO:
        carrito.clear()
        return "🗑️ Carrito vaciado.", None

    pide_envio = _POR_MEDIO.search(texto_n) or (_PIDE_ENVIO.search(texto_n) and _MEDIO_ENVIO.search(texto_n))
    if pide_envio and _RE_MEDIO_CORREO.search(texto_n) and plataforma.correo_configurado():
        if not carrito and not sesion.get("ultima_cotizacion"):
            return "⚠️ Tu carrito está vacío. Busca un producto, agrégalo con su letra y luego pídeme enviar la cotización por correo.", None
        correo = _correo_en_texto(texto)
        if correo:
            return _enviar_cotizacion(session_id, empresa_id, sesion, correo, ip)
        sesion["esperando_correo_cot"] = 1
        return "¿A qué correo te envío la cotización? Escribe tu dirección (o 'cancelar').", None

    if pide_envio:
        sesion["ofrecer_derivar"] = True
        sesion["consulta_sin_resultado"] = texto[:200]
        sesion["motivo_derivar"] = "envio_cotizacion"
        return MENSAJE_ENVIO, None

    if any(p.startswith("cotiz") or p == "pdf" for p in palabras):
        if not carrito:
            return "⚠️ Tu carrito está vacío. Busca un producto y escribe su letra (a, b, c…) para agregarlo.", None
        archivo = generar_pdf_cotizacion(carrito, session_id, None if empresa_id == 1 else (empresas.obtener(empresa_id) or {}).get('nombre'))
        cantidad = len(carrito)
        total = sum(p["precio"] for p in carrito)
        cot_id = None
        try:
            cot_id = plataforma.registrar_cotizacion("web", session_id, archivo, list(carrito), empresa_id)
        except Exception as e:  # noqa: BLE001 - el registro nunca debe afectar al cliente
            print(f"[plataforma] no se pudo registrar: {type(e).__name__}")
        sesion["ultima_cotizacion"] = {"archivo": archivo, "id": cot_id}
        carrito.clear()
        return (
            f"✅ ¡Cotización generada! {cantidad} producto(s), total {fmt_precio(total)}.\n"
            f"Archivo: {archivo}",
            archivo,
        )

    if SELECCION_RE.fullmatch(texto_n):
        if not opciones:
            return "Primero busca un producto (ej: shampoo) y luego escribe la letra de la opción.", None
        agregados, invalidos = [], []
        fichas = re.findall(r"\d+|\b[a-e]\b", texto_n)
        for n in dict.fromkeys(_indice_opcion(x) for x in fichas):
            if n in opciones:
                carrito.append(opciones[n])
                agregados.append(f"🛒 Agregado: {opciones[n]['nombre']} ({fmt_precio(opciones[n]['precio'])})")
            else:
                invalidos.append(_token_opcion(n).upper())
        partes = list(agregados)
        if invalidos:
            partes.append(f"❌ No existe la opción {', '.join(invalidos)} en la lista actual.")
        if agregados:
            partes.append(f"📦 Total en carrito: {len(carrito)}. Escribe 'cotizar' para generar tu PDF.")
        return "\n".join(partes), None

    if _FUERA_DE_TEMA.search(texto_n):
        sesion["ofrecer_derivar"] = True
        sesion["consulta_sin_resultado"] = texto[:200]
        sesion["motivo_derivar"] = "consulta_fuera_de_tema"
        return MENSAJE_FUERA_DE_TEMA, None

    resultados = buscar_productos(texto, LIMITE_RESULTADOS, empresa_id)
    if not resultados:
        sesion["ofrecer_derivar"] = True
        sesion["consulta_sin_resultado"] = texto[:200]
        return ("No encontré productos en el catálogo que coincidan con tu búsqueda.\n"
                "¿Quieres que dejemos tu consulta para que una persona del equipo la revise? Responde 'sí' o 'no', "
                "o escribe tu nombre y un teléfono o correo para que te contacten."), None

    opciones.clear()
    fix = correcciones_de(texto, empresa_id)
    lineas = ["Entendí «" + "», «".join(fix.values()) + "». Encontré estas opciones:"] if fix else ["Encontré estas opciones:"]
    # Asistente con modelo de lenguaje (opcional): redacta con los productos encontrados; si no hay clave o falla, queda el texto de siempre
    hechos_ia = contexto_para_ia(texto, LIMITE_RESULTADOS, empresa_id)
    redactado = ia.redactar(texto, hechos_ia)
    if redactado:
        lineas = [redactado, "Estas son las opciones:"]
    for idx, prod in enumerate(resultados, 1):
        opciones[idx] = {"id": prod["id"], "nombre": prod["nombre"], "precio": prod["precio"]}
        lineas.append(f"[{_token_opcion(idx)}] {prod['nombre']} - {fmt_precio(prod['precio'])}{_texto_stock(prod)}")
    if not redactado and os.environ.get("LIA_RECOMENDACION_LOCAL", "1") != "0":
        sugerencia = ia.recomendacion_local(hechos_ia, _comparable_con(texto))             # gratis y sin modelo: reglas sobre datos reales
        if sugerencia:
            lineas.append(sugerencia)
    lineas.append("👉 Escribe la letra (a, b, c…) o toca + para agregar al carrito.")
    sesion["_tarjetas"] = _tarjetas(resultados, opciones)
    if len(resultados) >= LIMITE_RESULTADOS and len(expandir_terminos(texto)[0]) <= 1:
        lineas.append("💡 Hay más opciones. Para afinar, agrega la marca, el tamaño o para qué lo vas a usar.")
    return "\n".join(lineas), None


# ---------------------------------------------------------------- endpoints
class ChatEntrada(BaseModel):
    mensaje: str = Field("", max_length=500)
    # El identificador de sesión es el "secreto" de la conversación y del carrito: mínimo 24 caracteres (los generan los navegadores con crypto)
    session_id: str = Field(..., pattern=r"^[\w-]{24,64}$")
    empresa: str = Field("pits", pattern=r"^[a-z0-9_-]{1,40}$")


MAX_CHAT_SESION = 20       # mensajes por minuto en una misma sesión
MAX_CHAT_IP = 90           # mensajes por minuto desde una misma IP (varias personas pueden compartir la IP de una tienda)


def _limitar(clave: str, maximo: int, ventana: int = 60):
    plataforma.limitar_http(clave, maximo, ventana)


@app.post("/api/chat")
def chat_web(data: ChatEntrada, request: Request = None):
    _limitar("chat:s:" + data.session_id, MAX_CHAT_SESION)
    _limitar("chat:ip:" + _base.ip_cliente(request), MAX_CHAT_IP)
    mensaje = data.mensaje.strip()
    if not mensaje:
        return {"respuesta": "Escribe el producto que buscas.", "pdf": None}
    emp = empresas.id_por_codigo(data.empresa)
    if emp is None:
        raise HTTPException(status_code=404, detail="Empresa no encontrada.")
    ficha = empresas.obtener(emp)
    if not ficha or "chatbot" not in ficha["modulos"]:
        raise HTTPException(status_code=403, detail="El asistente no está habilitado para esta empresa.")
    sid = data.session_id
    # Atención en vivo: si una persona atiende esta sesión, el bot no responde; el mensaje va al trabajador.
    abierta_ = None
    try:
        abierta_ = atencion.abierta(emp, sid) if atencion.es_sesion_viva(sid) else None
    except Exception as e:  # noqa: BLE001 - si falla la consulta, el bot sigue funcionando
        print(f"[atencion] {type(e).__name__}")
    if abierta_:
        contacto = None
        if abierta_["contacto_pedido_en"] and not abierta_["contacto_telefono"] and not abierta_["contacto_correo"]:
            contacto = _contacto_desde_texto(mensaje)
            if contacto:
                derivaciones.crear(emp, "web", sid, "usuario_solicita_persona", "", contacto)
        if abierta_["estado"] in ("en_atencion", "contactada"):
            try:
                atencion.mensaje_cliente(emp, sid, mensaje)
            except ErrorNegocio as e:
                raise HTTPException(status_code=e.status, detail=e.mensaje)
            return {"respuesta": "✅ Anoté tu contacto en la solicitud." if contacto else "", "silencio": not contacto, "pdf": None, "productos": [],
                    "sugerencias": [], "atencion": atencion.estado_publico(emp, sid)}
        if contacto:
            return {"respuesta": "✅ Listo, agregué tus datos de contacto a la solicitud. El equipo la revisará.", "pdf": None, "productos": [],
                    "sugerencias": [], "atencion": atencion.estado_publico(emp, sid)}
    with lock:
        respuesta, archivo = procesar_mensaje(sid, mensaje, emp, _base.ip_cliente(request) if request is not None else "")
    _registrar(plataforma.registrar_intercambio, "web", sid, mensaje, respuesta, emp)
    extra = obtener_sesion(sid, emp).pop("_tarjetas", None) or {}
    try:
        estado_atencion = atencion.estado_publico(emp, sid)
    except Exception:  # noqa: BLE001
        estado_atencion = {"abierta": False, "estado": "", "atiende": ""}
    return {"respuesta": respuesta, "pdf": f"/api/pdf/{archivo}" if archivo else None,
            "productos": extra.get("productos", []), "sugerencias": extra.get("sugerencias", []), "atencion": estado_atencion}


# ---------------------------------------------------------------- carrito compartido (chat + tienda en línea)
class CarritoEntrada(BaseModel):
    session_id: str = Field(..., pattern=r"^[\w-]{24,64}$")
    empresa: str = Field("pits", pattern=r"^[a-z0-9_-]{1,40}$")
    id: int = Field(0, ge=0, le=10 ** 12)
    cantidad: int = Field(0, ge=0, le=tienda.MAX_UNIDADES_LINEA)


def _empresa_carrito(codigo: str) -> int:
    emp = empresas.id_por_codigo(codigo)
    if emp is None:
        raise HTTPException(status_code=404, detail="Empresa no encontrada.")
    return emp


def _carrito_publico(sesion, emp: int) -> dict:
    """El carrito de la sesión, con precio y disponibilidad al día. Es el mismo que ve el chat: lo que se agrega en uno aparece en el otro."""
    cuenta = {}
    for it in sesion["carrito"]:
        cuenta[it.get("id")] = cuenta.get(it.get("id"), 0) + 1
    datos = tienda.por_ids(emp, list(cuenta))
    items = []
    for pid, n in cuenta.items():
        d = datos.get(pid)
        if d and d["max"] > 0:
            items.append({"id": pid, "nombre": d["nombre"], "precio": d["precio"], "max": d["max"], "cantidad": min(n, d["max"])})
    return {"items": items, "unidades": sum(i["cantidad"] for i in items), "total": sum(i["cantidad"] * i["precio"] for i in items)}


@app.get("/api/carrito")
def carrito_ver(session_id: str, empresa: str = "pits", request: Request = None):
    _limitar("carrito:s:" + session_id, 120)
    if not re.fullmatch(r"[\w-]{24,64}", session_id) or not re.fullmatch(r"[a-z0-9_-]{1,40}", empresa):
        raise HTTPException(status_code=422, detail="Datos no válidos.")
    emp = _empresa_carrito(empresa)
    with lock:
        sesion = obtener_sesion(session_id, emp)
        guardar_sesion(sesion, forzar=False)      # solo renueva el vencimiento cada 5 minutos
        return _carrito_publico(sesion, emp)


@app.post("/api/carrito")
def carrito_fijar(data: CarritoEntrada):
    """Deja un producto con la cantidad indicada (0 lo quita). Sirve a la tienda en línea; el chat ve el mismo carrito."""
    _limitar("carrito:s:" + data.session_id, 120)
    emp = _empresa_carrito(data.empresa)
    if data.id < 1:
        raise HTTPException(status_code=422, detail="Producto no válido.")
    with lock:
        sesion = obtener_sesion(data.session_id, emp)
        carrito = sesion["carrito"]
        if data.cantidad > 0:
            d = tienda.por_ids(emp, [data.id]).get(data.id)
            if not d:
                raise HTTPException(status_code=404, detail="Ese producto ya no está disponible.")
            if data.cantidad > d["max"]:
                raise HTTPException(status_code=409, detail="No hay más unidades disponibles de este producto." if d["max"] else "Este producto está agotado.")
        resto = [it for it in carrito if it.get("id") != data.id]
        if data.cantidad > 0 and len(resto) + data.cantidad > 200:
            raise HTTPException(status_code=409, detail="El carrito llegó a su límite.")
        carrito[:] = resto + ([{"id": data.id, "nombre": d["nombre"], "precio": d["precio"]}] * data.cantidad if data.cantidad > 0 else [])
        guardar_sesion(sesion)
        return _carrito_publico(sesion, emp)


@app.post("/api/carrito/vaciar")
def carrito_vaciar(data: CarritoEntrada):
    _limitar("carrito:s:" + data.session_id, 120)
    emp = _empresa_carrito(data.empresa)
    with lock:
        sesion = obtener_sesion(data.session_id, emp)
        sesion["carrito"].clear()
        guardar_sesion(sesion)
        return _carrito_publico(sesion, emp)


@app.get("/api/pdf/{nombre}")
def descargar_pdf(nombre: str):
    if not PDF_NOMBRE_RE.fullmatch(nombre):
        raise HTTPException(status_code=404, detail="Archivo no encontrado")
    ruta = os.path.join(PDF_DIR, nombre)
    if not os.path.isfile(ruta):
        raise HTTPException(status_code=404, detail="Archivo no encontrado o expirado")
    return FileResponse(ruta, media_type="application/pdf", filename=nombre)


@app.get("/api/health")
def health():
    return {"ok": True, "productos": len(cargar_catalogo())}


@app.get("/")
def inicio():
    if os.path.isfile(INDEX_PATH):
        return FileResponse(INDEX_PATH, media_type="text/html")
    return {"ok": True, "mensaje": "API activa. Coloca index.html junto a app.py para ver la demo."}


@app.get("/widget.js")
def widget_js():
    """Script incrustable: <script src="https://TU-SERVIDOR/widget.js" defer></script>"""
    if not os.path.isfile(WIDGET_PATH):
        raise HTTPException(status_code=404, detail="widget.js no encontrado")
    return FileResponse(WIDGET_PATH, media_type="application/javascript")


# ---------------------------------------------------------------- navegación entre módulos
# Rutas limpias de cada demostración:
#   /            página principal          /whatsapp  Próximamente (opción 1)
#   /chatbot     demo del chatbot web      /totem     tótem de autoatención (opción 3)
#   /bodega      panel de bodega del tótem /nav.js    barra de navegación compartida
def _archivo_html(ruta: str, nombre: str):
    if not os.path.isfile(ruta):
        raise HTTPException(status_code=404, detail=f"{nombre} no encontrado")
    return FileResponse(ruta, media_type="text/html")


@app.get("/chatbot")
def chatbot_demo():
    return _archivo_html(DEMO_PATH, "demo-tienda.html")


@app.get("/demo", include_in_schema=False)
def demo_tienda():
    """Ruta anterior de la demo del chatbot: se mantiene para no romper enlaces."""
    return RedirectResponse(url="/chatbot")


@app.get("/whatsapp")
def whatsapp_proximamente():
    return _archivo_html(WHATSAPP_PATH, "whatsapp.html")


@app.get("/plataforma")
def plataforma_panel():
    # Enlace de siempre: lleva al inicio de sesión, que redirige según el rol (admin o cliente)
    return RedirectResponse("/login", status_code=302)


@app.get("/login")
def login_pagina():
    return _archivo_html(LOGIN_PATH, "login.html")


@app.get("/admin")
def admin_panel():
    return _archivo_html(ADMIN_PATH, "admin.html")


def _version_panel() -> str:
    """Cambia cuando cambia cualquier archivo del panel: así el navegador nunca usa una copia vieja de los scripts."""
    ultimo = os.path.getmtime(PANEL_PATH) if os.path.isfile(PANEL_PATH) else 0
    for carpeta, _, archivos in os.walk(PANEL_ASSETS_DIR):
        for a in archivos:
            ultimo = max(ultimo, os.path.getmtime(os.path.join(carpeta, a)))
    return str(int(ultimo))


@app.get("/panel")
def panel_gestion():
    if not os.path.isfile(PANEL_PATH):
        raise HTTPException(status_code=404, detail="panel.html no encontrado")
    with open(PANEL_PATH, encoding="utf-8") as f:
        html = f.read().replace("{{V}}", _version_panel())
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@app.get("/cliente")
def cliente_panel():
    return _archivo_html(CLIENTE_PATH, "cliente.html")


# Pedidos del tótem (/api/pedidos) y API del panel (/api/plataforma/*): ver plataforma.py
plataforma.registrar_rutas(app, cargar_catalogo, config, lambda: len(grupos_sinonimos))

# Panel de gestión (catálogo, inventario, ventas, caja, solicitudes, reportes, clientes, usuarios): ver rutas_panel.py
rutas_panel.registrar(app)


@app.get("/nav.js")
def nav_js():
    if not os.path.isfile(NAV_PATH):
        raise HTTPException(status_code=404, detail="nav.js no encontrado")
    return FileResponse(NAV_PATH, media_type="application/javascript")


@app.get("/cuenta.js")
def cuenta_js():
    """Menú de cuenta (nombre, cargo, cambiar contraseña, cerrar sesión) compartido por los paneles."""
    if not os.path.isfile(CUENTA_PATH):
        raise HTTPException(status_code=404, detail="cuenta.js no encontrado")
    return FileResponse(CUENTA_PATH, media_type="application/javascript")


def _pagina_totem(nombre: str):
    """Sirve una página de totem/ en una ruta sin carpeta (/totem, /bodega).
    Se inserta <base href="/totem/"> para que sus rutas relativas (catalogo.js, ../api/ticket…) sigan funcionando."""
    ruta = os.path.join(TOTEM_DIR, nombre)
    if not os.path.isfile(ruta):
        raise HTTPException(status_code=404, detail=f"totem/{nombre} no encontrado")
    with open(ruta, encoding="utf-8") as f:
        html = f.read()
    html = html.replace("<head>", '<head>\n<base href="/totem/">', 1)
    return HTMLResponse(html)


@app.get("/totem")
def totem_demo():
    return _pagina_totem("totem.html")


def _pagina_bodega(request: Request):
    """La bodega muestra pedidos de clientes: exige sesión con permiso para verlos. Solo la demo incrustada de la
    página principal (?embed=1) funciona sin sesión, y esa trabaja con datos locales del navegador, no con los del servidor."""
    if request.query_params.get("embed") != "1":
        u = auth.usuario_actual(request)
        if u is None:
            return RedirectResponse("/login?volver=" + "%2Fbodega", status_code=302)
        if not rutas_panel.tiene_permiso(u, "pedidos.ver"):
            return HTMLResponse("<!doctype html><meta charset=utf-8><title>Sin permiso</title><body style='font-family:sans-serif;padding:2em'>"
                                "<h2>Sin permiso</h2><p>Tu usuario no puede ver los pedidos del tótem. Pídele acceso a quien administra tu empresa.</p>"
                                "<p><a href='/panel'>Volver al panel</a></p>", status_code=403)
    return _pagina_totem("bodega.html")


@app.get("/bodega")
def bodega_demo(request: Request):
    return _pagina_bodega(request)


@app.get("/totem/bodega.html")
def bodega_estatica(request: Request):
    return _pagina_bodega(request)


# ---------------------------------------------------------------- tótem: ticket en PDF
# (la simulación de pedidos del tótem vive en el navegador; aquí solo se genera el PDF del ticket)
class ItemTicket(BaseModel):
    nombre: str = Field(..., max_length=120)
    cantidad: int = Field(..., ge=1, le=99)
    precio: int = Field(..., ge=0, le=10_000_000)


class TicketEntrada(BaseModel):
    numero: int = Field(..., ge=1, le=999999)
    fecha: str = Field("", max_length=40)
    estado: str = Field("", max_length=40)
    items: List[ItemTicket] = Field(..., min_length=1, max_length=50)


@registrar_api("ReportLab (Ticket de pedido)")
def generar_pdf_ticket(data: TicketEntrada):
    """Ticket tipo comprobante de 80 mm; el total se calcula aquí, no se confía en el del cliente."""
    os.makedirs(PDF_DIR, exist_ok=True)
    limpiar_pdfs_viejos()
    nombre_archivo = f"Ticket_{secrets.token_hex(16)}.pdf"
    ruta_pdf = os.path.join(PDF_DIR, nombre_archivo)

    ancho, margen = 80 * mm, 8
    disponible = ancho - 2 * margen - 12  # 12 = relleno interno del marco de ReportLab
    base = getSampleStyleSheet()["Normal"]
    normal = ParagraphStyle("TkN", parent=base, fontSize=8, leading=10)
    centro = ParagraphStyle("TkC", parent=normal, alignment=1)
    titulo = ParagraphStyle("TkT", parent=centro, fontName="Helvetica-Bold", fontSize=13, leading=16)
    numero = ParagraphStyle("TkNum", parent=centro, fontName="Helvetica-Bold", fontSize=24, leading=28)
    negrita = ParagraphStyle("TkB", parent=normal, fontName="Helvetica-Bold")
    derecha = ParagraphStyle("TkR", parent=normal, alignment=2)
    derecha_b = ParagraphStyle("TkRB", parent=derecha, fontName="Helvetica-Bold")

    def linea():
        return HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#5e7a5d"), dash=(2, 2), spaceBefore=5, spaceAfter=5)

    filas = [[Paragraph("Producto", negrita), Paragraph("Cant.", derecha_b), Paragraph("Subtotal", derecha_b)]]
    total = 0
    for it in data.items:
        sub = it.cantidad * it.precio
        total += sub
        filas.append([Paragraph(texto_pdf(it.nombre), normal), Paragraph(f"{it.cantidad} x", derecha), Paragraph(fmt_precio(sub), derecha)])
    tabla = Table(filas, colWidths=[disponible * 0.56, disponible * 0.16, disponible * 0.28])
    tabla.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.black),
        ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
    ]))
    total_t = Table(
        [[Paragraph("TOTAL", ParagraphStyle("TkTot", parent=negrita, fontSize=11, leading=13)),
          Paragraph(fmt_precio(total), ParagraphStyle("TkTotR", parent=derecha_b, fontSize=11, leading=13))]],
        colWidths=[disponible * 0.5, disponible * 0.5],
    )
    total_t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))

    historia = [
        Paragraph(f"<b>{texto_pdf(EMPRESA)}</b>", titulo),
        Paragraph("Ticket de pedido", centro), linea(),
        Paragraph(f"#{data.numero}", numero),
        Paragraph(texto_pdf(data.fecha), centro), linea(),
        tabla, linea(), total_t, Spacer(1, 6),
    ]
    if data.estado:
        historia.append(Paragraph(f"<b>ESTADO: {texto_pdf(data.estado.upper())}</b>", centro))
    historia += [Spacer(1, 6), Paragraph("Presenta este número en el mesón.<br/>Demostración: sin valor comercial.", centro)]

    alto = 2 * margen + 12 + 10
    for f in historia:
        _, h = f.wrap(disponible, 100000)
        alto += h + f.getSpaceBefore() + f.getSpaceAfter()

    doc = SimpleDocTemplate(ruta_pdf, pagesize=(ancho, alto), leftMargin=margen, rightMargin=margen, topMargin=margen, bottomMargin=margen)
    doc.build(historia)
    return nombre_archivo


@app.post("/api/ticket")
def crear_ticket(data: TicketEntrada, request: Request = None):
    _limitar("ticket:ip:" + _base.ip_cliente(request), 20, 600)       # cada ticket crea un archivo en el servidor
    return {"pdf": f"/api/pdf/{generar_pdf_ticket(data)}"}


# Archivos del tótem y del panel de bodega (HTML/CSS/JS estáticos): /totem/totem.html y /totem/bodega.html
if os.path.isdir(TOTEM_DIR):
    app.mount("/totem", StaticFiles(directory=TOTEM_DIR), name="totem")
if os.path.isdir(PANEL_ASSETS_DIR):                 # /panel-assets/panel.css y /panel-assets/js/*.js
    app.mount("/panel-assets", StaticFiles(directory=PANEL_ASSETS_DIR), name="panel-assets")

# Fotos de productos de la tienda en línea: /img/productos/<archivo> (ver tienda.IMG_DIR)
IMG_DIR = os.path.join(BASE_DIR, "img")
if os.path.isdir(IMG_DIR):
    app.mount("/img", StaticFiles(directory=IMG_DIR), name="img")
