# Cierres diarios de ruta

Aplicación web para que los vendedores de una distribuidora de agua registren el cierre de su ruta desde el celular, y para que el administrador vea ventas, utilidad, dinero pendiente y cuentas con proveedores.

**[Probar la demo]([https://ENLACE-DE-LA-DEMO.streamlit.app](https://cierres-ruta-demo.streamlit.app/))** · datos inventados · claves: Ruta A `1111`, Ruta B `2222`, Administrador `0000`

> Este proyecto está **en uso real** desde diciembre de 2026 en una distribuidora familiar de Ibagué, con dos rutas de venta. Este repositorio es la versión pública: precios, costos, nombres y datos son inventados.

<p>
  <img src="docs/img/01-inicio-celular.png" width="230" alt="Pantalla de entrada en el celular">
  <img src="docs/img/02-formulario-celular.png" width="230" alt="Formulario de cierre en el celular">
</p>

## El problema

Cada vendedor llenaba al final del día una planilla en papel: lo que cargó, lo que devolvió, gastos, descuentos y dinero entregado. Las sumas se hacían a mano y había errores. En una de las planillas revisadas, el total de descuentos y el de egresos no coincidían.

Además, la planilla mezclaba cosas distintas en la misma columna. Gastos de la ruta, rebajas a clientes, adelantos al administrador y pagos a proveedores se anotaban todos como "descuentos". Con eso no se podía saber cuánto dejaba realmente cada ruta.

## La solución

| Vendedor (celular) | Administrador (computador) |
|---|---|
| Anota cargado y devuelto; la app calcula lo vendido | Estado de resultados por ruta, sector y día |
| Reparte lo vendido entre sus precios habituales | Precio promedio real por producto y ruta |
| Registra gastos, descuentos, entregas y pagos a proveedores | Cierres que no cuadran y dinero pendiente, con marca de "recibido" |
| Ve al instante cuánto debe entregar y si la caja cuadra | Cuentas por pagar a cada proveedor |
| No ve costos ni utilidades | Configuración de costos y precios, historial de cambios y exportación a Excel |

![Panel de resultados](docs/img/03-panel-resultados.png)

![Dinero por recibir](docs/img/04-dinero-por-recibir.png)

## Decisiones de diseño

**Cada peso en su lugar.** El cierre separa cuatro tipos de registro, porque cada uno afecta una métrica distinta:

| Registro | Ventas | Utilidad | Dinero a entregar |
|---|:-:|:-:|:-:|
| Gasto de ruta (almuerzo, combustible, comisión) | | baja | baja |
| Descuento a cliente | baja | baja | baja |
| Entrega o adelanto al administrador | | | se descuenta |
| Pago directo a un proveedor | | | se descuenta, y baja la deuda con ese proveedor |

**Comparar rutas con reglas distintas.** Una ruta gana 10 % de comisión sobre lo vendido; la otra tiene sueldo fijo. La comisión se calcula sola como gasto diario, y el sueldo fijo se reparte entre los días laborales del mes. Así la utilidad de las dos rutas se puede comparar.

**La historia no se reescribe.** Cada venta guarda el costo del producto ese día. Si el costo cambia, los meses anteriores no se recalculan.

**Errores que se pueden corregir, con rastro.** Un cierre enviado queda bloqueado. Solo el administrador puede reabrirlo, y queda registrado quién lo hizo y por qué.

**Pensado para la ruta.** El formulario cabe en una pantalla de celular, propone el último sector visitado y valida antes de enviar: que no se devuelva más de lo cargado, que el reparto por precios cuadre y que los precios fuera de lo normal se confirmen.

**Privacidad.** No guarda datos de clientes. El análisis es por ruta, producto y sector.

## Arquitectura

```mermaid
flowchart LR
    V[Vendedor<br>celular] --> A[App Streamlit]
    E[Administrador] --> A
    A --> C[calculos.py<br>reglas de negocio]
    A --> D[db.py<br>capa de datos]
    D --> S[(SQLite<br>demo y pruebas)]
    D --> G[(Google Sheets<br>producción)]
    G --> P[Power BI]
```

En producción, Google Sheets es la fuente de verdad. Al arrancar, la app copia la hoja a una base SQLite temporal y trabaja sobre ella. Cada escritura se envía a la hoja en una sola petición **antes** de confirmarse: si falla la señal, no queda nada a medias y el vendedor puede reintentar.

### Modelo de datos

```mermaid
erDiagram
    CIERRES ||--o{ VENTAS : tiene
    CIERRES ||--o{ INVENTARIO : tiene
    CIERRES ||--o{ GASTOS : tiene
    CIERRES ||--o{ DESCUENTOS : tiene
    CIERRES ||--o{ MOVIMIENTOS : tiene
    CIERRES ||--o{ PAGOS_PROVEEDOR : genera
    PRODUCTOS ||--o{ VENTAS : ""
    RUTAS ||--o{ CIERRES : ""
    CIERRES {
        int id
        date fecha
        text ruta
        text sector
        text estado
    }
    VENTAS {
        int cierre_id
        text producto_id
        int cantidad
        real precio
        real costo_unit
    }
    MOVIMIENTOS {
        int cierre_id
        text tipo
        real valor
        text estado
    }
```

## Estructura

| Archivo | Contenido |
|---|---|
| `app.py` | Pantallas del vendedor y del administrador (Streamlit) |
| `calculos.py` | Reglas de negocio y métricas, separadas de la interfaz |
| `db.py` | Esquema, catálogo y escritura en SQLite o Google Sheets |
| `generar_demo.py` | Ocho semanas de cierres inventados |
| `tests/` | Pruebas automáticas de cálculos y escenarios reales |

## Ejecutar

```bash
pip install -r requirements-dev.txt
streamlit run app.py     # sin claves arranca en modo demo
python -m pytest         # pruebas
```

Para usarla con claves propias o con Google Sheets, copia `.streamlit/secrets.toml.example` como `.streamlit/secrets.toml` y complétalo.

## Qué aprendí

- Un problema de datos casi siempre empieza en cómo se captura la información. Separar bien los registros desde el formulario resolvió más que cualquier análisis posterior.
- Probar con datos inventados no basta: el primer día real tenía tablas vacías y un error que la demo nunca mostró. Esa situación quedó como prueba automática.
- Diseñar para quien usa la herramienta (un vendedor en la calle, con poca señal) importa tanto como el cálculo.

## Herramientas

Python · Streamlit · pandas · SQLite · Google Sheets API (gspread) · pytest

---

**Edwin Osorio** · Administrador de empresas y especialista en analítica de datos · [LinkedIn](https://www.linkedin.com/in/edwin-osorio-672405288) · [GitHub](https://github.com/edwinosorio-git)
