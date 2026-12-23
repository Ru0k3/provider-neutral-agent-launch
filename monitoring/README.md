# Monitoring setup

The service exposes Prometheus metrics at `/metrics`: request count, request
latency, errors by provider and error type, and provider-reported
input/output tokens.

**`/metrics` is not public data.** It reveals traffic volume, provider mix,
error patterns, and token spend. Keep it on a private network or behind
authentication in every deployment:

- Compose: Prometheus scrapes over the internal `monitoring` network, and
  both Prometheus (9090) and Grafana (3000) bind to `127.0.0.1` only. Use an
  SSH tunnel or an authenticated reverse proxy for remote access.
- Cloud Run / Render / any public URL: do not leave `/metrics` reachable by
  anonymous internet traffic. Use a private scrape path (managed Prometheus,
  an OpenTelemetry collector sidecar, VPC-internal scraping), app-level
  metrics auth, or disable public metrics exposure. See
  `deploy/cloud-run/README.md`.

## Local setup

Grafana refuses to start without an admin password; there is no usable
default login and anonymous access is off.

```bash
export GF_SECURITY_ADMIN_PASSWORD='a-long-random-password'
docker compose --profile monitoring up --build
```

Prometheus is at `http://127.0.0.1:9090` and Grafana at
`http://127.0.0.1:3000`. The Prometheus datasource and the dashboard are
provisioned from files (`monitoring/grafana/provisioning/` plus
`grafana-dashboard.json`), and both Prometheus and Grafana persist data in
named volumes. Prometheus retention defaults to 15 days / 2 GB; override with
`PROMETHEUS_RETENTION` and `PROMETHEUS_RETENTION_SIZE`.

Scrape targets live in `monitoring/targets.json` (file-based service
discovery), so another deployment can template host/port there without
editing `prometheus.yml`. If the app is configured with a metrics token, the
commented `bearer_token_file` / `basic_auth` options in `prometheus.yml` show
where it goes.

Pinned versions (verified Dec 2026): Prometheus `v3.17.0`, Grafana `13.4.0`.
Prometheus also publishes an LTS line (3.13.x) if you prefer slower upgrades.
Pin by digest in production and re-test dashboard provisioning on upgrade;
Grafana dashboard schema and Prometheus flags both change across majors.

## Alerts

`monitoring/alerts.yml` ships example rules: target down, error ratio above
5%, p95 latency, traffic with no successes, and provider error spikes. They
are starting points — tune thresholds against your baseline and SLO, and
connect Alertmanager or Grafana alerting so someone is actually notified.
The dashboard error-ratio panel uses `clamp_min` so idle periods show 0
instead of NaN; check the request-rate panel to tell "no traffic" apart from
"no errors".

## Cost and SLO panels

The dashboard shows tokens, not money. Add a dated, sourced price table for
the models you run and a recording rule that turns token rate into cost rate
(the dashboard's cost panel shows the shape), then alert on budget burn.
No prices are baked in here because they change and vary by contract.

Once real traffic exists, define availability and latency SLOs and add
burn-rate panels/alerts (1h and 6h windows are a common start). Alerting on
burn rate before you have an SLO just pages people for noise.

## Logs and traces

Metrics say *that* something is wrong; logs and traces say *why*. For
anything beyond a demo:

- Emit structured JSON logs with a request ID, tenant ID (hashed if needed),
  provider, model, endpoint, status, latency, and token counts.
- Add OpenTelemetry tracing around the request, provider call, tool calls,
  and Redis access, and export to your backend (Cloud Trace, Tempo, etc.).
  On Cloud Run, Google Cloud Managed Service for Prometheus plus Cloud
  Logging/Trace is the low-effort path; elsewhere an OTel collector sidecar
  keeps the app vendor-neutral.
- Redact by default: never log API keys, authorization headers, full user
  prompts, or full model outputs unless you have an explicit, reviewed
  reason and retention policy. Include provider/model/revision/region in
  logs and traces so incidents can be tied to a deploy.

## Cardinality rules

Allowed metric labels are small, bounded sets: `endpoint`, `provider`,
`status`, `direction`, `error_type`. Never use tenant ID, user ID,
conversation ID, model prompt, or raw error text as a label — each new value
creates a new time series and can explode Prometheus storage. Put
high-cardinality detail in logs/traces, where it belongs.
