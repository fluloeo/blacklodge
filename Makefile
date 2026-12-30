# make help shows what is here.
.DEFAULT_GOAL := help
VENV := .venv

.PHONY: help env up build down logs passkeys people backup restore install web format lint test test-db test-browser clean

help: ## show this list
	@awk -F ':.*## ' '/^[a-z-]+:.*## /{printf "  make %-14s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

## ---- run ----
env: ## write .env with random passwords (an existing one is not touched)
	@sh docker/make_env.sh

up: ## start the site described in .env; the ready image is downloaded
	docker compose up --detach

build: ## build the image from this folder, with your changes, and start the site with it
	docker compose up --build --detach

down: ## stop the site; its data stay
	docker compose down

logs: ## follow the logs of the site
	docker compose logs --follow --tail 100

passkeys: ## list passkeys, to choose the one that opens /admin
	@docker compose exec -T auth python -c "import sqlite3; [print(*row, sep=' | ') for row in sqlite3.connect('file:/data/auth/auth.db?mode=ro', uri=True).execute('SELECT id, name, label FROM passkeys')]"

people: ## show who may come in: teams, roles, blocked accounts, and how to change it
	@sh docker/people.sh

backup: ## save the database, the sign-in and the files of the site into ./backups
	@sh docker/backup.sh

restore: ## put a copy into a new site: make restore from=backups/<time>
	@sh docker/restore.sh "$(from)" $(passkeys)

## ---- develop ----
install: ## install everything for development (needs uv and Node.js 22+)
	uv sync --locked
	npm --prefix nextstack/web ci

web: ## check the types and build the interface
	npm --prefix nextstack/web run build

format: ## put all code into one style and fix what can be fixed safely
	$(VENV)/bin/ruff check --fix .
	$(VENV)/bin/ruff format .
	nextstack/web/node_modules/.bin/biome check --write .

lint: ## look for mistakes and for code in another style
	$(VENV)/bin/ruff check .
	$(VENV)/bin/ruff format --check .
	nextstack/web/node_modules/.bin/biome ci --error-on-warnings .

test: ## tests that need no database
	$(VENV)/bin/python -m unittest discover -s tests
	node --test tests/frontend.test.mjs

test-db: ## all Python tests on a temporary PostgreSQL in Docker
	@sh docker/test_db.sh $(VENV)/bin/python

test-browser: web ## every button in a real Chrome, on an invented team (or some: make test-browser area=tasks)
	BROWSER_CHANNEL=chrome $(VENV)/bin/python tests/browser_access.py
	@sh docker/test_db.sh $(VENV)/bin/python -m tests.browser $(area)

clean: ## delete what was built
	rm -rf nextstack/web/dist
	find app nextstack tests docker -name __pycache__ -type d -prune -exec rm -rf {} +
