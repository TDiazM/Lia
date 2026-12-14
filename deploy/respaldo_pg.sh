#!/usr/bin/env bash
# Respaldo diario de la base PostgreSQL de Lia.
#  - Lee DATABASE_URL del entorno o, si no está, de /etc/lia.env (solo esa línea; no ejecuta el archivo).
#  - Guarda un archivo comprimido en el formato de pg_dump (-Fc) en $LIA_RESPALDOS (por defecto /var/backups/lia), solo legible por su dueño.
#  - Comprueba que el archivo se pueda leer antes de darlo por bueno.
#  - Borra los respaldos con más de $LIA_RETENCION_DIAS días (por defecto 14), pero siempre deja los 3 más recientes.
#  - Nunca imprime la contraseña.
set -euo pipefail
umask 077

DESTINO="${LIA_RESPALDOS:-/var/backups/lia}"
DIAS="${LIA_RETENCION_DIAS:-14}"
ENTORNO="${LIA_ENTORNO_ARCHIVO:-/etc/lia.env}"

URL="${DATABASE_URL:-}"
if [ -z "$URL" ] && [ -r "$ENTORNO" ]; then
  URL="$(grep -m1 '^DATABASE_URL=' "$ENTORNO" | cut -d= -f2- | tr -d '\r' | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'\$//")"
fi
if [ -z "$URL" ]; then
  echo "[respaldo] No encontré DATABASE_URL (ni en el entorno ni en $ENTORNO)." >&2
  exit 1
fi
case "$DIAS" in ''|*[!0-9]*) echo "[respaldo] LIA_RETENCION_DIAS debe ser un número." >&2; exit 1;; esac
command -v pg_dump >/dev/null || { echo "[respaldo] pg_dump no está instalado (sudo apt install postgresql-client)." >&2; exit 1; }

mkdir -p "$DESTINO"
chmod 700 "$DESTINO"
SELLO="$(date +%Y-%m-%d_%H%M%S)"
ARCHIVO="$DESTINO/lia_${SELLO}.dump"
TMP="$ARCHIVO.parcial"
trap 'rm -f "$TMP"' EXIT

if ! pg_dump --format=custom --no-owner --no-privileges --file="$TMP" "$URL" 2> "$TMP.err"; then
  echo "[respaldo] pg_dump falló: $(sed "s#$URL#***#g" "$TMP.err" | head -c 300)" >&2
  rm -f "$TMP.err"
  exit 1
fi
rm -f "$TMP.err"

# Verificación: el archivo debe poder listarse y traer las tablas principales
LISTA="$(pg_restore --list "$TMP")" || { echo "[respaldo] El archivo generado no se puede leer." >&2; exit 1; }
echo "$LISTA" | grep -q "TABLE public usuarios" || { echo "[respaldo] El archivo no trae la tabla de usuarios: se descarta." >&2; exit 1; }

mv "$TMP" "$ARCHIVO"
TAM="$(du -h "$ARCHIVO" | cut -f1)"
echo "[respaldo] Listo: $ARCHIVO ($TAM)"

# Rotación: borra lo antiguo, conserva siempre los 3 más recientes
mapfile -t TODOS < <(ls -1t "$DESTINO"/lia_*.dump 2>/dev/null)
if [ "${#TODOS[@]}" -gt 3 ]; then
  for f in "${TODOS[@]:3}"; do
    if [ -n "$(find "$f" -mtime +"$DIAS" -print 2>/dev/null)" ]; then
      rm -f -- "$f"
      echo "[respaldo] Eliminado por antigüedad (> $DIAS días): $(basename "$f")"
    fi
  done
fi
