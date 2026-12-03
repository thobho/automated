# Local environment. Run from this folder. Needs podman (rootless) or docker with compose, and uv.
# Settings come from .env (optional) and the environment; see .env.example.
-include .env
export

COMPOSE ?= $(shell command -v podman >/dev/null 2>&1 && echo "podman compose" || echo "docker compose")
POSTGRES_PORT ?= 54320
MAILPIT_SMTP_PORT ?= 12025
WEB_NATIVE_PORT ?= 18001
ARTYSCI_STATE_DIR ?= $(HOME)/runtime/artysci-dla-szkol
export ARTYSCI_STATE_DIR
# Native web/worker talk to the published ports on 127.0.0.1.
POSTGRES_USER ?= artysci
POSTGRES_PASSWORD ?= artysci
# Local runs never use `artysci` (the pirx dev instance's database): see `make db-local`.
POSTGRES_DB ?= artysci_local
export DATABASE_URL ?= postgres://$(POSTGRES_USER):$(POSTGRES_PASSWORD)@127.0.0.1:$(POSTGRES_PORT)/$(POSTGRES_DB)
export DJANGO_EMAIL_BACKEND ?= django.core.mail.backends.smtp.EmailBackend
export EMAIL_HOST ?= 127.0.0.1
export EMAIL_PORT ?= $(MAILPIT_SMTP_PORT)

.PHONY: up-lite db-local stop-lite up-full down web media worker seed test load-test load-test-dev lint migrate \
	install-units-pirx deploy-pirx rollback-pirx smoke-pirx

up-lite:
	mkdir -p $(ARTYSCI_STATE_DIR)/postgres
	$(COMPOSE) --profile lite up -d
	$(MAKE) db-local

# Create the local database in the running Postgres container (idempotent: only when absent).
db-local:
	@for i in $$(seq 1 30); do $(COMPOSE) --profile lite exec -T db pg_isready -U $(POSTGRES_USER) >/dev/null 2>&1 && break; sleep 1; done
	@$(COMPOSE) --profile lite exec -T db psql -U $(POSTGRES_USER) -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname = '$(POSTGRES_DB)'" | grep -q 1 \
		|| $(COMPOSE) --profile lite exec -T db psql -U $(POSTGRES_USER) -d postgres -c 'CREATE DATABASE "$(POSTGRES_DB)"'

stop-lite:
	$(COMPOSE) --profile lite stop

up-full:
	mkdir -p $(ARTYSCI_STATE_DIR)/postgres $(ARTYSCI_STATE_DIR)/minio
	$(COMPOSE) --profile full up -d --build db
	$(MAKE) db-local
	$(COMPOSE) --profile full up -d --build

down:
	$(COMPOSE) --profile full down

migrate:
	uv run python manage.py migrate --noinput

# runserver has a thread per connection; kept database connections would use up PostgreSQL's 100.
web: migrate
	DATABASE_CONN_MAX_AGE=0 uv run python manage.py runserver 127.0.0.1:$(WEB_NATIVE_PORT)

# Browser tests against `make web` (needs `uv sync --group e2e`); same DATABASE_URL as the server.
e2e:
	DJANGO_SETTINGS_MODULE=config.settings.dev uv run pytest tests/e2e -ra -o addopts=--strict-markers --base-url http://127.0.0.1:$(WEB_NATIVE_PORT) --browser chromium $(E2E_ARGS)

MEDIA_PORT ?= 8101
media:
	uv run python manage.py serve_public_media --host 0.0.0.0 --port $(MEDIA_PORT)

worker:
	uv run python manage.py worker

seed: migrate
	uv run python manage.py seed

test:
	uv run pytest --cov $(PYTEST_ARGS)

# Catalog load test (US-4.7): the pytest version fills a scratch test database with 10 000 rows;
# the command version runs against the dev database filled by `catalog_fake_entries`.
load-test:
	uv run pytest -q --tb=short -p no:cacheprovider --no-cov apps/catalog/tests/test_load_postgres.py -s

load-test-dev: migrate
	uv run python manage.py catalog_fake_entries --count 10000
	uv run python manage.py catalog_load_test

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run python manage.py makemigrations --check --dry-run --settings=config.settings.test

# --- pirx dev instance (systemd user units, see README "Dev instance on pirx") ---------------
# Run these from the dedicated checkout the units point to (it is where install runs).
PIRX_ENV ?= $(HOME)/.config/artysci-dla-szkol/pirx.env
PIRX_UNIT_DIR ?= $(HOME)/.config/systemd/user
DEPLOY_REF ?= main
UV_BIN ?= $(shell command -v uv)
PIRX_SH = set -a; . $(PIRX_ENV); set +a;

# One-time, by the owner: writes the env file (new secret key) and units, enables them at boot.
install-units-pirx:
	@test -n "$(UV_BIN)" || { echo "uv not found in PATH"; exit 1; }
	mkdir -p $(PIRX_UNIT_DIR) $(dir $(PIRX_ENV)) $(ARTYSCI_STATE_DIR)/logs $(ARTYSCI_STATE_DIR)/postgres \
		$(ARTYSCI_STATE_DIR)/media/private $(ARTYSCI_STATE_DIR)/media/public
	@test -f $(PIRX_ENV) || { \
		key=$$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))'); \
		sed "s|^DJANGO_SECRET_KEY=.*|DJANGO_SECRET_KEY=$$key|" deploy/pirx/pirx.env.example > $(PIRX_ENV); \
		chmod 600 $(PIRX_ENV); echo "created $(PIRX_ENV)"; }
	@for f in deploy/pirx/ads-*.service deploy/pirx/ads-*.timer; do \
		sed -e "s|@PROJECT@|$(CURDIR)|g" -e "s|@UV@|$(UV_BIN)|g" $$f > $(PIRX_UNIT_DIR)/$$(basename $$f); \
	done
	systemctl --user daemon-reload
	systemctl --user enable --now ads-lite ads-web ads-worker ads-media ads-logrotate.timer ads-redeploy.timer
	systemctl --user --no-pager status ads-lite ads-web ads-worker ads-media ads-logrotate.timer ads-redeploy.timer || true

# Update the dev instance: pull, sync, migrate, collectstatic, restart, smoke test.
deploy-pirx:
	@test -f $(PIRX_ENV) || { echo "missing $(PIRX_ENV): run make install-units-pirx first"; exit 1; }
	git fetch origin
	git checkout $(DEPLOY_REF)
	git merge --ff-only origin/$(DEPLOY_REF)
	bash deploy/pirx/refresh-units.sh
	$(PIRX_SH) uv sync --frozen --no-dev
	systemctl --user start ads-lite
	$(PIRX_SH) bash deploy/pirx/ensure-db.sh
	$(PIRX_SH) uv run --frozen --no-dev python manage.py migrate --noinput
	$(PIRX_SH) uv run --frozen --no-dev python manage.py rebuild_catalog
	$(PIRX_SH) uv run --frozen --no-dev python manage.py collectstatic --noinput
	$(PIRX_SH) uv run --frozen --no-dev python manage.py seed
	$(PIRX_SH) uv run --frozen --no-dev python manage.py purge_test_data
	systemctl --user restart ads-web ads-worker ads-media
	$(MAKE) smoke-pirx

# Put an already deployed older commit back (used by redeploy.sh after a failed deploy).
# Migrations are not reversed; deploy migrations must stay backward compatible.
rollback-pirx:
	@test -n "$(ROLLBACK_REF)" || { echo "ROLLBACK_REF is required"; exit 1; }
	git checkout --detach $(ROLLBACK_REF)
	$(PIRX_SH) uv sync --frozen --no-dev
	systemctl --user start ads-lite
	$(PIRX_SH) bash deploy/pirx/ensure-db.sh
	$(PIRX_SH) uv run --frozen --no-dev python manage.py collectstatic --noinput
	systemctl --user restart ads-web ads-worker ads-media

smoke-pirx:
	$(PIRX_SH) bash deploy/pirx/smoke.sh
