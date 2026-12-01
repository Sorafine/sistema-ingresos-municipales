import argparse
import csv
import hashlib
import io
import json
import logging
import re
import shutil
import sqlite3
import tempfile
import time
import unicodedata
import zipfile
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

MEF = 'https://datosabiertos.mef.gob.pe/Rest/PortalWebDatasetDetalle/v1.0/getDatasetDetalle'
SLUGS = {'siaf': 'presupuesto-y-ejecucion-de-ingreso',
         'sismepre': 'seguimiento-de-la-meta-del-impuesto-predial'}
RENAMU = ('https://www.datosabiertos.gob.pe/dataset/registro-nacional-de-'
          'municipalidades-renamu-2022-instituto-nacional-de-estad%C3%ADstica-e')
RENAMU_COMPLETO = 'https://www.datosabiertos.gob.pe/node/12270/download'
CAMPOS_SIAF = ('ANO_DOC MES_DOC SEC_EJEC EJECUTORA_NOMBRE NIVEL_GOBIERNO '
               'DEPARTAMENTO_EJECUTORA_NOMBRE FUENTE_FINANCIAMIENTO_NOMBRE '
               'GENERICA_NOMBRE MONTO_PIA MONTO_PIM MONTO_RECAUDADO').split()

def abrir(url, datos=None):
    return urlopen(Request(url, datos, {'User-Agent': 'IngestaMunicipal/1.0',
                                        'Content-Type': 'application/json'}), timeout=90)

class Enlaces(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = set()

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get('href') or ''
        if tag == 'a' and urlsplit(href).path.lower().endswith(('.csv', '.zip')):
            self.urls.add(href)

def recursos(fuente, anios, manual):
    if manual:
        for valor in manual:
            nombre = Path(urlsplit(valor).path if valor.startswith('https://') else valor).name
            yield nombre, valor, None
    elif fuente in SLUGS:
        with abrir(MEF, json.dumps({'dataset': SLUGS[fuente]}).encode()) as respuesta:
            catalogo = json.load(respuesta)
        if catalogo['status'] != '0000':
            raise ValueError(f'El MEF no encontró {SLUGS[fuente]}')
        encontrados = set()
        for recurso in catalogo['resources']:
            nombre = recurso['resource_title']
            if recurso['resource_format'].lower() != 'csv':
                continue
            if fuente == 'siaf':
                anio = nombre[:4]
                if not re.fullmatch(r'[0-9]{4}', anio) or 'diario' in nombre.lower():
                    continue
                if anios is not None and anio not in anios:
                    continue
                encontrados.add(anio)
            elif 'diccionario' in nombre.lower():
                continue
            yield nombre, recurso['resource_url'], recurso.get('resource_download_url_zip')
        if fuente == 'siaf' and anios is not None and anios - encontrados:
            raise ValueError('SIAF sin archivo mensual para ' + ', '.join(sorted(anios - encontrados)))
    elif fuente == 'renamu':
        enlaces = []
        try:
            with abrir(RENAMU + '-2') as respuesta:
                parser = Enlaces()
                parser.feed(respuesta.read().decode('utf-8', errors='replace'))
                enlaces = [urljoin(respuesta.url, href) for href in sorted(parser.urls)
                           if urlsplit(href).path.lower().endswith('.zip')]
        except OSError as exc:
            logging.warning('Catálogo RENAMU: %s', exc)
        yield 'RENAMU_2022.zip', RENAMU_COMPLETO, next(iter(enlaces), None)


def descargar(origen, alternativo, destino):
    if not origen.startswith('https://'):
        shutil.copyfile(origen, destino)
        return
    error = None
    for url in dict.fromkeys(u for u in (alternativo, origen) if u):
        try:
            with abrir(url) as respuesta, destino.open('wb') as salida:
                if respuesta.headers.get_content_type() in {'text/html', 'application/json'}:
                    raise ValueError('Se recibió una página o JSON en lugar de un archivo')
                total = respuesta.headers.get('Content-Length', '')
                descargado = 0
                ultimo = time.monotonic()
                while bloque := respuesta.read(1024 * 1024):
                    salida.write(bloque)
                    descargado += len(bloque)
                    ahora = time.monotonic()
                    if ahora - ultimo >= 5:
                        if total.isdigit() and int(total):
                            logging.info('Descarga: %.1f%% (%.1f MB)', 100 * descargado / int(total),
                                         descargado / 1_000_000)
                        else:
                            logging.info('Descarga: %.1f MB recibidos', descargado / 1_000_000)
                        ultimo = ahora
            return
        except (OSError, ValueError) as exc:
            error = exc
    raise error

@contextmanager
def abrir_csv(archivo, miembro, encoding):
    if miembro is None:
        with archivo.open(encoding=encoding, newline='') as texto:
            yield texto
    else:
        with zipfile.ZipFile(archivo) as paquete, paquete.open(miembro) as binario:
            with io.TextIOWrapper(binario, encoding=encoding, newline='') as texto:
                yield texto

def identificador(texto):
    ascii_text = unicodedata.normalize('NFKD', texto).encode('ascii', 'ignore').decode()
    return re.sub(r'[^a-z0-9]+', '_', ascii_text.lower()).strip('_')

def columnas(fila):
    nombres = []
    for indice, original in enumerate(fila, 1):
        base = identificador(original) or f'columna_{indice}'
        nombre = base
        sufijo = 2
        while nombre in nombres or nombre == '_fila':
            nombre = f'{base}_{sufijo}'
            sufijo += 1
        nombres.append(nombre)
    return nombres

def seleccionar_formato(archivo, miembro, encoding):
    try:
        with abrir_csv(archivo, miembro, encoding) as texto:
            muestra = texto.read(65536)
        if muestra.lstrip().startswith(('<', '{')):
            raise ValueError('El contenido no es un CSV')
        try:
            return csv.Sniffer().sniff(muestra, delimiters=',;\t|').delimiter
        except csv.Error:
            encabezado = muestra.splitlines()[0]
            return max(',;\t|', key=encabezado.count)
    except IndexError as exc:
        raise ValueError('CSV vacío') from exc

def centimos(valor):
    if not valor.strip():
        raise ValueError('Monto vacío')
    decimal = Decimal(valor.strip())
    if not decimal.is_finite() or decimal * 100 != (decimal * 100).to_integral_value():
        raise ValueError('Monto inválido')
    resultado = int(decimal * 100)
    if abs(resultado) > 2**63 - 1:
        raise ValueError('Monto fuera del rango SQLite')
    return resultado

def filas_csv(lector):
    while True:
        linea = lector.line_num + 1
        try:
            yield linea, next(lector), None
        except csv.Error as exc:
            yield linea, None, f'Sintaxis CSV: {exc}'
        except StopIteration:
            return

def procesar(db, fuente, nombre, origen, archivo, miembro, sha, encoding):
    clave = hashlib.sha256(f'{fuente}/{origen}/{miembro}'.encode()).hexdigest()[:16]
    tabla = f'silver_{fuente}_{identificador(Path(nombre).stem)[:55]}_{clave}'
    if fuente == 'siaf':
        existentes = db.execute('SELECT tabla FROM control_archivos WHERE fuente=? AND archivo=?',
                                (fuente, nombre)).fetchall()
        if len(existentes) > 1:
            raise ValueError(f'Hay más de una carga SIAF para {nombre}; revisa control_archivos')
        if existentes:
            tabla = existentes[0][0]
    anterior = db.execute('SELECT sha256 FROM control_archivos WHERE tabla=?', (tabla,)).fetchone()
    if anterior == (sha,):
        db.execute('UPDATE control_archivos SET archivo=?, origen=? WHERE tabla=?', (nombre, origen, tabla))
        logging.info('%s ya cargado', nombre)
        return
    delimitador = seleccionar_formato(archivo, miembro, encoding)
    with abrir_csv(archivo, miembro, encoding) as texto:
        lector = csv.reader(texto, delimiter=delimitador, strict=True)
        originales = next(lector)
        nombres = columnas(originales)
        if fuente == 'siaf' and not set(c.lower() for c in CAMPOS_SIAF) <= set(nombres):
            raise ValueError(f'Esquema SIAF incompleto en {nombre}')
        campos = ', '.join(f'"{c}" TEXT' for c in nombres)
        db.execute(f'DROP TABLE IF EXISTS {tabla}')
        db.execute(f'CREATE TABLE {tabla} (_fila INTEGER PRIMARY KEY, {campos})')
        db.execute('DELETE FROM calidad_rechazos WHERE tabla=?', (tabla,))
        db.execute('DELETE FROM silver_ingresos WHERE tabla=?', (tabla,))
        insertar = f'INSERT INTO {tabla} VALUES ({",".join("?" for _ in range(len(nombres)+1))})'
        indices = [nombres.index(c.lower()) for c in CAMPOS_SIAF] if fuente == 'siaf' else []
        validas = rechazadas = locales = otras = 0
        lote, ingresos, rechazos = [], [], []
        for linea, fila, error in filas_csv(lector):
            try:
                if error:
                    raise ValueError(error)
                if len(fila) != len(nombres):
                    raise ValueError('Cantidad de columnas inesperada')
                if indices:
                    valores = [fila[i].strip() for i in indices]
                    nivel = identificador(valores[4])
                    if nivel not in {'m', 'gobierno_local', 'gobiernos_locales'}:
                        otras += 1
                        continue
                    anio, mes = map(int, valores[:2])
                    if not (1900 <= anio <= 2100 and 1 <= mes <= 12 and valores[2].isdigit()):
                        raise ValueError('Año, mes o SEC_EJEC inválido')
                    importes = [centimos(v) for v in valores[-3:]]
                    ingresos.append((tabla, linea, anio, mes, valores[2].lstrip('0') or '0',
                                     valores[3], *valores[5:8], *importes))
                    locales += 1
                lote.append((linea, *fila))
                validas += 1
            except (ValueError, InvalidOperation) as exc:
                rechazos.append((tabla, linea, str(exc)))
                rechazadas += 1
            if len(lote) + len(rechazos) >= 5000:
                guardar_lote(db, insertar, lote, ingresos, rechazos)
        guardar_lote(db, insertar, lote, ingresos, rechazos)
        if not validas:
            raise ValueError(f'{nombre} no contiene filas válidas')
        db.execute('''INSERT OR REPLACE INTO control_archivos
                      VALUES (?,?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)''',
                   (tabla, fuente, nombre, origen, sha, encoding, json.dumps(originales, ensure_ascii=False),
                    validas, rechazadas, locales, otras))
        logging.info('%s: %s cargadas, %s rechazadas, %s no municipales',
                     nombre, validas, rechazadas, otras)

def guardar_lote(db, insertar, lote, ingresos, rechazos):
    db.executemany(insertar, lote)
    db.executemany('INSERT INTO silver_ingresos VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', ingresos)
    db.executemany('INSERT INTO calidad_rechazos VALUES (?,?,?)', rechazos)
    lote.clear()
    ingresos.clear()
    rechazos.clear()

def cargar(db, bronze, fuente, nombre, origen, alternativo):
    with tempfile.TemporaryDirectory(dir=bronze) as carpeta:
        archivo = Path(carpeta) / 'descarga'
        descargar(origen, alternativo, archivo)
        with archivo.open('rb') as entrada:
            sha = hashlib.file_digest(entrada, 'sha256').hexdigest()
        comprimido = zipfile.is_zipfile(archivo)
        destino = bronze / (sha + ('.zip' if comprimido else '.csv'))
        archivo.replace(destino)
    if comprimido:
        with zipfile.ZipFile(destino) as paquete:
            miembros = [n for n in paquete.namelist() if n.lower().endswith('.csv')]
            if len(set(miembros)) != len(miembros):
                raise ValueError('El ZIP contiene nombres CSV repetidos')
    else:
        miembros = [None]
    if not miembros:
        raise ValueError(f'{nombre} no contiene CSV')
    db.execute('BEGIN IMMEDIATE')
    try:
        for miembro in miembros:
            db.execute('SAVEPOINT csv')
            for encoding in ('utf-8-sig', 'cp1252', 'iso-8859-1'):
                try:
                    procesar(db, fuente, miembro or nombre, origen, destino, miembro, sha, encoding)
                    break
                except UnicodeDecodeError:
                    db.execute('ROLLBACK TO csv')
            db.execute('RELEASE csv')
        db.commit()
    except BaseException:
        db.rollback()
        raise

def main():
    parser = argparse.ArgumentParser(description='Ingesta municipal en SQLite')
    parser.add_argument('--fuente', choices=['todas', *SLUGS, 'renamu', 'categorias'], default='todas')
    periodo = parser.add_mutually_exclusive_group()
    periodo.add_argument('--anio', action='append', help='Año SIAF. Repetible. Predeterminado: 2022.')
    periodo.add_argument('--todos-anios', action='store_true', help='Todos los años mensuales que publique SIAF.')
    parser.add_argument('--renamu', action='append', help='CSV/ZIP local o enlace HTTPS de RENAMU.')
    parser.add_argument('--categorias', default=str(Path(__file__).with_name('CategoriasMunicipalidades.csv')))
    parser.add_argument('--directorio', type=Path, default=Path('datos'))
    parser.add_argument('--sin-categorias', action='store_true', help='Omite categorías al cargar todas las fuentes.')
    parser.add_argument('--archivo', action='append', help='Sobrescribe el catálogo de una fuente específica.')
    args = parser.parse_args()
    if args.archivo and args.fuente == 'todas':
        parser.error('--archivo requiere seleccionar una fuente')
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    bronze = args.directorio / 'bronze'
    bronze.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(args.directorio / 'municipal.db', timeout=60)
    db.executescript(Path(__file__).with_name('modelo.sql').read_text(encoding='utf-8'))
    fuentes = [*SLUGS, 'renamu', 'categorias'] if args.fuente == 'todas' else [args.fuente]
    if args.sin_categorias and args.fuente == 'todas':
        fuentes.remove('categorias')
    anios = None if args.todos_anios else set(args.anio or ['2022'])
    errores = 0
    for fuente in fuentes:
        manual = args.archivo or {'renamu': args.renamu, 'categorias': [args.categorias]}.get(fuente)
        try:
            logging.info('Consultando fuente %s', fuente)
            lista = list(recursos(fuente, anios, manual))
            if not lista:
                raise ValueError('La página no publicó enlaces CSV o ZIP detectables')
            for nombre, origen, alternativo in lista:
                try:
                    logging.info('Descargando y validando %s', nombre)
                    cargar(db, bronze, fuente, nombre, origen, alternativo)
                except (OSError, ValueError, csv.Error, sqlite3.Error, zipfile.BadZipFile, StopIteration) as exc:
                    errores += 1
                    logging.error('%s/%s: %s', fuente, nombre, exc)
        except (OSError, ValueError, KeyError) as exc:
            errores += 1
            logging.error('%s: %s', fuente, exc)
    db.close()
    return int(errores > 0)

if __name__ == '__main__':
    raise SystemExit(main())
