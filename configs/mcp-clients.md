# Conectar `toolmcp-reporter` a clientes MCP

El servidor corre sobre transporte **`stdio`** usando el intérprete Python del entorno virtual del proyecto.

## Resumen rápido

| Cliente | Método recomendado | Archivo / Comando |
| :--- | :--- | :--- |
| **MCP Inspector** | CLI `npx` | `npx @modelcontextprotocol/inspector <PYTHON_VENV> -m toolmcp.servers.research_reporter` |
| **Antigravity (`AGy`)** | JSON global | `~/.gemini/config/mcp_config.json` |
| **Claude Code** | CLI `claude mcp add` | `claude mcp add toolmcp-reporter ...` |
| **Claude Desktop** | JSON global | `%APPDATA%\Claude\claude_desktop_config.json` |
| **OpenAI Codex CLI** | CLI `codex mcp add` | `codex mcp add toolmcp-reporter ...` |

En los ejemplos de abajo:
- Sustituye `<TOOLMCP_DIR>` por la carpeta donde clonaste el repositorio (por ejemplo `D:\ToolMCP` en Windows o `/home/usuario/ToolMCP` en Linux/macOS).
- En **Windows**, el intérprete es `<TOOLMCP_DIR>\.venv\Scripts\python.exe` (en archivos JSON escribe las barras dobles: `D:\\ToolMCP\\.venv\\Scripts\\python.exe`).
- En **Linux / macOS**, el intérprete es `<TOOLMCP_DIR>/.venv/bin/python`.

---

## 1. MCP Inspector (probar herramientas manualmente)

Ideal para inspeccionar esquemas, lanzar `start_run` y ver exactamente qué devuelve cada tool sin gastar tokens de un LLM.

### Windows (PowerShell)
```powershell
npx @modelcontextprotocol/inspector D:\ToolMCP\.venv\Scripts\python.exe -m toolmcp.servers.research_reporter
```

### Linux / macOS
```bash
npx @modelcontextprotocol/inspector <TOOLMCP_DIR>/.venv/bin/python -m toolmcp.servers.research_reporter
```

> Si en MCP Inspector quieres controlar dónde se crean `runs/` y `output/`, define `TOOLMCP_DATA_DIR` en la pestaña **Environment** o antes de lanzar `npx`.

---

## 2. Antigravity (`AGy`)

Edita el archivo global de configuración MCP:
- **Windows:** `%USERPROFILE%\.gemini\config\mcp_config.json`
- **Linux / macOS:** `~/.gemini/config/mcp_config.json`

### Ejemplo para Windows (`D:\ToolMCP`)
```json
{
  "mcpServers": {
    "toolmcp-reporter": {
      "command": "D:\\ToolMCP\\.venv\\Scripts\\python.exe",
      "args": ["-m", "toolmcp.servers.research_reporter"],
      "env": {
        "TOOLMCP_DATA_DIR": "D:\\ToolMCP"
      }
    }
  }
}
```

### Ejemplo para Linux / macOS
```json
{
  "mcpServers": {
    "toolmcp-reporter": {
      "command": "<TOOLMCP_DIR>/.venv/bin/python",
      "args": ["-m", "toolmcp.servers.research_reporter"],
      "env": {
        "TOOLMCP_DATA_DIR": "<TOOLMCP_DIR>"
      }
    }
  }
}
```

---

## 3. Claude Code & Claude Desktop

### Claude Code (CLI)

**Windows:**
```powershell
claude mcp add toolmcp-reporter -s user -e TOOLMCP_DATA_DIR=D:\ToolMCP -- D:\ToolMCP\.venv\Scripts\python.exe -m toolmcp.servers.research_reporter
```

**Linux / macOS:**
```bash
claude mcp add toolmcp-reporter -s user -e TOOLMCP_DATA_DIR=<TOOLMCP_DIR> -- <TOOLMCP_DIR>/.venv/bin/python -m toolmcp.servers.research_reporter
```

Para comprobar que conectó correctamente:
```powershell
claude mcp list
```

### Claude Desktop

Edita el archivo de configuración:
- **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`
- **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`

Añade dentro de `"mcpServers"`:
```json
{
  "mcpServers": {
    "toolmcp-reporter": {
      "command": "D:\\ToolMCP\\.venv\\Scripts\\python.exe",
      "args": ["-m", "toolmcp.servers.research_reporter"],
      "env": {
        "TOOLMCP_DATA_DIR": "D:\\ToolMCP"
      }
    }
  }
}
```
*(En macOS cambia `command` a `"<TOOLMCP_DIR>/.venv/bin/python"` y `TOOLMCP_DATA_DIR` a `"<TOOLMCP_DIR>"`. Luego reinicia Claude Desktop.)*

---

## 4. OpenAI Codex CLI

**Windows:**
```powershell
codex mcp add toolmcp-reporter --env TOOLMCP_DATA_DIR=D:\ToolMCP -- D:\ToolMCP\.venv\Scripts\python.exe -m toolmcp.servers.research_reporter
```

**Linux / macOS:**
```bash
codex mcp add toolmcp-reporter --env TOOLMCP_DATA_DIR=<TOOLMCP_DIR> -- <TOOLMCP_DIR>/.venv/bin/python -m toolmcp.servers.research_reporter
```

Para verificar que quedó registrado:
```powershell
codex mcp list
```

---

## Variables de entorno adicionales (opcional)

Si quieres leer archivos fuera de `TOOLMCP_DATA_DIR` o `Documents`/`Desktop`/`Downloads` (por ejemplo una unidad de red o carpeta `C:\Reportes`), agrega `TOOLMCP_ALLOWED_DIRS` y/o `TOOLMCP_OUTPUT_DIRS` al bloque `env`:

```json
"env": {
  "TOOLMCP_DATA_DIR": "D:\\ToolMCP",
  "TOOLMCP_ALLOWED_DIRS": "D:\\ToolMCP;C:\\Reportes",
  "TOOLMCP_OUTPUT_DIRS": "D:\\ToolMCP\\output;C:\\Reportes\\Salidas"
}
```
*(En Linux/macOS separa múltiples rutas con `:` en lugar de `;`.)*
