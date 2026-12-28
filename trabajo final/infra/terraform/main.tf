# Infraestructura de RailControl como código: la misma pila que docker-compose.yml
# (API, UI, Prometheus y Grafana), declarada con Terraform / OpenTofu.
#
#   cd infra/terraform
#   export TF_VAR_grafana_admin_password='una-contraseña-larga'
#   tofu init && tofu apply        # o terraform init && terraform apply
#   tofu destroy                   # elimina todo lo creado

locals {
  project_root = abspath("${path.module}/../..")

  # Etiquetas comunes para identificar los recursos gestionados por Terraform.
  labels = {
    "com.railcontrol.project"    = var.project
    "com.railcontrol.managed-by" = "terraform"
  }

  # Las imágenes se reconstruyen cuando cambia el código o las dependencias.
  source_hash = sha1(join("", [
    for f in sort(concat(
      tolist(fileset(local.project_root, "src/**/*.py")),
      tolist(fileset(local.project_root, "ui/*.py")),
      ["pyproject.toml", "docker/Dockerfile.api", "docker/Dockerfile.ui"],
    )) : filesha1("${local.project_root}/${f}")
  ]))
}

# ------------------------------------------------------------------ red y datos --
resource "docker_network" "railcontrol" {
  name = "${var.project}-net"

  dynamic "labels" {
    for_each = local.labels
    content {
      label = labels.key
      value = labels.value
    }
  }
}

resource "docker_volume" "data" {
  for_each = toset(["data", "prometheus", "grafana"])
  name     = "${var.project}-${each.key}"

  dynamic "labels" {
    for_each = local.labels
    content {
      label = labels.key
      value = labels.value
    }
  }
}

# --------------------------------------------------------------------- imágenes --
resource "docker_image" "api" {
  name = "${var.project}-api:local"
  build {
    context    = local.project_root
    dockerfile = "docker/Dockerfile.api"
  }
  triggers = { source = local.source_hash }
}

resource "docker_image" "ui" {
  name = "${var.project}-ui:local"
  build {
    context    = local.project_root
    dockerfile = "docker/Dockerfile.ui"
  }
  triggers = { source = local.source_hash }
}

resource "docker_image" "prometheus" {
  name         = "prom/prometheus:v3.1.0"
  keep_locally = true
}

resource "docker_image" "grafana" {
  name         = "grafana/grafana:11.4.0"
  keep_locally = true
}

# ------------------------------------------------------------------ contenedores --
resource "docker_container" "api" {
  name    = "${var.project}-api"
  image   = docker_image.api.image_id
  restart = "unless-stopped"

  env = compact([
    "RAILCONTROL_DATA_MODE=${var.data_mode}",
    "RAILCONTROL_LLM_PROVIDER=${var.llm_provider}",
    "RAILCONTROL_OLLAMA_BASE_URL=${var.ollama_base_url}",
    "RAILCONTROL_OLLAMA_MODEL=${var.ollama_model}",
    var.admin_token != "" ? "RAILCONTROL_ADMIN_TOKEN=${var.admin_token}" : "",
    var.anthropic_api_key != "" ? "ANTHROPIC_API_KEY=${var.anthropic_api_key}" : "",
  ])

  # host.docker.internal existe en Docker Desktop; en Linux hay que declararlo.
  host {
    host = "host.docker.internal"
    ip   = "host-gateway"
  }

  networks_advanced {
    name    = docker_network.railcontrol.id
    aliases = ["api"] # nombre que usan Prometheus (prometheus.yml) y la UI
  }

  ports {
    internal = 8000
    external = var.ports.api
    ip       = var.bind_address
  }

  volumes {
    volume_name    = docker_volume.data["data"].name
    container_path = "/app/data"
  }

  healthcheck {
    test         = ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"]
    interval     = "30s"
    timeout      = "5s"
    start_period = "30s"
    retries      = 3
  }
  wait         = true # Terraform espera a que la API esté sana antes de seguir
  wait_timeout = 120

  dynamic "labels" {
    for_each = local.labels
    content {
      label = labels.key
      value = labels.value
    }
  }
}

resource "docker_container" "ui" {
  name    = "${var.project}-ui"
  image   = docker_image.ui.image_id
  restart = "unless-stopped"

  env = compact([
    "RAILCONTROL_API_URL=http://api:8000",
    var.admin_token != "" ? "RAILCONTROL_ADMIN_TOKEN=${var.admin_token}" : "",
  ])

  networks_advanced {
    name = docker_network.railcontrol.id
  }

  ports {
    internal = 8501
    external = var.ports.ui
    ip       = var.bind_address
  }

  depends_on = [docker_container.api]

  dynamic "labels" {
    for_each = local.labels
    content {
      label = labels.key
      value = labels.value
    }
  }
}

resource "docker_container" "prometheus" {
  name    = "${var.project}-prometheus"
  image   = docker_image.prometheus.image_id
  restart = "unless-stopped"

  networks_advanced {
    name    = docker_network.railcontrol.id
    aliases = ["prometheus"] # nombre que usa el datasource de Grafana
  }

  ports {
    internal = 9090
    external = var.ports.prometheus
    ip       = var.bind_address
  }

  volumes {
    host_path      = "${local.project_root}/monitoring/prometheus.yml"
    container_path = "/etc/prometheus/prometheus.yml"
    read_only      = true
  }

  volumes {
    volume_name    = docker_volume.data["prometheus"].name
    container_path = "/prometheus"
  }

  depends_on = [docker_container.api]

  dynamic "labels" {
    for_each = local.labels
    content {
      label = labels.key
      value = labels.value
    }
  }
}

resource "docker_container" "grafana" {
  name    = "${var.project}-grafana"
  image   = docker_image.grafana.image_id
  restart = "unless-stopped"

  env = [
    "GF_SECURITY_ADMIN_PASSWORD=${var.grafana_admin_password}",
    "GF_USERS_ALLOW_SIGN_UP=false",
  ]

  networks_advanced {
    name = docker_network.railcontrol.id
  }

  ports {
    internal = 3000
    external = var.ports.grafana
    ip       = var.bind_address
  }

  volumes {
    host_path      = "${local.project_root}/monitoring/grafana/provisioning"
    container_path = "/etc/grafana/provisioning"
    read_only      = true
  }

  volumes {
    volume_name    = docker_volume.data["grafana"].name
    container_path = "/var/lib/grafana"
  }

  depends_on = [docker_container.prometheus]

  dynamic "labels" {
    for_each = local.labels
    content {
      label = labels.key
      value = labels.value
    }
  }
}
