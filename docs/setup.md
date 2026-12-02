# Setup

## Requirements

- Python 3.11 or newer, or Docker.
- ~200 MB of disk for the package, plus the SQLite database (grows with memory
  and cache; prune with `jiro memory forget`).
- No Redis, no Postgres, no message broker, no account.

## Install

```bash
pip install jirosearch
jiro --version
```

From source:

```bash
git clone https://github.com/DevAnimecx/jiro
cd jiro
pip install -e ".[dev]"
```

Optional extras:

| Extra | Adds |
|-------|------|
| `browser` | Playwright, for JS-rendered pages |
| `semantic` | ONNX runtime + tokenizers, for local embeddings |
| `recipes` | lxml, for CSS/XPath recipe extraction |
| `openai`, `anthropic`, `langchain`, `llamaindex` | Provider SDKs |

## First run

```bash
jiro serve
```

The server binds `127.0.0.1:8000` with authentication off, because loopback is
the only place that is safe by default. Verify:

```bash
curl -s http://127.0.0.1:8000/health | jq '.status, .engines'
```

Then either call the API or connect an agent:

```bash
jiro agent "compare sqlite and postgres for a small app"
jiro connect            # detect installed MCP clients
```

## Configuration

Precedence, lowest to highest:

1. Built-in defaults (`jiro/config.py`)
2. `~/.jiro/config.yaml` (or `JIRO_CONFIG=/path/to.yaml`)
3. Environment variables, `JIRO_SECTION__KEY` with `__` as the separator

```bash
jiro config show                 # effective config
jiro config path                 # which file is loaded
jiro config set cache.ttl_seconds 600
```

`config.example.yaml` documents every key. The important ones:

```yaml
db:
  path: ~/.jiro/jiro.db          # memory, cache, trust, threads, watches

cache:
  type: sqlite                   # sqlite | memory
  ttl_seconds: 3600

scraping:
  engines: [google, bing, brave, duckduckgo]
  timeout: 10
  retries: 3

llm:                             # optional; everything works without it
  provider: ollama               # openai | anthropic | gemini | openrouter | ollama
  base_url: http://localhost:11434/v1
  model: llama3.1
```

### Environment overrides

```bash
export JIRO_SERVER__PORT=9000
export JIRO_DB__PATH=/var/lib/jiro/jiro.db
export JIRO_CACHE__TYPE=memory
export JIRO_SCRAPING__ENGINES='["duckduckgo","bing"]'
```

Lists are JSON. Secrets are read from the environment, never written to the
config file.

## Authentication

Off by default on loopback. Before exposing the API:

```bash
export JIRO_AUTH__ENABLED=true
export JIRO_AUTH__JWT_SECRET="$(openssl rand -hex 32)"
export JIRO_ADMIN_KEY="jsk_$(openssl rand -hex 32)"   # first boot only
jiro serve --host 0.0.0.0
```

`JIRO_ADMIN_KEY` seeds one admin key when the database has none. It is ignored
on later boots, so a restart cannot add another admin.

```bash
jiro keys create --name ci --role admin
jiro keys list
curl -H "X-API-Key: jsk_..." http://localhost:8000/search.json?q=hello
```

Scopes, JWT issuance and OAuth 2.1 are covered in [mcp.md](mcp.md) and
`SECURITY.md`.

## Docker

```bash
docker build -t jirosearch:0.6.1 .
docker run -d --name jiro -p 8000:8000 \
  -v jiro-data:/data \
  -e JIRO_SERVER__INSECURE=true \
  jirosearch:0.6.1
```

The image is Alpine, runs as uid 10001 (`jiro`), ships no browser and is gated
below 500 MB. `/data` is the only writable path; mount it or lose memory on
restart. `docker compose up -d` uses the same settings.

## Kubernetes

```bash
helm install jiro ./helm --set persistence.enabled=true
```

The chart runs one replica because SQLite is the supported backend. A
ReadWriteOnce volume and a single replica are not a limitation to work around;
they are the deployment shape.

## Upgrade

```bash
pip install --upgrade jirosearch
jiro serve        # additive migrations run on startup
```

Migrations only add tables and columns. Back up `~/.jiro/jiro.db` before a
major version if you care about memory, trust and threads.

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| `refusing to bind 0.0.0.0 without auth` | Safety guard | Set `JIRO_AUTH__ENABLED=true` and a secret, or `JIRO_SERVER__INSECURE=true` for a trusted network |
| Every engine returns 429 | Datacenter IP | Add a proxy (`scraping.proxy`), or use DuckDuckGo/Bing |
| `sqlite-vec` missing | Optional extension | Falls back to pure-Python cosine; install `jirosearch[semantic]` for speed |
| Slow first query | Engine + page fetch | Normal; run `jiro bench --limit 5` to see the split |
| `database is locked` | Two writers on a network FS | Keep the DB on local disk; SQLite is not a network filesystem database |

## Uninstall

```bash
pip uninstall jirosearch
rm -rf ~/.jiro          # config, database, cache
```
