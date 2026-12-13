"""Pruebas de las reglas de negocio. Ejecutar:  python -m pytest"""
from datetime import date

import pandas as pd
import pytest

import calculos as calc
import db


def test_resumen_cierre_con_comision_y_pago_a_proveedor():
    ventas = [("paca300", 20, 3000), ("botellon", 10, 7000)]  # 60.000 + 70.000
    r = calc.resumen_cierre(ventas, comision=0.10, gastos_manuales=[12000],
                            descuentos=[2000], movimientos=[("efectivo", 80000),
                                                            ("pago_sur", 23000)])
    assert r["vendido"] == 130000
    assert r["comision"] == 13000
    assert r["gastos"] == 25000                      # almuerzo + 10 %
    assert r["a_entregar"] == 130000 - 2000 - 25000  # 103.000
    assert r["pagos_proveedor"] == 23000
    assert r["a_entregar_admin"] == 80000            # lo que debe llegar al administrador
    assert r["diferencia"] == 0                      # la caja cuadra


def test_dias_laborales_excluye_domingos():
    # Diciembre de 2026: 31 días, 4 domingos
    assert calc.dias_laborales(2026, 12) == 27


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "prueba.db")
    db.inicializar()
    return db


def tablas():
    return {n: db.tabla(n) for n in db.TABLAS}


def test_panel_con_tablas_vacias_no_falla(base):
    """Primer día real: un cierre sin gastos, descuentos ni dinero anotado."""
    base.guardar_cierre("2026-12-14", "A", "Norte", [("paca300", 20, 0)],
                        [("paca300", 20, 3800)], [], [(0, "")], [], "prueba")
    datos = calc.construir_datos(tablas(), date(2026, 12, 1), date(2026, 12, 15))
    r = calc.utilidad_por(datos, "ruta")
    assert r.loc["A", "Ventas netas"] == 76000
    assert r.loc["A", "Costo producto"] == 20 * 1300


def test_corregir_cierre_no_duplica_pagos(base):
    args = ("2026-12-14", "B", "Sur", [("paca300", 10, 0)], [("paca300", 10, 3200)],
            [], [(0, "")])
    cid = base.guardar_cierre(*args, [("pago_norte", 20000)], "prueba")
    base.reabrir_cierre(cid, "admin", "corrección")
    base.guardar_cierre(*args, [("pago_norte", 30000)], "prueba")
    pagos = db.tabla("pagos_proveedor")
    assert len(pagos) == 1 and pagos["valor"].iloc[0] == 30000


def test_cierre_enviado_queda_bloqueado(base):
    args = ("2026-12-14", "A", "Norte", [], [("paca300", 1, 3800)], [], [(0, "")], [], "x")
    base.guardar_cierre(*args)
    with pytest.raises(ValueError):
        base.guardar_cierre(*args)
