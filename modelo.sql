CREATE TABLE IF NOT EXISTS control_archivos (
    tabla TEXT PRIMARY KEY, fuente TEXT, archivo TEXT, origen TEXT,
    sha256 TEXT, encoding TEXT, encabezados TEXT, cargadas INTEGER,
    rechazadas INTEGER, municipales INTEGER, excluidas INTEGER, cargado_utc TEXT
);

CREATE TABLE IF NOT EXISTS calidad_rechazos (
    tabla TEXT, fila INTEGER, motivo TEXT, PRIMARY KEY(tabla, fila)
);

CREATE TABLE IF NOT EXISTS silver_ingresos (
    tabla TEXT, fila INTEGER, anio INTEGER, mes INTEGER, sec_ejec TEXT,
    municipalidad TEXT, departamento TEXT, fuente_financiamiento TEXT, generica TEXT,
    pia_cent INTEGER, pim_cent INTEGER, recaudado_cent INTEGER, PRIMARY KEY(tabla, fila)
);

CREATE VIEW IF NOT EXISTS gold_ingresos_mensuales AS
SELECT anio, mes, sec_ejec, municipalidad, departamento, fuente_financiamiento, generica,
       SUM(pia_cent) / 100.0 AS pia, SUM(pim_cent) / 100.0 AS pim,
       SUM(recaudado_cent) / 100.0 AS recaudado
FROM silver_ingresos
GROUP BY anio, mes, sec_ejec, municipalidad, departamento, fuente_financiamiento, generica;

CREATE VIEW IF NOT EXISTS gold_calidad AS
SELECT fuente, archivo, cargadas, rechazadas, excluidas, encoding, cargado_utc,
       rechazadas * 1.0 / NULLIF(cargadas + rechazadas, 0) AS tasa_rechazo
FROM control_archivos;
