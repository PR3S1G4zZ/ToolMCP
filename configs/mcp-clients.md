# Conexión del servidor MCP `toolmcp-reporter`

Sustituye `<TOOLMCP_DIR>` por la ruta absoluta donde clonaste el repositorio:
- **Windows:** `D:\ToolMCP` (en JSON escapa las barras: `D:\\ToolMCP`) y usa `<TOOLMCP_DIR>\.venv\Scripts\python.exe`
- **Linux / macOS:** `/ruta/a/ToolMCP` y usa `<TOOLMCP_DIR>/.venv/bin/python`

---

## 1. MCP Inspector (pruebas interactivas)

### Windows
```powershell
npx @modelcontextprotocol/inspector <TOOLMCP_DIR>\.venv\Scripts\python.exe -m toolmcp.servers.research_reporter
```

### Linux / macOS
```bash
npx @modelcontextprotocol/inspector <TOOLMCP_DIR>/.venv/bin/python -m toolmcp.servers.research_reporter
```

---

## 2. Antigravity (`AGy`)

Edita `~/.gemini/config/mcp_config.json` (en Windows: `%USERPROFILE%\.gemini\config\mcp_config.json`):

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
*(En Windows usa `"<TOOLMCP_DIR>\\.venv\\Scripts\\python.exe"`.)*

---

## 3. Claude Code & Claude Desktop

### Claude Code (CLI)

```powershell
claude mcp add toolmcp-reporter -s user -e TOOLMCP_DATA_DIR=<TOOLMCP_DIR> -- <TOOLMCP_DIR>\.venv\Scripts\python.exe -m toolmcp.servers.research_reporter
```

### Claude Desktop

En `%APPDATA%\Claude\claude_desktop_config.json` (Windows) o `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS), añade bajo `"mcpServers"`:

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

## 4. OpenAI Codex CLI

```powershell
codex mcp add toolmcp-reporter --env TOOLMCP_DATA_DIR=<TOOLMCP_DIR> -- <TOOLMCP_DIR>\.venv\Scripts\python.exe -m toolmcp.servers.research_reporter
```

Para verificar que quedó registrado:

```powershell
codex mcp list
```
