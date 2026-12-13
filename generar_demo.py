"""Genera 8 semanas de cierres INVENTADOS para probar la app.

Uso:  python generar_demo.py
Borra data/ventas.db y la crea de nuevo. No usar con datos reales.
"""
import random
from datetime import datetime, timedelta

import calculos as calc
import db

random.seed(7)
SEMANAS = 8

# Rango de carga diaria por producto (inventado, en el orden de magnitud de la planilla)
CARGA = {"botellon": (35, 55), "bolsa6_tapa": (80, 110), "bolsa6_sin": (10, 30),
         "botella5": (5, 15), "paca300": (50, 80), "cubeta1100": (10, 25)}
# Peso de cada precio en la ruta B (más ventas al precio bajo)
PESOS_B = {2: [0.6, 0.4], 3: [0.45, 0.35, 0.2]}
# Cada sector vende un poco distinto
FACTOR_SECTOR = {"Norte": 1.05, "Centro": 0.9, "Sur": 1.1, "Oriente": 0.95,
                 "Occidente": 1.0}


def cierre(fecha, ruta, sector, precios, comision, pendiente):
    inventario, ventas = [], []
    for pid, (lo, hi) in CARGA.items():
        cargado = random.randint(lo, hi)
        vendido = min(cargado, round(cargado * random.uniform(0.7, 0.95) * FACTOR_SECTOR[sector]))
        inventario.append((pid, cargado, cargado - vendido))
        lista = precios[pid]
        if len(lista) == 1:
            ventas.append((pid, vendido, lista[0]))
            continue
        reparto = [0] * len(lista)
        for _ in range(vendido):
            reparto[random.choices(range(len(lista)), PESOS_B[len(lista)])[0]] += 1
        ventas += [(pid, q, p) for q, p in zip(reparto, lista)]

    almuerzo = 12000 if ruta == "A" else 15000
    acpm = random.choice([0, 40000, 50000]) if random.random() < 0.5 else 0
    arreglo = random.choice([25000, 60000]) if random.random() < 0.05 else 0
    otros = 8000 if random.random() < 0.15 else 0
    manuales = [almuerzo, arreglo, acpm, otros]
    gastos = [("Almuerzo", almuerzo, "", 0), ("Arreglo carro", arreglo, "", 0),
              ("ACPM", acpm, "", 0), ("Otros gastos", otros, "Hielo" if otros else "", 0)]
    desc = random.choice([0, 0, 0, 2000, 5000])

    r = calc.resumen_cierre(ventas, comision, manuales, [desc], [])
    if comision:
        gastos.append((db.CONCEPTO_COMISION, r["comision"], "", 1))
    a_entregar = r["a_entregar"]
    adelanto = random.choice([50000, 100000]) if random.random() < 0.15 else 0
    # A veces la caja no cuadra por poco
    error = random.choice([-5000, -2000, 3000]) if random.random() < 0.08 else 0
    # A veces el vendedor paga directamente a un proveedor con plata de la ruta
    pago = random.choice([50000, 80000]) if random.random() < 0.35 else 0
    tipo_pago = random.choice(list(db.TIPOS_PAGO))
    resto = a_entregar - adelanto - pago + error
    consignado = resto if random.random() < 0.25 else 0
    movimientos = [("adelanto", adelanto), ("efectivo", resto - consignado),
                   ("consignacion", consignado), (tipo_pago, pago)]
    cid = db.guardar_cierre(fecha, ruta, sector, inventario, ventas, gastos,
                            [(desc, "")], movimientos, "Generador demo")
    if not pendiente:
        with db.conectar() as c:
            c.execute("UPDATE movimientos SET estado='recibido', recibido_en=? WHERE cierre_id=?",
                      (f"{fecha} 19:00:00", cid))
            c.execute("UPDATE cierres SET caja_recibida=? WHERE id=?", (f"{fecha} 19:00:00", cid))


def main():
    # Vaciar sin borrar el archivo: otra sesión de la app puede tenerlo abierto.
    with db.conectar() as c:
        for t in db.TABLAS + ["intentos_login", "ajustes"]:
            c.execute(f"DROP TABLE IF EXISTS {t}")
    db.inicializar()
    hoy = datetime.now(db.ZONA).date()
    precios = {r: db.precios_ruta(r) for r in ("A", "B")}
    comisiones = {r["ruta"]: r["comision"] for r in db.rutas()}
    dia = hoy - timedelta(weeks=SEMANAS)
    n = 0
    while dia < hoy:  # el día de hoy queda libre para probar el formulario
        if dia.weekday() < 6:
            for ruta in ("A", "B"):
                if random.random() < 0.04:  # algún día sin ruta
                    continue
                sector = random.choice(db.SECTORES)
                cierre(dia, ruta, sector, precios[ruta], comisiones[ruta],
                       pendiente=(hoy - dia).days <= 2)
                n += 1
        dia += timedelta(days=1)
    with db.conectar() as c:
        c.execute("DELETE FROM auditoria")
        c.execute("INSERT INTO pagos_proveedor(fecha, proveedor, valor, nota) VALUES (?,?,?,?)",
                  (str(hoy - timedelta(days=10)), "Proveedor Norte", 800000, "Pago demo"))
    print(f"Listo: {n} cierres inventados en {db.DB_PATH}")


if __name__ == "__main__":
    main()
