output "urls" {
  description = "Direcciones de los servicios desplegados."
  value = {
    ui         = "http://localhost:${var.ports.ui}"
    api_docs   = "http://localhost:${var.ports.api}/docs"
    prometheus = "http://localhost:${var.ports.prometheus}"
    grafana    = "http://localhost:${var.ports.grafana}"
  }
}
