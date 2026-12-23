# Terraform for Cloud Run, Secret Manager, and optional Memorystore

This module provisions the GCP resources for the containerized
provider-neutral agent: required APIs, a dedicated runtime service account,
Secret Manager secrets with least-privilege access, a Cloud Run v2 service
with app auth always on, optional Artifact Registry, and optional
Memorystore Redis over VPC.

Versions: Terraform `>= 1.9, < 2.0`, `hashicorp/google ~> 8.0` (8.12 was the
latest 8.x in Dec 2026). When upgrading the provider across majors, read the
upgrade guide, clear deprecations on the old major first, and commit the
updated `.terraform.lock.hcl`.

## State: use the remote backend

Do not run this with local state beyond a throwaway experiment. Copy
`backend.tf.example` to `backend.tf`, point it at a versioned,
IAM-restricted GCS bucket, and `terraform init`. State can contain sensitive
values (the generated Redis AUTH string, for one), cannot lock concurrent
applies when local, and is painful to lose.

## Secrets: values never go through Terraform

There is no `secret_value` variable, on purpose. Terraform creates the
secret containers; you add versions out of band, so provider keys and tenant
key hashes never land in state or tfvars.

Two-phase first apply:

```bash
cp terraform.tfvars.example terraform.tfvars   # edit placeholders
terraform init
# Phase 1: create just the secrets (and APIs/service account).
terraform apply -var-file=terraform.tfvars \
  -target=google_secret_manager_secret.provider_key \
  -target=google_secret_manager_secret.agent_api_keys
# Add the values. AGENT_API_KEYS is a JSON map tenant -> SHA-256 key hash.
printf '%s' "$GEMINI_API_KEY" | gcloud secrets versions add provider-api-key --data-file=-
printf '%s' "$AGENT_API_KEYS" | gcloud secrets versions add agent-api-keys --data-file=-
# Phase 2: full apply. The readiness gate reads the referenced versions and
# fails loudly here if a version is missing, instead of at first request.
terraform plan -var-file=terraform.tfvars
terraform apply -var-file=terraform.tfvars
```

For `model_provider = "mock"` or `"ollama"` no provider secret is created at
all. Rotation: add a new secret version, bump `secret_version` /
`agent_api_keys_secret_version` (pin numbers in production, not `latest`),
apply, verify, then disable the old version.

## Access mode: private or public, chosen on purpose

- `access_mode = "private"` (default): internal load-balancer ingress. The
  service is unreachable until you put an internal load balancer, IAP, or a
  VPC path in front and grant `roles/run.invoker` via `invoker_members`.
  A direct curl to the `run.app` URL failing is correct.
- `access_mode = "public"`: internet ingress. App auth is still always on
  (`REQUIRE_API_KEY=true`, `AGENT_API_KEYS` from Secret Manager, rate
  limit), and you must additionally ensure `/metrics` is not anonymously
  scrapeable and a provider spend cap exists. Verify `/run` rejects missing
  and wrong keys before sharing the URL.

## Provider and BASE_URL

The input is `model_provider` because `provider` is reserved by Terraform:

```hcl
model_provider = "openai_compatible"
base_url       = "https://your-endpoint.example/v1"  # app appends /chat/completions
```

```hcl
model_provider = "ollama"
base_url       = "http://10.0.0.5:11434/api"  # native API; app appends /chat
```

`/api` and `/v1` are different contracts and validation enforces the right
suffix per provider. Plaintext `http://` is only accepted to private
RFC1918 addresses, so bearer keys do not cross the internet unencrypted.
Ollama has no auth of its own: keep it on a private host/network. For
Gemini/Claude, leave `base_url` empty.

## Sizing

`cpu`, `memory`, `cpu_idle`, `max_instance_request_concurrency`,
`cloud_run_timeout_seconds`, and min/max instances are variables with
validation. Agent calls are long and provider-bound: start with low
concurrency, a timeout covering your slowest legitimate call, and
`max_instance_count` as a spend control. Tune with `loadtest/` evidence.
The startup probe is always on; the liveness probe is opt-in
(`enable_liveness_probe`) because a probe that fires during a long
legitimate request kills good work.

## Redis / Valkey

`enable_redis = true` provisions Memorystore Redis with AUTH and
server-authenticated transit encryption, injects `REDIS_URL` (`rediss://`)
from Secret Manager, and attaches Cloud Run to the VPC. Direct VPC egress
is the default (`vpc_mode = "direct"`, needs `subnetwork_name`); the
Serverless VPC Access connector remains as a legacy option with explicit
machine type/instance sizing. Migrating connector -> direct changes the
egress path: plan it, deploy, verify health, then remove the connector.

Decide what Redis is before production: cache/session store can lose data
(`redis_persistence_mode = "DISABLED"` is then honest); anything closer to a
source of truth needs `STANDARD_HA`, RDB persistence, a maintenance window,
backups/exports, and a tested restore. The private service range defaults
to a `/24`; keep it as small as Google supports for your setup and check it
against your VPC address plan.

Two cautions:

- With server-authenticated TLS, the Redis client must trust Memorystore's
  CA. Verify the app's Redis TLS configuration before relying on this.
- Google also offers Memorystore for Valkey (Private Service Connect,
  BSD-licensed upstream). Evaluate it for new deployments; moving from this
  module's Redis to Valkey is a data/endpoint migration, not a flag flip.

## Artifact Registry

`create_artifact_registry = true` provisions a Docker repository with
immutable tags. Still deploy by digest (`container_image` rejects
`:latest`). Enable vulnerability scanning and an image cleanup policy per
your project standards.

## Logging, monitoring, budgets

This module does not silently create project-level policy. Before
production: a billing budget with alerts, Cloud Monitoring alerts on 5xx
ratio / p95 latency / instance count, log-based alerts for auth and
provider failures, token-spend visibility (see `monitoring/README.md`), and
a provider-side spend cap where available.

## Destroy

`deletion_protection` defaults to true. To destroy, set it to `false`,
apply that change, back up anything in Redis/secrets you still need, then
`terraform destroy`. Destroying Secret Manager secrets and Memorystore is
destructive; if secrets must outlive the service, manage them in separate
state.
