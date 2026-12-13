"""Cierres diarios de ruta para una distribuidora de agua.

Ejecutar:  streamlit run app.py
"""
import hmac
import io
import json
from datetime import date, datetime

import pandas as pd
import streamlit as st

import calculos as calc
import db
from calculos import pesos

st.set_page_config(page_title="Cierres de ruta", page_icon="💧", layout="centered")


# Perfiles de la demostración pública: se usan solo si no hay archivo de claves.
PERFILES_DEMO = {
    "ruta_a": {"nombre": "Vendedor Ruta A", "rol": "vendedor", "ruta": "A", "pin": "1111"},
    "ruta_b": {"nombre": "Vendedor Ruta B", "rol": "vendedor", "ruta": "B", "pin": "2222"},
    "admin": {"nombre": "Administrador", "rol": "admin", "pin": "0000"},
}


def perfiles_configurados():
    try:
        return {k: dict(v) for k, v in st.secrets["perfiles"].items()}
    except Exception:
        return None


MODO_DEMO = perfiles_configurados() is None


def demo_desactualizada(dias=3):
    """La demo se regenera si está vacía o si su último cierre tiene más de `dias`."""
    cierres = db.tabla("cierres")
    if cierres.empty:
        return True
    ultimo = pd.to_datetime(cierres["fecha"]).max().date()
    return (datetime.now(db.ZONA).date() - ultimo).days > dias


@st.cache_resource(ttl=3 * 3600, show_spinner="Preparando datos de demostración…")
def preparar_demo():
    """Una sola vez por proceso (y cada 3 horas), aunque entren varias sesiones a la vez."""
    with db._LOCK:
        if demo_desactualizada():
            import generar_demo
            generar_demo.main()
    return True


def preparar_datos():
    """Usa Google Sheets si los secretos lo indican; si no, SQLite local.

    En modo demo (sin claves), llena la base con datos inventados la primera vez.
    """
    try:
        alm = dict(st.secrets.get("almacenamiento", {}))
    except Exception:
        alm = {}
    try:
        if alm.get("tipo") == "sheets":
            db.configurar("sheets", alm["hoja_id"], json.loads(alm["credenciales_json"]))
        db.inicializar()
        if MODO_DEMO and db.modo() == "local":
            preparar_demo()
    except Exception as ex:
        if db.modo() == "sheets":
            st.error("No se pudo abrir la hoja de datos de Google. Revisa que la hoja esté "
                     "compartida con la cuenta de servicio y que los secretos estén completos.")
        else:
            st.error("No se pudo preparar la base de datos. Recarga la página en unos segundos.")
        st.caption(f"Detalle técnico: {type(ex).__name__}: {ex}")
        st.stop()


preparar_datos()

ERROR_GUARDAR = ("No se pudo guardar. Revisa la señal de internet e intenta de nuevo; "
                 "no se perdió nada de lo que escribiste.")


def guardar(funcion, *args):
    """Ejecuta una escritura y muestra un mensaje claro si falla (p. ej., sin señal)."""
    try:
        funcion(*args)
        return True
    except ValueError as ex:
        st.error(str(ex))
    except Exception:
        st.error(ERROR_GUARDAR)
    return False


ESTILO_CELULAR = """
<style>
/* En el celular, mantener las columnas del formulario en una sola fila */
@media (max-width: 640px) {
  [data-testid="stHorizontalBlock"] { flex-wrap: nowrap !important; gap: .5rem !important; }
  [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
    min-width: 0 !important; width: auto !important; flex: 1 1 0 !important; }
  [data-testid="stNumberInputStepDown"], [data-testid="stNumberInputStepUp"] { display: none; }
  [data-testid="stMetricValue"] { font-size: 1.6rem; }
  [data-testid="stWidgetLabel"] p { font-size: .85rem; }
  h1 { font-size: 1.7rem !important; padding-top: 0 !important; }
}
</style>
"""


# ---------------------------------------------------------------------------
# Acceso
# ---------------------------------------------------------------------------
def perfiles():
    return PERFILES_DEMO if MODO_DEMO else perfiles_configurados()


def pantalla_login():
    st.title("💧 Cierres de ruta")
    if MODO_DEMO:
        st.info("**Demostración con datos inventados.** Claves: Ruta A `1111` · "
                "Ruta B `2222` · Administrador `0000`. Puedes enviar cierres de prueba.")
    ps = perfiles()
    with st.form("login"):
        clave_perfil = st.selectbox("¿Quién eres?", list(ps), format_func=lambda k: ps[k]["nombre"])
        pin = st.text_input("Clave", type="password", max_chars=40)
        entrar = st.form_submit_button("Entrar", type="primary", width="stretch")
    if not entrar:
        return
    estado = db.estado_login(clave_perfil)
    if estado["bloqueado_hasta"] and estado["bloqueado_hasta"] > db.ahora():
        st.error(f"Demasiados intentos. Intenta de nuevo después de {estado['bloqueado_hasta'][11:16]}.")
        return
    ok = hmac.compare_digest(pin.encode(), str(ps[clave_perfil]["pin"]).encode())
    if not MODO_DEMO:  # en la demo pública no se bloquean perfiles
        db.registrar_intento(clave_perfil, ok)
    if ok:
        st.session_state.usuario = clave_perfil
        st.rerun()
    st.error("Clave incorrecta.")


# ---------------------------------------------------------------------------
# Vista del vendedor
# ---------------------------------------------------------------------------
def numero(label, key, valor=0, paso=1):
    return st.number_input(label, min_value=0, value=int(valor), step=paso, key=key)


def vista_vendedor(perfil):
    ruta = perfil["ruta"]
    hoy = datetime.now(db.ZONA).date()
    st.markdown(ESTILO_CELULAR, unsafe_allow_html=True)
    st.title(f"Cierre del día · Ruta {ruta}")

    fecha = st.date_input("Fecha", hoy, max_value=hoy, format="DD/MM/YYYY")
    if fecha.weekday() == 6:
        st.warning("Esta fecha es domingo. Revisa que sea la correcta.")

    existente = db.obtener_cierre(fecha, ruta)
    if existente and existente["estado"] == "cerrado":
        st.success(f"El cierre de este día ya fue enviado (sector {existente['sector']}).")
        mostrar_cierre(existente["id"], ruta, ver_costos=False)
        st.info("Si hay un error, pídele al administrador que lo reabra para corregirlo.")
        return

    previo = db.detalle_cierre(existente["id"]) if existente else None
    if previo:
        st.warning("El administrador reabrió este cierre para corrección. Revisa y vuelve a enviarlo.")

    cfg = db.ruta_config(ruta)
    precios = db.precios_ruta(ruta)
    k = f"{ruta}_{fecha}_"  # prefijo para que cada fecha tenga su propio formulario

    sectores = db.sectores()
    sugerido = existente["sector"] if existente else db.ultimo_sector(ruta)
    sector = st.selectbox("Sector de hoy", sectores,
                          index=sectores.index(sugerido) if sugerido in sectores else 0)

    inv_prev = {r["producto_id"]: r for r in previo["inventario"]} if previo else {}
    ven_prev = {}
    for r in (previo["ventas"] if previo else []):
        ven_prev.setdefault(r["producto_id"], {})[r["precio"]] = ven_prev.get(
            r["producto_id"], {}).get(r["precio"], 0) + r["cantidad"]

    # --- Productos -------------------------------------------------------
    st.subheader("Productos")
    inventario, ventas, errores, fuera_de_rango = [], [], [], []
    for p in db.productos_vendedor():
        pid, lista = p["id"], precios.get(p["id"], [])
        with st.container(border=True):
            st.markdown(f"**{p['nombre']}**")
            c1, c2, c3 = st.columns(3)
            with c1:
                cargado = numero("Cargué", k + pid + "_c", inv_prev.get(pid, {}).get("cargado", 0))
            with c2:
                devuelto = numero("Devolví", k + pid + "_d", inv_prev.get(pid, {}).get("devuelto", 0))
            vendido = cargado - devuelto
            c3.metric("Vendí", vendido if vendido >= 0 else "—")
            inventario.append((pid, cargado, devuelto))
            if vendido < 0:
                errores.append(f"{p['nombre']}: devolviste más de lo que cargaste.")
                continue
            if vendido == 0:
                continue

            prev = ven_prev.get(pid, {})
            if len(lista) == 1:
                # Precio fijo (ruta A): todo lo vendido va a ese precio.
                ventas.append((pid, vendido, lista[0]))
                st.caption(f"{vendido} × {pesos(lista[0])} = {pesos(vendido * lista[0])}")
                continue

            # Varios precios (ruta B): el vendedor reparte lo vendido.
            st.caption(f"¿A qué precio vendiste las {vendido}?")
            cols = st.columns(len(lista) + 1)
            asignado = 0
            for col, precio in zip(cols, lista):
                with col:
                    q = numero(f"a {pesos(precio)}", k + pid + f"_{precio}", prev.get(precio, 0))
                ventas.append((pid, q, precio))
                asignado += q
            otros_prev = {pr: q for pr, q in prev.items() if pr not in lista}
            pr_o, q_o = next(iter(otros_prev.items()), (0, 0))
            with cols[-1]:
                q_otro = numero("otro precio", k + pid + "_oq", q_o)
            if q_otro:
                precio_otro = st.number_input("Valor del otro precio", min_value=0, step=50,
                                              value=int(pr_o), key=k + pid + "_op")
                if precio_otro == 0:
                    errores.append(f"{p['nombre']}: escribe el valor del otro precio.")
                elif not p["precio_min"] <= precio_otro <= p["precio_max"]:
                    fuera_de_rango.append(f"{p['nombre']} a {pesos(precio_otro)}")
                ventas.append((pid, q_otro, precio_otro))
                asignado += q_otro
            if asignado != vendido:
                errores.append(f"{p['nombre']}: repartiste {asignado} de {vendido} vendidas.")
                st.error(f"Repartiste {asignado} de {vendido}. Deben cuadrar.")

    # --- Gastos de ruta --------------------------------------------------
    st.subheader("Gastos de ruta")
    g_prev = {g["concepto"]: g for g in (previo["gastos"] if previo else []) if not g["automatico"]}
    gastos, valores_gastos = [], []
    c1, c2 = st.columns(2)
    for i, concepto in enumerate(db.GASTOS_MANUALES):
        with (c1 if i % 2 == 0 else c2):
            v = numero(concepto, k + "g_" + concepto, g_prev.get(concepto, {}).get("valor", 0), 1000)
        detalle = ""
        if concepto == "Otros gastos" and v:
            detalle = st.text_input("¿En qué fue el otro gasto?", key=k + "g_det",
                                    value=g_prev.get(concepto, {}).get("detalle") or "")
        gastos.append((concepto, v, detalle, 0))
        valores_gastos.append(v)

    # --- Descuentos ------------------------------------------------------
    st.subheader("Descuentos a clientes")
    st.caption("Solo rebajas de precio que hiciste al vender. Los adelantos van abajo.")
    d_prev = previo["descuentos"][0] if previo and previo["descuentos"] else {}
    desc = numero("Valor total de descuentos", k + "desc", d_prev.get("valor", 0), 500)
    desc_det = st.text_input("Detalle (opcional)", key=k + "desc_det",
                             value=d_prev.get("detalle") or "") if desc else ""

    # --- Movimientos de caja ---------------------------------------------
    st.subheader("Dinero entregado")
    m_prev = {}
    for m in (previo["movimientos"] if previo else []):
        m_prev[m["tipo"]] = m_prev.get(m["tipo"], 0) + m["valor"]
    movimientos = []
    for tipo, etiqueta in db.TIPOS_ENTREGA.items():
        movimientos.append((tipo, numero(etiqueta, k + "m_" + tipo, m_prev.get(tipo, 0), 1000)))

    st.subheader("Pagos a proveedores")
    st.caption("Lo que pagaste hoy directamente a un proveedor con plata de la ruta. "
               "No es un gasto: se descuenta de lo que debes entregar.")
    c1, c2 = st.columns(2)
    for col, (tipo, (_, etiqueta)) in zip((c1, c2), db.TIPOS_PAGO.items()):
        with col:
            movimientos.append((tipo, numero(etiqueta, k + "m_" + tipo, m_prev.get(tipo, 0), 1000)))

    # --- Resumen ---------------------------------------------------------
    r = calc.resumen_cierre(ventas, cfg["comision"], valores_gastos, [desc], movimientos)
    st.subheader("Resumen")
    c1, c2 = st.columns(2)
    c1.metric("Total vendido", pesos(r["vendido"]))
    c2.metric("Debes entregar", pesos(r["a_entregar_admin"]))
    if cfg["comision"]:
        st.caption(f"Incluye {cfg['comision']:.0%} de porcentaje de venta: {pesos(r['comision'])} "
                   "(se calcula solo).")
    detalle = (f"Gastos {pesos(r['gastos'])} · Descuentos {pesos(r['descuentos'])} · "
               f"Entregado {pesos(r['entregado_admin'])}")
    if r["pagos_proveedor"]:
        detalle += f" · Pagado a proveedores {pesos(r['pagos_proveedor'])}"
    st.caption(detalle)
    if r["diferencia"] == 0:
        st.success("La caja cuadra.")
    elif r["diferencia"] < 0:
        st.warning(f"Faltan {pesos(-r['diferencia'])} por entregar.")
    else:
        st.warning(f"Entregaste {pesos(r['diferencia'])} de más.")

    if cfg["comision"] and r["comision"]:
        gastos.append((db.CONCEPTO_COMISION, r["comision"], "", 1))

    for e in errores:
        st.error(e)
    confirmado = True
    if fuera_de_rango:
        confirmado = st.checkbox("Confirmo estos precios poco comunes: " + ", ".join(fuera_de_rango))

    listo = not errores and confirmado and (r["vendido"] > 0 or r["gastos"] > 0)
    if st.button("Enviar cierre", type="primary", disabled=not listo, width="stretch"):
        if guardar(db.guardar_cierre, fecha, ruta, sector, inventario, ventas, gastos,
                   [(desc, desc_det)], movimientos, perfil["nombre"]):
            st.toast("Cierre enviado")
            st.rerun()
    if not listo and not errores:
        st.caption("Completa las ventas para poder enviar.")


def mostrar_cierre(cierre_id, ruta, ver_costos):
    d = db.detalle_cierre(cierre_id, con_costos=ver_costos)
    nombres = {p["id"]: p["nombre"] for p in db.productos_vendedor()}
    v = pd.DataFrame(d["ventas"])
    if len(v):
        v["Producto"] = v["producto_id"].map(nombres)
        v["Valor"] = v["cantidad"] * v["precio"]
        cols = ["Producto", "cantidad", "precio", "Valor"]
        if ver_costos:
            v["Costo"] = v["cantidad"] * v["costo_unit"]
            cols.append("Costo")
        st.dataframe(v[cols].rename(columns={"cantidad": "Cantidad", "precio": "Precio"}),
                     hide_index=True, width="stretch")
    for titulo, filas in (("Gastos", d["gastos"]), ("Descuentos", d["descuentos"])):
        if filas:
            st.caption(titulo + ": " + ", ".join(
                f"{f.get('concepto', 'Descuento')} {pesos(f['valor'])}" for f in filas))
    if d["movimientos"]:
        st.caption("Entregas: " + ", ".join(
            f"{db.TIPOS_MOVIMIENTO[m['tipo']]} {pesos(m['valor'])} ({m['estado']})"
            for m in d["movimientos"]))


# ---------------------------------------------------------------------------
# Vista del administrador
# ---------------------------------------------------------------------------
def tablas():
    return {n: db.tabla(n) for n in db.TABLAS}


def vista_admin(perfil):
    st.title("Panel de administración")
    if db.modo() != "sheets" and not MODO_DEMO:
        st.error("La app NO está guardando en Google Sheets: los datos se borrarán al "
                 "reiniciarse. Revisa la sección [almacenamiento] de los secretos.")
    copia = None if MODO_DEMO else db.respaldo_semanal()
    if copia:
        st.toast(f"Copia de seguridad semanal guardada: {copia.name}")

    hoy = datetime.now(db.ZONA).date()
    opciones = calc.periodos(hoy)
    eleccion = st.segmented_control("Periodo", list(opciones) + ["Otro"], default="Esta quincena")
    if eleccion == "Otro":
        rango = st.date_input("Desde y hasta", (hoy.replace(day=1), hoy), format="DD/MM/YYYY")
        desde, hasta = (rango if len(rango) == 2 else (rango[0], rango[0]))
    else:
        desde, hasta = opciones[eleccion or "Esta quincena"]
    st.caption(f"Del {desde:%d/%m/%Y} al {hasta:%d/%m/%Y}")

    t = tablas()
    datos = calc.construir_datos(t, desde, hasta)
    pestañas = st.tabs(["Resultados", "Cierres", "Dinero por recibir", "Proveedores",
                        "Configuración", "Respaldo"])
    with pestañas[0]:
        tab_resultados(datos)
    with pestañas[1]:
        tab_cierres(datos, perfil)
    with pestañas[2]:
        tab_caja(t, perfil)
    with pestañas[3]:
        tab_proveedores(t, datos, desde, hasta, perfil)
    with pestañas[4]:
        tab_config(perfil)
    with pestañas[5]:
        tab_respaldo(t)


def porcentaje(x):
    return "—" if pd.isna(x) else f"{x:.1f} %"


def tabla_pesos(df):
    """Pesos en todas las celdas, salvo la fila o columna 'Margen %'."""
    if "Margen %" in df.index:  # tabla girada: los conceptos son filas
        return df.style.format(pesos).format(porcentaje, subset=pd.IndexSlice[["Margen %"], :])
    fmt = {c: pesos for c in df.columns if c != "Margen %"}
    if "Margen %" in df.columns:
        fmt["Margen %"] = porcentaje
    return df.style.format(fmt)


def tab_resultados(datos):
    if datos["cierres"].empty:
        st.info("No hay cierres en este periodo.")
        return
    por_ruta = calc.utilidad_por(datos, "ruta")
    total = por_ruta.sum(numeric_only=True)
    c1, c2, c3 = st.columns(3)
    c1.metric("Ventas netas", pesos(total["Ventas netas"]))
    c2.metric("Utilidad", pesos(total["Utilidad"]))
    c3.metric("Margen", f"{total['Utilidad'] / total['Ventas netas'] * 100:.1f} %"
              if total["Ventas netas"] else "—")

    st.subheader("Por ruta")
    st.dataframe(tabla_pesos(por_ruta.T), width="stretch")
    st.caption("El costo personal fijo es el costo mensual de la ruta repartido entre los días "
               "de lunes a sábado del mes. El porcentaje de venta está en gastos de ruta.")

    st.subheader("Ventas netas por día")
    diario = calc.utilidad_por(datos, ["fecha", "ruta"])["Ventas netas"].unstack("ruta").fillna(0)
    diario.columns = [f"Ruta {c}" for c in diario.columns]
    st.line_chart(diario)

    st.subheader("Por sector")
    st.dataframe(tabla_pesos(calc.utilidad_por(datos, "sector")
                             [["Ventas netas", "Utilidad", "Margen %"]]), width="stretch")

    st.subheader("Precio promedio real por producto")
    pp = calc.precios_promedio(datos)
    pp.columns = [f"Ruta {c}" for c in pp.columns]
    st.dataframe(pp.style.format(lambda x: "—" if pd.isna(x) else pesos(x)),
                 width="stretch")

    st.subheader("Gastos de ruta por concepto")
    if datos["gastos"].empty:
        st.caption("Aún no hay gastos registrados en este periodo.")
        return
    g = datos["gastos"].groupby(["concepto", "ruta"])["valor"].sum().unstack("ruta").fillna(0)
    g.columns = [f"Ruta {c}" for c in g.columns]
    st.dataframe(g.style.format(pesos), width="stretch")


def tab_cierres(datos, perfil):
    dif = calc.diferencias_caja(datos)
    if dif.empty:
        st.info("No hay cierres en este periodo.")
        return
    descuadres = dif[dif["diferencia"] != 0]
    if len(descuadres):
        st.warning(f"{len(descuadres)} " + ("cierre no cuadra" if len(descuadres) == 1 else "cierres no cuadran") + ". Revisa la columna diferencia.")
    vista = dif[["fecha", "ruta", "sector", "vendido", "a_entregar", "entregado", "diferencia"]]
    st.dataframe(vista.style.format({c: pesos for c in
                                     ["vendido", "a_entregar", "entregado", "diferencia"]}),
                 hide_index=True, width="stretch")

    st.subheader("Ver o corregir un cierre")
    ids = list(dif.index)
    cid = st.selectbox("Cierre", ids, format_func=lambda i: (
        f"{dif.loc[i, 'fecha']:%d/%m/%Y} · Ruta {dif.loc[i, 'ruta']} · {dif.loc[i, 'sector']}"))
    mostrar_cierre(cid, dif.loc[cid, "ruta"], ver_costos=True)
    motivo = st.text_input("Motivo para reabrir")
    if st.button("Reabrir para que el vendedor lo corrija", disabled=not motivo):
        if guardar(db.reabrir_cierre, cid, perfil["nombre"], motivo):
            st.toast("Cierre reabierto")
            st.rerun()


DIAS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]


def tab_caja(t, perfil):
    # Todos los cierres enviados cuyo dinero no has confirmado, sin importar el periodo.
    todos = calc.construir_datos(t, date.min, date.max)
    caja = calc.diferencias_caja(todos)
    pendientes = t["cierres"].set_index("id")["caja_recibida"].isna()
    caja = caja[caja.index.map(pendientes).astype(bool)]
    if caja.empty:
        st.success("No hay dinero pendiente por recibir.")
        return
    st.metric("Pendiente por recibir", pesos(caja["a_entregar_admin"].sum()))
    st.caption("Un día por ruta. Marca la casilla cuando tengas el dinero de ese día.")
    tabla_ed = pd.DataFrame({
        "Recibido": False,
        "Fecha": caja["fecha"].map(lambda f: f"{DIAS[f.weekday()]} {f:%d/%m}"),
        "Ruta": caja["ruta"],
        "Debe entregarte": caja["a_entregar_admin"].map(pesos),
        "Registró": caja["entregado_admin"].map(lambda v: pesos(v) if v else "Nada"),
        "Pagó a proveedores": caja["pagos_proveedor"].map(lambda v: pesos(v) if v else "—"),
        "Diferencia": caja["diferencia"].map(lambda v: "Cuadra" if v == 0 else pesos(v)),
    }, index=caja.index)
    if not caja["pagos_proveedor"].any():
        tabla_ed = tabla_ed.drop(columns="Pagó a proveedores")
    editado = st.data_editor(tabla_ed, hide_index=True, width="stretch",
                             disabled=[c for c in tabla_ed.columns if c != "Recibido"])
    marcados = [int(i) for i in editado.index[editado["Recibido"]]]
    etiqueta = "Confirmar 1 día recibido" if len(marcados) == 1 else \
        f"Confirmar {len(marcados)} días recibidos"
    if st.button(etiqueta, type="primary", disabled=not marcados):
        if guardar(db.marcar_recibidos, marcados, perfil["nombre"]):
            st.rerun()
    st.caption("\"Registró\" es lo que el vendedor anotó como entregado o consignado a ti. "
               "Lo pagado a proveedores ya se sumó a la cuenta del proveedor. "
               "Marcar como recibido no cambia las ventas, solo el dinero pendiente.")


def tab_proveedores(t, datos, desde, hasta, perfil):
    st.caption("Lo que se debe según las unidades vendidas de sus productos, al costo. "
               "El botellón no genera cuenta porque es producción propia.")
    r = calc.cuentas_proveedores(t["pagos_proveedor"], datos, desde, hasta)
    st.dataframe(r.style.format(pesos), width="stretch")

    pagos = t["pagos_proveedor"].copy()
    if len(pagos):
        fechas = pd.to_datetime(pagos["fecha"]).dt.date
        pagos = pagos[(fechas >= desde) & (fechas <= hasta)].sort_values(
            ["fecha", "id"], ascending=False)
    if len(pagos):
        st.markdown("**Pagos del periodo**")
        st.dataframe(pd.DataFrame({
            "Fecha": pd.to_datetime(pagos["fecha"]).dt.strftime("%d/%m/%Y"),
            "Proveedor": pagos["proveedor"],
            "Valor": pd.to_numeric(pagos["valor"]).map(pesos),
            "Origen": pagos["nota"].fillna(""),
        }), hide_index=True, width="stretch")
    st.caption("Los pagos que los vendedores registran en su cierre aparecen aquí solos. "
               "Usa el formulario solo para pagos que hagas tú.")
    with st.form("pago"):
        st.markdown("**Registrar un pago**")
        c1, c2, c3 = st.columns(3)
        prov = c1.selectbox("Proveedor", ["Proveedor Norte", "Proveedor Sur"])
        fecha = c2.date_input("Fecha", datetime.now(db.ZONA).date(), format="DD/MM/YYYY")
        valor = c3.number_input("Valor", min_value=0, step=10000)
        nota = st.text_input("Nota")
        if st.form_submit_button("Guardar pago") and valor:
            if guardar(db.registrar_pago_proveedor, fecha, prov, valor, nota, perfil["nombre"]):
                st.rerun()


def tab_config(perfil):
    st.caption("Estos datos solo los ve el administrador. Un cambio de costo aplica a los "
               "cierres nuevos; los ya enviados conservan el costo de su día.")
    prods = pd.DataFrame(db.productos_admin())[["id", "nombre", "proveedor", "costo",
                                                "precio_min", "precio_max"]]
    st.markdown("**Productos**")
    prods_ed = st.data_editor(prods, hide_index=True, width="stretch",
                              disabled=["id", "nombre", "proveedor"],
                              column_config={"id": None,
                                             "precio_min": "Precio mínimo normal",
                                             "precio_max": "Precio máximo normal"})
    st.markdown("**Rutas**")
    rutas_ed = st.data_editor(pd.DataFrame(db.rutas()), hide_index=True, width="stretch",
                              disabled=["ruta"],
                              column_config={"comision": st.column_config.NumberColumn(
                                  "Porcentaje de venta", format="percent", min_value=0, max_value=1),
                                  "costo_mensual": "Costo mensual de personal"})
    st.markdown("**Precios por ruta** (separados por coma)")
    filas = []
    for ruta in ("A", "B"):
        for pid, lista in db.precios_ruta(ruta).items():
            filas.append({"ruta": ruta, "producto_id": pid,
                          "precios": ", ".join(str(int(x)) for x in lista)})
    precios_ed = st.data_editor(pd.DataFrame(filas), hide_index=True, width="stretch",
                                disabled=["ruta", "producto_id"])
    if st.button("Guardar configuración", type="primary"):
        try:
            precios = {(r.ruta, r.producto_id): [int(x) for x in str(r.precios).split(",") if x.strip()]
                       for r in precios_ed.itertuples()}
            if any(not v for v in precios.values()):
                raise ValueError
        except ValueError:
            st.error("Cada producto necesita al menos un precio, solo con números.")
            return
        if guardar(db.actualizar_config, prods_ed.to_dict("records"),
                   rutas_ed.to_dict("records"), precios, perfil["nombre"]):
            st.success("Configuración guardada.")


def tab_respaldo(t):
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as xls:
        for nombre, df in t.items():
            df.to_excel(xls, sheet_name=nombre[:31], index=False)
    st.download_button("Descargar todos los datos en Excel", buffer.getvalue(),
                       file_name=f"cierres_{datetime.now(db.ZONA):%Y-%m-%d}.xlsx",
                       width="stretch")
    if db.modo() == "sheets":
        st.caption("Los datos viven en tu hoja de Google, que guarda su propio historial de "
                   "versiones (Archivo > Historial de versiones). No edites la hoja a mano "
                   "mientras la app está en uso; si lo haces, pulsa el botón de abajo.")
        if st.button("Volver a leer la hoja de Google"):
            if guardar(db.recargar):
                st.toast("Datos actualizados desde la hoja")
                st.rerun()
    else:
        st.caption("Además, la app guarda una copia automática de la base cada semana.")
    st.markdown("**Historial de cambios**")
    st.dataframe(t["auditoria"].sort_values("id", ascending=False).drop(columns="id"),
                 hide_index=True, width="stretch")


# ---------------------------------------------------------------------------
if "usuario" not in st.session_state:
    pantalla_login()
else:
    perfil = perfiles()[st.session_state.usuario]
    with st.sidebar:
        st.write(f"Hola, {perfil['nombre']}")
        if st.button("Salir"):
            del st.session_state.usuario
            st.rerun()
    if perfil["rol"] == "admin":
        vista_admin(perfil)
    else:
        vista_vendedor(perfil)
