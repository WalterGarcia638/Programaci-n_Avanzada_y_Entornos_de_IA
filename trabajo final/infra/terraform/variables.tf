variable "docker_host" {
  description = "Daemon de Docker donde se despliega (local por defecto; puede ser ssh://usuario@servidor)."
  type        = string
  default     = "unix:///var/run/docker.sock"
}

variable "project" {
  description = "Prefijo de los recursos (contenedores, red, volúmenes)."
  type        = string
  default     = "railcontrol"
}

variable "bind_address" {
  description = "Interfaz donde se publican los puertos. 127.0.0.1 = solo accesibles desde la máquina."
  type        = string
  default     = "127.0.0.1"
}

variable "ports" {
  description = "Puertos publicados de cada servicio."
  type = object({
    api        = number
    ui         = number
    prometheus = number
    grafana    = number
  })
  default = {
    api        = 8000
    ui         = 8501
    prometheus = 9090
    grafana    = 3000
  }
}

variable "data_mode" {
  description = "Origen de los datos: live (APIs), sample (muestra local) o auto (APIs con respaldo)."
  type        = string
  default     = "auto"

  validation {
    condition     = contains(["live", "sample", "auto"], var.data_mode)
    error_message = "data_mode debe ser live, sample o auto."
  }
}

variable "llm_provider" {
  description = "Proveedor del modelo del agente: ollama (local) o anthropic (Claude)."
  type        = string
  default     = "ollama"

  validation {
    condition     = contains(["ollama", "anthropic"], var.llm_provider)
    error_message = "llm_provider debe ser ollama o anthropic."
  }
}

variable "ollama_base_url" {
  description = "Servidor de Ollama visto desde el contenedor de la API (por defecto, el del ordenador)."
  type        = string
  default     = "http://host.docker.internal:11434"
}

variable "ollama_model" {
  description = "Modelo de Ollama del agente."
  type        = string
  default     = "qwen3:8b"
}

variable "anthropic_api_key" {
  description = "Clave de Anthropic (solo con llm_provider = anthropic). Pásala con TF_VAR_anthropic_api_key."
  type        = string
  default     = ""
  sensitive   = true
}

variable "admin_token" {
  description = "Token para forzar la ingesta (POST /api/ingest). Vacío = sin token (solo uso local)."
  type        = string
  default     = ""
  sensitive   = true
}

variable "grafana_admin_password" {
  description = "Contraseña del usuario admin de Grafana. Obligatoria: pásala con TF_VAR_grafana_admin_password."
  type        = string
  sensitive   = true

  validation {
    condition     = length(var.grafana_admin_password) >= 12
    error_message = "La contraseña de Grafana debe tener al menos 12 caracteres."
  }
}
