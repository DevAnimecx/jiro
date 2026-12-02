# jiro-cli — Search API & Web Scraping CLI

> 9 search engines, 12 social platforms, 24 MCP tools, one self-hosted API.

[![npm](https://img.shields.io/npm/v/jiro-cli.svg)](https://www.npmjs.com/package/jiro-cli)
[![License](https://img.shields.io/npm/l/jiro-cli.svg)](https://opensource.org/licenses/MIT)

A Node.js CLI wrapper for [Jiro Search](https://github.com/DevAnimecx/jiro) —
a self-hosted search and scraping API with web scraping, an MCP server,
agentic research and a compliance layer. There is no cloud tier and no account.

## Features

- **9 search engines**: Google, Bing, Brave, DuckDuckGo, YouTube, Amazon, eBay,
  Yandex, Baidu
- **12 social platforms**: Reddit, HN, YouTube, Bluesky, Twitter, Threads,
  Instagram, TikTok, LinkedIn, Facebook, Telegram, Pinterest
- **Shaped context**: `POST /context` fits web text to a token budget
- **MCP server**: 26 tools, configured with one command (`jiro connect`)
- **MIT**: every feature, no paid tier

## Installation

```bash
npm install -g jiro-cli
```

The CLI uses the Python package. If `jirosearch` is missing, the first command
that needs it runs `pip install "jirosearch>=0.6.0"`.

## Quick Start

### Start server

```bash
jiro serve
```

### Configure an MCP client

```bash
jiro connect                 # detect installed clients
jiro connect claude-code     # or name one
```

### Search

```bash
jiro search "python web scraping"
jiro search "AI news" --engine bing --num 20
```

### Scrape

```bash
jiro scrape https://example.com
jiro scrape https://example.com --format markdown
```

### Check status

```bash
jiro status
```

### MCP server (for AI agents)

```bash
jiro mcp
```

## Configuration

### Claude Desktop / Cursor

Add to your MCP config:

```json
{
  "mcpServers": {
    "jiro": {
      "command": "jiro",
      "args": ["mcp"]
    }
  }
}
```

`jiro connect` writes this for you and keeps a backup of the original file.

### Config file

Create `~/.jiro/config.yaml`:

```yaml
server:
  host: 0.0.0.0
  port: 8000

scraping:
  engines:
    - google
    - bing
    - brave

cache:
  type: sqlite
  ttl_seconds: 3600

auth:
  enabled: true
  jwt_secret: ${JIRO_JWT_SECRET}
```

## API Usage

### Start server

```bash
jiro serve --host 0.0.0.0 --port 8000
```

### Search API

```bash
curl -X POST http://localhost:8000/search \
  -H "Content-Type: application/json" \
  -d '{"q": "python web scraping", "engine": "google"}'
```

### Shaped context

```bash
curl -X POST http://localhost:8000/context \
  -H "Content-Type: application/json" \
  -d '{"query": "python web scraping", "token_budget": 2000, "fetch_pages": false}'
```

### Social scraping

```bash
curl -X POST http://localhost:8000/social \
  -H "Content-Type: application/json" \
  -d '{"url": "https://reddit.com/r/programming"}'
```

### Smart search

```bash
curl -X POST http://localhost:8000/v1/smart \
  -H "Content-Type: application/json" \
  -d '{"query": "github.com/fastapi"}'
```

## MCP Tools

26 tools, including:

| Tool | Description |
|------|-------------|
| `search` | Search across 9 engines |
| `get_context` | Search and fit the web to a token budget |
| `scrape` | Extract URL content |
| `ai_search` | Research with citations |
| `search_hybrid` | Hybrid multi-signal search |
| `search_structured` | Extract with JSON schema |
| `social_scrape` | Scrape social URLs |
| `social_search` | Search social platforms |
| `smart_search` | Intent-aware routing |
| `compare_engines` | Compare engine results |
| `search_graph` | Run a query graph with cited evidence |
| `web_query` | SQL-like structured query over live search results |
| `dashboard` | Render engine health, threads, cache and trust as an MCP App |
| `monitor_status` | Server health metrics |
| `research_thread` | Durable research: spawn, steer, pause, resume, collect |

## Pricing

**Free. All of it. MIT.** There is no paid tier and no hosted endpoint.

## Requirements

- **Node.js**: >= 18.0.0
- **Python**: >= 3.11

## Links

- **GitHub**: https://github.com/DevAnimecx/jiro
- **Documentation**: https://github.com/DevAnimecx/jiro/blob/main/docs/README.md
- **PyPI**: https://pypi.org/project/jirosearch/
- **npm SDK**: https://www.npmjs.com/package/jiro-sdk

## License

MIT License - see [LICENSE](https://github.com/DevAnimecx/jiro/blob/main/LICENSE) for details.
