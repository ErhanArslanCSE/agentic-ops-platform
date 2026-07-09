# Makefile — thin wrappers over docker compose + the dev gates.
# `make up` is the single command; everything else is convenience.

.DEFAULT_GOAL := help

# Host-facing URLs (APP_DATABASE_URL, REDIS_URL, MCP_URL, LITELLM_BASE_URL, KC_URL, DATABASE_URL, …)
# point at the PUBLISHED high ports on localhost so host-side tools (pytest, the eval) can reach the
# stack. They must NEVER leak into `docker compose`: compose resolves each service's env via
# ${VAR:-internal-default}, so a host LITELLM_BASE_URL=http://localhost:14000 (or a localhost DSN)
# gets interpolated INTO the embedder/app/mcp containers — where localhost is the container itself,
# not the host. `make embed` then fails silently (exit 0, GatewayError, embeddings stay NULL, RAG
# degrades to FTS). Strip them from the compose process env so containers always fall back to their
# internal service names (litellm:4000 / postgres:5432 / redis:6379 / mcp:8001). `env -u` scopes the
# unset to the compose invocation ONLY — the containers' baked env comes from the compose defaults,
# and the inline DSNs the pytest/eval targets set for host-side `uv run` are untouched.
COMPOSE_HOST_STRIP := LITELLM_BASE_URL APP_DATABASE_URL DATABASE_URL OWNER_DATABASE_URL MCP_URL REDIS_URL KC_URL KEYCLOAK_URL APP_URL
COMPOSE := env $(addprefix -u ,$(COMPOSE_HOST_STRIP)) docker compose

.PHONY: help up down reset logs ps seed embed validate-seed verify test uat eval seam lock token inspect-token audit-immutable rbac-check verify-audit-chain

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

embed: ## Populate the RAG vectors LOCALLY (kb_articles + resolved-issue embeddings). Idempotent.
	# Runs scripts/build-embeddings.py as the DB owner via the one-shot `embedder` service against
	# the running stack (needs postgres + ollama + litellm healthy). `make reset`/`up` already run
	# this once; re-run after adding a KB article or resolving an issue (only NULL embeddings).
	$(COMPOSE) run --rm embedder

validate-seed: ## Assert the live seed still provides every coverage fixture the demo/eval depend on
	APP_DATABASE_URL="$${APP_DATABASE_URL:-postgresql://acme_app:acme_app-dev-throwaway@localhost:15432/acme}" \
		uv run --frozen pytest tests/test_seed_contract.py -q

seam: ## Enforce the core/ ↔ domains/ seam (no domain terms in core/)
	./scripts/check-core-seam.sh

audit-immutable: ## Prove audit_log is INSERT-only for the app role (not owner/superuser)
	./scripts/verify-audit-immutable.sh

verify-audit-chain: ## Verify the audit_log prev_hash chain is intact (content tamper-evidence)
	APP_DATABASE_URL="$${APP_DATABASE_URL:-postgresql://acme_app:acme_app-dev-throwaway@localhost:15432/acme}" \
		uv run --frozen python scripts/verify-audit-chain.py

rbac-check: ## Run the tiered RBAC matrix (3 roles x 12 tools) through the live MCP server + print the audit rows
	# Standard-port defaults; override the three URLs for a remapped host port (e.g. 18080/18001/15432).
	APP_DATABASE_URL="$${APP_DATABASE_URL:-postgresql://acme_app:acme_app-dev-throwaway@localhost:15432/acme}" \
	KC_URL="$${KC_URL:-http://localhost:18080}" MCP_URL="$${MCP_URL:-http://localhost:18001/mcp}" \
		uv run --frozen pytest tests/test_rbac_matrix_integration.py -q
	@echo "--- audit_log rows produced (caller, role, tool, outcome — the oracle) ---"
	$(COMPOSE) exec -T postgres sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB" -c "SELECT user_id, role, tool, outcome, grounded_row_ids, latency_ms FROM audit_log ORDER BY id"'

verify: ## Bring the stack up healthy and prove the seam + audit immutability hold
	$(MAKE) up
	$(MAKE) ps
	$(MAKE) seam
	$(MAKE) audit-immutable

test: ## Run integration tests against the live stack (host-reachable acme_app URL)
	# The committed compose publishes Postgres on host port 15432 (a high range so the stack never
	# collides with a local Postgres on 5432); this default matches. Set APP_DATABASE_URL if you remap it.
	APP_DATABASE_URL="$${APP_DATABASE_URL:-postgresql://acme_app:acme_app-dev-throwaway@localhost:15432/acme}" \
	REDIS_URL="$${REDIS_URL:-redis://localhost:16379/0}" \
	KC_URL="$${KC_URL:-http://localhost:18080}" MCP_URL="$${MCP_URL:-http://localhost:18001/mcp}" \
	APP_URL="$${APP_URL:-http://localhost:18000}" \
		uv run --frozen pytest -m integration -q

uat: ## Deterministic end-to-end UAT (~120 scenarios, 3 roles x every capability) over the live stack
	# End-to-end acceptance run. Needs the stack up + a PRISTINE seed (`make reset`) + embeddings
	# (`make embed`) + a working cloud key for the /ui/chat round-trips. Drives the MCP boundary
	# (bearer/role) and POST /ui/chat (cookie); asserts RBAC + audit rows + data + grounding +
	# component + injection-safety. Prints a pass/fail + coverage report (uat/last_run.json).
	APP_DATABASE_URL="$${APP_DATABASE_URL:-postgresql://acme_app:acme_app-dev-throwaway@localhost:15432/acme}" \
	KC_URL="$${KC_URL:-http://localhost:18080}" MCP_URL="$${MCP_URL:-http://localhost:18001/mcp}" \
	APP_URL="$${APP_URL:-http://localhost:18000}" \
		uv run --frozen pytest uat -m uat -p no:cacheprovider -v

demo: ## Headline demo: the RBAC contrast (sales DENIED vs admin ALLOWED) proven against the audit table
	@echo "== Same 'create a next action' request, two roles — enforced server-side, LLM-free =="
	APP_DATABASE_URL="$${APP_DATABASE_URL:-postgresql://acme_app:acme_app-dev-throwaway@localhost:15432/acme}" \
	KC_URL="$${KC_URL:-http://localhost:18080}" MCP_URL="$${MCP_URL:-http://localhost:18001/mcp}" \
		uv run --frozen pytest tests/test_rbac_matrix_integration.py -q
	@echo "== The audit oracle — the two contrast rows (sales DENIED, admin ALLOWED): =="
	$(COMPOSE) exec -T postgres sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB" -tAc "SELECT user_name, role, tool, outcome FROM audit_log WHERE tool = '"'"'create_next_action'"'"' AND user_name IN ('"'"'sales'"'"','"'"'admin'"'"') ORDER BY user_name, id"'
	@echo "== Now open http://localhost:18000, log in as sales vs admin, and ask 'create a next action for issue 101' to see the same contrast render in the tool-call trace. =="

eval: ## Run the STOCHASTIC LLM eval live (informational, N runs/case, pass-rates) -> eval/results/
	# INFORMATIONAL, never a gate — the deterministic gate is `make rbac-check` / `pytest -m integration`.
	# Needs the stack + a working cloud key. Set the host URLs if you changed the published ports, e.g.:
	#   KC_URL=http://localhost:18080 MCP_URL=http://localhost:18001/mcp REDIS_URL=redis://localhost:16379/0 \
	#   APP_DATABASE_URL=postgresql://acme_app:acme_app-dev-throwaway@localhost:15432/acme \
	#   LITELLM_BASE_URL=http://localhost:14000 LITELLM_MASTER_KEY=... EVAL_RUNS=5 make eval
	uv run --frozen python eval/run_eval.py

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
