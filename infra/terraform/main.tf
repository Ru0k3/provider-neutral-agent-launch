terraform {
  # Tested range: cross-variable validation needs >= 1.9. Do not widen this
  # to an untested future major without running validate/plan first.
  required_version = ">= 1.9.0, < 2.0.0"

  required_providers {
    google = {
      source = "hashicorp/google"
      # 8.x is the current major (8.12 was latest in Dec 2026). Upgrading
      # across majors: read the provider upgrade guide, clear deprecations
      # on the old major first, and commit the updated .terraform.lock.hcl.
      version = "~> 8.0"
    }
  }

  # No backend block here on purpose: state location is per-deployment.
  # Use the GCS remote backend in backend.tf.example (copy it to
  # backend.tf and fill in your bucket). Local state can be lost, cannot
  # lock concurrent applies, and may contain sensitive values.
}

provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  labels = {
    app         = var.service_name
    environment = var.environment
    owner       = var.owner
    managed_by  = "terraform"
  }

  # mock and ollama need no provider API key secret. Creating one anyway
  # only adds IAM surface and confusion.
  needs_provider_secret = contains(["gemini", "claude", "openai_compatible"], var.model_provider)
  provider_env_name = {
    gemini            = "GEMINI_API_KEY"
    claude            = "ANTHROPIC_API_KEY"
    openai_compatible = "OPENAI_COMPATIBLE_API_KEY"
  }

  # Access path is an explicit choice, documented in the README:
  #   private -> internal load-balancer ingress; unreachable until you add
  #              an internal LB / IAP / VPC path plus invoker IAM below.
  #   public  -> internet ingress; app API-key auth + rate limiting (always
  #              injected below) are the gate, and /metrics must not be
  #              anonymously scrapeable.
  ingress = var.access_mode == "public" ? "INGRESS_TRAFFIC_ALL" : "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"
}

resource "google_project_service" "run" {
  project            = var.project_id
  service            = "run.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "secretmanager" {
  project            = var.project_id
  service            = "secretmanager.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "artifactregistry" {
  count              = var.create_artifact_registry ? 1 : 0
  project            = var.project_id
  service            = "artifactregistry.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "redis" {
  count              = var.enable_redis ? 1 : 0
  project            = var.project_id
  service            = "redis.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "compute" {
  count              = var.enable_redis ? 1 : 0
  project            = var.project_id
  service            = "compute.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "vpcaccess" {
  count              = var.enable_redis && var.vpc_mode == "connector" ? 1 : 0
  project            = var.project_id
  service            = "vpcaccess.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "servicenetworking" {
  count              = var.enable_redis ? 1 : 0
  project            = var.project_id
  service            = "servicenetworking.googleapis.com"
  disable_on_destroy = false
}

# Optional image registry. Immutable tags stop a pushed tag being silently
# replaced; still deploy by digest. Enable vulnerability scanning
# (Container Analysis) and a cleanup policy for old images in your project
# standards if this repository is long-lived.
resource "google_artifact_registry_repository" "agent" {
  count         = var.create_artifact_registry ? 1 : 0
  project       = var.project_id
  location      = var.region
  repository_id = var.artifact_registry_repository_id
  format        = "DOCKER"
  description   = "Provider-neutral agent containers"
  labels        = local.labels

  docker_config {
    immutable_tags = true
  }

  depends_on = [google_project_service.artifactregistry]
}

# VPC lookups only happen when Redis actually needs them, so a plan without
# Redis cannot fail on a network that was never going to be used.
data "google_compute_network" "selected" {
  count   = var.enable_redis ? 1 : 0
  name    = var.network_name
  project = var.project_id
}

data "google_compute_subnetwork" "selected" {
  count   = var.enable_redis && var.vpc_mode == "direct" ? 1 : 0
  name    = var.subnetwork_name
  region  = var.region
  project = var.project_id
}

resource "google_compute_global_address" "private_service_range" {
  count         = var.enable_redis ? 1 : 0
  name          = "${var.service_name}-private-range"
  purpose       = "VPC_PEERING"
  address_type  = "INTERNAL"
  prefix_length = var.private_service_prefix_length
  network       = data.google_compute_network.selected[0].id
  project       = var.project_id

  depends_on = [google_project_service.compute]
}

resource "google_service_networking_connection" "private_service_access" {
  count                   = var.enable_redis ? 1 : 0
  network                 = data.google_compute_network.selected[0].id
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.private_service_range[0].name]

  depends_on = [google_project_service.servicenetworking]
}

# Legacy path only. Direct VPC egress (below) is Google's recommended
# default for Cloud Run; keep the connector only where Direct VPC egress
# cannot be used, and size it deliberately: machine type and instance
# counts set both throughput and cost.
resource "google_vpc_access_connector" "agent" {
  count         = var.enable_redis && var.vpc_mode == "connector" ? 1 : 0
  name          = "${var.service_name}-vpc"
  region        = var.region
  project       = var.project_id
  network       = data.google_compute_network.selected[0].name
  ip_cidr_range = "10.8.0.0/28"
  machine_type  = var.connector_machine_type
  min_instances = var.connector_min_instances
  max_instances = var.connector_max_instances

  depends_on = [google_project_service.vpcaccess]
}

# Memorystore Redis with AUTH and transit encryption on. The app receives a
# rediss:// URL from Secret Manager (below). Note: with server-authenticated
# TLS the client must trust Memorystore's CA; verify the app's Redis TLS
# configuration before enabling this in production.
#
# Valkey note: Google also offers Memorystore for Valkey (Private Service
# Connect, BSD-licensed upstream). Evaluate it for new deployments; this
# module keeps Redis because the app/URL contract is already Redis-shaped.
# Migration is a data and endpoint change, not a flag flip.
resource "google_redis_instance" "agent" {
  count                   = var.enable_redis ? 1 : 0
  name                    = "${var.service_name}-redis"
  tier                    = var.redis_tier
  memory_size_gb          = var.redis_memory_size_gb
  region                  = var.region
  redis_version           = var.redis_version
  authorized_network      = data.google_compute_network.selected[0].id
  connect_mode            = "PRIVATE_SERVICE_ACCESS"
  project                 = var.project_id
  auth_enabled            = true
  transit_encryption_mode = "SERVER_AUTHENTICATION"
  # No read-replica argument: google_redis_instance in provider 8 does not
  # expose one; STANDARD_HA gives failover, not read scaling.
  labels = local.labels

  persistence_config {
    persistence_mode    = var.redis_persistence_mode
    rdb_snapshot_period = var.redis_persistence_mode == "RDB" ? var.redis_rdb_snapshot_period : null
  }

  dynamic "maintenance_policy" {
    for_each = var.redis_maintenance_day == "" ? [] : [1]
    content {
      weekly_maintenance_window {
        day = var.redis_maintenance_day
        start_time {
          hours = var.redis_maintenance_hour
        }
      }
    }
  }

  depends_on = [google_project_service.redis, google_service_networking_connection.private_service_access]
}

resource "google_service_account" "runtime" {
  account_id   = var.service_account_id
  display_name = "Provider-neutral agent Cloud Run runtime"
  project      = var.project_id
}

# Secret values are added out of band (gcloud secrets versions add), never
# through Terraform variables, so provider keys and tenant key hashes do
# not land in state. See the README two-phase flow.
resource "google_secret_manager_secret" "provider_key" {
  count     = local.needs_provider_secret ? 1 : 0
  project   = var.project_id
  secret_id = var.secret_id
  labels    = local.labels

  replication {
    auto {}
  }

  depends_on = [google_project_service.secretmanager]
}

resource "google_secret_manager_secret" "agent_api_keys" {
  project   = var.project_id
  secret_id = var.agent_api_keys_secret_id
  labels    = local.labels

  replication {
    auto {}
  }

  depends_on = [google_project_service.secretmanager]
}

# The Redis AUTH string is generated by Google, so Terraform necessarily
# handles it to build REDIS_URL. It is stored as a secret version and will
# exist in state: another reason the remote backend needs encryption,
# versioning, and tight IAM. Rotate by resetting AUTH and re-applying.
resource "google_secret_manager_secret" "redis_url" {
  count     = var.enable_redis ? 1 : 0
  project   = var.project_id
  secret_id = "${var.service_name}-redis-url"
  labels    = local.labels

  replication {
    auto {}
  }

  depends_on = [google_project_service.secretmanager]
}

resource "google_secret_manager_secret_version" "redis_url" {
  count       = var.enable_redis ? 1 : 0
  secret      = google_secret_manager_secret.redis_url[0].id
  secret_data = "rediss://default:${google_redis_instance.agent[0].auth_string}@${google_redis_instance.agent[0].host}:6379/0"
}

# Readiness gate: fail during apply, with a clear cause, if the referenced
# secret versions do not exist yet, instead of failing at first request.
data "google_secret_manager_secret_version" "provider_key" {
  count   = local.needs_provider_secret && var.require_existing_secret_versions ? 1 : 0
  secret  = google_secret_manager_secret.provider_key[0].id
  version = var.secret_version
}

data "google_secret_manager_secret_version" "agent_api_keys" {
  count   = var.require_existing_secret_versions ? 1 : 0
  secret  = google_secret_manager_secret.agent_api_keys.id
  version = var.agent_api_keys_secret_version
}

resource "google_secret_manager_secret_iam_member" "provider_key_accessor" {
  count     = local.needs_provider_secret ? 1 : 0
  project   = var.project_id
  secret_id = google_secret_manager_secret.provider_key[0].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_secret_manager_secret_iam_member" "agent_api_keys_accessor" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.agent_api_keys.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_secret_manager_secret_iam_member" "redis_url_accessor" {
  count     = var.enable_redis ? 1 : 0
  project   = var.project_id
  secret_id = google_secret_manager_secret.redis_url[0].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_cloud_run_v2_service" "agent" {
  name                = var.service_name
  location            = var.region
  project             = var.project_id
  ingress             = local.ingress
  deletion_protection = var.deletion_protection
  labels              = local.labels

  template {
    service_account                  = google_service_account.runtime.email
    max_instance_request_concurrency = var.max_instance_request_concurrency
    timeout                          = "${var.cloud_run_timeout_seconds}s"
    labels                           = local.labels

    scaling {
      min_instance_count = var.min_instance_count
      max_instance_count = var.max_instance_count
    }

    # Direct VPC egress is the preferred path. Migration from a connector:
    # set vpc_mode = "direct", provide subnetwork_name, plan carefully
    # (egress path changes), and remove the connector only after the new
    # revision is healthy.
    dynamic "vpc_access" {
      for_each = var.enable_redis ? [1] : []
      content {
        connector = var.vpc_mode == "connector" ? google_vpc_access_connector.agent[0].id : null
        egress    = "PRIVATE_RANGES_ONLY"

        dynamic "network_interfaces" {
          for_each = var.vpc_mode == "direct" ? [1] : []
          content {
            network    = data.google_compute_network.selected[0].id
            subnetwork = data.google_compute_subnetwork.selected[0].id
          }
        }
      }
    }

    containers {
      image = var.container_image

      ports {
        container_port = 8000
      }

      resources {
        limits = {
          cpu    = var.cpu
          memory = var.memory
        }
        cpu_idle = var.cpu_idle
      }

      env {
        name  = "PROVIDER"
        value = var.model_provider
      }

      env {
        name  = "MODEL"
        value = var.model
      }

      dynamic "env" {
        for_each = var.base_url == "" ? [] : [1]
        content {
          name  = "BASE_URL"
          value = var.base_url
        }
      }

      # App auth is always on in this module, in both access modes.
      env {
        name  = "REQUIRE_API_KEY"
        value = "true"
      }

      env {
        name  = "RATE_LIMIT_REQUESTS_PER_MINUTE"
        value = tostring(var.rate_limit_requests_per_minute)
      }

      env {
        name  = "MAX_TOKENS"
        value = tostring(var.max_tokens)
      }

      env {
        name  = "REQUEST_TIMEOUT_SECONDS"
        value = tostring(var.request_timeout_seconds)
      }

      env {
        name = "AGENT_API_KEYS"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.agent_api_keys.secret_id
            version = var.agent_api_keys_secret_version
          }
        }
      }

      dynamic "env" {
        for_each = local.needs_provider_secret ? [1] : []
        content {
          name = local.provider_env_name[var.model_provider]
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.provider_key[0].secret_id
              version = var.secret_version
            }
          }
        }
      }

      dynamic "env" {
        for_each = var.enable_redis ? [1] : []
        content {
          name = "REDIS_URL"
          value_source {
            secret_key_ref {
              secret = google_secret_manager_secret.redis_url[0].secret_id
              # "latest" is safe here: Terraform owns this secret's versions.
              version = "latest"
            }
          }
        }
      }

      startup_probe {
        http_get {
          path = "/health"
          port = 8000
        }
        initial_delay_seconds = 2
        timeout_seconds       = 3
        period_seconds        = 5
        failure_threshold     = 12
      }

      # Liveness is opt-in and conservative. /health must stay responsive
      # during your longest legitimate agent request, or this probe will
      # kill healthy work. Graceful shutdown also depends on the app
      # handling SIGTERM (the image execs uvicorn as PID 1 for this).
      dynamic "liveness_probe" {
        for_each = var.enable_liveness_probe ? [1] : []
        content {
          http_get {
            path = "/health"
            port = 8000
          }
          timeout_seconds   = 3
          period_seconds    = 30
          failure_threshold = 3
        }
      }
    }
  }

  depends_on = [
    google_project_service.run,
    google_secret_manager_secret_iam_member.agent_api_keys_accessor,
  ]
}

# Invoker IAM for the private path (and for authenticated callers in
# public mode). Grant the narrowest identities that actually call the
# service: people, service accounts, scheduler/queue identities.
resource "google_cloud_run_v2_service_iam_member" "invokers" {
  for_each = toset(var.invoker_members)
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.agent.name
  role     = "roles/run.invoker"
  member   = each.value
}

# Logging/monitoring/budget are intentionally not silently created here:
# they are project-level policy. Before production, set up a billing
# budget with alerts, Cloud Monitoring alerts on 5xx ratio / p95 latency /
# instance count, log-based alerts for auth and provider failures, and a
# provider-side spend cap. See the README.
