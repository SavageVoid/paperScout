.PHONY: demo eval init up down reset logs ps test lint fmt smoke trigger backfill digest silver-dry silver silver-verify backup restore-drill runs success-rate gold chaos

COMPOSE ?= docker compose
# Same compose files and project as the scripts; see compose.env.
include compose.env
export COMPOSE_PROJECT_NAME COMPOSE_FILE
DATE ?= $(shell python3 -c "from datetime import date,timedelta;print(date.today()-timedelta(days=1))")

.env:
	cp .env.example .env
	fernet=$$(openssl rand -base64 32 | tr '+/' '-_'); secret=$$(openssl rand -hex 32); \
	  sed -i.bak "s|^AIRFLOW_FERNET_KEY=.*|AIRFLOW_FERNET_KEY=$$fernet|; s|^AIRFLOW_SECRET_KEY=.*|AIRFLOW_SECRET_KEY=$$secret|" .env && rm -f .env.bak
	echo "Created .env. Edit ARXIV_CONTACT_EMAIL before the first run."

init: .env  ## create .env with generated secrets

up: .env  ## build and start the stack (Airflow UI on http://localhost:8080)
	$(COMPOSE) up -d --build

down:  ## stop the stack, keep data
	$(COMPOSE) down

reset:  ## stop the stack and DELETE all volumes (db, object store, logs)
	$(COMPOSE) down -v

ps:
	$(COMPOSE) ps

logs:
	$(COMPOSE) logs -f --tail=100

trigger:  ## run the bronze DAG once now (ingests the most recent complete day)
	$(COMPOSE) exec -T airflow-scheduler airflow dags trigger arxiv_bronze_ingest

backfill:  ## (re)run bronze for ONE day: make backfill DATE=2026-10-26
	$(COMPOSE) exec -T airflow-scheduler airflow dags backfill arxiv_bronze_ingest -s $(DATE) -e $(DATE) --reset-dagruns -y

demo: .env  ## fresh clone: load the demo corpus (release asset) and start the search API
	bash scripts/demo_load.sh

eval:  ## score the API (demo corpus) against eval/baselines; exit 1 on a significant regression
	bash scripts/eval_gate.sh

backup:  ## pg_dump the corpus to ~/docpulse-backups with a .meta sidecar, keep the last 7
	bash scripts/backup.sh

restore-drill:  ## restore the newest backup into a scratch db and check it against its sidecar
	bash scripts/restore_drill.sh

gold:  ## build and test the dbt gold models (schema "gold" in docpulse_embed)
	$(COMPOSE) --profile gold run --rm dbt build

runs:  ## sync Airflow and embedder run history into pipeline_runs
	bash scripts/runs_sync.sh

success-rate:  ## success rate per job, with its window: make success-rate SINCE=2026-12-06
	bash scripts/success_rate.sh --sync $(if $(SINCE),--since $(SINCE))

digest:  ## fingerprint of one bronze partition: make digest DATE=2026-10-28
	$(COMPOSE) exec -T airflow-scheduler python - $(DATE) < scripts/bronze_digest.py

AIRFLOW_IMAGE ?= docpulse-airflow:local

chaos:  ## 6 injected faults through the real ingest+silver code, offline: PASS/FAIL each
	docker run --rm --network none -e PYTHONPATH=/w/src -v "$(CURDIR)":/w:ro -w /w \
		--entrypoint python $(AIRFLOW_IMAGE) scripts/chaos.py $(SCENARIO)

silver-dry:  ## parse+validate all bronze, print quarantine stats, write nothing
	$(COMPOSE) exec -T airflow-scheduler python -m docpulse.silver.cli --dry-run

silver:  ## build silver from all bronze (also runs as part of the DAG)
	$(COMPOSE) exec -T airflow-scheduler python -m docpulse.silver.cli

silver-verify:  ## re-check silver files against the contract and manifest
	$(COMPOSE) exec -T airflow-scheduler python -m docpulse.silver.cli --verify-only

test:  ## unit tests (pytest if installed, else unittest)
	PYTHONPATH=src:tests python3 -m pytest -q 2>/dev/null || PYTHONPATH=src:tests python3 -m unittest discover -s tests

lint:
	ruff check . && ruff format --check .

fmt:
	ruff check --fix . && ruff format .

smoke:  ## real arXiv call, no Docker: ONE page into ./data/lake (needs network)
	PYTHONPATH=src python3 -m docpulse.ingest.cli --store local --ingest-date $(DATE) --max-pages 1
