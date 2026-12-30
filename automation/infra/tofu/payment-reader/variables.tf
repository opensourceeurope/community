variable "project_name" {
  description = "Scaleway project that holds only the payment check's temporary GPU server. The n8n key is limited to it, and payments 2 alerts on anything else in it."
  type        = string
  default     = "ose-payment-reader"
}

variable "zone" {
  description = "Scaleway zone of the GPU server. payments 2 and payments 3 name the same zone."
  type        = string
  default     = "fr-par-2"
}
