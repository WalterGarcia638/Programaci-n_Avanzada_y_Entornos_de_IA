.PHONY: install test lint api ui up down sample

install:
	python3 -m venv .venv && .venv/bin/pip install -e ".[ui,dev]"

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
