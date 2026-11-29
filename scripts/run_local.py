#!/usr/bin/env python3
"""Levanta Cross Monitor sin Docker: backend (uvicorn) en un hilo y el
frontend estático con proxy /api en el hilo principal.

Uso:
    pip install -r backend/requirements.txt
    python scripts/run_local.py

Luego abrir: http://127.0.0.1:18765  (no "localhost": puede resolver a IPv6 y chocar con otros servicios)

Variables de entorno (opcionales, mismas que .env): AUTH_TOKEN,
VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY, VAPID_CLAIM_EMAIL, TWELVE_DATA_KEY,
SCAN_INTERVAL_MIN, SCAN_MARKET_HOURS_ONLY. Si existe un archivo .env en la
raíz del repo, se carga automáticamente.
"""
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND_PORT = 8000
# No 8080: es el puerto por defecto de medio mundo (contenedores Docker, WSL,
# otros proyectos) y, en Windows, varios programas pueden quedar escuchando el
# mismo puerto a la vez -- el navegador terminaba hablando con el que no era.
FRONTEND_PORT = 18765
FRONTEND_DIR = os.path.join(ROOT, "frontend", "public")
BACKEND_URL = f"http://127.0.0.1:{BACKEND_PORT}"

sys.path.insert(0, os.path.join(ROOT, "backend"))
from app.config import DEV_AUTH_TOKEN, carpeta_datos_local  # noqa: E402 — requiere el sys.path.insert previo


def load_dotenv() -> None:
    env_path = os.path.join(ROOT, ".env")
    if not os.path.exists(env_path):
        return
    with open(env_path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())


def prepare_data() -> None:
    """La base vive fuera de la carpeta del proyecto (que sincroniza Synology Drive); lo
    que va a la carpeta sincronizada son los respaldos diarios, que son archivos cerrados.
    La primera vez se trae la base que antes vivía en data/ -- copiándola, sin borrarla."""
    if "DB_PATH" not in os.environ:
        destino = carpeta_datos_local() / "monitor.db"
        anterior = os.path.join(ROOT, "data", "monitor.db")
        if not destino.exists() and os.path.exists(anterior):
            from app.respaldo import copiar_base
            copiar_base(Path(anterior), destino)
            print(f"Base trasladada: {anterior} -> {destino}")
        os.environ["DB_PATH"] = str(destino)
    os.makedirs(os.path.dirname(os.environ["DB_PATH"]) or ".", exist_ok=True)
    os.environ.setdefault("BACKUP_DIR", os.path.join(ROOT, "data", "respaldos"))


def show_error(message: str) -> None:
    """El lanzador corre sin consola visible (Iniciar Cross Monitor.vbs): el error va a
    un cuadro de diálogo; si no hay escritorio, a la consola."""
    print(message, file=sys.stderr)
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, "Cross Monitor", 0x10)
    except Exception:  # noqa: BLE001 — sin Windows o sin escritorio: ya quedó en la consola
        pass


def start_backend() -> None:
    import uvicorn
    uvicorn.run("app.main:app", host="127.0.0.1", port=BACKEND_PORT, log_level="info")


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=FRONTEND_DIR, **kw)

    def _proxy(self):
        body = None
        if "Content-Length" in self.headers:
            body = self.rfile.read(int(self.headers["Content-Length"]))
        req = urllib.request.Request(BACKEND_URL + self.path, data=body, method=self.command)
        req.add_header("X-Auth-Token", os.environ.get("AUTH_TOKEN", DEV_AUTH_TOKEN))
        for h in ("Content-Type",):
            if h in self.headers:
                req.add_header(h, self.headers[h])
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                self.send_response(resp.status)
                for k, v in resp.getheaders():
                    if k.lower() not in ("transfer-encoding", "connection"):
                        self.send_header(k, v)
                self.end_headers()
                self.wfile.write(resp.read())
        except urllib.error.HTTPError as e:
            self.send_response(e.code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(e.read())
        except (urllib.error.URLError, TimeoutError):
            self.send_response(502)
            self.end_headers()
            self.wfile.write(b'{"detail":"Backend no disponible"}')

    def _serve_range(self) -> bool:
        """Responde 206 a un único rango `bytes=a-b` sobre un archivo estático.

        SimpleHTTPRequestHandler ignora Range y siempre manda el archivo
        entero; con eso un <video> reproduce desde el principio pero no se
        puede adelantar. nginx y el StaticFiles del .exe ya soportan rangos.
        """
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "").strip())
        if not m or m.groups() == ("", ""):
            return False
        path = self.translate_path(self.path)
        if not os.path.isfile(path):
            return False
        size = os.path.getsize(path)
        first, last = m.groups()
        if first == "":  # sufijo: los últimos N bytes
            start, end = max(0, size - int(last)), size - 1
        else:
            start, end = int(first), min(int(last), size - 1) if last else size - 1
        if start > end and first and last and int(first) > int(last):
            return False  # rango mal formado (bytes=500-100): se ignora y va el archivo entero
        if start >= size or start > end:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return True
        length = end - start + 1
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(length))
        # Para que el navegador no mezcle trozos si el archivo se reemplaza con la pestaña abierta.
        self.send_header("Last-Modified", self.date_time_string(int(os.path.getmtime(path))))
        self.end_headers()
        try:
            with open(path, "rb") as fh:
                fh.seek(start)
                while length > 0:
                    chunk = fh.read(min(256 * 1024, length))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    length -= len(chunk)
        except ConnectionError:
            pass  # el navegador corta la descarga al adelantar el video: es normal
        return True

    def do_GET(self):
        if self.path.startswith("/api/"):
            self._proxy()
        elif not self._serve_range():
            super().do_GET()

    def do_POST(self):
        self._proxy()

    def do_PUT(self):
        self._proxy()

    def do_DELETE(self):
        self._proxy()

    def log_message(self, fmt, *args):
        pass  # el log de uvicorn ya es suficiente

    def end_headers(self):
        # Sin esto, el navegador puede quedarse indefinidamente con una copia
        # vieja del HTML/JS (SimpleHTTPRequestHandler no manda Cache-Control),
        # así que un cambio de código nunca llega aunque el archivo en disco
        # ya esté actualizado. nginx (despliegue Docker) ya hace esto mismo.
        # Solo estáticos: _proxy() ya reenvía los headers tal cual los manda
        # el backend, así que agregar esto acá también duplicaría el header
        # si algún endpoint llegara a mandar su propio Cache-Control.
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Accept-Ranges", "bytes")
        super().end_headers()


class ExclusiveServer(ThreadingHTTPServer):
    """En Windows, con SO_REUSEADDR (el valor por defecto de http.server) varios
    procesos pueden escuchar el mismo puerto a la vez y el sistema reparte las
    conexiones entre ellos. Con uso exclusivo, si el puerto está ocupado el
    arranque falla con un error claro en vez de compartirlo en silencio."""
    allow_reuse_address = False

    def server_bind(self):
        import socket
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def open_browser_when_ready(url: str) -> None:
    """Espera a que el backend responda antes de abrir el navegador -- con un
    tiempo fijo (antes, 1.5s), si el backend tarda más en arrancar (import de
    yfinance/apscheduler, primera vez que se crea la base), la página carga
    y pide autenticarse contra un backend que todavía no está arriba: el
    proxy devuelve 502, la app lo interpreta como "sin token válido" y
    muestra la pantalla de acceso aunque el token configurado sea correcto.
    Mismo patrón que `desktop/app_entry.py`."""
    for _ in range(60):
        try:
            urllib.request.urlopen(BACKEND_URL + "/api/health", timeout=1)
            webbrowser.open(url)
            return
        except Exception:
            time.sleep(0.5)
    webbrowser.open(url)  # no respondió en 30s: igual lo abrimos, mejor que nada


def main() -> None:
    # 127.0.0.1 y no "localhost": en Windows "localhost" resuelve primero a IPv6
    # (::1), y si otro programa publica el mismo puerto en IPv6, el navegador
    # termina hablando con ese otro servicio y no con este.
    url = f"http://127.0.0.1:{FRONTEND_PORT}/"

    # Segundo doble clic en el ícono: ya hay un Cross Monitor corriendo, así que
    # solo se abre el navegador. Dos copias a la vez compartían el puerto y se
    # repartían las conexiones. Se pregunta POR EL PUERTO DE LA INTERFAZ (pasa
    # por el proxy hasta el backend), no solo al backend: una copia vieja que
    # sirviera la interfaz en otro puerto (8080) no cuenta como "ya corriendo".
    try:
        urllib.request.urlopen(url + "api/health", timeout=1)
        print("Cross Monitor ya está corriendo; abriendo el navegador.")
        webbrowser.open(url)
        return
    except Exception:
        pass

    load_dotenv()
    os.environ.setdefault("AUTH_TOKEN", DEV_AUTH_TOKEN)
    print("Acceso local automático habilitado")
    # En el hilo principal y antes de abrir nada: si la base no se puede preparar o migrar,
    # el motivo se muestra. Dentro del hilo del backend el fallo quedaba escondido y la
    # página, sin backend, mostraba la pantalla de token.
    try:
        prepare_data()
        from app import db
        db.init_db()
    except Exception as exc:  # noqa: BLE001
        show_error(f"Cross Monitor no pudo preparar su base de datos:\n\n{exc}")
        return

    threading.Thread(target=start_backend, daemon=True).start()

    print(f"Cross Monitor: {url}")
    print("Ctrl+C para detener.")
    threading.Thread(target=open_browser_when_ready, args=(url,), daemon=True).start()

    server = ExclusiveServer(("127.0.0.1", FRONTEND_PORT), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor detenido.")


if __name__ == "__main__":
    main()
