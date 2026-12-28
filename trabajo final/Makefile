.PHONY: install ollama test lint api ui up down sample infra-up infra-down

install:
	python3 -m venv .venv && .venv/bin/pip install -e ".[ui,dev]"

# Comprueba Ollama, lo arranca si hace falta y descarga el modelo del agente
ollama:
	sh scripts/setup_ollama.sh

test:
	.venv/bin/pytest -q

lint:
	.venv/bin/ruff check src tests ui && .venv/bin/ruff format --check src tests ui

api:
	.venv/bin/uvicorn railcontrol.api.main:app --reload --port 8000

ui:
	.venv/bin/streamlit run ui/app.py

up:
	docker compose up --build

down:
	docker compose down

# Actualiza la muestra local con datos reales actuales
sample:
	.venv/bin/python scripts/refresh_sample.py

# Infraestructura como código (Terraform u OpenTofu). Requiere TF_VAR_grafana_admin_password.
TF ?= $(shell command -v tofu >/dev/null 2>&1 && echo tofu || echo terraform)

infra-up:
	cd infra/terraform && $(TF) init -input=false && $(TF) apply

infra-down:
	cd infra/terraform && $(TF) destroy
