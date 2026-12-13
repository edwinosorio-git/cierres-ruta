"""Cálculos del negocio, separados de la interfaz para poder probarlos."""
import calendar
from datetime import date, timedelta

import pandas as pd


def pesos(v):
    return "$ " + f"{v:,.0f}".replace(",", ".")


def resumen_cierre(ventas, comision, gastos_manuales, descuentos, movimientos):
    """ventas: [(producto, cantidad, precio)]; movimientos: [(tipo, valor)]."""
    vendido = sum(q * p for _, q, p in ventas)
    valor_comision = round(vendido * comision)
    gastos = sum(gastos_manuales) + valor_comision
    desc = sum(descuentos)
    a_entregar = vendido - desc - gastos
    entregado = sum(v for _, v in movimientos)
    pagos = sum(v for t, v in movimientos if t.startswith("pago_"))
    return {
        "vendido": vendido, "comision": valor_comision, "gastos": gastos,
        "descuentos": desc, "a_entregar": a_entregar, "entregado": entregado,
        "diferencia": entregado - a_entregar,
        "pagos_proveedor": pagos,
        "a_entregar_admin": a_entregar - pagos,
        "entregado_admin": entregado - pagos,
    }


def dias_laborales(anio, mes):
    """Lunes a sábado del mes (domingo no se trabaja)."""
    _, n = calendar.monthrange(anio, mes)
    return sum(1 for d in range(1, n + 1) if date(anio, mes, d).weekday() < 6)


def periodos(hoy):
    inicio_q = hoy.replace(day=1 if hoy.day <= 15 else 16)
    fin_q = hoy.replace(day=15) if hoy.day <= 15 else hoy.replace(
        day=calendar.monthrange(hoy.year, hoy.month)[1])
    if hoy.day <= 15:
        prev_fin = hoy.replace(day=1) - timedelta(days=1)
        prev_ini = prev_fin.replace(day=16)
    else:
        prev_ini, prev_fin = hoy.replace(day=1), hoy.replace(day=15)
    mes_ini = hoy.replace(day=1)
    mes_ant_fin = mes_ini - timedelta(days=1)
    return {
        "Esta quincena": (inicio_q, fin_q),
        "Quincena anterior": (prev_ini, prev_fin),
        "Este mes": (mes_ini, hoy.replace(day=calendar.monthrange(hoy.year, hoy.month)[1])),
        "Mes anterior": (mes_ant_fin.replace(day=1), mes_ant_fin),
    }


NUMERICAS = {"cantidad", "precio", "costo_unit", "valor", "cargado", "devuelto",
             "comision", "costo_mensual", "costo", "cierre_id", "automatico",
             "paga_proveedor", "precio_min", "precio_max", "orden"}


def _numeros(nombre, df):
    """Las tablas vacías llegan sin tipo; fuerza números donde corresponde."""
    df = df.copy()
    numericas = NUMERICAS | ({"id"} if nombre != "productos" else set())
    for c in df.columns:
        if c in numericas:
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0)
    return df


def construir_datos(t, desde, hasta):
    """Une las tablas en dataframes listos para analizar en un periodo."""
    t = {k: _numeros(k, v) for k, v in t.items()}
    cierres = t["cierres"].copy()
    cierres["fecha"] = pd.to_datetime(cierres["fecha"]).dt.date
    cierres = cierres[(cierres["fecha"] >= desde) & (cierres["fecha"] <= hasta)
                      & (cierres["estado"] == "cerrado")]
    ids = set(cierres["id"])
    base = cierres[["id", "fecha", "ruta", "sector"]].rename(columns={"id": "cierre_id"})

    v = t["ventas"][t["ventas"]["cierre_id"].isin(ids)].merge(base, on="cierre_id")
    v = v.merge(t["productos"][["id", "nombre", "proveedor", "paga_proveedor"]],
                left_on="producto_id", right_on="id", suffixes=("", "_p"))
    v["valor"] = v["cantidad"] * v["precio"]
    v["costo"] = v["cantidad"] * v["costo_unit"]

    g = t["gastos"][t["gastos"]["cierre_id"].isin(ids)].merge(base, on="cierre_id")
    d = t["descuentos"][t["descuentos"]["cierre_id"].isin(ids)].merge(base, on="cierre_id")
    m = t["movimientos"][t["movimientos"]["cierre_id"].isin(ids)].merge(base, on="cierre_id")

    # Costo fijo de personal (sueldo fijo de la ruta B) repartido por día trabajado.
    cfg = t["rutas"].set_index("ruta")
    fijo = base.copy()
    fijo["costo_fijo"] = fijo.apply(
        lambda r: cfg.loc[r["ruta"], "costo_mensual"]
        / dias_laborales(r["fecha"].year, r["fecha"].month), axis=1) if len(fijo) else 0.0
    return {"cierres": base, "ventas": v, "gastos": g, "descuentos": d,
            "movimientos": m, "fijo": fijo}


def utilidad_por(datos, clave):
    """Estado de resultados agrupado por 'ruta', 'sector' o 'fecha'."""
    v, g, d, f = datos["ventas"], datos["gastos"], datos["descuentos"], datos["fijo"]
    r = pd.DataFrame({
        "Ventas": v.groupby(clave)["valor"].sum(),
        "Descuentos": d.groupby(clave)["valor"].sum(),
        "Costo producto": v.groupby(clave)["costo"].sum(),
        "Gastos de ruta": g.groupby(clave)["valor"].sum(),
        "Costo personal fijo": f.groupby(clave)["costo_fijo"].sum(),
    }).fillna(0).astype(float)
    r["Ventas netas"] = r["Ventas"] - r["Descuentos"]
    r["Utilidad"] = (r["Ventas netas"] - r["Costo producto"]
                     - r["Gastos de ruta"] - r["Costo personal fijo"])
    r["Margen %"] = (r["Utilidad"] / r["Ventas netas"].where(r["Ventas netas"] != 0)) * 100
    return r[["Ventas", "Descuentos", "Ventas netas", "Costo producto",
              "Gastos de ruta", "Costo personal fijo", "Utilidad", "Margen %"]]


def precios_promedio(datos):
    v = datos["ventas"]
    if v.empty:
        return pd.DataFrame()
    r = v.groupby(["nombre", "ruta"]).agg(unidades=("cantidad", "sum"), valor=("valor", "sum"))
    r["precio_promedio"] = r["valor"] / r["unidades"]
    return r["precio_promedio"].unstack("ruta").round(0)


def diferencias_caja(datos):
    c, v, g, d, m = (datos[k] for k in ("cierres", "ventas", "gastos", "descuentos", "movimientos"))
    r = c.set_index("cierre_id")[["fecha", "ruta", "sector"]].copy()
    r["vendido"] = v.groupby("cierre_id")["valor"].sum()
    r["descuentos"] = d.groupby("cierre_id")["valor"].sum()
    r["gastos"] = g.groupby("cierre_id")["valor"].sum()
    r["entregado"] = m.groupby("cierre_id")["valor"].sum()
    pagos = m[m["tipo"].astype(str).str.startswith("pago_")] if len(m) else m
    r["pagos_proveedor"] = pagos.groupby("cierre_id")["valor"].sum()
    r = r.fillna(0)
    montos = ["vendido", "descuentos", "gastos", "entregado", "pagos_proveedor"]
    r[montos] = r[montos].astype(float)
    r["a_entregar"] = r["vendido"] - r["descuentos"] - r["gastos"]
    r["diferencia"] = r["entregado"] - r["a_entregar"]
    r["a_entregar_admin"] = r["a_entregar"] - r["pagos_proveedor"]
    r["entregado_admin"] = r["entregado"] - r["pagos_proveedor"]
    return r.sort_values("fecha", ascending=False)


def cuentas_proveedores(pagos, datos, desde, hasta):
    """Lo que se le debe a cada proveedor por lo vendido, menos lo pagado."""
    v = datos["ventas"]
    v = v[v["paga_proveedor"] == 1]
    debe = v.groupby("proveedor")["costo"].sum()
    pagos = pagos.copy()
    if len(pagos):
        fechas = pd.to_datetime(pagos["fecha"]).dt.date
        pagos = pagos[(fechas >= desde) & (fechas <= hasta)]
    pagado = pagos.groupby("proveedor")["valor"].sum() if len(pagos) else pd.Series(dtype=float)
    r = pd.DataFrame({"Según lo vendido": debe, "Pagado": pagado}).fillna(0)
    r["Saldo pendiente"] = r["Según lo vendido"] - r["Pagado"]
    return r
