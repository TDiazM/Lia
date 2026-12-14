"""Seguimiento de las cotizaciones que el chatbot genera y que no se convirtieron en venta.

Una cotización queda «pendiente» al crearse. Pasado el plazo configurado (por defecto 2 días) aparece en la lista
«Cotizaciones por seguir» para que una persona la contacte. Estados: pendiente, contactada, vendida, descartada.

- «Posible venta»: el sistema avisa cuando, después de la cotización, la empresa registró una venta con alguno de los
  mismos productos. Es solo una pista: quien da seguimiento decide si fue la misma persona y marca «vendida».
- Recordatorio por correo: solo si el cliente dejó su correo para recibir la cotización; se envía como máximo UNA vez
  por cotización, con un texto fijo (sin texto libre) y solo cuando una persona lo pide desde el panel.
- Cada empresa ve únicamente sus cotizaciones.
"""
import json
import os
import re
from datetime import timedelta

import base
import plataforma
from base import ErrorNegocio, ahora_iso, auditar, lectura, transaccion, una_linea

ESTADOS = ("pendiente", "contactada", "vendida", "descartada")
DIAS_POR_DEFECTO = 2


def dias_de_vida_pdf(config=None) -> float:
    """Cuántos días se conserva el PDF de una cotización (cotizacion_dias en config.json o LIA_COTIZACION_DIAS). Entre 1 y 365."""
    crudo = os.environ.get("LIA_COTIZACION_DIAS") or (config or {}).get("cotizacion_dias") or 7
    try:
        d = float(crudo)
    except (TypeError, ValueError):
        d = 7.0
    return min(max(d, 1.0), 365.0)


def _ids(items_json: str) -> list:
    try:
        return [int(i["id"]) for i in json.loads(items_json) if str(i.get("id", "")).isdigit()]
    except (ValueError, TypeError, AttributeError):
        return []


def _posible_venta(c, empresa_id: int, creada: str, ids: list):
    if not ids:
        return None
    marcas = ",".join("?" * len(ids))
    fila = c.execute(
        "SELECT v.numero, v.creada FROM erp_ventas v JOIN erp_venta_items i ON i.venta_id = v.id "
        f"WHERE v.empresa_id=? AND v.estado='completada' AND v.creada >= ? AND i.producto_id IN ({marcas}) ORDER BY v.creada LIMIT 1",
        (empresa_id, creada, *ids)).fetchone()
    return {"numero": fila["numero"], "fecha": fila["creada"]} if fila else None


def por_seguir(empresa_id: int, dias: int = DIAS_POR_DEFECTO, limite: int = 100) -> dict:
    """Cotizaciones sin cerrar con más de `dias` días, de la más reciente a la más antigua."""
    dias = max(0, min(int(dias), 365))
    limite = max(1, min(int(limite), 300))
    corte = (base.ahora() - timedelta(days=dias)).isoformat(timespec="seconds")
    with lectura() as c:
        filas = c.execute(
            "SELECT * FROM cotizaciones WHERE empresa_id=? AND seguimiento_estado IN ('pendiente','contactada') AND creada <= ? "
            "ORDER BY id DESC LIMIT ?", (empresa_id, corte, limite)).fetchall()
        items = []
        for f in filas:
            items.append({
                "id": f["id"], "creada": f["creada"], "n_items": f["n_items"], "total": f["total"], "items": json.loads(f["items_json"]),
                "tiene_correo": bool(f["contacto_correo"]), "correo": _enmascarar(f["contacto_correo"]),
                "estado": f["seguimiento_estado"], "nota": f["seguimiento_nota"], "recordatorio_en": f["recordatorio_en"],
                "pdf_disponible": plataforma.pdf_disponible(f["archivo"]), "archivo": f["archivo"],
                "posible_venta": _posible_venta(c, empresa_id, f["creada"], _ids(f["items_json"])),
            })
    return {"dias": dias, "total": len(items), "monto": sum(i["total"] for i in items), "items": items}


def _enmascarar(correo: str) -> str:
    if not correo or "@" not in correo:
        return ""
    usuario, dominio = correo.rsplit("@", 1)
    return usuario[:2] + "***@" + dominio


def marcar(empresa_id: int, usuario: dict, cotizacion_id: int, estado: str, nota: str = "", ip: str = "") -> dict:
    if estado not in ESTADOS:
        raise ErrorNegocio("Estado no válido.")
    nota = una_linea(nota, "Nota", 300) if nota else ""
    with transaccion() as c:
        f = c.execute("SELECT id FROM cotizaciones WHERE id=? AND empresa_id=?", (cotizacion_id, empresa_id)).fetchone()
        if f is None:
            raise ErrorNegocio("Cotización no encontrada.", 404)
        c.execute("UPDATE cotizaciones SET seguimiento_estado=?, seguimiento_nota=?, seguimiento_en=? WHERE id=?",
                  (estado, nota, ahora_iso(), cotizacion_id))
        auditar(c, empresa_id, usuario, "cotizacion.seguimiento", "cotizacion", cotizacion_id, {"estado": estado}, ip)
    return {"id": cotizacion_id, "estado": estado, "nota": nota}


def enviar_recordatorio(empresa_id: int, usuario: dict, cotizacion_id: int, nombre_empresa: str, ip: str = "") -> dict:
    """Un solo recordatorio por correo, con texto fijo, a quien dejó su correo al pedir la cotización."""
    with lectura() as c:
        f = c.execute("SELECT * FROM cotizaciones WHERE id=? AND empresa_id=?", (cotizacion_id, empresa_id)).fetchone()
    if f is None:
        raise ErrorNegocio("Cotización no encontrada.", 404)
    if not f["contacto_correo"]:
        raise ErrorNegocio("Esta cotización no tiene un correo del cliente.", 409)
    if f["recordatorio_en"]:
        raise ErrorNegocio("Ya se envió un recordatorio para esta cotización.", 409)
    if f["seguimiento_estado"] not in ("pendiente", "contactada"):
        raise ErrorNegocio("Esta cotización ya está cerrada.", 409)
    if not plataforma.correo_configurado():
        raise ErrorNegocio("El envío de correos no está configurado.", 409)
    lineas = "\n".join(f"- {i['nombre']}: ${int(i['precio']):,}".replace(",", ".") for i in json.loads(f["items_json"])[:30])
    texto = (f"Hola,\n\nHace unos días armaste una cotización en el chat de {re.sub(r'\s+', ' ', str(nombre_empresa or 'nuestra tienda'))[:80]}:\n\n{lineas}\n\n"
             f"Total: ${f['total']:,}".replace(",", ".") + "\n\nSi aún te interesa, escríbenos o visítanos; con gusto te ayudamos. "
             "Los precios y la disponibilidad pueden haber cambiado.\n\nEste es el único recordatorio que recibirás por esta cotización.")
    estado = plataforma.enviar_correo([f["contacto_correo"]], "Tu cotización sigue disponible", texto)
    if estado != "enviado":
        raise ErrorNegocio("No se pudo enviar el correo ahora. Inténtalo más tarde.", 502)
    with transaccion() as c:
        c.execute("UPDATE cotizaciones SET recordatorio_en=?, seguimiento_estado='contactada', seguimiento_en=? WHERE id=?",
                  (ahora_iso(), ahora_iso(), cotizacion_id))
        auditar(c, empresa_id, usuario, "cotizacion.recordatorio", "cotizacion", cotizacion_id, {}, ip)
    return {"id": cotizacion_id, "estado": "contactada"}
