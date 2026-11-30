terraform {
  required_providers {
    helm       = { source = "hashicorp/helm" }
    kubernetes = { source = "hashicorp/kubernetes" }
    random     = { source = "hashicorp/random" }
  }
}

# --- Application namespace and database secret -------------------------------
# The password is generated here and lives only in Terraform state and the cluster,
# never in Git. The manifests in k8s/ reference the Secret by name.
resource "kubernetes_namespace" "pulse" {
  metadata {
    name = "pulse"
  }
}

resource "random_password" "db" {
  length  = 24
  special = false
}

resource "kubernetes_secret" "db" {
  metadata {
    name      = "pulse-db"
    namespace = kubernetes_namespace.pulse.metadata[0].name
  }
  data = {
    POSTGRES_PASSWORD = random_password.db.result
  }
}

# The administrator login of the app and the key that signs its login tokens.
resource "random_password" "admin" {
  length  = 20
  special = false
}

resource "random_password" "signing_key" {
  length  = 48
  special = false
}

resource "kubernetes_secret" "admin" {
  metadata {
    name      = "pulse-admin"
    namespace = kubernetes_namespace.pulse.metadata[0].name
  }
  data = {
    ADMIN_PASSWORD = random_password.admin.result
    SECRET_KEY     = random_password.signing_key.result
  }
}

# --- GitOps: ArgoCD ------------------------------------------------------------
resource "helm_release" "argocd" {
  name             = "argocd"
  namespace        = "argocd"
  create_namespace = true
  repository       = "https://argoproj.github.io/argo-helm"
  chart            = "argo-cd"
  wait             = true
  timeout          = 600

  # Trimmed down to save memory on a laptop.
  values = [yamlencode({
    dex            = { enabled = false }
    notifications  = { enabled = false }
    applicationSet = { enabled = false }
    redis          = { resources = { limits = { memory = "128Mi" } } }
    server         = { resources = { limits = { memory = "256Mi" } } }
    controller     = { resources = { limits = { memory = "512Mi" } } }
    repoServer     = { resources = { limits = { memory = "256Mi" } } }
  })]
}

# The Application that makes ArgoCD deploy the app from Git and keep it in sync.
resource "helm_release" "pulse_app" {
  name       = "pulse-app"
  namespace  = "argocd"
  repository = "https://argoproj.github.io/argo-helm"
  chart      = "argocd-apps"
  depends_on = [helm_release.argocd, kubernetes_secret.db, kubernetes_secret.admin]

  values = [yamlencode({
    # Role-based access control for GitOps: the pulse project may only deploy this repository
    # into the pulse namespace, and may only create Namespace-level cluster resources.
    projects = {
      pulse = {
        namespace                = "argocd"
        description              = "Pulse Incident Tracker"
        sourceRepos              = [var.git_repo_url]
        destinations             = [{ server = "https://kubernetes.default.svc", namespace = "pulse" }]
        clusterResourceWhitelist = [{ group = "", kind = "Namespace" }]
      }
    }
    applications = {
      pulse = {
        namespace = "argocd"
        project   = "pulse"
        source = {
          repoURL        = var.git_repo_url
          targetRevision = var.git_revision
          path           = var.app_path
        }
        destination = {
          server    = "https://kubernetes.default.svc"
          namespace = "pulse"
        }
        syncPolicy = {
          automated   = { prune = true, selfHeal = true }
          syncOptions = ["ServerSideApply=true"]
        }
      }
    }
  })]
}

# --- Monitoring: Prometheus + Grafana --------------------------------------------
resource "helm_release" "monitoring" {
  name             = "monitoring"
  namespace        = "monitoring"
  create_namespace = true
  repository       = "https://prometheus-community.github.io/helm-charts"
  chart            = "kube-prometheus-stack"
  wait             = true
  timeout          = 900

  values = [file("${path.module}/../../../monitoring/kube-prometheus-stack-values.yaml")]
}

# Grafana's dashboard sidecar loads any ConfigMap labelled grafana_dashboard=1.
resource "kubernetes_config_map" "pulse_dashboard" {
  metadata {
    name      = "pulse-dashboard"
    namespace = "monitoring"
    labels    = { grafana_dashboard = "1" }
  }
  data = {
    "pulse-dashboard.json" = file("${path.module}/../../../monitoring/pulse-dashboard.json")
  }
  depends_on = [helm_release.monitoring]
}

# --- Logging: Fluentd -> Loki (viewed in Grafana) ---------------------------------
resource "helm_release" "loki" {
  name             = "loki"
  namespace        = "logging"
  create_namespace = true
  repository       = "https://grafana.github.io/helm-charts"
  chart            = "loki-stack"
  wait             = true
  timeout          = 600

  values = [file("${path.module}/../../../logging/loki-values.yaml")]
}

resource "helm_release" "fluentd" {
  name       = "fluentd"
  namespace  = "logging"
  repository = "https://fluent.github.io/helm-charts"
  chart      = "fluentd"
  wait       = true
  timeout    = 600

  values     = [file("${path.module}/../../../logging/fluentd-values.yaml")]
  depends_on = [helm_release.loki]
}
