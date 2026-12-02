# Jiro Search — Search API & Web Scraping

> 9 search engines, 12 social platforms, 24 MCP tools, one self-hosted image.

## What is Jiro?

Jiro is a self-hosted search and scraping API. It runs in your network, stores
nothing outside it, and has no account, credit or license server.

- **9 search engines**: Google, Bing, Brave, DuckDuckGo, YouTube, Amazon, eBay,
  Yandex, Baidu
- **12 social platforms**: Reddit, Hacker News, YouTube, Bluesky, Twitter,
  Threads, Instagram, TikTok, LinkedIn, Facebook, Telegram, Pinterest
- **Shaped context**: `POST /context` returns web text sized to a token budget
- **MCP server**: 26 tools for AI agents, plus `jiro connect` for setup
- **Query graph**: plans a research shape and returns cited evidence packets
- **MIT**: every feature, no tiers

## Quick Start

### Docker

```bash
docker run -p 8000:8000 -v jiro-data:/data \
  -e JIRO_DB__PATH=/data/jiro.db \
  ghcr.io/devanimecx/jiro:0.6.0
```

### Docker Compose

```yaml
services:
  jiro:
    image: ghcr.io/devanimecx/jiro:0.6.0
    ports:
      - "8000:8000"
    volumes:
      - jiro-data:/data
    environment:
      - JIRO_DB__PATH=/data/jiro.db
volumes:
  jiro-data:
```

```bash
docker compose up -d
```

### Kubernetes (Helm)

```bash
helm install jiro ./helm
```

The chart is in this repository; there is no hosted chart repository.

## API Usage

### Search

```bash
curl -X POST http://localhost:8000/search \
  -H "Content-Type: application/json" \
  -d '{"q": "python web scraping", "engine": "google"}'
```

### Context for a prompt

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

## Configuration

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
Environment variables use nested names (`JIRO_SECTION__KEY`). Flat names like
`JIRO_DB_PATH` are ignored.

| Variable | Default | Description |
|----------|---------|-------------|
| `JIRO_SERVER__HOST` | `127.0.0.1` | Server host |
| `JIRO_SERVER__PORT` | `8000` | Server port |
| `JIRO_DB__PATH` | `~/.jiro/jiro.db` | SQLite database path |
| `JIRO_CACHE__TYPE` | `sqlite` | Cache type (sqlite/memory/redis) |
| `JIRO_CACHE__TTL_SECONDS` | `3600` | Cache TTL in seconds |
| `JIRO_AUTH__ENABLED` | `false` | Enable authentication |
| `JIRO_AUTH__JWT_SECRET` | | JWT signing secret (required when auth is on) |
| `JIRO_ADMIN_KEY` | | Seeds an admin API key when no admin key exists |

### Config File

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
    - duckduckgo

cache:
  type: sqlite
  ttl_seconds: 3600

auth:
  enabled: true
  jwt_secret: ${JIRO_JWT_SECRET}   # set it, or auth will refuse to start
```

## MCP Integration

Run `jiro connect` on the host to configure a client, or point a client at the
container:

```json
{
  "mcpServers": {
    "jiro": {
      "command": "docker",
      "args": ["exec", "-i", "jiro", "python", "-m", "jiro", "mcp"]
    }
  }
}
```

For Streamable HTTP, expose `/mcp` and use `jiro connect --server http://host:8000`.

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

**Free. All of it. MIT.** There is no paid tier, no credit system and no hosted
endpoint. Run it yourself.

## Links

- **GitHub**: https://github.com/DevAnimecx/jiro
- **Documentation**: https://github.com/DevAnimecx/jiro/blob/main/docs/README.md
- **PyPI**: https://pypi.org/project/jirosearch/
- **npm CLI**: https://www.npmjs.com/package/jiro-cli
- **npm SDK**: https://www.npmjs.com/package/jiro-sdk
- **Container**: https://github.com/DevAnimecx/jiro/pkgs/container/jiro

## License

MIT License - see [LICENSE](../LICENSE) for details.
