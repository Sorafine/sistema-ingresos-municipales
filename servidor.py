"""Panel local de seguimiento de la ingesta municipal."""
import argparse
import json
import re
import sqlite3
import subprocess
import sys
import threading
import uuid
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

RAIZ = Path(__file__).resolve().parent
FUENTES = ('siaf', 'sismepre', 'renamu', 'categorias')
ESTATICOS = {'/': ('index.html', 'text/html'), '/panel.css': ('panel.css', 'text/css'),
             '/panel.js': ('panel.js', 'text/javascript')}


def fecha():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


class Panel:
    def __init__(self, datos):
        self.datos = datos.resolve()
        self.datos.mkdir(parents=True, exist_ok=True)
        self.base = self.datos / 'municipal.db'
        self.historial = self.datos / 'panel.db'
        self.bloqueo = threading.Lock()
        with closing(sqlite3.connect(self.base)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript((RAIZ / 'modelo.sql').read_text(encoding='utf-8'))
        with closing(self.conectar_historial()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS cargas (
                    id TEXT PRIMARY KEY, fuente TEXT, anio INTEGER, inicio TEXT,
                    fin TEXT, estado TEXT, codigo INTEGER
                );
                CREATE TABLE IF NOT EXISTS eventos (
                    numero INTEGER PRIMARY KEY, carga TEXT, mensaje TEXT
                );
                CREATE INDEX IF NOT EXISTS eventos_carga ON eventos(carga, numero);
                UPDATE cargas SET estado='interrumpida', fin=CURRENT_TIMESTAMP
                WHERE estado='en_curso';
            """)

    def conectar_historial(self):
        db = sqlite3.connect(self.historial)
        db.row_factory = sqlite3.Row
        return db

    def consultar(self, sql, parametros=()):
        with closing(sqlite3.connect(self.base.as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            return [dict(fila) for fila in db.execute(sql, parametros)]

    def cargas(self):
        with closing(self.conectar_historial()) as db:
            return [dict(fila) for fila in db.execute(
                'SELECT * FROM cargas ORDER BY inicio DESC, rowid DESC LIMIT 30')]

    def eventos(self, carga, despues):
        with closing(self.conectar_historial()) as db:
            return [dict(fila) for fila in db.execute("""
                SELECT numero, mensaje FROM eventos
                WHERE carga=? AND numero>? ORDER BY numero LIMIT 500
            """, (carga, despues))]

    def iniciar(self, fuente, anio, todos_anios=False):
        if (fuente not in ('todas', *FUENTES) or type(todos_anios) is not bool
                or (todos_anios and fuente not in ('todas', 'siaf'))
                or (not todos_anios and (type(anio) is not int or not 2009 <= anio <= 2100))):
            raise ValueError('Selecciona una fuente y un año válidos.')
        anio = None if todos_anios else anio
        with self.bloqueo, closing(self.conectar_historial()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM cargas WHERE estado='en_curso'").fetchone():
                return None
            carga = uuid.uuid4().hex
            db.execute("INSERT INTO cargas VALUES (?,?,?,?,NULL,'en_curso',NULL)",
                       (carga, fuente, anio, fecha()))
        threading.Thread(target=self.ejecutar, args=(carga, fuente, anio), daemon=True).start()
        return carga

    def ejecutar(self, carga, fuente, anio):
        comando = [sys.executable, '-u', '-X', 'utf8', str(RAIZ / 'ingesta.py'),
                   '--fuente', fuente, '--directorio', str(self.datos)]
        comando.extend(['--todos-anios'] if anio is None else ['--anio', str(anio)])
        codigo = 1
        with closing(self.conectar_historial()) as db:
            try:
                with subprocess.Popen(comando, cwd=RAIZ, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, encoding='utf-8',
                                      errors='replace') as proceso:
                    for linea in proceso.stdout:
                        with db:
                            db.execute('INSERT INTO eventos(carga,mensaje) VALUES (?,?)',
                                       (carga, linea.rstrip()))
                    codigo = proceso.wait()
            except OSError as exc:
                with db:
                    db.execute('INSERT INTO eventos(carga,mensaje) VALUES (?,?)',
                               (carga, f'ERROR {exc}'))
            finally:
                with db:
                    db.execute('UPDATE cargas SET fin=?, estado=?, codigo=? WHERE id=?',
                               (fecha(), 'completada' if codigo == 0 else 'con_errores', codigo, carga))

    def resumen(self):
        return self.consultar("""
            SELECT fuente, COUNT(*) archivos, SUM(cargadas) filas, SUM(rechazadas) rechazos,
                   SUM(excluidas) excluidas, MAX(cargado_utc) ultima
            FROM control_archivos GROUP BY fuente
        """)

    def ingresos(self, anio):
        anios = [r['anio'] for r in self.consultar('SELECT DISTINCT anio FROM silver_ingresos ORDER BY anio DESC')]
        anio = anio or (anios[0] if anios else None)
        totales = self.consultar("""
            SELECT mes, SUM(pia_cent)/100.0 pia, SUM(pim_cent)/100.0 pim,
                   SUM(recaudado_cent)/100.0 recaudado
            FROM silver_ingresos WHERE anio=? GROUP BY mes ORDER BY mes
        """, (anio,))
        municipios = self.consultar("""
            SELECT sec_ejec, MAX(municipalidad) municipalidad,
                   SUM(pim_cent)/100.0 pim, SUM(recaudado_cent)/100.0 recaudado
            FROM silver_ingresos WHERE anio=? GROUP BY sec_ejec ORDER BY recaudado DESC LIMIT 10
        """, (anio,))
        return dict(anios=anios, anio=anio, meses=totales, municipios=municipios)

    def registros(self, tabla, pagina, modo):
        if not re.fullmatch(r'silver_[a-z0-9_]+', tabla):
            raise ValueError('Selecciona un archivo válido.')
        archivos = self.consultar('SELECT * FROM control_archivos WHERE tabla=?', (tabla,))
        if not archivos:
            raise ValueError('El archivo solicitado no existe.')
        if modo == 'rechazos':
            filas = self.consultar('SELECT fila, motivo FROM calidad_rechazos WHERE tabla=? '
                                   'ORDER BY fila LIMIT 25 OFFSET ?', (tabla, (pagina - 1) * 25))
        else:
            filas = self.consultar(f'SELECT * FROM "{tabla}" ORDER BY _fila LIMIT 25 OFFSET ?',
                                   ((pagina - 1) * 25,))
        return dict(filas=filas, total=archivos[0]['rechazadas' if modo == 'rechazos' else 'cargadas'])


class Servidor(ThreadingHTTPServer):
    def __init__(self, puerto):
        super().__init__(('127.0.0.1', puerto), Solicitud)


class Solicitud(BaseHTTPRequestHandler):
    def responder(self, codigo, contenido, tipo):
        self.send_response(codigo)
        self.send_header('Content-Type', tipo + '; charset=utf-8')
        self.send_header('Content-Length', str(len(contenido)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(contenido)

    def json(self, contenido, codigo=200):
        self.responder(codigo, json.dumps(contenido, ensure_ascii=False).encode(), 'application/json')

    def origen_local(self):
        puerto = self.server.server_port
        permitidos = {f'localhost:{puerto}', f'127.0.0.1:{puerto}'}
        origen = self.headers.get('Origin')
        return self.headers.get('Host') in permitidos and (
            origen is None or origen in {f'http://{host}' for host in permitidos})

    def do_GET(self):
        if not self.origen_local():
            self.json({'error': 'Abre el panel desde localhost.'}, 403)
            return
        url = urlsplit(self.path)
        parametros = {k: v[0] for k, v in parse_qs(url.query).items()}
        panel = self.server.panel
        try:
            if url.path in ESTATICOS:
                archivo, tipo = ESTATICOS[url.path]
                self.responder(200, (RAIZ / 'web' / archivo).read_bytes(), tipo)
            elif url.path == '/api/resumen':
                self.json(panel.resumen())
            elif url.path == '/api/cargas':
                self.json(panel.cargas())
            elif url.path == '/api/eventos':
                self.json(panel.eventos(parametros.get('carga', ''), int(parametros.get('despues', 0))))
            elif url.path == '/api/archivos':
                self.json(panel.consultar('SELECT * FROM control_archivos ORDER BY fuente, archivo'))
            elif url.path == '/api/registros':
                pagina = max(1, min(1000000, int(parametros.get('pagina', 1))))
                self.json(panel.registros(parametros.get('tabla', ''), pagina, parametros.get('modo')))
            elif url.path == '/api/ingresos':
                self.json(panel.ingresos(int(parametros['anio']) if 'anio' in parametros else None))
            else:
                self.json({'error': 'Ruta no encontrada.'}, 404)
        except ValueError as exc:
            self.json({'error': str(exc)}, 400)
        except sqlite3.Error:
            self.json({'error': 'SQLite no está disponible en este momento.'}, 503)

    def do_POST(self):
        if not self.origen_local():
            self.json({'error': 'Origen no permitido.'}, 403)
            return
        if self.path != '/api/cargas':
            self.json({'error': 'Ruta no encontrada.'}, 404)
            return
        try:
            longitud = int(self.headers.get('Content-Length', '0'))
            if not 0 < longitud <= 4096 or self.headers.get_content_type() != 'application/json':
                raise ValueError('Se requiere una solicitud JSON.')
            datos = json.loads(self.rfile.read(longitud))
            if not isinstance(datos, dict):
                raise ValueError('Solicitud inválida.')
            carga = self.server.panel.iniciar(datos.get('fuente'), datos.get('anio'), datos.get('todos_anios', False))
        except (ValueError, UnicodeError) as exc:
            self.json({'error': str(exc)}, 400)
            return
        if carga:
            self.json({'id': carga}, 202)
        else:
            self.json({'error': 'Ya hay una carga en curso.'}, 409)

    def log_message(self, formato, *args):
        if args[1] not in ('200', '202'):
            super().log_message(formato, *args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--puerto', type=int, default=8765)
    parser.add_argument('--directorio', type=Path, default=RAIZ / 'datos')
    args = parser.parse_args()
    with Servidor(args.puerto) as servidor:
        servidor.panel = Panel(args.directorio)
        print(f'Panel municipal: http://127.0.0.1:{servidor.server_port}', flush=True)
        try:
            servidor.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
