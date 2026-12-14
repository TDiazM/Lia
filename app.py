import difflib
import json
import os
import re
import sqlite3
import threading
import time
import unicodedata
from datetime import datetime
from typing import List
from xml.sax.saxutils import escape as xml_escape

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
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
from base import ErrorNegocio
import derivaciones
import empresas
import erp
import plataforma
import rutas_panel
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

PDF_NOMBRE_RE = re.compile(r"(?:Cotizacion|Ticket)_\w{1,20}_\d{8}_\d{6}\.pdf")
PDF_MAX_EDAD_SEG = 24 * 3600
SESION_MAX_EDAD_SEG = 2 * 3600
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
    "quiero", "busco", "necesito", "hola", "favor", "algo", "mi", "mis", "tu", "sus",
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
    allow_origins=config.get("origenes_permitidos", ["*"]),
    allow_credentials=False,  # "*" con credenciales no es válido ni seguro
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

sesiones = {}
lock = threading.Lock()


def _registrar(funcion, *args):
    """Guarda datos en la plataforma (data/plataforma.db). Si falla, el chat sigue funcionando igual."""
    try:
        funcion(*args)
    except Exception as e:  # noqa: BLE001 - el registro nunca debe afectar al cliente
        print(f"[plataforma] no se pudo registrar: {e}")


_registrar(plataforma.iniciar)

_al_iniciar = getattr(app, "on_event", None)      # el sustituto de pruebas no tiene on_event
if _al_iniciar:
    @app.on_event("startup")
    def _iniciar_vigilante():
        """Cada 30 s revisa las solicitudes que nadie ha tomado en 5 minutos y avisa a los trabajadores."""
        atencion.iniciar_vigilante()


def obtener_sesion(session_id: str, empresa_id: int = 1):
    session_id = plataforma.clave_sesion(empresa_id, session_id)
    ahora = time.time()
    # Limpieza de sesiones viejas para que la memoria no crezca sin límite
    for sid in [s for s, d in sesiones.items() if ahora - d["visto"] > SESION_MAX_EDAD_SEG]:
        del sesiones[sid]
    while len(sesiones) >= SESIONES_MAX and session_id not in sesiones:
        del sesiones[min(sesiones, key=lambda s: sesiones[s]["visto"])]
    sesion = sesiones.setdefault(session_id, {"carrito": [], "ultimas_opciones": {}, "visto": ahora})
    sesion["visto"] = ahora
    return sesion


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
    if not re.search(r"(?<!\w)" + re.escape(termino), texto):
        return 0.0
    exacta = re.search(r"(?<!\w)" + re.escape(termino) + r"(?!\w)", texto) is not None
    return peso_nombre * (2.0 if exacta else 1.0) if peso_nombre else peso_detalle


_vocab_cache = {}


def _vocabulario(catalogo) -> list:
    """Palabras que aparecen en el catálogo (y en los grupos de sinónimos); sirve para corregir errores de tipeo."""
    clave = (id(catalogo), len(catalogo))
    if _vocab_cache.get("clave") != clave:
        palabras = set()
        for prod in catalogo:
            palabras.update(w for w in re.findall(r"\w+", prod["nombre_n"]) if len(w) >= 4 and w not in NO_PRODUCTO)
        for grupo in grupos_sinonimos:
            palabras.update(w for w in grupo if len(w) >= 4)
        _vocab_cache["clave"], _vocab_cache["palabras"] = clave, sorted(palabras)
    return _vocab_cache["palabras"]


def corregir_terminos(originales: list, catalogo) -> dict:
    """Para cada palabra que no existe en el catálogo, busca la más parecida («aseite» -> «aceite»). Devuelve {escrita: corregida}."""
    vocab, vocab_set, fix = _vocabulario(catalogo), None, {}
    vocab_set = set(vocab)
    for t in originales:
        if len(t) < 4 or t.isdigit() or t in vocab_set or any(_equivalentes(t, v) for v in vocab if v[0] == t[0]):
            continue
        cerca = difflib.get_close_matches(t, vocab, n=1, cutoff=0.74 if len(t) <= 5 else 0.78)
        if cerca:
            fix[t] = cerca[0]
    return fix


def correcciones_de(consulta: str, empresa_id: int = 1) -> dict:
    originales, _ = expandir_terminos(consulta)
    return corregir_terminos(originales, cargar_catalogo(empresa_id))


@registrar_api("Catálogo de productos")
def buscar_productos(consulta: str, limite: int = LIMITE_RESULTADOS, empresa_id: int = 1):
    catalogo = cargar_catalogo(empresa_id)
    originales, sinonimos = expandir_terminos(consulta)
    if not originales:
        return []

    corregidas = corregir_terminos(originales, catalogo)      # errores de tipeo: se buscan también con la palabra corregida
    sinonimos = list(sinonimos) + [c for c in corregidas.values() if c not in sinonimos and c not in originales]
    puntuados = []
    for prod in catalogo:
        score = 0.0
        for t in originales:
            score += _puntaje_termino(t, prod["nombre_n"], 3.0, 0)
            score += _puntaje_termino(t, prod["detalle_n"], 0, 1.0)
        for t in sinonimos:
            score += _puntaje_termino(t, prod["nombre_n"], 2.5 if t in corregidas.values() else 1.0, 0)
            score += _puntaje_termino(t, prod["detalle_n"], 0, 0.3)
        if score > 0:
            puntuados.append((score, prod))

    puntuados.sort(key=lambda x: (-x[0], x[1]["id"]))
    return [
        {"id": p["id"], "nombre": p["nombre"], "precio": p["precio"], "stock": p.get("stock"),
         "categoria": p.get("categoria", ""), "marca": p.get("marca", ""), "nombre_n": p["nombre_n"]}
        for _, p in puntuados[:limite]
    ]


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
    ahora = time.time()
    for archivo in os.listdir(PDF_DIR):
        ruta = os.path.join(PDF_DIR, archivo)
        if PDF_NOMBRE_RE.fullmatch(archivo) and ahora - os.path.getmtime(ruta) > PDF_MAX_EDAD_SEG:
            try:
                os.remove(ruta)
            except OSError:
                pass


@registrar_api("ReportLab (Generación de PDF)")
def generar_pdf_cotizacion(items_carrito, identificador, nombre_empresa=None):
    os.makedirs(PDF_DIR, exist_ok=True)
    limpiar_pdfs_viejos()

    seguro = re.sub(r"\W", "", str(identificador))[:20] or "cliente"
    nombre_archivo = f"Cotizacion_{seguro}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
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


def _datos_para_persona(texto: str):
    """Nombre (obligatorio) y, si los escribió, teléfono o correo. None si no se entiende un nombre."""
    c = _contacto_desde_texto(texto)
    if c:
        nombre, tel, correo = c["nombre"], c["telefono"], c["correo"]
    else:
        nombre, tel, correo = texto, "", ""
        nombre = re.sub(r"\b(mi nombre es|me llamo|soy)\b", " ", nombre, flags=re.I)
        nombre = " ".join(re.sub(r"[^\w\sáéíóúñÁÉÍÓÚÑ'-]", " ", nombre).split())
    if len(nombre) < 2 or len(nombre.split()) > 6 or any(ch.isdigit() for ch in nombre):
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


def procesar_mensaje(session_id: str, texto: str, empresa_id: int = 1):
    """Devuelve (respuesta, nombre_pdf_o_None)."""
    sesion = obtener_sesion(session_id, empresa_id)
    carrito = sesion["carrito"]
    opciones = sesion["ultimas_opciones"]
    texto_n = plegar(texto).strip()
    palabras = re.findall(r"\w+", texto_n)

    sesion.pop("_tarjetas", None)       # solo la búsqueda de este mensaje puede dejar tarjetas
    hist = sesion.setdefault("historial", [])
    hist.append(texto[:200])
    del hist[:-20]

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

    if _POR_MEDIO.search(texto_n) or (_PIDE_ENVIO.search(texto_n) and _MEDIO_ENVIO.search(texto_n)):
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
        _registrar(plataforma.registrar_cotizacion, "web", session_id, archivo, list(carrito), empresa_id)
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
    for idx, prod in enumerate(resultados, 1):
        opciones[idx] = {"id": prod["id"], "nombre": prod["nombre"], "precio": prod["precio"]}
        lineas.append(f"[{_token_opcion(idx)}] {prod['nombre']} - {fmt_precio(prod['precio'])}{_texto_stock(prod)}")
    lineas.append("👉 Escribe la letra (a, b, c…) o toca + para agregar al carrito.")
    sesion["_tarjetas"] = _tarjetas(resultados, opciones)
    if len(resultados) >= LIMITE_RESULTADOS and len(expandir_terminos(texto)[0]) <= 1:
        lineas.append("💡 Hay más opciones. Para afinar, agrega la marca, el tamaño o para qué lo vas a usar.")
    return "\n".join(lineas), None


# ---------------------------------------------------------------- endpoints
class ChatEntrada(BaseModel):
    mensaje: str = Field("", max_length=500)
    session_id: str = Field("web_demo", pattern=r"^[\w-]{1,64}$")
    empresa: str = Field("pits", pattern=r"^[a-z0-9_-]{1,40}$")


@app.post("/api/chat")
def chat_web(data: ChatEntrada):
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
        if abierta_["estado"] == "en_atencion":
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
        respuesta, archivo = procesar_mensaje(sid, mensaje, emp)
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
    session_id: str = Field(..., pattern=r"^[\w-]{1,64}$")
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
def carrito_ver(session_id: str, empresa: str = "pits"):
    if not re.fullmatch(r"[\w-]{1,64}", session_id) or not re.fullmatch(r"[a-z0-9_-]{1,40}", empresa):
        raise HTTPException(status_code=422, detail="Datos no válidos.")
    emp = _empresa_carrito(empresa)
    with lock:
        return _carrito_publico(obtener_sesion(session_id, emp), emp)


@app.post("/api/carrito")
def carrito_fijar(data: CarritoEntrada):
    """Deja un producto con la cantidad indicada (0 lo quita). Sirve a la tienda en línea; el chat ve el mismo carrito."""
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
        return _carrito_publico(sesion, emp)


@app.post("/api/carrito/vaciar")
def carrito_vaciar(data: CarritoEntrada):
    emp = _empresa_carrito(data.empresa)
    with lock:
        sesion = obtener_sesion(data.session_id, emp)
        sesion["carrito"].clear()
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


@app.get("/panel")
def panel_gestion():
    return _archivo_html(PANEL_PATH, "panel.html")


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


@app.get("/bodega")
def bodega_demo():
    return _pagina_totem("bodega.html")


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
    nombre_archivo = f"Ticket_{data.numero}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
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
def crear_ticket(data: TicketEntrada):
    return {"pdf": f"/api/pdf/{generar_pdf_ticket(data)}"}


# Archivos del tótem y del panel de bodega (HTML/CSS/JS estáticos): /totem/totem.html y /totem/bodega.html
if os.path.isdir(TOTEM_DIR):
    app.mount("/totem", StaticFiles(directory=TOTEM_DIR), name="totem")
