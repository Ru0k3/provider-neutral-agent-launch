# Outputs marked sensitive are operational details: do not paste them into
# public issues, chats, or screenshots.
output "cloud_run_service_name" {
  value       = google_cloud_run_v2_service.agent.name
  description = "Cloud Run service name."
}

output "cloud_run_uri" {
  value       = google_cloud_run_v2_service.agent.uri
  description = "Cloud Run service URI. In private access mode this does not answer direct internet curls; use the LB/IAP/VPC path."
}

output "runtime_service_account" {
  value       = google_service_account.runtime.email
  description = "Runtime service account email."
  sensitive   = true
}

output "provider_secret_id" {
  value       = local.needs_provider_secret ? google_secret_manager_secret.provider_key[0].secret_id : null
  description = "Provider API key secret ID, or null for mock/ollama."
  sensitive   = true
}

output "agent_api_keys_secret_id" {
  value       = google_secret_manager_secret.agent_api_keys.secret_id
  description = "AGENT_API_KEYS secret ID."
  sensitive   = true
}

output "redis_host" {
  value       = var.enable_redis ? google_redis_instance.agent[0].host : null
  description = "Private Memorystore Redis host when enable_redis is true."
  sensitive   = true
}

output "artifact_registry_repository" {
  value       = var.create_artifact_registry ? google_artifact_registry_repository.agent[0].id : null
  description = "Artifact Registry repository ID when create_artifact_registry is true."
}
