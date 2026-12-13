"""Capa de datos: esquema, catálogo inicial y consultas.

Dos modos de guardado:
- "local": SQLite en data/ventas.db (pruebas en tu computador).
- "sheets": Google Sheets es la fuente de verdad. Al arrancar, la app copia la
  hoja a una base SQLite temporal y trabaja sobre ella; cada escritura se envía
  a la hoja en una sola petición ANTES de confirmarse. Si Google falla, la
  escritura se deshace y el vendedor puede intentar de nuevo.
"""
import json
import sqlite3
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ZONA = ZoneInfo("America/Bogota")
DATA_DIR = Path(__file__).parent / "data"
DB_PATH = DATA_DIR / "ventas.db"

_MODO = "local"
_HOJA = None              # gspread.Spreadsheet en modo "sheets"
_PESTANAS = {}            # nombre de tabla -> Worksheet
_FILAS_EN_HOJA = {}       # filas escritas por tabla, para limpiar sobrantes
_CARGADO = False
_LOCK = threading.RLock()
TABLAS_NUBE = ["productos", "rutas", "precios_ruta", "sectores", "cierres", "inventario",
               "ventas", "gastos", "descuentos", "movimientos", "pagos_proveedor", "auditoria"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS productos(
    id TEXT PRIMARY KEY, nombre TEXT, proveedor TEXT, costo REAL,
    paga_proveedor INTEGER, precio_min REAL, precio_max REAL, orden INTEGER);
CREATE TABLE IF NOT EXISTS rutas(
    ruta TEXT PRIMARY KEY, comision REAL, costo_mensual REAL);
CREATE TABLE IF NOT EXISTS precios_ruta(
    ruta TEXT, producto_id TEXT, precios TEXT, PRIMARY KEY(ruta, producto_id));
CREATE TABLE IF NOT EXISTS sectores(nombre TEXT PRIMARY KEY, orden INTEGER);
CREATE TABLE IF NOT EXISTS cierres(
    id INTEGER PRIMARY KEY AUTOINCREMENT, fecha TEXT, ruta TEXT, sector TEXT,
    estado TEXT, creado TEXT, actualizado TEXT, UNIQUE(fecha, ruta));
CREATE TABLE IF NOT EXISTS inventario(
    cierre_id INTEGER, producto_id TEXT, cargado INTEGER, devuelto INTEGER,
    PRIMARY KEY(cierre_id, producto_id));
CREATE TABLE IF NOT EXISTS ventas(
    id INTEGER PRIMARY KEY AUTOINCREMENT, cierre_id INTEGER, producto_id TEXT,
    cantidad INTEGER, precio REAL, costo_unit REAL);
CREATE TABLE IF NOT EXISTS gastos(
    id INTEGER PRIMARY KEY AUTOINCREMENT, cierre_id INTEGER, concepto TEXT,
    valor REAL, detalle TEXT, automatico INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS descuentos(
    id INTEGER PRIMARY KEY AUTOINCREMENT, cierre_id INTEGER, valor REAL, detalle TEXT);
CREATE TABLE IF NOT EXISTS movimientos(
    id INTEGER PRIMARY KEY AUTOINCREMENT, cierre_id INTEGER, tipo TEXT,
    valor REAL, estado TEXT, recibido_en TEXT);
CREATE TABLE IF NOT EXISTS pagos_proveedor(
    id INTEGER PRIMARY KEY AUTOINCREMENT, fecha TEXT, proveedor TEXT,
    valor REAL, nota TEXT, cierre_id INTEGER);
CREATE TABLE IF NOT EXISTS auditoria(
    id INTEGER PRIMARY KEY AUTOINCREMENT, momento TEXT, usuario TEXT,
    accion TEXT, detalle TEXT);
CREATE TABLE IF NOT EXISTS intentos_login(
    perfil TEXT PRIMARY KEY, fallos INTEGER, bloqueado_hasta TEXT);
CREATE TABLE IF NOT EXISTS ajustes(clave TEXT PRIMARY KEY, valor TEXT);
"""

# --- Catálogo inicial -------------------------------------------------------
# (id, nombre, proveedor, costo, paga_proveedor, precio_min, precio_max)
# Valores INVENTADOS para la demostración pública.
PRODUCTOS = [
    ("botellon", "Botellón 20 L", "Proveedor Sur", 2500, 0, 4000, 15000),
    ("bolsa6_tapa", "Bolsa 6 L con tapa", "Proveedor Sur", 1200, 1, 1200, 4000),
    ("bolsa6_sin", "Bolsa 6 L sin tapa", "Proveedor Sur", 1100, 1, 1200, 4000),
    ("botella5", "Botella 5 L", "Proveedor Sur", 2800, 1, 2000, 7000),
    ("paca300", "Paca 300 ml", "Proveedor Norte", 1300, 1, 2000, 6000),
    ("cubeta1100", "Cubeta 1100 ml", "Proveedor Norte", 1100, 1, 2000, 6000),
]
# Ruta A: un precio fijo, el que paga a la empresa. Ruta B: varios precios habituales.
# Los valores marcados "por confirmar" no salen de la planilla.
PRECIOS = {
    "A": {"botellon": [7000], "bolsa6_tapa": [2500], "bolsa6_sin": [2200],
          "botella5": [4500], "paca300": [3800], "cubeta1100": [3200]},
    "B": {"botellon": [6500, 8000, 9500], "bolsa6_tapa": [2200, 2800],
          "bolsa6_sin": [2000, 2500], "botella5": [3800, 4800],
          "paca300": [3200, 4200], "cubeta1100": [2900, 3400, 3900]},
}
RUTAS = [("A", 0.10, 0), ("B", 0.0, 2_000_000)]
SECTORES = ["Norte", "Centro", "Sur", "Oriente", "Occidente"]

GASTOS_MANUALES = ["Almuerzo", "Arreglo carro", "ACPM", "Otros gastos"]
CONCEPTO_COMISION = "Porcentaje de venta"
# Dinero que el vendedor entrega al administrador
TIPOS_ENTREGA = {
    "adelanto": "Adelanto durante la ruta",
    "efectivo": "Entregué al administrador",
    "consignacion": "Consigné al administrador",
}
# Dinero que el vendedor paga directamente a un proveedor (tipo -> proveedor, etiqueta)
TIPOS_PAGO = {
    "pago_norte": ("Proveedor Norte", "Pagué a Proveedor Norte"),
    "pago_sur": ("Proveedor Sur", "Pagué a Proveedor Sur"),
}
TIPOS_MOVIMIENTO = {**TIPOS_ENTREGA, **{k: v[1] for k, v in TIPOS_PAGO.items()}}


def ahora():
    return datetime.now(ZONA).strftime("%Y-%m-%d %H:%M:%S")


@contextmanager
def conectar(path=None):
    DATA_DIR.mkdir(exist_ok=True)
    conn = sqlite3.connect(path or DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def configurar(modo="local", hoja_id=None, credenciales=None, hoja=None):
    """Activa Google Sheets. `hoja` permite pasar un objeto de prueba."""
    global _MODO, _HOJA, DB_PATH
    with _LOCK:
        if modo != "sheets" or _HOJA is not None:
            return
        if hoja is None:
            import gspread
            hoja = gspread.service_account_from_dict(credenciales).open_by_key(hoja_id)
        _HOJA = hoja
        _MODO = "sheets"
        DB_PATH = Path(tempfile.gettempdir()) / "agua_ventas_espejo.db"


def modo():
    return _MODO


def recargar():
    """Vuelve a leer todo desde Google Sheets (por si se editó la hoja a mano)."""
    global _CARGADO
    with _LOCK:
        _CARGADO = False
        inicializar()


def _pestana(tabla, columnas):
    if tabla not in _PESTANAS:
        existentes = {ws.title: ws for ws in _HOJA.worksheets()}
        _PESTANAS[tabla] = existentes.get(tabla) or _HOJA.add_worksheet(
            title=tabla, rows=1000, cols=max(columnas, 10))
    return _PESTANAS[tabla]


def _cargar_desde_hoja(c):
    existentes = {ws.title: ws for ws in _HOJA.worksheets()}
    _PESTANAS.update(existentes)
    if "productos" not in existentes:
        return False
    for t in TABLAS_NUBE:
        ws = existentes.get(t)
        _FILAS_EN_HOJA[t] = 0
        if ws is None:
            continue
        filas = ws.get(value_render_option="UNFORMATTED_VALUE")
        if not filas:
            continue
        cols = [x for x in filas[0] if x != ""]
        datos = []
        for f in filas[1:]:
            f = (list(f) + [""] * len(cols))[:len(cols)]
            if any(v != "" for v in f):
                datos.append([None if v == "" else v for v in f])
        if datos:
            c.executemany(f"INSERT INTO {t} ({', '.join(cols)}) "
                          f"VALUES ({', '.join('?' * len(cols))})", datos)
        _FILAS_EN_HOJA[t] = len(filas)
    return True


def _sincronizar(c, tablas):
    """Escribe en la hoja las tablas indicadas, en una sola petición."""
    cuerpo, nuevas = [], {}
    for t in tablas:
        cur = c.execute(f"SELECT * FROM {t}")
        cols = [d[0] for d in cur.description]
        filas = [["" if v is None else v for v in r] for r in cur.fetchall()]
        ws = _pestana(t, len(cols))
        total = len(filas) + 1
        relleno = max(0, _FILAS_EN_HOJA.get(t, 0) - total)
        if ws.row_count < total + relleno:
            ws.resize(rows=total + relleno + 500)
        cuerpo.append({"range": f"'{t}'!A1",
                       "values": [cols] + filas + [[""] * len(cols)] * relleno})
        nuevas[t] = total
    _HOJA.values_batch_update({"valueInputOption": "RAW", "data": cuerpo})
    _FILAS_EN_HOJA.update(nuevas)


@contextmanager
def escribir(*tablas):
    """Conexión para escribir: en modo hoja, sube los cambios antes de confirmarlos."""
    with _LOCK, conectar() as c:
        yield c
        if _MODO == "sheets":
            _sincronizar(c, tablas)


def inicializar(path=None):
    global _CARGADO
    with _LOCK:
        if _MODO == "sheets" and _CARGADO:
            return
        nube = _MODO == "sheets"
        if nube and DB_PATH.exists():
            DB_PATH.unlink()
        with conectar(path) as c:
            _inicializar(c, nube)
        _CARGADO = nube


def _inicializar(c, nube):
    c.executescript(SCHEMA)
    # El check de dinero recibido es por cierre (día y ruta).
    columnas = [r[1] for r in c.execute("PRAGMA table_info(cierres)")]
    cols_pagos = [r[1] for r in c.execute("PRAGMA table_info(pagos_proveedor)")]
    if "cierre_id" not in cols_pagos:
        c.execute("ALTER TABLE pagos_proveedor ADD COLUMN cierre_id INTEGER")
    if "caja_recibida" not in columnas:
        c.execute("ALTER TABLE cierres ADD COLUMN caja_recibida TEXT")
        c.execute("""UPDATE cierres SET caja_recibida =
            (SELECT MAX(recibido_en) FROM movimientos WHERE cierre_id = cierres.id)
            WHERE id IN (SELECT cierre_id FROM movimientos GROUP BY cierre_id
                         HAVING SUM(estado = 'pendiente') = 0)""")
    if nube and _cargar_desde_hoja(c):
        return
    if c.execute("SELECT COUNT(*) FROM productos").fetchone()[0] == 0:
        for i, p in enumerate(PRODUCTOS):
            c.execute("INSERT INTO productos VALUES (?,?,?,?,?,?,?,?)", (*p, i))
        for ruta, precios in PRECIOS.items():
            for pid, lista in precios.items():
                c.execute("INSERT INTO precios_ruta VALUES (?,?,?)",
                          (ruta, pid, json.dumps(lista)))
        c.executemany("INSERT INTO rutas VALUES (?,?,?)", RUTAS)
        c.executemany("INSERT INTO sectores VALUES (?,?)",
                      [(s, i) for i, s in enumerate(SECTORES)])
        if nube:
            _sincronizar(c, TABLAS_NUBE)


# --- Lecturas de catálogo ---------------------------------------------------
def productos_vendedor():
    """Solo lo que un vendedor puede ver: sin costos."""
    with conectar() as c:
        return [dict(r) for r in c.execute(
            "SELECT id, nombre, precio_min, precio_max FROM productos ORDER BY orden")]


def productos_admin():
    with conectar() as c:
        return [dict(r) for r in c.execute("SELECT * FROM productos ORDER BY orden")]


def precios_ruta(ruta):
    with conectar() as c:
        return {r["producto_id"]: json.loads(r["precios"]) for r in c.execute(
            "SELECT * FROM precios_ruta WHERE ruta=?", (ruta,))}


def ruta_config(ruta):
    with conectar() as c:
        return dict(c.execute("SELECT * FROM rutas WHERE ruta=?", (ruta,)).fetchone())


def rutas():
    with conectar() as c:
        return [dict(r) for r in c.execute("SELECT * FROM rutas ORDER BY ruta")]


def sectores():
    with conectar() as c:
        return [r[0] for r in c.execute("SELECT nombre FROM sectores ORDER BY orden")]


def ultimo_sector(ruta):
    with conectar() as c:
        r = c.execute("SELECT sector FROM cierres WHERE ruta=? ORDER BY fecha DESC LIMIT 1",
                      (ruta,)).fetchone()
        return r[0] if r else None


# --- Cierres ----------------------------------------------------------------
def obtener_cierre(fecha, ruta):
    with conectar() as c:
        r = c.execute("SELECT * FROM cierres WHERE fecha=? AND ruta=?",
                      (str(fecha), ruta)).fetchone()
        return dict(r) if r else None


def detalle_cierre(cierre_id, con_costos=False):
    with conectar() as c:
        cols = "producto_id, cantidad, precio" + (", costo_unit" if con_costos else "")
        return {
            "inventario": [dict(r) for r in c.execute(
                "SELECT * FROM inventario WHERE cierre_id=?", (cierre_id,))],
            "ventas": [dict(r) for r in c.execute(
                f"SELECT {cols} FROM ventas WHERE cierre_id=?", (cierre_id,))],
            "gastos": [dict(r) for r in c.execute(
                "SELECT concepto, valor, detalle, automatico FROM gastos WHERE cierre_id=?",
                (cierre_id,))],
            "descuentos": [dict(r) for r in c.execute(
                "SELECT valor, detalle FROM descuentos WHERE cierre_id=?", (cierre_id,))],
            "movimientos": [dict(r) for r in c.execute(
                "SELECT id, tipo, valor, estado, recibido_en FROM movimientos WHERE cierre_id=?",
                (cierre_id,))],
        }


def guardar_cierre(fecha, ruta, sector, inventario, ventas, gastos, descuentos,
                   movimientos, usuario):
    """Guarda (o reemplaza, si estaba reabierto) un cierre y lo deja bloqueado.

    El costo de cada producto se copia en la venta al momento de guardar, para
    que un cambio de costos futuro no altere la historia.
    """
    with escribir("cierres", "inventario", "ventas", "gastos", "descuentos",
                  "movimientos", "pagos_proveedor", "auditoria") as c:
        costos = {r["id"]: r["costo"] for r in c.execute("SELECT id, costo FROM productos")}
        previo = c.execute("SELECT id, estado FROM cierres WHERE fecha=? AND ruta=?",
                           (str(fecha), ruta)).fetchone()
        if previo and previo["estado"] == "cerrado":
            raise ValueError("Ese cierre ya fue enviado.")
        if previo:
            cid = previo["id"]
            for t in ("inventario", "ventas", "gastos", "descuentos", "movimientos",
                      "pagos_proveedor"):
                c.execute(f"DELETE FROM {t} WHERE cierre_id=?", (cid,))
            c.execute("UPDATE cierres SET sector=?, estado='cerrado', caja_recibida=NULL, "
                      "actualizado=? WHERE id=?",
                      (sector, ahora(), cid))
            accion = "Corrigió cierre"
        else:
            cid = c.execute(
                "INSERT INTO cierres(fecha, ruta, sector, estado, creado, actualizado) "
                "VALUES (?,?,?,'cerrado',?,?)",
                (str(fecha), ruta, sector, ahora(), ahora())).lastrowid
            accion = "Envió cierre"
        c.executemany("INSERT INTO inventario VALUES (?,?,?,?)",
                      [(cid, p, ca, de) for p, ca, de in inventario])
        c.executemany(
            "INSERT INTO ventas(cierre_id, producto_id, cantidad, precio, costo_unit) "
            "VALUES (?,?,?,?,?)",
            [(cid, p, q, pr, costos[p]) for p, q, pr in ventas if q > 0])
        c.executemany(
            "INSERT INTO gastos(cierre_id, concepto, valor, detalle, automatico) VALUES (?,?,?,?,?)",
            [(cid, *g) for g in gastos if g[1] > 0])
        c.executemany("INSERT INTO descuentos(cierre_id, valor, detalle) VALUES (?,?,?)",
                      [(cid, *d) for d in descuentos if d[0] > 0])
        c.executemany(
            "INSERT INTO movimientos(cierre_id, tipo, valor, estado) VALUES (?,?,?,'pendiente')",
            [(cid, *m) for m in movimientos if m[1] > 0])
        # Los pagos a proveedores hechos en ruta quedan también como pago al proveedor.
        c.executemany(
            "INSERT INTO pagos_proveedor(fecha, proveedor, valor, nota, cierre_id) "
            "VALUES (?,?,?,?,?)",
            [(str(fecha), TIPOS_PAGO[t][0], v, f"Pagado por Ruta {ruta} en su cierre", cid)
             for t, v in movimientos if t in TIPOS_PAGO and v > 0])
        c.execute("INSERT INTO auditoria(momento, usuario, accion, detalle) VALUES (?,?,?,?)",
                  (ahora(), usuario, accion, f"Ruta {ruta}, {fecha}"))
        return cid


def reabrir_cierre(cierre_id, usuario, motivo):
    with escribir("cierres", "auditoria") as c:
        r = c.execute("SELECT fecha, ruta FROM cierres WHERE id=?", (cierre_id,)).fetchone()
        c.execute("UPDATE cierres SET estado='abierto', actualizado=? WHERE id=?",
                  (ahora(), cierre_id))
        c.execute("INSERT INTO auditoria(momento, usuario, accion, detalle) VALUES (?,?,?,?)",
                  (ahora(), usuario, "Reabrió cierre",
                   f"Ruta {r['ruta']}, {r['fecha']}. Motivo: {motivo}"))


def marcar_recibidos(cierre_ids, usuario):
    """Marca como recibido el dinero de uno o varios cierres (día y ruta)."""
    momento = ahora()
    with escribir("cierres", "movimientos", "auditoria") as c:
        for cid in cierre_ids:
            c.execute("UPDATE cierres SET caja_recibida=? WHERE id=?", (momento, cid))
            c.execute("UPDATE movimientos SET estado='recibido', recibido_en=? "
                      "WHERE cierre_id=? AND estado='pendiente'", (momento, cid))
            r = c.execute("SELECT fecha, ruta FROM cierres WHERE id=?", (cid,)).fetchone()
            c.execute("INSERT INTO auditoria(momento, usuario, accion, detalle) VALUES (?,?,?,?)",
                      (momento, usuario, "Marcó dinero recibido", f"Ruta {r[1]}, {r[0]}"))


def registrar_pago_proveedor(fecha, proveedor, valor, nota, usuario):
    with escribir("pagos_proveedor", "auditoria") as c:
        c.execute("INSERT INTO pagos_proveedor(fecha, proveedor, valor, nota) VALUES (?,?,?,?)",
                  (str(fecha), proveedor, valor, nota))
        c.execute("INSERT INTO auditoria(momento, usuario, accion, detalle) VALUES (?,?,?,?)",
                  (ahora(), usuario, "Registró pago a proveedor", f"{proveedor}: {valor:,.0f}"))


def actualizar_config(productos, rutas_cfg, precios, usuario):
    with escribir("productos", "rutas", "precios_ruta", "auditoria") as c:
        for p in productos:
            c.execute("UPDATE productos SET costo=?, precio_min=?, precio_max=? WHERE id=?",
                      (p["costo"], p["precio_min"], p["precio_max"], p["id"]))
        for r in rutas_cfg:
            c.execute("UPDATE rutas SET comision=?, costo_mensual=? WHERE ruta=?",
                      (r["comision"], r["costo_mensual"], r["ruta"]))
        for (ruta, pid), lista in precios.items():
            c.execute("UPDATE precios_ruta SET precios=? WHERE ruta=? AND producto_id=?",
                      (json.dumps(lista), ruta, pid))
        c.execute("INSERT INTO auditoria(momento, usuario, accion, detalle) VALUES (?,?,?,?)",
                  (ahora(), usuario, "Cambió configuración", "Costos, rutas o precios"))


# --- Acceso -----------------------------------------------------------------
def estado_login(perfil):
    with conectar() as c:
        r = c.execute("SELECT * FROM intentos_login WHERE perfil=?", (perfil,)).fetchone()
        return dict(r) if r else {"perfil": perfil, "fallos": 0, "bloqueado_hasta": None}


def registrar_intento(perfil, exito, max_fallos=5, minutos=15):
    from datetime import timedelta
    with conectar() as c:
        if exito:
            c.execute("DELETE FROM intentos_login WHERE perfil=?", (perfil,))
            return
        r = c.execute("SELECT fallos FROM intentos_login WHERE perfil=?", (perfil,)).fetchone()
        fallos = (r[0] if r else 0) + 1
        hasta = None
        if fallos >= max_fallos:
            hasta = (datetime.now(ZONA) + timedelta(minutes=minutos)).strftime("%Y-%m-%d %H:%M:%S")
            fallos = 0
        c.execute("INSERT OR REPLACE INTO intentos_login VALUES (?,?,?)", (perfil, fallos, hasta))


# --- Lecturas para análisis y respaldo --------------------------------------
TABLAS = ["cierres", "inventario", "ventas", "gastos", "descuentos", "movimientos",
          "pagos_proveedor", "productos", "rutas", "precios_ruta", "sectores", "auditoria"]


def tabla(nombre):
    import pandas as pd
    assert nombre in TABLAS
    with conectar() as c:
        return pd.read_sql_query(f"SELECT * FROM {nombre}", c)


def respaldo_semanal(dias=7):
    """Copia la base a data/respaldos si la última copia tiene más de `dias`."""
    if _MODO == "sheets":
        return None  # Google Sheets guarda su propio historial de versiones
    carpeta = DATA_DIR / "respaldos"
    carpeta.mkdir(parents=True, exist_ok=True)
    hoy = datetime.now(ZONA).date()
    with conectar() as c:
        r = c.execute("SELECT valor FROM ajustes WHERE clave='ultimo_respaldo'").fetchone()
        if r and (hoy - datetime.strptime(r[0], "%Y-%m-%d").date()).days < dias:
            return None
        destino = carpeta / f"ventas_{hoy}.db"
        with sqlite3.connect(destino) as copia:
            c.backup(copia)
        c.execute("INSERT OR REPLACE INTO ajustes VALUES ('ultimo_respaldo', ?)", (str(hoy),))
        return destino
