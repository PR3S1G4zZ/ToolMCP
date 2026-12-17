# ToolMCP

Arquitectura modular de servidores **Model Context Protocol (MCP)** en Python diseñada para escalar múltiples herramientas sin saturar el contexto del modelo ni duplicar lógica base.

## Estructura del proyecto

```text
ToolMCP/
├── .github/workflows/ci.yml            # CI con Ruff + pytest (Python 3.11 y 3.13)
├── configs/
│   └── mcp-clients.md                  # Snippets para Claude, Codex, AGy y MCP Inspector
├── examples/                           # Archivos de ejemplo (CSV, XLSX, DOCX) para probar el flujo
├── src/toolmcp/
│   ├── shared/                         # Núcleo compartido entre servidores MCP
│   │   ├── models.py                   # Esquemas Pydantic canónicos
│   │   ├── security.py                 # Sandboxing de rutas y protección SSRF
│   │   ├── run_store.py                # Workspace persistente por run + caché web
│   │   ├── web.py                      # Scraper HTML/tablas/JSON por streaming + caché local
│   │   ├── office.py                   # Extractores .xlsx, .xlsm, .csv, .tsv, .docx, .pptx
│   │   ├── compare.py                  # Motor determinista de cruce y diferencias
│   │   └── export.py                   # Borrador versionado, re-import Markdown y exportadores
│   └── servers/
│       ├── _template/                  # Plantilla base para agregar nuevos servidores MCP
│       └── research_reporter/          # Primer servidor MCP: Web + Office -> Borrador -> Publicación
│           ├── server.py
│           └── __main__.py
└── tests/                              # Suite de pruebas unitarias y end-to-end
```

## Flujo del servidor `research-reporter`

1. `start_run` / `list_runs` / `delete_run`: crea, lista o limpia sesiones de trabajo persistidas en `runs/<run_id>/`.
2. `ingest_web`: scrapea URLs (HTML, tablas `<table>`, JSON o texto plano) con caché local, streaming acotado y validación SSRF.
3. `ingest_office`: ingesta archivos `.xlsx`, `.xlsm`, `.csv`, `.tsv`, `.docx` y `.pptx` devolviendo solo resúmenes compactos al chat.
4. `inspect_source`: permite paginar filas o secciones concretas bajo demanda.
5. `link_and_compare`: entrelaza múltiples fuentes por columnas clave compartidas (o términos clave en texto), detectando registros faltantes y discrepancias. Permite comparar hojas concretas dentro de un mismo Excel usando `table_selectors` (ej. `["xlsx_1::Enero", "xlsx_1::Febrero"]`).
6. `generate_draft`, `edit_draft` e `import_draft_markdown`: crea un borrador versionado (`draft_v1.md`, `draft_v2.md`...) editable por sección mediante tools o editando el `.md` manualmente y re-importándolo.
7. `publish_report`: exporta el borrador aprobado y matrices comparativas a `.docx`, `.xlsx` o `.md` en la carpeta local `output/<run_id>/` (o ruta autorizada).

También expone:
- **Recurso MCP:** `draft://{run_id}/latest`
- **Prompt MCP:** `research_report_workflow`

## Cómo agregar un nuevo servidor MCP en `ToolMCP`

1. Copia [src/toolmcp/servers/_template](src/toolmcp/servers/_template) a `src/toolmcp/servers/<nuevo_servidor>/`.
2. Reutiliza los helpers de `toolmcp.shared` (`RunStore`, `security`, `web`, `office`, `export`) y mantén tus logs en `stderr`.
3. Registra el script en `[project.scripts]` dentro de [pyproject.toml](pyproject.toml).
4. Añade un test de handshake `stdio` similar a `tests/test_mcp_server.py`.

## Variables de entorno opcionales

Consulta [.env.example](.env.example):
- `TOOLMCP_DATA_DIR`: directorio base donde se guardan `runs/` y `output/` (por defecto el directorio de trabajo actual).
- `TOOLMCP_ALLOWED_DIRS`: rutas locales permitidas para lectura separadas por `;` en Windows (`:` en Linux/macOS).
- `TOOLMCP_OUTPUT_DIRS`: rutas locales permitidas para escritura.
- `TOOLMCP_ALLOW_LOCAL_URLS`: pon `"1"` solo si necesitas scrapear servicios locales (`localhost`/red privada).

## Instalación y verificación

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\ruff.exe check src tests
.\.venv\Scripts\pytest.exe -v
```

Consulta [configs/mcp-clients.md](configs/mcp-clients.md) para conectar este servidor en **Claude**, **Codex**, **Antigravity (AGy)** y **MCP Inspector**, y [examples/README.md](examples/README.md) para probar el flujo con datos de muestra.
