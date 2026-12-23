variable "project_id" {
  description = "GCP project hosting the Cloud Run service."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must look like a GCP project ID (lowercase letters, digits, hyphens)."
  }
}

variable "region" {
  description = "GCP region for Cloud Run, Artifact Registry, and Memorystore. Choose by user/provider latency and data residency; for India compare asia-south1 (Mumbai) and asia-southeast1 (Singapore) and verify service availability there."
  type        = string
  default     = "us-central1"

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
    error_message = "region must look like a GCP region name, e.g. us-central1 or asia-south1."
  }
}

variable "service_name" {
  description = "Cloud Run service name."
  type        = string
  default     = "provider-neutral-agent"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{0,48}[a-z0-9]$", var.service_name))
    error_message = "service_name must be lowercase letters, digits, and hyphens, starting with a letter."
  }
}

variable "environment" {
  description = "Environment label applied to resources (dev, staging, prod, ...)."
  type        = string
  default     = "dev"
}

variable "owner" {
  description = "Owner label applied to resources (team or person accountable for cost/cleanup)."
  type        = string
  default     = "unassigned"
}

variable "container_image" {
  description = "Fully qualified container image. Production must pin by digest (name@sha256:...), never :latest."
  type        = string

  validation {
    condition     = !endswith(var.container_image, ":latest")
    error_message = "container_image must not use the :latest tag; pin a version tag or, preferably, a digest."
  }
}

variable "model_provider" {
  description = "Model provider selected by the container. Note the name: it is model_provider, not provider (reserved by Terraform)."
  type        = string
  default     = "gemini"

  validation {
    condition     = contains(["gemini", "claude", "ollama", "openai_compatible", "mock"], var.model_provider)
    error_message = "model_provider must be gemini, claude, ollama, openai_compatible, or mock."
  }
}

variable "model" {
  description = "Provider model identifier. Must match model_provider; the default is a Gemini model, so change it when you change provider."
  type        = string
  default     = "gemini-3.8-flash"
}

variable "base_url" {
  description = "Provider endpoint base. Required for ollama (native API base ending in /api; the app appends /chat) and openai_compatible (base ending in /v1; the app appends /chat/completions). Leave empty for gemini/claude/mock."
  type        = string
  default     = ""

  validation {
    condition     = var.base_url == "" || startswith(var.base_url, "https://") || startswith(var.base_url, "http://localhost") || startswith(var.base_url, "http://127.0.0.1") || startswith(var.base_url, "http://ollama") || startswith(var.base_url, "http://host.docker.internal")
    error_message = "base_url must be https://, or http:// only to loopback or an exact compose service name (the app rejects plain http to private IPs at startup). Bearer keys must not cross the internet in plaintext."
  }

  validation {
    condition     = !contains(["ollama", "openai_compatible"], var.model_provider) || var.base_url != ""
    error_message = "base_url is required when model_provider is ollama or openai_compatible."
  }

  validation {
    condition     = var.model_provider != "ollama" || endswith(trimsuffix(var.base_url, "/"), "/api")
    error_message = "For ollama, base_url must be the native API base ending in /api (the app appends /chat)."
  }

  validation {
    condition     = var.model_provider != "openai_compatible" || endswith(trimsuffix(var.base_url, "/"), "/v1")
    error_message = "For openai_compatible, base_url must end in /v1 (the app appends /chat/completions)."
  }
}

variable "access_mode" {
  description = "private = internal load-balancer ingress only (needs an LB/IAP/VPC path and invoker IAM to be reachable); public = internet ingress, where app API-key auth and rate limiting are the gate. Pick deliberately; see README."
  type        = string
  default     = "private"

  validation {
    condition     = contains(["private", "public"], var.access_mode)
    error_message = "access_mode must be private or public."
  }
}

variable "invoker_members" {
  description = "IAM members granted roles/run.invoker, e.g. [\"user:you@example.com\", \"serviceAccount:caller@project.iam.gserviceaccount.com\"]. Required for private mode callers. Adding allUsers makes invocation public."
  type        = list(string)
  default     = []
}

variable "secret_id" {
  description = "Secret Manager secret ID holding the selected provider API key. Only created for gemini/claude/openai_compatible. The value is added out of band; Terraform never sees it."
  type        = string
  default     = "provider-api-key"

  validation {
    condition     = can(regex("^[A-Za-z0-9_-]{1,255}$", var.secret_id))
    error_message = "secret_id may contain letters, digits, hyphens, and underscores."
  }
}

variable "secret_version" {
  description = "Provider secret version to inject. Pin a version number in production so rotation is a reviewed change; \"latest\" is the demo convenience."
  type        = string
  default     = "latest"
}

variable "agent_api_keys_secret_id" {
  description = "Secret Manager secret ID holding the AGENT_API_KEYS JSON map (tenant -> SHA-256 key hash). Value added out of band."
  type        = string
  default     = "agent-api-keys"
}

variable "agent_api_keys_secret_version" {
  description = "AGENT_API_KEYS secret version to inject. Pin a number in production."
  type        = string
  default     = "latest"
}

variable "require_existing_secret_versions" {
  description = "Readiness gate: read the referenced secret versions during apply so a missing version fails loudly instead of at first request. Requires the two-phase flow in the README (create secrets, add versions, then apply)."
  type        = bool
  default     = true
}

variable "rate_limit_requests_per_minute" {
  description = "Per-tenant request rate limit injected into the app."
  type        = number
  default     = 60

  validation {
    condition     = var.rate_limit_requests_per_minute >= 1 && var.rate_limit_requests_per_minute <= 100000
    error_message = "rate_limit_requests_per_minute must be between 1 and 100000."
  }
}

variable "max_tokens" {
  description = "MAX_TOKENS injected into the app (output cap where the provider supports it)."
  type        = number
  default     = 512

  validation {
    condition     = var.max_tokens >= 1 && var.max_tokens <= 1000000
    error_message = "max_tokens must be between 1 and 1000000."
  }
}

variable "request_timeout_seconds" {
  description = "Per-provider-call timeout injected into the app. Must be shorter than cloud_run_timeout_seconds."
  type        = number
  default     = 60

  validation {
    condition     = var.request_timeout_seconds >= 1 && var.request_timeout_seconds < var.cloud_run_timeout_seconds
    error_message = "request_timeout_seconds must be positive and shorter than cloud_run_timeout_seconds."
  }
}

variable "service_account_id" {
  description = "Account ID for the Cloud Run runtime service account."
  type        = string
  default     = "provider-neutral-agent"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.service_account_id))
    error_message = "service_account_id must be 6-30 chars of lowercase letters, digits, and hyphens."
  }
}

variable "cpu" {
  description = "Cloud Run CPU limit per instance (e.g. \"1\", \"2\")."
  type        = string
  default     = "1"
}

variable "memory" {
  description = "Cloud Run memory limit per instance (e.g. \"512Mi\", \"1Gi\", \"2Gi\")."
  type        = string
  default     = "1Gi"
}

variable "cpu_idle" {
  description = "true = CPU throttled outside requests (cheaper, default). false = CPU always allocated, needed for background work after the response."
  type        = bool
  default     = true
}

variable "max_instance_request_concurrency" {
  description = "Concurrent requests per instance. Agent calls are long; start low and raise only with load-test evidence."
  type        = number
  default     = 10

  validation {
    condition     = var.max_instance_request_concurrency >= 1 && var.max_instance_request_concurrency <= 1000
    error_message = "max_instance_request_concurrency must be between 1 and 1000."
  }
}

variable "cloud_run_timeout_seconds" {
  description = "Cloud Run request timeout. Must cover the slowest legitimate agent call."
  type        = number
  default     = 300

  validation {
    condition     = var.cloud_run_timeout_seconds >= 10 && var.cloud_run_timeout_seconds <= 3600
    error_message = "cloud_run_timeout_seconds must be between 10 and 3600."
  }
}

variable "min_instance_count" {
  description = "Minimum Cloud Run instances. 0 scales to zero (cold starts); 1+ removes cold starts at steady cost."
  type        = number
  default     = 0

  validation {
    condition     = var.min_instance_count >= 0 && var.min_instance_count <= var.max_instance_count
    error_message = "min_instance_count must be >= 0 and <= max_instance_count."
  }
}

variable "max_instance_count" {
  description = "Maximum Cloud Run instances. Also a spend control."
  type        = number
  default     = 10

  validation {
    condition     = var.max_instance_count >= 1 && var.max_instance_count <= 1000
    error_message = "max_instance_count must be between 1 and 1000."
  }
}

variable "enable_liveness_probe" {
  description = "Enable a conservative liveness probe on /health. Off by default: a liveness probe that fires during a long legitimate agent request kills good work. Enable only after checking /health stays responsive under your longest calls."
  type        = bool
  default     = false
}

variable "deletion_protection" {
  description = "Cloud Run deletion protection. Keep true outside throwaway dev projects; set false explicitly before terraform destroy."
  type        = bool
  default     = true
}

variable "create_artifact_registry" {
  description = "Provision an Artifact Registry Docker repository for the agent image (immutable tags). Leave false if the repository is managed elsewhere."
  type        = bool
  default     = false
}

variable "artifact_registry_repository_id" {
  description = "Artifact Registry repository ID when create_artifact_registry is true."
  type        = string
  default     = "agent-images"
}

variable "enable_redis" {
  description = "Provision Memorystore Redis and attach Cloud Run to the VPC for shared conversation/rate-limit state."
  type        = bool
  default     = false
}

variable "network_name" {
  description = "Existing VPC network name. Only read when enable_redis is true."
  type        = string
  default     = "default"
}

variable "subnetwork_name" {
  description = "Existing subnetwork name for Direct VPC egress. Required when enable_redis is true and vpc_mode is direct."
  type        = string
  default     = ""

  validation {
    condition     = !(var.enable_redis && var.vpc_mode == "direct") || var.subnetwork_name != ""
    error_message = "subnetwork_name is required for Direct VPC egress (vpc_mode = \"direct\") when enable_redis is true."
  }
}

variable "vpc_mode" {
  description = "direct = Direct VPC egress (Google's recommended default for Cloud Run). connector = legacy Serverless VPC Access connector, only where Direct VPC egress cannot be used."
  type        = string
  default     = "direct"

  validation {
    condition     = contains(["direct", "connector"], var.vpc_mode)
    error_message = "vpc_mode must be direct or connector."
  }
}

variable "connector_machine_type" {
  description = "Serverless VPC Access connector machine type (connector mode only). Throughput and cost scale with this and the instance counts."
  type        = string
  default     = "e2-micro"
}

variable "connector_min_instances" {
  description = "Serverless VPC Access connector minimum instances (connector mode only)."
  type        = number
  default     = 2
}

variable "connector_max_instances" {
  description = "Serverless VPC Access connector maximum instances (connector mode only)."
  type        = number
  default     = 3

  validation {
    condition     = var.connector_max_instances >= var.connector_min_instances
    error_message = "connector_max_instances must be >= connector_min_instances."
  }
}

variable "private_service_prefix_length" {
  description = "Prefix length of the private service access range for Memorystore. Keep it as small as Google supports for your tier/HA setup and check it against your VPC address plan; the old /16 wasted a large block."
  type        = number
  default     = 24

  validation {
    condition     = var.private_service_prefix_length >= 16 && var.private_service_prefix_length <= 29
    error_message = "private_service_prefix_length must be between 16 and 29; verify the minimum Google supports for your Memorystore setup."
  }
}

variable "redis_tier" {
  description = "Memorystore Redis tier. BASIC is suitable for development; STANDARD_HA is recommended for production."
  type        = string
  default     = "BASIC"

  validation {
    condition     = contains(["BASIC", "STANDARD_HA"], var.redis_tier)
    error_message = "redis_tier must be BASIC or STANDARD_HA."
  }
}

variable "redis_memory_size_gb" {
  description = "Memorystore Redis memory size in GiB."
  type        = number
  default     = 1

  validation {
    condition     = var.redis_memory_size_gb >= 1 && var.redis_memory_size_gb <= 300
    error_message = "redis_memory_size_gb must be between 1 and 300."
  }
}

variable "redis_version" {
  description = "Memorystore Redis version. Managed versions lag upstream Redis; verify what your region offers before changing."
  type        = string
  default     = "REDIS_7_2"
}

variable "redis_persistence_mode" {
  description = "Memorystore RDB persistence: DISABLED or RDB. Decide what Redis is first: cache/session store can lose data; source of truth needs persistence, backups, and a tested restore."
  type        = string
  default     = "DISABLED"

  validation {
    condition     = contains(["DISABLED", "RDB"], var.redis_persistence_mode)
    error_message = "redis_persistence_mode must be DISABLED or RDB."
  }
}

variable "redis_rdb_snapshot_period" {
  description = "RDB snapshot period when redis_persistence_mode is RDB (e.g. ONE_HOUR, SIX_HOURS, TWELVE_HOURS, TWENTY_FOUR_HOURS). Verify supported values for your tier."
  type        = string
  default     = "TWELVE_HOURS"
}

variable "redis_maintenance_day" {
  description = "Weekly maintenance window day for Memorystore (e.g. MONDAY). Empty leaves the Google default."
  type        = string
  default     = ""
}

variable "redis_maintenance_hour" {
  description = "Weekly maintenance window start hour (UTC, 0-23) when redis_maintenance_day is set."
  type        = number
  default     = 3

  validation {
    condition     = var.redis_maintenance_hour >= 0 && var.redis_maintenance_hour <= 23
    error_message = "redis_maintenance_hour must be between 0 and 23."
  }
}
