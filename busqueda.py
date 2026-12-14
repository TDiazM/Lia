"""Motor de búsqueda de productos del chatbot (la «R» de un sistema RAG).

Cómo ordena los resultados:
  1. Cada palabra se reduce a su raíz en español («lavar», «lavado», «lava» -> «lav»; «ceras» -> «cer»; «tapices» -> «tapic»).
  2. Las palabras de relleno («ayuda», «no sé», «poder», «the») no se buscan ni se «corrigen».
  3. Puntaje BM25 (el método clásico de los buscadores): una palabra poco común pesa más que una común, y un nombre corto que
     contiene la palabra gana a uno largo. El nombre del producto pesa 3 veces más que su descripción.
  4. Los productos que cumplen todas las palabras van antes que los que cumplen solo algunas.
  5. Los sinónimos (keywords.json) ayudan a encontrar, pero valen menos que la palabra escrita.
  6. Solo si una palabra no existe en el catálogo se intenta corregir un error de tipeo, y con criterio estricto.
Sin librerías externas: funciona igual en tu servidor que en las pruebas.
"""
import math
import re
from difflib import SequenceMatcher, get_close_matches

K1, B = 1.2, 0.75
PESO_NOMBRE, PESO_DETALLE = 3.0, 1.0
PESO_SINONIMO, PESO_SINONIMO_CLAVE, PESO_CORREGIDA = 0.5, 0.9, 0.9    # clave = la palabra principal del grupo
COBERTURA_SINONIMO = 0.7

# Palabras que no son un producto: saludos, verbos y muletillas del cliente, y relleno en inglés.
RELLENO = frozenset("""
ahora ahorita hoy manana ayer siempre nunca tambien todavia luego despues antes pronto
buenas buenos dias tardes noches gracias chao adios perdon disculpa bueno vale okey ok
como donde cuando cual cuales quien porque pero aqui alla esto eso esta este ese esa estas estos esos
tienen tiene tienes hay puedo puede puedes poder podria podrias podrian pueden estoy soy eres mucho muy bien mal
nada todo todos cosa cosas ayuda ayudar ayudarme ayudarte ayudame nombre llamo quieres quisiera queria quiero busco necesito
hola favor algo mi mis tu sus su nos les para los las con del una uno unos unas por que sin sobre entre hasta desde
de la el en un y al es lo me no se si le ya o a e u mas menos otro otra otros otras
hacer hago haces hacen usar uso usas sirve sirven servir saber se sabe sabes conozco quiere quieren
recomendacion recomendaciones recomiendas recomiendan recomienda sugerencia sugerencias sugiere sugieres opinion
mostrar muestra muestrame dame dar dime decir ver veo busca buscar buscando encontrar tengo tenemos
quitar quito quitarle sacar saco sacarle eliminar elimino arreglar arreglo solucionar mejorar cuidar necesita necesitas
auto autos carro carros coche coches vehiculo vehiculos automovil automoviles
i want the to my for with and need please some you have do can looking is are it of in on
""".split())

_SUFIJOS = ("amientos", "amiento", "aciones", "acion", "adores", "adoras", "ador", "adora", "ables", "able",
            "antes", "ante", "ando", "iendo", "ados", "adas", "ado", "ada", "idos", "idas", "ido", "ida", "ar", "er", "ir", "es", "s")
_SUENAN_IGUAL = ({"s", "c", "z"}, {"b", "v"}, {"k", "c", "q"}, {"g", "j"}, {"y", "l"}, {"h", "j"})


def tokens(texto: str) -> list:
    """Palabras en minúscula y sin tildes; separa letras de números («500ml» -> «500», «ml»)."""
    return re.findall(r"[a-z]+|\d+", texto or "")


def raiz(palabra: str) -> str:
    """Raíz ligera en español. No pretende ser perfecta: solo juntar plurales, géneros y formas verbales corrientes."""
    if palabra.isdigit() or len(palabra) <= 3:
        return palabra
    r = palabra
    for suf in _SUFIJOS:
        if r.endswith(suf) and len(r) - len(suf) >= 3:
            r = r[: -len(suf)]
            break
    if len(r) >= 4 and r[-1] in "aeo":
        r = r[:-1]
    return r.replace("z", "c")


def _inicio_parecido(a: str, b: str) -> bool:
    """La primera letra de un tipeo solo cambia por otra que suena igual («sera» -> «cera»)."""
    return a == b or any(a in g and b in g for g in _SUENAN_IGUAL)


class Indice:
    """Índice invertido del catálogo de una empresa. Se arma una vez y se reutiliza mientras el catálogo no cambie."""

    def __init__(self, catalogo: list, grupos_sinonimos: list):
        self.catalogo = catalogo                                  # se guarda la referencia: mientras viva, su id no se reutiliza
        self.n = len(catalogo)
        self.post = {}                                            # raíz -> {posición: [tf_nombre, tf_detalle]}
        self.largo_n, self.largo_d = [], []
        self.nombres = []                                         # palabras tal cual del nombre de cada producto
        self.palabras = {}                                        # palabra del nombre -> en cuántos productos aparece
        for pos, prod in enumerate(catalogo):
            tn = tokens(prod["nombre_n"])
            td = tokens(prod.get("detalle_n") or "")
            self.largo_n.append(len(tn) or 1)
            self.nombres.append(set(tn))
            self.largo_d.append(len(td) or 1)
            for campo, toks in ((0, tn), (1, td)):
                for t in toks:
                    self.post.setdefault(raiz(t), {}).setdefault(pos, [0, 0])[campo] += 1
            for w in set(tn):
                if len(w) >= 4:
                    self.palabras[w] = self.palabras.get(w, 0) + 1
        self.prom_n = (sum(self.largo_n) / self.n) if self.n else 1.0
        self.prom_d = (sum(self.largo_d) / self.n) if self.n else 1.0
        self.raices = sorted(self.post)
        # grupos de sinónimos como conjuntos de raíces (de palabras sueltas)
        self.grupos = []                                          # (raíces de la palabra principal, raíces de todo el grupo)
        for g in grupos_sinonimos:
            # las palabras de relleno no cuentan dentro de un grupo («de» en «barra de arcilla» uniría todo el catálogo)
            def utiles(palabra):
                return [t for t in tokens(palabra) if not t.isdigit() and t not in RELLENO and len(t) >= 3]
            rs = {raiz(t) for palabra in g for t in utiles(palabra)}
            clave = {raiz(t) for t in utiles(g[0])} if g else set()
            if rs:
                self.grupos.append((clave, rs))
        for g in grupos_sinonimos:                                # las palabras de los sinónimos también sirven para corregir tipeos
            for palabra in g:
                for t in tokens(palabra):
                    if len(t) >= 4 and t not in RELLENO:
                        self.palabras.setdefault(t, 0)

    # ---------------------------------------------------------------- raíces que coinciden con una palabra
    def raices_de(self, termino: str) -> set:
        """Raíces del catálogo que cuentan como «la misma palabra»: igual, o una que empieza con la otra (mínimo 5 letras y a lo
        más 2 letras de diferencia: «tapic» ~ «tapicer», pero «motor» no es la marca «Motorlife»)."""
        r = raiz(termino)
        out = {r} if r in self.post else set()
        if len(r) >= 5:
            out.update(x for x in self.raices if len(x) >= 5 and abs(len(x) - len(r)) <= 2 and (x.startswith(r) or r.startswith(x)))
        return out

    def sinonimos_de(self, termino: str) -> dict:
        """{raíz: peso} de las palabras equivalentes según keywords.json. La palabra principal del grupo («shampoo») pesa más
        que sus parientes lejanos («espuma», «lavado»)."""
        r = raiz(termino)
        out = {}
        for clave, g in self.grupos:
            if any(x == r or (len(x) >= 5 and len(r) >= 5 and abs(len(x) - len(r)) <= 2 and (x.startswith(r) or r.startswith(x))) for x in g):
                for x in g:
                    if x in self.post:
                        out[x] = max(out.get(x, 0.0), PESO_SINONIMO_CLAVE if x in clave else PESO_SINONIMO)
        return out

    # ---------------------------------------------------------------- tipeos
    def corregir(self, termino: str):
        """Palabra del catálogo parecida a una que no existe («shanpoo» -> «shampoo»), o None. A igual parecido gana la más usada."""
        if len(termino) < 4 or termino.isdigit() or termino in self.palabras:
            return None
        candidatas = [w for w in self.palabras if _inicio_parecido(termino[0], w[0]) and abs(len(w) - len(termino)) <= 2]
        mismo = termino[0]
        cerca = get_close_matches(termino, candidatas, n=5, cutoff=0.74)
        cerca = [w for w in cerca
                 if SequenceMatcher(None, termino, w).ratio() >= (0.74 if w[0] != mismo else 0.82)]
        if not cerca:
            return None
        mejor = max(SequenceMatcher(None, termino, w).ratio() for w in cerca)
        top = [w for w in cerca if mejor - SequenceMatcher(None, termino, w).ratio() < 0.005]
        return max(top, key=lambda w: self.palabras.get(w, 0))

    # ---------------------------------------------------------------- puntaje
    def _bm25(self, pos: int, tf_n: int, tf_d: int) -> float:
        s = 0.0
        if tf_n:
            s += PESO_NOMBRE * tf_n * (K1 + 1) / (tf_n + K1 * (1 - B + B * self.largo_n[pos] / self.prom_n))
        if tf_d:
            s += PESO_DETALLE * tf_d * (K1 + 1) / (tf_d + K1 * (1 - B + B * self.largo_d[pos] / self.prom_d))
        return s

    def _idf(self, df: int) -> float:
        return math.log(1 + (self.n - df + 0.5) / (df + 0.5))

    def buscar(self, terminos: list, relleno: frozenset = frozenset()):
        """Devuelve (lista de (puntaje, posición), correcciones {escrita: corregida}). `terminos` ya sin relleno."""
        correcciones, plan = {}, []
        for t in terminos:
            directas = self.raices_de(t)
            sin = {r: w for r, w in self.sinonimos_de(t).items() if r not in directas}
            corregida = None
            df_directo = len({p for r in directas for p in self.post[r]})
            if (not directas and not sin) or (t not in self.palabras and not sin and df_directo <= 30):
                # la palabra no existe en el catálogo (o solo aparece perdida en alguna descripción): ¿será un error de tipeo?
                corregida = self.corregir(t)
                if corregida and (not directas or self.palabras.get(corregida, 0) >= max(df_directo, 1)):
                    correcciones[t] = corregida
                    directas = self.raices_de(corregida)
                    sin = {r: w for r, w in self.sinonimos_de(corregida).items() if r not in directas} or sin
                else:
                    corregida = None
            if not directas and not sin:
                continue
            df = len({p for r in directas for p in self.post[r]}) or len({p for r in sin for p in self.post[r]})
            plan.append({"literal": t, "idf": self._idf(df), "directas": directas, "sin": sin, "corregida": bool(corregida)})
        if not plan:
            return [], correcciones
        if len(plan) > 1:                      # una palabra muy específica no debe tapar a las demás: se acota su peso
            media = sum(p["idf"] for p in plan) / len(plan) or 1.0
            for p in plan:
                p["idf"] = min(max(p["idf"] / media, 0.7), 1.4)
            plan[0]["idf"] *= 1.25             # en español el producto suele ir primero («cera para auto negro»): manda sobre los detalles

        candidatos = set()
        for p in plan:
            for r in set(p["directas"]) | set(p["sin"]):
                candidatos.update(self.post[r])
        resultados = []
        for pos in candidatos:
            total, cubierto = 0.0, 0.0
            for p in plan:
                mejor, es_directa, en_nombre = 0.0, False, False
                for r in p["directas"]:
                    tf = self.post[r].get(pos)
                    if tf:
                        v = self._bm25(pos, tf[0], tf[1]) * (PESO_CORREGIDA if p["corregida"] else 1.0)
                        if v > mejor:
                            mejor, es_directa, en_nombre = v, True, bool(tf[0])
                for r, peso in p["sin"].items():
                    tf = self.post[r].get(pos)
                    if tf:
                        v = self._bm25(pos, tf[0], tf[1]) * peso
                        if v > mejor:
                            mejor, es_directa, en_nombre = v, False, bool(tf[0])
                if mejor:
                    total += p["idf"] * mejor * (1.15 if p["literal"] in self.nombres[pos] else 1.0)   # la palabra exacta vale algo más
                    base = 1.0 if (es_directa and not p["corregida"]) else (0.9 if es_directa else COBERTURA_SINONIMO)
                    cubierto += base if en_nombre else base * 0.6        # una palabra que solo está en la descripción cubre menos
            if total > 0:
                if len(plan) > 1:
                    total *= 0.4 + 0.6 * (cubierto / len(plan))
                resultados.append((total, pos))
        resultados.sort(key=lambda x: (-x[0], self.catalogo[x[1]]["id"]))
        return resultados, correcciones


_cache = {}
MAX_INDICES = 16


def indice_de(catalogo: list, grupos_sinonimos: list) -> Indice:
    """Un índice por catálogo (el catálogo de cada empresa es una lista distinta; cambia de lista cuando cambian sus productos)."""
    ix = _cache.get(id(catalogo))
    if ix is None or ix.catalogo is not catalogo or ix.n != len(catalogo):
        if len(_cache) >= MAX_INDICES:
            _cache.pop(next(iter(_cache)))
        ix = _cache[id(catalogo)] = Indice(catalogo, grupos_sinonimos)
    return ix


def coincide_en(termino: str, texto_plegado: str) -> bool:
    """¿Alguna palabra del texto es «la misma» que el término? (misma raíz, o raíz que empieza con la otra desde 5 letras)."""
    r = raiz(termino)
    for t in tokens(texto_plegado):
        x = raiz(t)
        if x == r or (len(x) >= 5 and len(r) >= 5 and abs(len(x) - len(r)) <= 2 and (x.startswith(r) or r.startswith(x))):
            return True
    return False


def terminos_de(consulta_plegada: str, relleno) -> list:
    """Palabras significativas de la consulta, sin repetir. Si todo era relleno, se conservan las palabras para no quedarse sin nada."""
    toks = tokens(consulta_plegada)
    utiles = [t for t in toks if t not in relleno and (len(t) >= 2 or t.isdigit())]
    if not utiles:
        utiles = [t for t in toks if t and t not in relleno]
    return list(dict.fromkeys(utiles))
