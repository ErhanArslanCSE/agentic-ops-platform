# Makefile — thin wrappers over docker compose + the dev gates.
# `make up` is the single command; everything else is convenience.

.DEFAULT_GOAL := help
COMPOSE := docker compose

.PHONY: help up down reset logs ps seed verify test seam lock token inspect-token audit-immutable

help: ## List targets
	@grep -hE '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | sort | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

up: ## Build + start the full stack (detached); waits for healthchecks
	$(COMPOSE) up -d --build --wait

down: ## Stop and remove containers (keeps the pgdata volume)
	$(COMPOSE) down

reset: ## Full reset: drop the DB volume and rebuild (re-applies schema.sql + seed.sql)
	$(COMPOSE) down -v
	$(COMPOSE) up -d --build --wait

logs: ## Follow logs for all services
	$(COMPOSE) logs -f

ps: ## Show service status (health column)
	$(COMPOSE) ps

seed: ## Idempotently re-apply the Acme schema + seed into the running Postgres
	$(COMPOSE) exec -T postgres sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"' < domains/acme/schema.sql
	$(COMPOSE) exec -T postgres sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"' < domains/acme/seed.sql

seam: ## Enforce the core/ ↔ domains/ seam (no domain terms in core/)
	./scripts/check-core-seam.sh

audit-immutable: ## Prove audit_log is INSERT-only for the app role (not owner/superuser)
	./scripts/verify-audit-immutable.sh

verify: ## Bring the stack up healthy and prove the seam + audit immutability hold
	$(MAKE) up
	$(MAKE) ps
	$(MAKE) seam
	$(MAKE) audit-immutable

test: ## Run integration tests against the live stack (host-reachable acme_app URL)
	# Defaults to localhost:5432 (a fresh machine). If a local override remaps the
	# Postgres host port (e.g. 15432), run: APP_DATABASE_URL=postgresql://acme_app:acme_app-dev-throwaway@localhost:15432/acme make test
	APP_DATABASE_URL="$${APP_DATABASE_URL:-postgresql://acme_app:acme_app-dev-throwaway@localhost:5432/acme}" \
		uv run --frozen pytest -m integration -q

lock: ## Regenerate uv.lock from pyproject.toml
	uv lock

# ---- Auth helpers (step 04) ----
# NOTE: editing keycloak/realm.json requires a container RECREATE to re-import
# (`make reset` or `docker compose down -v && up`) — a plain restart won't re-import.
# On a host where 8080 is taken, pass the remapped port, e.g. KC_URL=http://localhost:18080.

token: ## Get an access token via password grant: make token USER=sales
	./scripts/get-token.sh $(or $(USER),sales)

inspect-token: ## Validate tokens against JWKS + prove forgeries rejected: make inspect-token [USER=sales]
	uv run scripts/inspect-token.py $(USER)
