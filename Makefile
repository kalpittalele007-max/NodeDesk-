.PHONY: up down migrate test api web worker lint

up:            ## start the whole local stack (db, redis, migrate, api, worker, beat, web)
	docker compose up --build

down:
	docker compose down

migrate:       ## apply SQL migrations using the bootstrap role
	cd apps/api && DATABASE_ADMIN_URL=$${DATABASE_ADMIN_URL} python scripts/migrate.py

test:          ## backend test suite (starts its own embedded PostgreSQL)
	cd apps/api && python -m pytest

api:           ## run the API without docker
	cd apps/api && uvicorn app.main:app --reload --port 8000

web:           ## run the frontend without docker
	cd apps/web && npm run dev

worker:
	cd apps/worker && celery -A celery_app worker --loglevel=INFO

beat:
	cd apps/worker && celery -A celery_app beat --loglevel=INFO
