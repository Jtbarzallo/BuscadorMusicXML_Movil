#!/usr/bin/env python3
"""BuscadorMusicXML_Movil: servidor local (solo librería estándar de Python).

Escucha únicamente en 127.0.0.1, así que nadie más en la red WiFi puede usarlo.
  /                            interfaz (index.html)
  /api/health                  comprobación de que está encendido
  /api/search?q=...            búsqueda en todas las fuentes
  /api/repo?name=dueño/repo    partituras que contiene un repositorio
  /api/download?url=...&name=  valida, guarda una copia y entrega el archivo
"""
import concurrent.futures as cf
import io
import json
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
import urllib.error
import urllib.parse as up
import urllib.request as ur
import zipfile
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# ---------- Configuración ----------
HOST, PUERTO = "127.0.0.1", 8765
BASE = Path(__file__).resolve().parent
TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
AGENTE = "BuscadorMusicXML_Movil/1.0 (uso personal)"
ESPERA = 12              # segundos máximos por petición a una fuente
ESPERA_TOTAL = 20        # segundos máximos por búsqueda completa
CACHE_SEG = 300          # caché corta de búsquedas, en memoria
INDICE_SEG = 7 * 86400   # el listado de cada colección se renueva cada 7 días
MAX_ARCHIVO = 25 * 1024 * 1024
MAX_JSON = 40 * 1024 * 1024
MAX_POR_FUENTE = 150
DIR_INDICE = Path.home() / ".cache" / "buscador_musicxml"
DESCARGAS = Path.home() / "storage" / "downloads"
RESPALDO = BASE / "descargas"

# Listas estrictas: el servidor no se conecta a ningún otro sitio.
HOSTS_API = {"api.github.com", "imslp.org", "www.cpdl.org"}
HOSTS_DESCARGA = {"raw.githubusercontent.com"}
EXTENSIONES = (".mxl", ".musicxml", ".xml")

# Colecciones públicas con muchas partituras. Se consulta su listado de archivos
# porque la búsqueda de código de GitHub no indexa los .mxl (son comprimidos).
COLECCIONES = (
    "OpenScore/Lieder", "cuthbertLab/music21", "MarkGotham/When-in-Rome",
    "hromerovelo/folkroot", "fosfrancesco/asap-dataset", "musetrainer/library",
    "midasmusictheory/schubert", "ya-luotao/dacapo", "cuthbertLab/womenComposers",
)
VACIAS = {"de", "del", "la", "el", "los", "las", "y", "en", "the", "of", "and", "a", "in"}
CARPETAS_SIN_NOMBRE = {"scores", "score", "corpus", "_", "data", "src", "origin", "library"}


class ErrorFuente(Exception):
    """Fallo explicable al usuario; una fuente caída no tumba a las demás."""


# ---------- Red ----------
def url_segura(url, hosts):
    """Comprueba https, dominio exacto, y que no haya usuario ni puerto raros."""
    try:
        p = up.urlsplit(url)
        puerto = p.port
    except ValueError:
        return False
    return (p.scheme == "https" and p.hostname in hosts and puerto in (None, 443)
            and p.username is None and p.password is None)


class RedireccionSegura(ur.HTTPRedirectHandler):
    """Solo sigue redirecciones hacia el mismo dominio (protege también el token)."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not url_segura(newurl, {up.urlsplit(req.full_url).hostname}):
            raise ErrorFuente("el sitio intentó redirigir a una dirección no permitida")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


ABRIDOR = ur.build_opener(RedireccionSegura)


def obtener(url, hosts, limite):
    """Descarga con límite de tamaño y de tiempo. Devuelve bytes."""
    if not url_segura(url, hosts):
        raise ErrorFuente("dirección no permitida")
    cab = {"User-Agent": AGENTE, "Accept-Encoding": "gzip"}
    if up.urlsplit(url).hostname == "api.github.com":
        cab["Accept"] = "application/vnd.github+json"
        if TOKEN:  # el token solo viaja a la API de GitHub
            cab["Authorization"] = "Bearer " + TOKEN
    fin = time.monotonic() + ESPERA * 2
    try:
        with ABRIDOR.open(ur.Request(url, headers=cab), timeout=ESPERA) as r:
            gz = zlib.decompressobj(31) if r.headers.get("Content-Encoding") == "gzip" else None
            datos = bytearray()
            while trozo := r.read(65536):
                datos += gz.decompress(trozo, limite + 1) if gz else trozo
                if len(datos) > limite:
                    raise ErrorFuente("el archivo es demasiado grande")
                if time.monotonic() > fin:
                    raise ErrorFuente("tardó demasiado en responder")
            return bytes(datos)
    except urllib.error.HTTPError as e:
        raise ErrorFuente(explicar_http(e)) from None
    except TimeoutError:
        raise ErrorFuente("tardó demasiado en responder") from None
    except (OSError, zlib.error, ur.http.client.HTTPException):
        raise ErrorFuente("sin conexión con el sitio") from None


def explicar_http(e):
    if e.code == 401:
        return "GitHub rechazó el GITHUB_TOKEN (revísalo o créalo de nuevo)"
    if e.code in (403, 429):
        if e.headers.get("X-RateLimit-Remaining") == "0":
            try:
                minutos = max(1, round((int(e.headers["X-RateLimit-Reset"]) - time.time()) / 60))
            except (KeyError, TypeError, ValueError):
                minutos = 60
            return f"límite de consultas de GitHub; espera unos {minutos} min o usa un token"
        return "el sitio bloqueó la consulta automática"
    return "no se encontró" if e.code == 404 else f"el sitio respondió con error {e.code}"


def pedir_json(url, **parametros):
    if parametros:
        url += "?" + up.urlencode(parametros)
    try:
        datos = json.loads(obtener(url, HOSTS_API, MAX_JSON))
    except ValueError:
        raise ErrorFuente("respondió algo que no se puede leer") from None
    if not isinstance(datos, dict):
        raise ErrorFuente("respondió con un formato inesperado")
    return datos


# ---------- Texto y nombres ----------
def normal(texto):
    """Minúsculas, sin tildes y con separadores convertidos en espacios."""
    t = unicodedata.normalize("NFD", texto.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(re.findall(r"[^\W_]+", t))


def palabras(consulta):
    todas = normal(consulta).split()
    return [p for p in todas if p not in VACIAS] or todas


def contiene_todas(texto, claves):
    """Cada palabra buscada debe iniciar alguna palabra del texto."""
    t = " " + normal(texto)
    return all(" " + c in t for c in claves)


def titulo_de(ruta):
    """Título legible; si el archivo se llama 'score' o 'lc123' usa sus carpetas."""
    *carpetas, archivo = ruta.split("/")
    nombre = archivo.rsplit(".", 1)[0]
    generico = re.fullmatch(r"(xml_)?score|(lc|sq)\d+", nombre, re.I)
    if generico or not re.search(r"[^\W\d_]{4}", nombre):
        utiles = [c for c in carpetas if c.lower() not in CARPETAS_SIN_NOMBRE][-3:]
        partes = utiles + ([] if generico and utiles else [nombre])
    else:
        partes = [nombre]
    return " - ".join(" ".join(p.replace("_", " ").split()) for p in partes)


def nombre_seguro(nombre, extension):
    """Nombre de archivo sin rutas, símbolos peligrosos ni largo excesivo."""
    n = unicodedata.normalize("NFC", nombre)
    if n.lower().endswith(EXTENSIONES):
        n = n.rsplit(".", 1)[0]
    n = "".join(" " if c in '<>:"/\\|?*' or not c.isprintable() else c for c in n)
    n = " ".join(n.split()).strip(". ")
    n = n.encode()[:180].decode(errors="ignore").strip(". ")
    return (n or "partitura") + extension


# ---------- Fuentes ----------
def ficha_archivo(repo, ruta, ref="HEAD"):
    r = up.quote(ruta)
    return {"titulo": titulo_de(ruta), "ruta": ruta, "fuente": repo,
            "tipo": "MXL" if ruta.lower().endswith(".mxl") else "MUSICXML",
            "url": f"https://raw.githubusercontent.com/{repo}/{ref}/{r}",
            "pagina": f"https://github.com/{repo}/blob/{ref}/{r}"}


def es_partitura(ruta):
    r = ruta.lower()
    if r.endswith((".mxl", ".musicxml")):
        return not re.search(r"(^|/)(tests?|fixtures|__tests__)/", r)
    # Un .xml puede ser cualquier cosa: se descartan los típicos de programación.
    return r.endswith(".xml") and not re.search(
        r"(^|/)(tests?|\.[^/]+|res|build|node_modules)/|manifest|pom\.xml|build\.xml|container\.xml", r)


def listado(repo):
    """Rutas de partituras de un repositorio, con índice guardado en disco.

    Sin internet se usa el índice viejo, así la búsqueda sigue funcionando."""
    archivo = DIR_INDICE / (repo.replace("/", "__") + ".json")
    viejo = None
    try:
        viejo = json.loads(archivo.read_text("utf-8"))
        if time.time() - archivo.stat().st_mtime < INDICE_SEG:
            return viejo
    except (OSError, ValueError):
        pass
    try:
        datos = pedir_json(f"https://api.github.com/repos/{repo}/git/trees/HEAD", recursive=1)
    except ErrorFuente:
        if viejo is not None:
            return viejo
        raise
    rutas = [i["path"] for i in datos.get("tree", [])
             if i.get("type") == "blob" and es_partitura(i["path"])]
    try:
        DIR_INDICE.mkdir(parents=True, exist_ok=True)
        temporal = archivo.with_suffix(f".{threading.get_ident()}.tmp")
        temporal.write_text(json.dumps(rutas), "utf-8")
        os.replace(temporal, archivo)
    except OSError:
        pass  # sin espacio: se sigue trabajando sin índice en disco
    return rutas


def buscar_colecciones(consulta):
    claves, items, fallos = palabras(consulta), [], []

    def una(repo):
        try:
            return [ficha_archivo(repo, r) for r in listado(repo) if contiene_todas(r, claves)]
        except ErrorFuente as e:
            fallos.append(str(e))
            return []

    with cf.ThreadPoolExecutor(len(COLECCIONES)) as ex:
        for lista in ex.map(una, COLECCIONES):
            items += lista
    if len(fallos) == len(COLECCIONES):
        raise ErrorFuente(fallos[0])
    aviso = f"faltaron {len(fallos)} de {len(COLECCIONES)}: {fallos[0]}" if fallos else ""
    return items, aviso


def buscar_codigo(consulta):
    if not TOKEN:
        return [], "apagada: necesita GITHUB_TOKEN (gratis, opcional)"
    texto, items = " ".join(re.findall(r"\w+", consulta)), []
    for filtro in ("extension:musicxml", "score-partwise extension:xml"):
        datos = pedir_json("https://api.github.com/search/code", q=f"{texto} {filtro}", per_page=50)
        for i in datos.get("items", []):
            ref = up.parse_qs(up.urlsplit(i.get("url", "")).query).get("ref", ["HEAD"])[0]
            if es_partitura(i["path"]):
                items.append(ficha_archivo(i["repository"]["full_name"], i["path"], ref))
    return items, ""


def buscar_repos(consulta):
    texto = " ".join(re.findall(r"\w+", consulta))
    datos = pedir_json("https://api.github.com/search/repositories",
                       q=f"{texto} musicxml", per_page=10)
    return [{"titulo": i["full_name"], "ruta": i.get("description") or "Sin descripción",
             "tipo": "REPO", "fuente": "GitHub", "url": "", "pagina": i["html_url"]}
            for i in datos.get("items", [])], ""


def buscar_wiki(sitio, api, consulta):
    """IMSLP y CPDL usan MediaWiki: se piden fichas, no archivos."""
    datos = pedir_json(api, action="query", list="search", srsearch=consulta,
                       srlimit=20, format="json")
    if "error" in datos:
        raise ErrorFuente("el sitio no aceptó la búsqueda")
    items = []
    for i in datos.get("query", {}).get("search", []):
        if i.get("snippet", "").lstrip().upper().startswith("#REDIRECT"):
            continue
        items.append({"titulo": i["title"], "ruta": f"Ficha en {sitio}", "tipo": "FICHA",
                      "fuente": sitio, "url": "", "pagina": api.rsplit("/", 1)[0]
                      + ("/index.php/" if sitio == "CPDL" else "/wiki/")
                      + up.quote(i["title"].replace(" ", "_"))})
    return items, ""


def buscar_imslp(consulta):
    return buscar_wiki("IMSLP", "https://imslp.org/api.php", consulta)


def buscar_cpdl(consulta):
    return buscar_wiki("CPDL", "https://www.cpdl.org/wiki/api.php", consulta)


# Nombre visible, función y página para buscar a mano si la fuente falla.
FUENTES = (
    ("Colecciones de GitHub", buscar_colecciones, "https://github.com/search?type=code&q="),
    ("Código en GitHub", buscar_codigo, "https://github.com/search?type=code&q="),
    ("Repositorios", buscar_repos, "https://github.com/search?type=repositories&q="),
    ("IMSLP", buscar_imslp, "https://imslp.org/index.php?title=Special:Search&search="),
    ("CPDL", buscar_cpdl, "https://www.cpdl.org/wiki/index.php?title=Special:Search&search="),
)

# ---------- Búsqueda con caché ----------
CACHE, CANDADO = {}, threading.Lock()
TRABAJADORES = cf.ThreadPoolExecutor(20)


def buscar(consulta):
    clave = " ".join(consulta.lower().split())
    with CANDADO:
        guardado = CACHE.get(clave)
    if guardado and time.monotonic() - guardado[0] < CACHE_SEG:
        return {**guardado[1], "cache": True}

    futuros = [(n, TRABAJADORES.submit(f, consulta), web) for n, f, web in FUENTES]
    cf.wait([f for _, f, _ in futuros], timeout=ESPERA_TOTAL)
    resultados, estado, vistos, completo = [], [], set(), True
    for nombre, futuro, web in futuros:
        items, ok = [], True
        try:
            items, aviso = futuro.result(timeout=0)
        except (cf.TimeoutError, TimeoutError):
            ok, aviso = False, "tardó demasiado; intenta de nuevo"
        except ErrorFuente as e:
            ok, aviso = False, str(e)
        except Exception as e:  # formato inesperado de una fuente
            print(f"[{nombre}] {type(e).__name__}: {e}", flush=True)
            ok, aviso = False, "respondió con un formato inesperado"
        completo = completo and ok and not aviso.startswith("faltaron")
        nuevos = []
        for i in items:
            identidad = (i["fuente"], i["ruta"] if i["url"] else i["pagina"])
            if identidad not in vistos:
                vistos.add(identidad)
                nuevos.append(i)
        claves = palabras(consulta)
        # Primero los que tienen todas las palabras en el título.
        nuevos.sort(key=lambda i: (not contiene_todas(i["titulo"], claves), len(i["titulo"])))
        if len(nuevos) > MAX_POR_FUENTE:
            aviso = f"mostrando {MAX_POR_FUENTE} de {len(nuevos)}; escribe más palabras"
        resultados += nuevos[:MAX_POR_FUENTE]
        estado.append({"nombre": nombre, "ok": ok, "total": len(nuevos), "aviso": aviso,
                       "web": web + up.quote(consulta)})
    datos = {"q": consulta, "resultados": resultados, "fuentes": estado, "cache": False}
    if completo:  # una búsqueda incompleta no se guarda, para poder reintentar
        with CANDADO:
            CACHE[clave] = (time.monotonic(), datos)
            while len(CACHE) > 50:
                CACHE.pop(next(iter(CACHE)))
    return datos


# ---------- Descarga ----------
def validar_descarga(url):
    """Devuelve la extensión si la URL es aceptable; si no, lanza ErrorFuente."""
    if not url_segura(url, HOSTS_DESCARGA):
        raise ErrorFuente("solo se permite descargar desde raw.githubusercontent.com")
    p = up.urlsplit(url)
    partes = up.unquote(p.path).split("/")[1:]
    if (p.query or p.fragment or len(partes) < 4 or "\\" in p.path
            or any(s in ("", ".", "..") for s in partes)):
        raise ErrorFuente("la dirección del archivo no es válida")
    extension = Path(partes[-1]).suffix.lower()
    if extension not in EXTENSIONES:
        raise ErrorFuente("solo se descargan archivos .mxl, .musicxml o .xml")
    return extension


def comprobar_contenido(datos, extension):
    """Confirma que lo recibido es una partitura y no una página de error."""
    if datos.startswith(b"version https://git-lfs"):
        raise ErrorFuente("el repositorio guarda ese archivo aparte (Git LFS); ábrelo en GitHub")
    if extension == ".mxl":
        try:
            with zipfile.ZipFile(io.BytesIO(datos)) as z:
                if any(n.lower().endswith((".xml", ".musicxml")) for n in z.namelist()):
                    return
        except zipfile.BadZipFile:
            pass
        raise ErrorFuente("el archivo .mxl está dañado o no es una partitura")
    inicio = datos[:200000].replace(b"\0", b"")  # quitar ceros permite leer UTF-16
    if not re.search(rb"<(!DOCTYPE\s+)?score-(partwise|timewise)", inicio):
        raise ErrorFuente("ese .xml no es una partitura MusicXML")


def guardar(datos, nombre):
    """Guarda sin sobrescribir. Devuelve (ruta, True si quedó en Descargas)."""
    base, extension = os.path.splitext(nombre)
    for carpeta, publica in ((DESCARGAS, True), (RESPALDO, False)):
        try:
            if not publica:
                carpeta.mkdir(exist_ok=True)
            for n in range(1, 1000):
                destino = carpeta / (nombre if n == 1 else f"{base} ({n}){extension}")
                try:
                    with open(destino, "xb") as f:  # "x": falla si ya existe
                        try:
                            f.write(datos)
                        except OSError:
                            destino.unlink(missing_ok=True)
                            raise
                except FileExistsError:
                    if destino.is_file() and destino.read_bytes() == datos:
                        return destino, publica  # ya lo tenías: no se duplica
                    continue
                if publica and shutil.which("termux-media-scan"):
                    subprocess.Popen(["termux-media-scan", str(destino)],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return destino, publica
        except OSError:
            continue  # sin permiso o sin carpeta: se prueba la de respaldo
    raise ErrorFuente("no se pudo guardar: revisa el espacio y el permiso de almacenamiento")


# ---------- Servidor HTTP ----------
class Manejador(BaseHTTPRequestHandler):
    server_version, sys_version = "BuscadorMusicXML", ""

    def log_message(self, formato, *args):
        print(time.strftime("%H:%M:%S"), formato % args, flush=True)

    def enviar(self, codigo, cuerpo, tipo, **cabeceras):
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in cabeceras.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        self.wfile.write(cuerpo)

    def enviar_json(self, datos, codigo=200):
        self.enviar(codigo, json.dumps(datos, ensure_ascii=False).encode(),
                    "application/json; charset=utf-8")

    def do_GET(self):
        try:
            self.atender()
        except ErrorFuente as e:
            self.enviar_json({"error": str(e)}, 502)
        except (BrokenPipeError, ConnectionResetError):
            pass  # el navegador cerró la conexión
        except Exception as e:
            print(f"Error interno: {type(e).__name__}: {e}", flush=True)
            self.enviar_json({"error": "error interno; mira servidor.log"}, 500)

    def atender(self):
        # Evita que otra página web abierta en el teléfono use este servidor.
        if (self.headers.get("Host") not in (f"127.0.0.1:{PUERTO}", f"localhost:{PUERTO}")
                or (self.path.startswith("/api/")
                    and self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"))):
            return self.enviar_json({"error": "origen no permitido"}, 403)
        p = up.urlsplit(self.path)
        arg = {k: v[0].strip() for k, v in up.parse_qs(p.query).items()}

        if p.path in ("/", "/index.html"):
            return self.enviar(200, (BASE / "index.html").read_bytes(), "text/html; charset=utf-8",
                               Content_Security_Policy="default-src 'none'; connect-src 'self'; "
                               "img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                               "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        if p.path == "/api/health":
            return self.enviar_json({"app": "BuscadorMusicXML_Movil", "pid": os.getpid(),
                                     "token": bool(TOKEN)})
        if p.path == "/api/search":
            q = arg.get("q", "")
            if len(q) > 120 or not palabras(q):
                return self.enviar_json({"error": "escribe entre 1 y 120 letras"}, 400)
            return self.enviar_json(buscar(q))
        if p.path == "/api/repo":
            repo = arg.get("name", "")
            if not re.fullmatch(r"[A-Za-z0-9-]{1,39}/(?!\.\.?$)[\w.-]{1,100}", repo, re.A):
                return self.enviar_json({"error": "repositorio no válido"}, 400)
            rutas = listado(repo)
            return self.enviar_json({"total": len(rutas),
                                     "resultados": [ficha_archivo(repo, r) for r in rutas[:500]]})
        if p.path == "/api/download":
            try:
                extension = validar_descarga(arg.get("url", ""))
            except ErrorFuente as e:
                return self.enviar_json({"error": str(e)}, 400)
            datos = obtener(arg["url"], HOSTS_DESCARGA, MAX_ARCHIVO)
            comprobar_contenido(datos, extension)
            nombre = arg.get("name") or titulo_de(up.unquote(up.urlsplit(arg["url"]).path))
            destino, publica = guardar(datos, nombre_seguro(nombre, extension))
            final = up.quote(destino.name)
            return self.enviar(
                200, datos, "application/vnd.recordare.musicxml" + ("" if extension == ".mxl" else "+xml"),
                Content_Disposition=f"attachment; filename*=UTF-8''{final}",
                X_Archivo=final, X_En_Descargas="1" if publica else "0")
        self.enviar_json({"error": "no existe"}, 404)


if __name__ == "__main__":
    try:
        servidor = ThreadingHTTPServer((HOST, PUERTO), Manejador)
    except OSError:
        raise SystemExit(f"El puerto {PUERTO} ya está ocupado.")
    print(f"Listo en http://{HOST}:{PUERTO}  (token de GitHub: {'sí' if TOKEN else 'no'})", flush=True)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass
