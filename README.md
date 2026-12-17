# ToolMCP

Suite modular de servidores **Model Context Protocol (MCP)** en Python para ingestar páginas web y archivos de Microsoft Office/CSV, cruzar y comparar resultados de forma determinista, iterar borradores editables y exportar reportes finales en local (`.docx`, `.xlsx`, `.md`).

---

## Por qué ToolMCP está diseñado así

Uno de los errores más comunes al construir herramientas MCP para análisis de datos es devolver el contenido crudo de 10–20 archivos Excel/Word directamente al chat del modelo. Eso **satura la ventana de contexto**, encarece las llamadas y provoca alucinaciones al comparar cifras.

ToolMCP resuelve esto con **3 principios**:

1. **Workspace persistente por ejecución (`runs/<run_id>/`)**: las herramientas de ingesta normalizan y guardan los datos en disco, devolviendo al modelo únicamente esquemas, conteos y muestras pequeñas.
2. **Cruce determinista en Python**: la detección de claves faltantes y discrepancias entre fuentes se ejecuta en código (`compare.py`), no por "ojo" del LLM.
3. **Borrador versionado antes de publicar**: primero se genera un borrador editable por secciones (`v1`, `v2`, ...), se revisa o modifica (vía MCP o editando el `.md` manualmente) y solo al final se exporta el documento final.

```mermaid
flowchart LR
    W["Web (HTML / Tablas / JSON)"] --> ING["Ingesta normalizada"]
    O["Office (.xlsx / .csv / .docx / .pptx)"] --> ING
    ING --> RUN["RunStore (runs/run_id/)"]
    RUN --> CMP["link_and_compare (Cruce por clave o términos)"]
    CMP --> DRF["Borrador editable (v1 -> v2 -> ...)"]
    DRF -->|edit_draft o import_draft_markdown| DRF
    DRF -->|publish_report| PUB["Salida local (.docx / .xlsx / .md)"]
```

---

## Requisitos e inicio rápido

- **Python** `>= 3.11` (probado en Windows y Linux con Python 3.11 y 3.13)
- **Node.js / `npx`** *(opcional, solo si deseas abrir la interfaz visual de MCP Inspector)*

### 1. Instalar en entorno virtual

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

**Linux / macOS:**
```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

### 2. Verificar que todo funciona

**Windows (PowerShell):**
```powershell
.\.venv\Scripts\ruff.exe check src tests
.\.venv\Scripts\pytest.exe -v
```

**Linux / macOS:**
```bash
.venv/bin/ruff check src tests
.venv/bin/pytest -v
```

### 3. Probar visualmente o conectar a tu cliente

- **MCP Inspector:** ejecuta `npx @modelcontextprotocol/inspector .\.venv\Scripts\python.exe -m toolmcp.servers.research_reporter` (en Linux/macOS usa `.venv/bin/python`).
- **Claude, Codex o Antigravity (`AGy`):** sigue la guía paso a paso en [configs/mcp-clients.md](configs/mcp-clients.md).
- **Datos de ejemplo:** sigue el tutorial guiado en [examples/README.md](examples/README.md).

---

## Servidor `research-reporter`: referencia de herramientas

El servidor `toolmcp-research-reporter` (`python -m toolmcp.servers.research_reporter` o el comando `toolmcp-reporter`) se ejecuta sobre transporte **`stdio`** y expone **11 tools**, **1 recurso** y **1 prompt**:

### Gestión de sesiones (`runs/`)
| Tool | Parámetros principales | Qué hace |
| :--- | :--- | :--- |
| `start_run` | `name="report-run"`, `run_id=None` | Crea o reanuda una sesión de trabajo en `runs/<run_id>/`. |
| `list_runs` | — | Lista las sesiones existentes con su estado, conteo de fuentes y versión de borrador. |
| `delete_run` | `run_id`, `include_output=False` | Elimina el workspace temporal de un `run_id` (y opcionalmente su carpeta `output/<run_id>/`). |

### Ingesta y consulta bajo demanda
| Tool | Parámetros principales | Qué hace |
| :--- | :--- | :--- |
| `ingest_web` | `run_id`, `urls[]`, `mode="auto"`, `use_cache=True` | Scrapea URLs (`auto`, `tables` o `text`), extrae texto limpio y `<table>` HTML o JSON tabular, con caché local (TTL 1 h). |
| `ingest_office` | `run_id`, `paths[]` | Extrae tablas y secciones de archivos locales `.xlsx`, `.xlsm`, `.csv`, `.tsv`, `.docx` y `.pptx`. |
| `inspect_source` | `run_id`, `source_id`, `table_name=None`, `offset=0`, `limit=20` | Pagina filas de una tabla (máx. 100 por llamada) o secciones de texto cuando necesites ver detalles puntuales. |

### Cruce y comparación
| Tool | Parámetros principales | Qué hace |
| :--- | :--- | :--- |
| `link_and_compare` | `run_id`, `source_ids=None`, `key_columns=None`, `table_map=None`, `table_selectors=None` | Entrelaza 2+ fuentes o tablas por columnas clave (autodetección de `SKU`, `ID`, `correo`, `nombre`, etc., o términos en texto si no hay tablas). Usa `table_selectors=["xlsx_1::Enero", "xlsx_1::Febrero"]` para comparar hojas dentro de un mismo Excel. |

### Borradores y publicación local
| Tool | Parámetros principales | Qué hace |
| :--- | :--- | :--- |
| `generate_draft` | `run_id`, `title=None`, `executive_note=None` | Genera el borrador versionado (`draft_v1.md` y `.json`) citando cada fuente y resumiendo discrepancias. |
| `edit_draft` | `run_id`, `action`, `section_id`, `heading`, `body`, `after_section_id`, `new_title`, `base_version` | Modifica una sección sin regenerar todo el documento (`replace`, `append`, `prepend`, `add`, `delete`, `rename_title`) y crea una nueva versión (`v+1`). |
| `import_draft_markdown` | `run_id`, `markdown_path=None`, `markdown_text=None` | Re-importa un archivo `.md` editado manualmente por ti (por defecto toma el último `draft_v*.md` del run) como una nueva versión lista para exportar. |
| `publish_report` | `run_id`, `format="docx"`, `output_path=None`, `filename=None`, `draft_version=None`, `include_comparisons=True` | Exporta el borrador aprobado y sus matrices comparativas a `.docx`, `.xlsx` (con hojas `Borrador`, `Fuentes`, `Comparacion_*` y `Discrepancias_*`) o `.md`. |

### Recurso y Prompt incluidos
- **Recurso MCP:** `draft://{run_id}/latest` — devuelve el Markdown del último borrador del run.
- **Prompt MCP:** `research_report_workflow` — guía al agente cliente paso a paso en el flujo completo.

---

## Formatos soportados y detalle de extracción

| Tipo | Extensiones / Content-Type | Qué extrae | Notas |
| :--- | :--- | :--- | :--- |
| **Excel** | `.xlsx`, `.xlsm` | Cada hoja no vacía como tabla independiente | Detecta automáticamente la fila de encabezados saltando filas vacías iniciales y normaliza fechas a ISO (`YYYY-MM-DD`). |
| **CSV / TSV** | `.csv`, `.tsv` | Tabla normalizada | Detecta encoding (`utf-8-sig`, `utf-8`, `cp1252`, `latin-1`) y delimitador (`,`, `;`, `\t`, `\|`). |
| **Word** | `.docx` | Secciones agrupadas por títulos (`Heading`) + todas las tablas | Preserva nivel jerárquico y contenido por sección. |
| **PowerPoint** | `.pptx` | Texto por diapositiva, notas del orador (`[Notes]`) y tablas | — |
| **Web** | `text/html`, `application/json`, `text/plain` | Texto limpio (`<main>`/`<article>`), tablas `<table>` y listas JSON de objetos | Ignora `<script>`, `<style>`, `<svg>`, `<iframe>` y `noscript`. |

> **Fuera de alcance en este MVP:** formatos binarios legacy de Office 97–2003 (`.doc`, `.xls`, `.ppt` — devuelven un mensaje pidiendo guardarlos como `.docx`/`.xlsx`/`.pptx`), PDFs, sitios SPA que dependen 100% de JavaScript en navegador y conectores en la nube de Microsoft 365 (SharePoint/OneDrive vía Graph API).

---

## Dos formas de editar el borrador antes de publicar

1. **Directamente desde el chat (vía MCP):** pídele al agente *"cambia la sección conclusions..."* o *"añade una sección de riesgos..."* y ejecutará `edit_draft`. Cada cambio crea `draft_v2.md`, `draft_v3.md`, etc. sin sobrescribir versiones anteriores.
2. **Editando el archivo a mano:** abre `runs/<run_id>/drafts/draft_v1.md` en VS Code o cualquier editor, haz tus cambios, guárdalo y dile al agente *"importa mis cambios del borrador y publícalo en Word"*. El agente llamará a `import_draft_markdown` (creando `v2`) y luego a `publish_report`.

---

## Seguridad y límites por defecto

- **Sandboxing de archivos locales:** `ingest_office` e `import_draft_markdown` solo leen dentro de las carpetas autorizadas (por defecto: `TOOLMCP_DATA_DIR`, directorio actual, `~/Documents`, `~/Desktop` y `~/Downloads`), con límite de **50 MB** por archivo.
- **Escritura controlada:** `publish_report` escribe en `output/<run_id>/` (o rutas permitidas en `TOOLMCP_OUTPUT_DIRS`).
- **Protección SSRF en web:** `ingest_web` solo acepta `http`/`https`, bloquea IPs privadas/loopback/metadata (`127.0.0.1`, `10.x`, `169.254.169.254`, `localhost`, `.internal`, `.local`), valida cada salto de redirección (máx. 5) y corta descargas por streaming si superan **10 MB**.
- **Transporte `stdio` limpio:** todos los logs del servidor van a `stderr` para no corromper los mensajes JSON-RPC en `stdout`.

### Variables de entorno (ver [.env.example](.env.example))
- `TOOLMCP_DATA_DIR`: carpeta raíz donde se guardan `runs/` y `output/`.
- `TOOLMCP_ALLOWED_DIRS`: carpetas extra permitidas para lectura (separadas por `;` en Windows o `:` en Linux/macOS).
- `TOOLMCP_OUTPUT_DIRS`: carpetas extra permitidas para escritura al publicar.
- `TOOLMCP_ALLOW_LOCAL_URLS`: pon `"1"` únicamente si necesitas scrapear un servicio local (`localhost`/red privada).

---

## Estructura del proyecto y cómo escalar ToolMCP

```text
ToolMCP/
├── .github/workflows/ci.yml            # CI automático: Ruff + pytest (Python 3.11 y 3.13)
├── configs/mcp-clients.md              # Guía de conexión para AGy, Claude, Codex e Inspector
├── examples/                           # Archivos de ejemplo y guía de prueba
├── src/toolmcp/
│   ├── shared/                         # Núcleo compartido entre todos los servidores
│   │   ├── models.py                   # Modelos Pydantic canónicos
│   │   ├── security.py                 # Sandboxing de rutas y validación SSRF
│   │   ├── run_store.py                # Persistencia por run y caché web
│   │   ├── web.py                      # Scraper web por streaming
│   │   ├── office.py                   # Extractores Office y CSV/TSV
│   │   ├── compare.py                  # Motor determinista de cruce y diferencias
│   │   └── export.py                   # Borradores, parser Markdown y exportadores
│   └── servers/
│       ├── _template/                  # Plantilla lista para nuevos servidores MCP
│       └── research_reporter/          # Servidor MCP Web + Office -> Borrador -> Publicación
└── tests/                              # Pruebas unitarias, integración y handshake stdio
```

### Cómo agregar un nuevo servidor MCP

1. Copia [src/toolmcp/servers/_template](src/toolmcp/servers/_template) a `src/toolmcp/servers/<nuevo_servidor>/`.
2. Implementa una función factory `create_server(store: RunStore | None = None)` reutilizando `toolmcp.shared` y manteniendo tus tools pequeñas (5–8 por servidor).
3. Registra el nuevo script en `[project.scripts]` dentro de [pyproject.toml](pyproject.toml) y reinstala con `pip install -e ".[dev]"`.
4. Añade pruebas unitarias y de handshake `stdio` siguiendo el patrón de [tests/test_mcp_server.py](tests/test_mcp_server.py).

---

## Solución de problemas frecuentes

- **`Access denied for path ...` al leer un archivo:** la ruta está fuera de los directorios permitidos. Mueve el archivo a `Documents`/`Desktop`/`Downloads` o al workspace, o agrega la carpeta en `TOOLMCP_ALLOWED_DIRS`.
- **`Blocked internal hostname` o `Blocked private IP` en `ingest_web`:** por seguridad SSRF se bloquean URLs locales (`localhost`, `127.0.0.1`, `192.168.x.x`). Si estás probando contra un servidor local propio, define `TOOLMCP_ALLOW_LOCAL_URLS=1`.
- **`Legacy binary format '.xls' is not supported`:** guarda el archivo como `.xlsx` (o `.docx`/`.pptx`) desde Excel/Word/PowerPoint o LibreOffice antes de ingestarlo.
- **El cliente MCP no arranca el servidor:** verifica que estés apuntando al `python.exe` dentro de `.venv` (no al Python global del sistema) y que `TOOLMCP_DATA_DIR` apunte a una carpeta con permisos de escritura.
