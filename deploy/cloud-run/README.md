# Deploy the Dockerized agent to Google Cloud Run

This deploys the repository's Docker image as a Cloud Run service. The
container listens on `$PORT` (8000 in these examples). Model credentials and
tenant key hashes live in Secret Manager, never in the repo. [1] [2]

## Pick an access path first

These are two different deployments. Mixing them is how services end up
either unreachable or wide open.

**Path A — private (recommended for internal agents).** Ingress is
`internal-and-cloud-load-balancing`, unauthenticated calls are off, and
callers need `roles/run.invoker`. The `*.run.app` URL will *not* answer a
direct curl from your laptop. You reach it through an internal load
balancer, IAP, a VPC-connected client, or another Google Cloud service with
an identity token.

**Path B — public with app auth.** Ingress is `all` and unauthenticated
Cloud Run invocation is allowed, so the app itself is the gate:
`REQUIRE_API_KEY=true`, `AGENT_API_KEYS` from Secret Manager, rate limiting
on, `/metrics` not publicly scrapeable, and a provider spend cap. Only pick
this if anonymous internet traffic reaching your auth check is acceptable.

## Prerequisites

```bash
gcloud auth login
gcloud config set project PROJECT_ID
# cloudbuild.googleapis.com is required for `gcloud builds submit`;
# skip it only if you build locally with Docker.
gcloud services enable run.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com cloudbuild.googleapis.com

REGION="us-central1"        # see "Region choice" below
REPOSITORY="agent-images"
gcloud artifacts repositories create "$REPOSITORY" \
  --repository-format=docker --location="$REGION" \
  --description='Provider-neutral agent containers'
gcloud auth configure-docker "${REGION}-docker.pkg.dev"
```

## Runtime service account (least privilege)

Do not use the default Compute Engine service account. Create a dedicated
runtime identity and grant it access to only the secrets it needs:

```bash
gcloud iam service-accounts create provider-neutral-agent \
  --display-name='Provider-neutral agent Cloud Run runtime'
SERVICE_ACCOUNT="provider-neutral-agent@$(gcloud config get-value project).iam.gserviceaccount.com"
# Grant secret access after creating the secrets (below). Add
# roles/logging.logWriter / roles/monitoring.metricWriter only if your
# setup needs them beyond Cloud Run's built-in log/metric collection.
```

## Build and push, pinned by digest

```bash
PROJECT_ID="$(gcloud config get-value project)"
IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPOSITORY}/provider-neutral-agent:$(git rev-parse --short HEAD)"
gcloud builds submit --tag "$IMAGE" .
# Resolve the immutable digest and deploy that, never :latest:
DIGEST_IMAGE="$(gcloud artifacts docker images describe "$IMAGE" \
  --format='value(image_summary.digest)' )"
IMAGE="${IMAGE%:*}@${DIGEST_IMAGE}"
echo "$IMAGE"   # record this in your release notes
```

Cloud Build is optional; a local `docker build` + `docker push` works too.
Either way, record the digest you deployed — rollback depends on it.

## Secrets: create-or-add-version, rotation-aware

`gcloud secrets create` fails on rerun, so use a create-or-add-version flow.
The same pattern applies to the provider key and to `agent-api-keys`
(a JSON map of tenant -> SHA-256 hash of the tenant API key):

```bash
add_secret_version() {  # $1 = secret id, value on stdin
  gcloud secrets describe "$1" >/dev/null 2>&1 || \
    gcloud secrets create "$1" --replication-policy=automatic
  gcloud secrets versions add "$1" --data-file=-
}
printf '%s' "$GEMINI_API_KEY" | add_secret_version gemini-api-key
printf '%s' "$AGENT_API_KEYS" | add_secret_version agent-api-keys

for s in gemini-api-key agent-api-keys; do
  gcloud secrets add-iam-policy-binding "$s" \
    --member="serviceAccount:${SERVICE_ACCOUNT}" \
    --role="roles/secretmanager.secretAccessor"
done
```

Rotation: add a new version, deploy a new revision pointing at that version
number (pin versions in production instead of `latest`, see
`service.yaml`), verify, then disable the old version:
`gcloud secrets versions disable VERSION --secret=SECRET_ID`. Rolling back
is then just shifting traffic to the previous revision.

## Deploy

Path A (private):

```bash
gcloud run deploy provider-neutral-agent \
  --image "$IMAGE" --region "$REGION" --platform managed \
  --port 8000 --service-account "$SERVICE_ACCOUNT" \
  --ingress internal-and-cloud-load-balancing \
  --no-allow-unauthenticated \
  --concurrency 10 --timeout 300 --cpu 1 --memory 1Gi \
  --min-instances 0 --max-instances 10 \
  --set-env-vars PROVIDER=gemini,MODEL=gemini-3.8-flash,REQUIRE_API_KEY=true,RATE_LIMIT_REQUESTS_PER_MINUTE=60 \
  --set-secrets GEMINI_API_KEY=gemini-api-key:1,AGENT_API_KEYS=agent-api-keys:1
```

Path B (public + app auth): same command with `--ingress all` and
`--allow-unauthenticated`. The app-level key check and rate limit are then
load-bearing; test them before sharing the URL, and confirm `/metrics` is
not anonymously readable.

Sizing notes: agent requests are long and mostly wait on the provider, so
start with low concurrency (10) and a timeout that covers your slowest
legitimate call (provider timeout plus tool calls). `--cpu-throttling`
(default) bills CPU mainly during requests; disable it
(`--no-cpu-throttling`) only if you do background work after responding.
`--min-instances 1` removes cold starts at a steady cost. Tune all of these
with the load tests in `loadtest/`, not by guessing.

Grant invoker access to the actual callers (Path A):

```bash
# A person, a service account, or a scheduler/queue identity:
gcloud run services add-iam-policy-binding provider-neutral-agent \
  --region "$REGION" --member="user:you@example.com" --role="roles/run.invoker"
gcloud run services add-iam-policy-binding provider-neutral-agent \
  --region "$REGION" --member="serviceAccount:caller@PROJECT_ID.iam.gserviceaccount.com" \
  --role="roles/run.invoker"
```

`service.yaml` in this folder is the same deployment as a template with
`${...}` placeholders, probes, and pinned secret versions. Render it with
`envsubst`, check no `${` remains, then `gcloud run services replace`.

## Test

Path A: test from inside the VPC / through the load balancer, or with an
identity token from an identity that has `roles/run.invoker`:

```bash
SERVICE_URL="$(gcloud run services describe provider-neutral-agent \
  --region "$REGION" --format='value(status.url)')"
curl -H "Authorization: Bearer $(gcloud auth print-identity-token)" \
  "$SERVICE_URL/health"
```

A plain unauthenticated curl failing on Path A is correct behaviour, not a
bug. On Path B, `/health` answers directly, but `/run` without a valid
`X-API-Key` must be rejected — verify that explicitly.

## Rollback and canary

```bash
gcloud run revisions list --service provider-neutral-agent --region "$REGION"
# Canary: send 10% to the new revision, watch errors/latency, then shift.
gcloud run services update-traffic provider-neutral-agent --region "$REGION" \
  --to-revisions NEW_REVISION=10
gcloud run services update-traffic provider-neutral-agent --region "$REGION" \
  --to-revisions NEW_REVISION=100
# Rollback: send everything back to the previous known-good revision.
gcloud run services update-traffic provider-neutral-agent --region "$REGION" \
  --to-revisions PREVIOUS_REVISION=100
```

Check error rate, p95 latency, and provider errors after each shift before
going further. Digest-pinned images make "previous revision" exact.

## Budgets and alerts (before public exposure)

- Create a billing budget with alert thresholds for the project, and a
  provider-side spend cap/quota where the provider offers one. Cloud Run
  scaling limits (`--max-instances`) are also a spend control.
- Alert on 5xx ratio, p95 latency, and instance count from Cloud Monitoring;
  add a log-based alert for repeated provider/auth failures.
- Watch token usage, not just requests: a cheap-looking endpoint can burn
  quota through long prompts. See `monitoring/README.md`.

## State and long-running work

This service is a stateless request/response demo unless you wire state:

- Conversation history and rate limits across instances need shared state:
  Memorystore Redis/Valkey over VPC (see `infra/terraform/`), with
  `REDIS_URL` injected from Secret Manager. In-memory fallback state breaks
  silently when Cloud Run scales or restarts instances.
- Work that can outlive one HTTP request belongs in a queue: Cloud Tasks or
  Pub/Sub in front of a worker service, Cloud Scheduler for timed jobs,
  with idempotency keys and a dead-letter path. Do not stretch the request
  timeout to cover batch agent jobs.
- Durable records (runs, artifacts, audit) belong in a database/object
  storage, not in Redis alone.

## Region choice

Examples use `us-central1`. Choose by user latency, data-residency needs,
provider endpoint latency, and service availability: for users in India,
compare Mumbai (`asia-south1`) and Singapore (`asia-southeast1`) against
your model provider's region, and check current Cloud Run/Artifact
Registry/Memorystore availability and pricing in that region before
committing. Keep the image registry in the same region as the service.

## Claude, Ollama, OpenAI-compatible

- Claude: `PROVIDER=claude`, a current Claude `MODEL`, secret
  `ANTHROPIC_API_KEY`.
- Ollama: do not stuff a large local model into this small stateless
  service. Run Ollama on a suitable private/GPU host and set
  `PROVIDER=ollama` with `BASE_URL` at the native API base ending in
  `/api` (the app appends `/chat`), reached over VPC/private networking
  with authentication in front — Ollama itself has no auth.
- OpenAI-compatible: `PROVIDER=openai_compatible`, `BASE_URL` ending in
  `/v1` (the app appends `/chat/completions`), secret
  `OPENAI_COMPATIBLE_API_KEY`. `/api` and `/v1` are different contracts;
  do not swap them.

## References

[1]: https://docs.cloud.google.com/run/docs/deploying — Google Cloud, Deploy container images to Cloud Run services
[2]: https://docs.cloud.google.com/run/docs/configuring/services/secrets — Google Cloud, Configure secrets for services
[3]: https://docs.cloud.google.com/sdk/gcloud/reference/run/deploy — Google Cloud SDK, `gcloud run deploy`
