import argparse
import csv
import re
import sqlite3
from pathlib import Path


def exportar(db, tabla, ruta):
    if not re.fullmatch('[a-z0-9_]+', tabla):
        raise ValueError(f'Identificador de tabla inválido: {tabla}')
    consulta = db.execute(f'SELECT * FROM "{tabla}"')
    with ruta.open('w', encoding='utf-8-sig', newline='') as salida:
        escritor = csv.writer(salida)
        escritor.writerow([columna[0] for columna in consulta.description])
        escritor.writerows(consulta)


def exportar_equivalencias(db, salida):
    equivalencias = set()
    origenes = db.execute("SELECT tabla FROM control_archivos WHERE fuente='siaf'")
    for (tabla,) in origenes:
        if not re.fullmatch('[a-z0-9_]+', tabla):
            raise ValueError(f'Identificador de tabla inválido: {tabla}')
        campos = {fila[1] for fila in db.execute(f'PRAGMA table_info("{tabla}")')}
        if 'ejecutora' not in campos:
            continue
        equivalencias.update(db.execute(f"""
            SELECT DISTINCT trim(ano_doc), ltrim(trim(sec_ejec), '0'), trim(ejecutora)
            FROM "{tabla}"
            WHERE length(trim(ejecutora)) = 6 AND trim(ejecutora) NOT GLOB '*[^0-9]*'
        """))
    db.execute('CREATE TEMP TABLE equivalencias (anio TEXT, sec_ejec TEXT, ubigeo TEXT)')
    db.executemany('INSERT INTO equivalencias VALUES (?,?,?)', sorted(equivalencias))
    db.execute("""CREATE TEMP VIEW gold_equivalencias AS
        SELECT e.* FROM equivalencias e
        JOIN (SELECT anio, sec_ejec FROM equivalencias
              GROUP BY anio, sec_ejec HAVING COUNT(*)=1) s USING (anio, sec_ejec)
        JOIN (SELECT anio, ubigeo FROM equivalencias
              GROUP BY anio, ubigeo HAVING COUNT(*)=1) u USING (anio, ubigeo)
        ORDER BY e.anio, e.sec_ejec
    """)
    exportar(db, 'gold_equivalencias', salida / 'gold_equivalencias.csv')


def exportar_categorias(db, salida):
    db.execute('CREATE TEMP TABLE clasificacion (anio TEXT, ubigeo TEXT, categoria TEXT)')
    for (tabla,) in db.execute("SELECT tabla FROM control_archivos WHERE fuente='categorias'"):
        if not re.fullmatch('[a-z0-9_]+', tabla):
            raise ValueError(f'Identificador de tabla inválido: {tabla}')
        campos = {fila[1] for fila in db.execute(f'PRAGMA table_info("{tabla}")')}
        if not {'anio', 'ubigeo', 'categoria'} <= campos:
            continue
        db.execute(f"""
            INSERT INTO clasificacion
            SELECT trim(anio), trim(ubigeo), upper(trim(categoria)) FROM "{tabla}"
            WHERE trim(anio) GLOB '[0-9][0-9][0-9][0-9]'
              AND length(trim(ubigeo))=6 AND trim(ubigeo) NOT GLOB '*[^0-9]*'
              AND upper(trim(categoria)) IN ('A','B','C','D','E','F','G')
        """)
    db.execute("""
        CREATE TEMP VIEW gold_categorias_municipales AS
        SELECT c.anio, c.ubigeo, e.sec_ejec, c.categoria
        FROM (
            SELECT anio, ubigeo, MIN(categoria) AS categoria
            FROM clasificacion GROUP BY anio, ubigeo HAVING COUNT(DISTINCT categoria)=1
        ) c
        LEFT JOIN gold_equivalencias e USING (anio, ubigeo)
        ORDER BY c.anio, c.ubigeo
    """)
    exportar(db, 'gold_categorias_municipales', salida / 'gold_categorias_municipales.csv')


def main():
    parser = argparse.ArgumentParser(description='Exporta tablas para importar en Power BI')
    parser.add_argument('--base', type=Path, default=Path('datos/municipal.db'))
    parser.add_argument('--salida', type=Path, default=Path('powerbi_datos'))
    args = parser.parse_args()
    args.salida.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(args.base.resolve().as_uri() + '?mode=ro', uri=True) as db:
        db.execute('BEGIN')
        for vista in ('gold_ingresos_mensuales', 'gold_calidad'):
            exportar(db, vista, args.salida / f'{vista}.csv')
        exportar_equivalencias(db, args.salida)
        exportar_categorias(db, args.salida)
        consulta = """SELECT tabla, fuente, archivo FROM control_archivos
                      WHERE fuente IN ('renamu','categorias')
                         OR (fuente='sismepre' AND archivo='rentas_esat_estadistica_atm.csv')"""
        for tabla, fuente, archivo in db.execute(consulta):
            etiqueta = 'predial' if fuente == 'sismepre' else fuente
            print(f'{archivo} → {etiqueta}_{tabla}.csv')
            exportar(db, tabla, args.salida / f'{etiqueta}_{tabla}.csv')


if __name__ == '__main__':
    main()
