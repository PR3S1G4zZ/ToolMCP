# Ejemplos de prueba (`examples/`)

Esta carpeta incluye 3 archivos listos para probar el flujo completo de `toolmcp-reporter`:

- `sample_web_prices.csv`: catálogo exportado (3 SKUs, precios de referencia).
- `sample_erp.xlsx`: libro Excel con dos hojas (`Enero` y `Febrero`) y diferencias intencionales de precio/stock para probar cruces entre hojas y entre archivos.
- `sample_notes.docx`: documento Word con notas ejecutivas y una tabla de observaciones.

## Prompt sugerido para probar en Claude / Codex / AGy

> Usa las tools de `toolmcp-reporter`:
> 1. Inicia un run con `start_run`.
> 2. Ingesta `examples/sample_web_prices.csv`, `examples/sample_erp.xlsx` y `examples/sample_notes.docx`.
> 3. Compara las fuentes con `link_and_compare` (prueba también comparar `Enero` vs `Febrero` del mismo Excel usando `table_selectors`).
> 4. Genera el borrador con `generate_draft`, ajusta la sección `conclusions` con `edit_draft` y exporta el resultado final a `.xlsx` y `.docx` con `publish_report`.
