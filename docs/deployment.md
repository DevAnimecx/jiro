# Deployment

Jiro is one process and one SQLite file. Everything below follows from that.

| Shape | When | Command |
|-------|------|---------|
| Local | Your laptop | `jiro serve` |
| Docker | One box, easy upgrades | `docker compose up -d` |
| Helm | A cluster with a ReadWriteOnce volume | `helm install jiro ./helm` |
| systemd | A VM without Docker | unit file below |

Do not run multiple writers against one SQLite file over a network filesystem.
The Helm chart defaults to one replica for this reason; it is the supported
shape, not a temporary limit.

## Docker

```bash
docker build -t jirosearch:0.6.1 .
docker run -d --name jiro \
  -p 8000:8000 \
  -v jiro-data:/data \
  -e JIRO_AUTH__ENABLED=true \
  -e JIRO_AUTH__JWT_SECRET="$(openssl rand -hex 32)" \
  -e JIRO_ADMIN_KEY="jsk_$(openssl rand -hex 32)" \
  jirosearch:0.6.1
```

- The container runs as uid 10001 (`jiro`). A bind mount must be writable by it:
  `chown -R 10001:10001 ./data`.
- `/data` is the only writable path. `JIRO_DB__PATH=/data/jiro.db` is set in the
  image.
- The image has no browser. If a target needs JS rendering, build a derived
  image with the `browser` extra; the default image will not pay for it.
- The healthcheck calls `/health` with the Python standard library, so it works
  even if `curl` is absent.

`docker compose up -d` starts the API and the optional local dashboard. The
dashboard is for humans; agents should use `/mcp`.

## Helm

```bash
helm install jiro ./helm \
  --set persistence.enabled=true \
  --set persistence.size=10Gi \
  --set config.envFromSecret=jiro-secrets \
  --set config.env.JIRO_AUTH__ENABLED=true \
  --set config.env.JIRO_SERVER__INSECURE=false
```

Put `JIRO_AUTH__JWT_SECRET` and `JIRO_ADMIN_KEY` in the Secret, not in
`values.yaml`. `config.envFromSecret` loads that Secret into the pod. There is
no Redis or Postgres dependency to configure. See `helm/values.yaml` for
probes, resources and the volume claim.

## systemd

```ini
[Unit]
Description=Jiro search API
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=jiro
Group=jiro
WorkingDirectory=/opt/jiro
Environment=JIRO_DB__PATH=/var/lib/jiro/jiro.db
Environment=JIRO_AUTH__ENABLED=true
EnvironmentFile=/etc/jiro/jiro.env
ExecStart=/opt/jiro/.venv/bin/jiro serve --host 127.0.0.1 --port 8000
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=/var/lib/jiro

[Install]
WantedBy=multi-user.target
```

`jiro.env` holds `JIRO_AUTH__JWT_SECRET` and `JIRO_ADMIN_KEY` with mode `0600`.

## Reverse proxy

Terminate TLS in front of Jiro; do not expose uvicorn directly.

Caddy:

```caddyfile
search.example.com {
    reverse_proxy 127.0.0.1:8000
    encode zstd gzip
}
```

nginx:

```nginx
server {
    listen 443 ssl http2;
    server_name search.example.com;

    client_max_body_size 2m;
    proxy_read_timeout 120s;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

Notes:

- `/mcp` is plain HTTP request/response on the stateless path. Disable proxy
  buffering only if you use the legacy SSE transport (`/sse`), which needs
  streaming.
- Long graph or agent requests can exceed 60 s. Set `proxy_read_timeout` to at
  least 120 s, or use the thread/task APIs and poll.
- Rate limit at the proxy if the API is public; Jiro's own limiter is off by
  default.

## Backups

The database is the product state: memory, trust, threads, watches, cache.

```bash
sqlite3 /var/lib/jiro/jiro.db ".backup '/backup/jiro-$(date +%F).db'"
```

`.backup` is safe while the server is running; `cp` is not. Keep the
`jiro_research/` directory too if you want saved reports to survive a restore.

Restore:

```bash
systemctl stop jiro
cp /backup/jiro-2026-12-02.db /var/lib/jiro/jiro.db
chown jiro:jiro /var/lib/jiro/jiro.db
systemctl start jiro
```

## Resource limits

| Load | CPU | RAM | Disk |
|------|-----|-----|------|
| One agent, light use | 1 core | 512 MB | 1 GB |
| A team, heavy research | 2 cores | 2 GB | 20 GB |

Memory grows with concurrent page fetches and the semantic index, not with the
number of engines. Prune with `jiro memory forget` (hard delete, verified) and
`jiro cache-clear`.

## Observability

- `GET /health` - database, cache, engines, canary state.
- `GET /health/engines` - per-engine success rate, cooldown, last error.
- `GET /metrics` - Prometheus counters and latency histograms.
- `GET /audit` - hash-chained audit log (mutations, key use, MCP app actions).
- Logs are JSON on stdout; ship them with your normal collector.

## Hardening checklist

1. `JIRO_AUTH__ENABLED=true` with a >=32-byte secret.
2. TLS terminated by a proxy you control.
3. Bind to `127.0.0.1` unless the proxy is on the same host.
4. No `JIRO_SERVER__INSECURE=true` outside a trusted single-user box.
5. Keep `/data` on local disk, backed up with `.backup`.
6. Set a rate limit at the proxy if the endpoint is reachable from the internet.
7. Read [SECURITY.md](../SECURITY.md) before opening a port.
