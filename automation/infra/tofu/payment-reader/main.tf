resource "scaleway_account_project" "reader" {
  name        = var.project_name
  description = "The temporary GPU server that reads receipts and invoices. Nothing else belongs here"
}

# Nobody connects to the server, not even OSE. It calls n8n itself.
resource "scaleway_instance_security_group" "reader" {
  project_id              = scaleway_account_project.reader.id
  name                    = "${var.project_name}-closed"
  description             = "Lets nothing in"
  stateful                = true
  inbound_default_policy  = "drop"
  outbound_default_policy = "accept"
}

# The identity n8n creates and deletes the server as. Its API key is created by
# hand in the Scaleway console, so the secret never lands in this module's state.
resource "scaleway_iam_application" "n8n" {
  name        = "${var.project_name}-n8n"
  description = "Creates and deletes the temporary GPU server from n8n"
}

resource "scaleway_iam_policy" "n8n" {
  name           = "${var.project_name}-servers"
  description    = "Servers and disks in the payment reader project, nothing else"
  application_id = scaleway_iam_application.n8n.id

  rule {
    project_ids          = [scaleway_account_project.reader.id]
    permission_set_names = ["InstancesFullAccess", "BlockStorageFullAccess"]
  }
}
