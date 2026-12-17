# Tutorial práctico con archivos de ejemplo (`examples/`)

Esta carpeta contiene 3 archivos listos para probar el flujo completo de `toolmcp-reporter` sin necesidad de preparar datos propios.

## Qué contiene cada archivo

| Archivo | Contenido | Diferencias intencionales para probar el cruce |
| :--- | :--- | :--- |
| [sample_web_prices.csv](sample_web_prices.csv) | Catálogo con columnas `SKU`, `Producto`, `Precio`, `Estado` | Incluye `A101` (`55.00`), `A102` (`30.00`) y `A103` (`42.00` — exclusivo del CSV). |
| `sample_erp.xlsx` | Libro Excel con 2 hojas: **`Enero`** y **`Febrero`** (`SKU`, `Producto`, `Precio`, `Fecha`) | `A102` cuesta `25.0` en `Enero` y `28.0` en `Febrero`; `A104` (`Monitor 27`) solo aparece en el Excel y el Word (`280.0` → `275.0`). |
| `sample_notes.docx` | Documento Word con título, párrafo narrativo y tabla de observaciones | Explica el ajuste de `A102` e indica en tabla que `A104` falta publicar en tienda web. |

---

## Escenario 1: Cruzar CSV + Excel + Word y publicar reporte

Pega este prompt en **Claude**, **Codex** o **Antigravity (`AGy`)**:

> Usando las tools de `toolmcp-reporter`:
> 1. Crea una sesión con `start_run` llamada `"Auditoria Ejemplo"`.
> 2. Ingesta `examples/sample_web_prices.csv`, `examples/sample_erp.xlsx` y `examples/sample_notes.docx` con `ingest_office`.
> 3. Ejecuta `link_and_compare` usando `key_columns=["SKU"]`.
> 4. Genera el borrador con `generate_draft`.
> 5. Usa `edit_draft` para agregar una recomendación en `conclusions` indicando que debe actualizarse el precio de `A102` y dar de alta `A104` en la web.
> 6. Exporta el reporte final en `.xlsx` y `.docx` con `publish_report`.

**Qué deberías observar:**
- El cruce detectará discrepancia de precio en `A102` (`30.00` en CSV vs `28.0` en la hoja `Febrero` del Excel), `A103` faltante en ERP/Word y `A104` faltante en el catálogo CSV.
- Los archivos exportados quedarán en `output/<run_id>/` y las versiones del borrador (`draft_v1.md`, `draft_v2.md`) en `runs/<run_id>/drafts/`.

---

## Escenario 2: Comparar dos hojas dentro del mismo Excel

También puedes comparar **`Enero`** contra **`Febrero`** dentro de `sample_erp.xlsx`:

> Con el `source_id` de `sample_erp.xlsx`, ejecuta `link_and_compare` pasando `table_selectors=["<SOURCE_ID>::Enero", "<SOURCE_ID>::Febrero"]` y `key_columns=["SKU"]`.

**Qué deberías observar:**
- Detectará cambios entre enero y febrero en `Precio` (`A102`: `25.0` → `28.0`; `A104`: `280.0` → `275.0`) y en `Fecha` (`2026-01-15` → `2026-02-15`).
