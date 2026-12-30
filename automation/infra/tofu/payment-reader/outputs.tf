output "project_id" {
  description = "SCALEWAY_GPU_PROJECT_ID in .env on the box, and the project to choose when creating the key"
  value       = scaleway_account_project.reader.id
}

output "security_group_id" {
  description = "SCALEWAY_GPU_SECURITY_GROUP_ID in .env on the box"
  value       = split("/", scaleway_instance_security_group.reader.id)[1]
}

output "application" {
  description = "Create the API key for this IAM application in the Scaleway console"
  value       = scaleway_iam_application.n8n.name
}
