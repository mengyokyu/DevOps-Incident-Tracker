output "cluster_name" {
  description = "Name of the kind cluster."
  value       = module.cluster.cluster_name
}

output "kubeconfig_path" {
  description = "Use with: export KUBECONFIG=<this path>"
  value       = module.cluster.kubeconfig_path
}

output "argocd_port_forward" {
  description = "Command to reach the ArgoCD UI at https://localhost:8443"
  value       = "kubectl -n argocd port-forward svc/argocd-server 8443:443"
}

output "argocd_admin_password_command" {
  description = "Command that prints the initial ArgoCD admin password."
  value       = "kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d"
}

output "grafana_port_forward" {
  description = "Command to reach Grafana at http://localhost:3000 (user: admin)."
  value       = "kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80"
}

output "grafana_admin_password_command" {
  description = "Command that prints the Grafana admin password."
  value       = "kubectl -n monitoring get secret monitoring-grafana -o jsonpath='{.data.admin-password}' | base64 -d"
}

output "app_admin_password_command" {
  description = "Command that prints the password for the Pulse admin login."
  value       = "kubectl -n pulse get secret pulse-admin -o jsonpath='{.data.ADMIN_PASSWORD}' | base64 -d"
}
