.PHONY: env up down clean logs test evals demo load scenarios n8n-import check-flows

env:            ## create .env with random local values
	@./scripts/init_env.sh

up: env         ## build and start everything, then load the n8n flows
	docker compose up -d --build --wait
	./scripts/n8n_import.sh

down:           ## stop, keep data
	docker compose down

clean:          ## stop and DELETE all data volumes
	docker compose down -v

logs:
	docker compose logs -f --tail 50 gateway rag agents n8n

test: env       ## all unit and integration tests (real Postgres and Redis)
	docker compose build gateway rag agents
	docker compose up -d --wait postgres redis
	@for s in gateway rag agents; do \
	  echo "== $$s"; \
	  docker compose run --rm --no-deps $$s python -m pytest -q -p no:cacheprovider || exit 1; \
	done

evals:          ## run the RAG evals and rewrite rag/evals/results.md
	docker compose exec -T rag python -m evals.runner

load:           ## 45 seconds of mock traffic with a provider outage in the middle
	python3 scripts/load_demo.py

scenarios:      ## three agent runs: approved, paused, rejected
	python3 scripts/agent_scenarios.py

check-flows:    ## trigger every webhook flow in n8n and check the result
	python3 scripts/check_flows.py

n8n-import:
	./scripts/n8n_import.sh

demo: scenarios load   ## the scripted part of the demo
