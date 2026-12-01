# Presupuesto y ejecución de ingresos municipales

## Abrir el panel web

Desde la terminal de Visual Studio, en la carpeta del repositorio, ejecuta:

```powershell
py servidor.py
```

Abre http://127.0.0.1:8765 en tu navegador. Si tu equipo usa el comando `python`, ejecuta `python servidor.py`. El panel y el backend usan Python 3.11 o posterior y su biblioteca estándar.

- **Actividad** inicia cargas, muestra mensajes de descarga y validación y conserva el historial de ejecuciones.
- **Datos y calidad** muestra archivos, filas cargadas, excluidas y rechazadas. Puedes abrir y paginar los registros y consultar el motivo de cada rechazo.
- **Ingresos SIAF** muestra PIA, PIM, recaudación, ejecución, serie mensual y ranking municipal por año fiscal.

El panel reutiliza `datos/municipal.db`. La opción **Todas las fuentes y categorías** carga SIAF, SISMEPRE, RENAMU y la clasificación incluida. Para agregar la clasificación a una base ya cargada, elige **Categorías municipales**. Mantén la terminal abierta mientras ejecutas una carga. El servidor solo escucha en el equipo donde se ejecuta.

## Ingesta

Requiere Python 3.11 o posterior. Ejecuta los comandos desde este directorio.

```bash
python ingesta.py
python exportar.py
```

La primera ejecución toma SIAF 2022 para coincidir con RENAMU 2022. Agrega años con `--anio 2022 --anio 2025`. Para descargar todo el histórico mensual publicado, activa **Todos los años disponibles** en el panel o ejecuta `py ingesta.py --fuente siaf --todos-anios`. Omite `--fuente siaf` para cargar también las demás fuentes. El histórico completo puede tardar y requiere varios GB de espacio. RENAMU y la clasificación incluida corresponden a 2022. El catálogo del MEF se consulta en cada ejecución y se prioriza el ZIP publicado. SIAF usa un archivo mensual por año; las descargas diarias y los diccionarios quedan fuera de la ingesta automática. SISMEPRE carga los conjuntos de datos de su catálogo. Las descargas históricas pueden ocupar cientos de MB de disco.

Si la descarga oficial de RENAMU falla, pasa uno o más archivos directos con `--renamu RENAMU.csv` o con `--fuente renamu --archivo RENAMU.zip`. Para cargar solo la clasificación incluida, ejecuta `python ingesta.py --fuente categorias`. Puedes sustituirla con `--fuente categorias --categorias ruta/al/archivo.csv`. Los recursos locales también se pueden proporcionar con `--archivo` cuando se elige una única fuente.

Cada recurso se confirma por separado. Un error de fuente devuelve código de salida 1 y los recursos completados siguen disponibles. Consulta el registro de la consola para identificar cuáles requieren otro intento.

## Clasificación municipal

El archivo `CategoriasMunicipalidades.csv` se extrajo de la relación de municipalidades por UBIGEO del **Anexo D del Decreto Supremo N.° 366-2021-EF**, correspondiente al Programa de Incentivos de 2022. Contiene 1.888 códigos únicos con las categorías A (74), B (122), C (42), D (129), E (378), F (509) y G (634). [Publicación oficial del MEF](https://www.gob.pe/institucion/mef/normas-legales/2570978-366-2021-ef)

`gold_categorias_municipales.csv` exporta la clasificación y el SEC_EJEC cuando existe una equivalencia unívoca de SIAF para el mismo año y UBIGEO. Conserva las categorías sin correspondencia con SEC_EJEC vacío. Para combinar varios años, utiliza claves compuestas de año y SEC_EJEC para SIAF y de año y UBIGEO para RENAMU. Importa ambos códigos como texto. Las filas inválidas o con categorías contradictorias para el mismo año y UBIGEO quedan fuera de esta exportación Gold.

## Arquitectura y calidad

| Capa | Ubicación y contenido |
|---|---|
| Bronze | `datos/bronze/`. Descarga original CSV o ZIP nombrada por su SHA-256. |
| Silver | `datos/municipal.db`. Una tabla por recurso o miembro CSV con encabezados normalizados. SIAF conserva solo gobiernos locales. `silver_ingresos` valida mes, año, código de ejecutora y montos en céntimos enteros. |
| Gold | `gold_ingresos_mensuales` agrega a nivel de año, mes, ejecutora, fuente de financiamiento y genérica. `gold_calidad` resume las validaciones por recurso. |

`control_archivos` identifica la fuente, archivo, encabezados originales, codificación, hash y cantidades de registros. `calidad_rechazos` registra la línea física inicial y el motivo. Se registran filas con errores de sintaxis, ancho incorrecto o valores SIAF inválidos. Se revierte el recurso entero si el archivo no se puede interpretar, el esquema SIAF carece de campos requeridos o no hay filas válidas. El cálculo de la tasa de rechazo usa las filas procesadas, descontando las de otros niveles de gobierno. Un error de comillas puede consumir varias líneas físicas en el lector CSV. El archivo Bronze permite revisar el texto original.

Silver conserva las filas de origen y su número de línea. Antes de consolidar años, revisa `control_archivos` para confirmar que hay una sola publicación SIAF por año. Una publicación SIAF con el mismo nombre de CSV sustituye la anterior. En las otras fuentes, una URL o ruta distinta se considera un recurso distinto. El mismo recurso con el mismo hash se reutiliza, y una versión nueva sustituye sus filas en una transacción. Los nombres y códigos se conservan como texto en las tablas por archivo. Power BI debe importar los identificadores como texto para preservar los ceros iniciales.

```sql
SELECT * FROM gold_calidad ORDER BY fuente, archivo;
SELECT tabla, motivo, COUNT(*) AS filas
FROM calidad_rechazos GROUP BY tabla, motivo;
```

La validación de RENAMU, categorías y los archivos SISMEPRE cubre estructura CSV, no la semántica de cada formulario. Contrasta los totales de SIAF con Consulta Amigable usando los mismos filtros y el mismo corte. Comprueba unicidad y cobertura de cada llave antes de incorporar una dimensión.

## Seis páginas de Power BI

Ejecuta `python exportar.py` después de la ingesta e importa los CSV UTF-8 desde **Obtener datos → Texto/CSV**. Usa `gold_ingresos_mensuales` como tabla de hechos. El exportador incluye SISMEPRE predial y las tablas de RENAMU y categorías disponibles. El archivo de Power BI se configura en Power BI Desktop.

| Página | Visuales y filtros |
|---|---|
| 1. Resumen ejecutivo | Tarjetas PIA, PIM, recaudado y porcentaje de ejecución. Segmentadores de año y departamento. |
| 2. Evolución mensual | Columnas de recaudación mensual y línea de recaudación acumulada. Segmentador de año y municipio. |
| 3. Comparación municipal | Barras por municipalidad y matriz con PIM, recaudado, brecha y ejecución. Filtros de año y departamento. |
| 4. Composición del ingreso | Barras por fuente de financiamiento y genérica. Incluye subtotal anual y participación por fuente. |
| 5. Impuesto predial | Tabla y tendencia de recaudación predial SISMEPRE por municipio. Filtra año de aplicación, período, formulario y año estadístico antes de sumar. Valida la granularidad y códigos especiales del mes estadístico, incluidos los registros con mes 13. |
| 6. Perfil y categorías | Matriz de ejecución por categoría y municipio, con variables de RENAMU. Incluye tarjetas de cobertura de cruce y conteos de rechazos. Usa la dimensión exportada y revisa la cobertura del cruce. |

Medidas DAX para SIAF:

```dax
PIA = SUM(gold_ingresos_mensuales[pia])
PIM = SUM(gold_ingresos_mensuales[pim])
Recaudado = SUM(gold_ingresos_mensuales[recaudado])
Ejecución % = DIVIDE([Recaudado], [PIM])
Brecha = [PIM] - [Recaudado]
```

Usa el PIA y el PIM con corte anual al evaluar el avance. Para una serie de recaudación acumulada, crea un calendario y acumula los meses del año seleccionado. SIAF y SISMEPRE se conectan por `SEC_EJEC` mediante una dimensión de municipalidad con una fila por código. Para RENAMU y categorías, utiliza `SEC_EJEC` si está publicado o una equivalencia validada de UBIGEO a SEC_EJEC. El exportador genera `gold_equivalencias.csv` con pares SEC_EJEC–UBIGEO únicos por año en SIAF. Usa el año 2022 para cruzar RENAMU 2022. Comprueba que los códigos de municipalidades provinciales y distritales no se mezclen en el cruce. Conserva las filas sin correspondencia y mide su cobertura.
