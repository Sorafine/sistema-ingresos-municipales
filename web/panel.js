'use strict';

const $ = id => document.getElementById(id);
const nombres = {todas: 'Todas las fuentes', siaf: 'SIAF', sismepre: 'SISMEPRE', renamu: 'RENAMU', categorias: 'Categorías'};
const estados = {en_curso: 'En curso', completada: 'Completada', con_errores: 'Con errores', interrumpida: 'Interrumpida'};
const numero = new Intl.NumberFormat('es-PE');
const soles = new Intl.NumberFormat('es-PE', {style: 'currency', currency: 'PEN', maximumFractionDigits: 2});
const porcentaje = new Intl.NumberFormat('es-PE', {style: 'percent', maximumFractionDigits: 1});
const hora = new Intl.DateTimeFormat('es-PE', {dateStyle: 'short', timeStyle: 'short', timeZone: 'America/Lima'});
const meses = ['Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun', 'Jul', 'Ago', 'Set', 'Oct', 'Nov', 'Dic'];
let seccion = 'actividad';
let carga = '';
let ultimoEvento = 0;
let ultimoResumen = '';
let enviando = false;
let archivos = [];
let tablaActiva = '';
let modo = 'filas';
let pagina = 1;
let solicitudRegistros = 0;
let solicitudIngresos = 0;

function elemento(tag, texto, clase) {
  const nodo = document.createElement(tag);
  if (texto != null) nodo.textContent = texto;
  if (clase) nodo.className = clase;
  return nodo;
}

function fecha(valor) {
  if (!valor) return '—';
  return hora.format(new Date(valor.includes('T') ? valor : valor.replace(' ', 'T') + 'Z'));
}

async function api(ruta, opciones) {
  const respuesta = await fetch('/api/' + ruta, opciones);
  const datos = await respuesta.json();
  if (!respuesta.ok) throw new Error(datos.error || 'Error al consultar el panel.');
  return datos;
}

function informar(error) {
  $('error').hidden = !error;
  $('error').textContent = error ? error.message : '';
}

function vacio(id, mensaje) {
  $(id).replaceChildren(elemento('p', mensaje, 'vacio'));
}

function pintarTabla(id, titulos, filas, mensaje) {
  if (!filas.length) {
    vacio(id, mensaje);
    return;
  }
  const tabla = elemento('table');
  const cabecera = tabla.createTHead().insertRow();
  for (const titulo of titulos) {
    const celda = elemento('th', titulo);
    celda.scope = 'col';
    cabecera.append(celda);
  }
  const cuerpo = tabla.createTBody();
  for (const fila of filas) {
    const renglon = cuerpo.insertRow();
    for (const valor of fila) {
      const celda = renglon.insertCell();
      if (valor instanceof Node) celda.append(valor);
      else celda.textContent = valor ?? '—';
    }
  }
  $(id).replaceChildren(tabla);
}

function metricas(id, valores) {
  $(id).replaceChildren(...valores.map(([etiqueta, valor]) => {
    const tarjeta = elemento('div', null, 'metrica');
    tarjeta.append(elemento('span', etiqueta), elemento('strong', valor));
    return tarjeta;
  }));
}

function pintarResumen(resumen) {
  const total = llave => numero.format(resumen.reduce((acum, fila) => acum + fila[llave], 0));
  metricas('metricas', [['Fuentes cargadas', resumen.length], ['Archivos procesados', total('archivos')],
    ['Filas guardadas', total('filas')], ['Filas rechazadas', total('rechazos')]]);
  pintarTabla('fuentes', ['Fuente', 'Archivos', 'Filas guardadas', 'Rechazos', 'Última carga (Lima)'],
    resumen.map(f => [nombres[f.fuente], numero.format(f.archivos), numero.format(f.filas),
      numero.format(f.rechazos), fecha(f.ultima)]), 'Inicia una carga para llenar la base de datos.');
}

function elegirCarga(id) {
  if (carga === id) return;
  carga = id;
  ultimoEvento = 0;
  $('eventos').textContent = id ? '' : 'Los mensajes de la carga aparecerán aquí.';
}

function pintarCargas(cargas) {
  const actual = cargas.find(f => f.id === carga) || cargas[0];
  elegirCarga(actual?.id || '');
  const opciones = cargas.map(f => {
    const etiqueta = nombres[f.fuente] + (['siaf', 'todas'].includes(f.fuente) ? (f.anio === null ? ' · Todos los años' : ' ' + f.anio) : '');
    return new Option(`${fecha(f.inicio)} · ${etiqueta} · ${estados[f.estado]}`, f.id);
  });
  const historial = $('historial');
  const firma = JSON.stringify(opciones.map(o => [o.value, o.text]));
  if (historial.dataset.firma !== firma) {
    historial.replaceChildren(...(opciones.length ? opciones : [new Option('Sin ejecuciones', '')]));
    historial.dataset.firma = firma;
  }
  historial.value = carga;
  $('estado').textContent = actual ? estados[actual.estado] : 'Sin actividad';
  $('estado').dataset.estado = actual?.estado || '';
  const activa = cargas.some(f => f.estado === 'en_curso');
  $('ejecutar').disabled = activa || enviando;
  $('ejecutar').textContent = activa ? 'Carga en curso' : 'Iniciar carga';
}

async function actualizar() {
  const [resumen, cargas] = await Promise.all([api('resumen'), api('cargas')]);
  $('conexion').textContent = 'SQLite conectado';
  const firma = JSON.stringify(resumen);
  if (firma !== ultimoResumen) {
    ultimoResumen = firma;
    pintarResumen(resumen);
    if (seccion === 'datos') await pintarArchivos();
    if (seccion === 'ingresos') await pintarIngresos($('anio-ingresos').value);
  }
  pintarCargas(cargas);
  const seleccion = carga;
  const desde = ultimoEvento;
  if (!seleccion) return;
  const eventos = await api(`eventos?carga=${seleccion}&despues=${desde}`);
  if (seleccion !== carga || desde !== ultimoEvento || !eventos.length) return;
  ultimoEvento = eventos.at(-1).numero;
  const consola = $('eventos');
  const alFinal = consola.scrollHeight - consola.scrollTop - consola.clientHeight < 28;
  consola.append(document.createTextNode(eventos.map(e => e.mensaje).join('\n') + '\n'));
  if (alFinal) consola.scrollTop = consola.scrollHeight;
}

async function pintarArchivos() {
  archivos = await api('archivos');
  const filas = archivos.map(f => {
    const abrir = elemento('button', 'Ver registros');
    abrir.type = 'button';
    abrir.addEventListener('click', () => {
      tablaActiva = f.tabla;
      modo = 'filas';
      pagina = 1;
      $('detalle').hidden = false;
      $('titulo-detalle').textContent = f.archivo;
      pintarRegistros().catch(informar);
    });
    return [nombres[f.fuente], f.archivo, numero.format(f.cargadas), numero.format(f.rechazadas),
      numero.format(f.excluidas), f.encoding, fecha(f.cargado_utc), abrir];
  });
  pintarTabla('archivos', ['Fuente', 'Archivo', 'Cargadas', 'Rechazos', 'Excluidas', 'Codificación', 'Carga (Lima)', 'Detalle'],
    filas, 'Todavía no hay archivos procesados.');
}

async function pintarRegistros() {
  const id = ++solicitudRegistros;
  const resultado = await api('registros?' + new URLSearchParams({tabla: tablaActiva, modo, pagina}));
  if (id !== solicitudRegistros) return;
  const columnas = Object.keys(resultado.filas[0] || {});
  pintarTabla('registros', columnas, resultado.filas.map(f => columnas.map(c => f[c])),
    modo === 'rechazos' ? 'El archivo no tiene filas rechazadas.' : 'No hay filas en esta página.');
  const paginas = Math.max(1, Math.ceil(resultado.total / 25));
  $('pagina').textContent = `Página ${pagina} de ${numero.format(paginas)}`;
  $('previa').disabled = pagina <= 1;
  $('siguiente').disabled = pagina >= paginas;
  $('filas').setAttribute('aria-pressed', modo === 'filas');
  $('rechazos').setAttribute('aria-pressed', modo === 'rechazos');
}

async function pintarIngresos(anio) {
  const id = ++solicitudIngresos;
  const datos = await api(anio ? 'ingresos?anio=' + encodeURIComponent(anio) : 'ingresos');
  if (id !== solicitudIngresos) return;
  $('anio-ingresos').replaceChildren(...(datos.anios.length
    ? datos.anios.map(y => new Option(y, y)) : [new Option('Sin años cargados', '')]));
  $('anio-ingresos').disabled = !datos.anios.length;
  $('anio-ingresos').value = datos.anio ?? '';
  if (!datos.meses.length) {
    $('indicadores').replaceChildren();
    vacio('grafico', 'Carga un archivo de SIAF para ver la recaudación.');
    vacio('ranking', 'Todavía no hay municipalidades para mostrar.');
    return;
  }
  const total = llave => datos.meses.reduce((acum, fila) => acum + fila[llave], 0);
  const pim = total('pim');
  const recaudado = total('recaudado');
  metricas('indicadores', [['PIA', soles.format(total('pia'))], ['PIM', soles.format(pim)],
    ['Recaudado', soles.format(recaudado)], ['Ejecución', pim ? porcentaje.format(recaudado / pim) : '—']]);
  const maximo = Math.max(1, ...datos.meses.map(f => Math.abs(f.recaudado)));
  $('grafico').replaceChildren(...datos.meses.map(f => {
    const fila = elemento('div', null, 'barra');
    const regla = elemento('div');
    regla.setAttribute('aria-hidden', 'true');
    const barra = elemento('span', null, f.recaudado < 0 ? 'negativo' : '');
    barra.style.width = (100 * Math.abs(f.recaudado) / maximo) + '%';
    regla.append(barra);
    fila.append(elemento('span', meses[f.mes - 1]), regla, elemento('strong', soles.format(f.recaudado)));
    return fila;
  }));
  pintarTabla('ranking', ['SEC_EJEC', 'Municipalidad', 'PIM', 'Recaudado', 'Ejecución'],
    datos.municipios.map(f => [f.sec_ejec, f.municipalidad, soles.format(f.pim), soles.format(f.recaudado),
      f.pim ? porcentaje.format(f.recaudado / f.pim) : '—']), 'No hay municipalidades para este año.');
}

$('navegacion').addEventListener('click', e => {
  const destino = e.target.dataset.seccion;
  if (!destino) return;
  seccion = destino;
  for (const boton of $('navegacion').querySelectorAll('button')) {
    const activa = boton.dataset.seccion === destino;
    $(boton.dataset.seccion).hidden = !activa;
    if (activa) boton.setAttribute('aria-current', 'page');
    else boton.removeAttribute('aria-current');
  }
  if (destino === 'datos') pintarArchivos().catch(informar);
  if (destino === 'ingresos') pintarIngresos($('anio-ingresos').value).catch(informar);
});

$('formulario').addEventListener('submit', async e => {
  e.preventDefault();
  if (enviando) return;
  enviando = true;
  $('ejecutar').disabled = true;
  informar(null);
  try {
    const respuesta = await api('cargas', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({fuente: $('fuente').value, anio: Number($('anio').value),
        todos_anios: !$('todos-anios').disabled && $('todos-anios').checked})});
    elegirCarga(respuesta.id);
    await actualizar();
  } catch (error) {
    informar(error);
  } finally {
    enviando = false;
  }
});
function ajustarPeriodo() {
  const usaSiaf = ['siaf', 'todas'].includes($('fuente').value);
  $('todos-anios').disabled = !usaSiaf;
  $('opcion-todos-anios').hidden = !usaSiaf;
  $('anio').disabled = !usaSiaf || $('todos-anios').checked;
}
$('todos-anios').addEventListener('change', ajustarPeriodo);
$('fuente').addEventListener('change', () => {
  ajustarPeriodo();
  $('ayuda-carga').textContent = $('fuente').value === 'categorias'
    ? 'Carga la clasificación oficial del MEF para 2022 incluida en el proyecto.'
    : 'El año solo aplica a SIAF. RENAMU usa la edición 2022.';
});
$('historial').addEventListener('change', e => {
  elegirCarga(e.target.value);
  actualizar().catch(informar);
});
$('anio-ingresos').addEventListener('change', e => pintarIngresos(e.target.value).catch(informar));
$('filas').addEventListener('click', () => { modo = 'filas'; pagina = 1; pintarRegistros().catch(informar); });
$('rechazos').addEventListener('click', () => { modo = 'rechazos'; pagina = 1; pintarRegistros().catch(informar); });
$('previa').addEventListener('click', () => { pagina -= 1; pintarRegistros().catch(informar); });
$('siguiente').addEventListener('click', () => { pagina += 1; pintarRegistros().catch(informar); });

async function sondear() {
  try {
    await actualizar();
  } catch (error) {
    $('conexion').textContent = 'Sin conexión';
    informar(error);
  } finally {
    setTimeout(sondear, 2200);
  }
}
ajustarPeriodo();
sondear();
