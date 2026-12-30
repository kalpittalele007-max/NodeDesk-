# Deploying the API on Render (and the database initialisation that was missing)

## Root cause of "Database error" on signup / login

The API started and `/health` answered, but the database was never initialised:
`public.schema_migrations` and `public.users` did not exist and the three
`nodedesk_*` roles were missing, because `scripts/migrate.py` had never been run
against the Render PostgreSQL. `POST /auth/signup` and `/auth/login` hit a
`DBAPIError` → HTTP 500 "Database error".

`/health` could not have caught it: it only ran `select 1`.

## The sequence

```
Render PostgreSQL
      |
      v
python apps/api/scripts/migrate.py      (DATABASE_ADMIN_URL + NODEDESK_APP_PASSWORD)
      |
      v
roles · tables · functions · indexes · RLS policies
      |
      v
FastAPI starts with DATABASE_URL (the nodedesk_app runtime role)
      |
      v
signup / login
```

## Render configuration

Web service (Docker), root directory `apps/api`:

| Variable | Purpose |
| --- | --- |
| `DATABASE_ADMIN_URL` | bootstrap connection for the migration only: `postgresql+psycopg://<admin>:<pw>@<host>:5432/<db>?sslmode=require` |
| `DATABASE_URL` | runtime connection, the restricted role: `postgresql+psycopg://nodedesk_app:<app-password>@<host>:5432/<db>?sslmode=require` |
| `NODEDESK_APP_PASSWORD` | the password the migration gives `nodedesk_app` — must match the one in `DATABASE_URL` |
| `RUN_MIGRATIONS` | `1` → apply pending migrations at startup, before serving (needed on the Free plan, which has no pre-deploy command) |
| `JWT_SECRET`, `CORS_ORIGINS`, `OPENAI_API_KEY` / `ANTHROPIC_API_KEY`, `META_WHATSAPP_*`, `STORAGE_LOCAL_DIR` (or `STORAGE_BACKEND=s3` + `S3_*`), `CREDENTIAL_KEY`, `BILLING_WEBHOOK_SECRET` | the application settings from `.env.example` |

Notes:

- Render may show `postgres://…`; the API and migration runner normalize both
  `postgres://` and `postgresql://` to psycopg 3. Keep `?sslmode=require` on
  the external address (Render's Postgres refuses plain connections:
  `FATAL: SSL/TLS required`).
- Paid plans: use the native pre-deploy command `python scripts/migrate.py` and
  leave `RUN_MIGRATIONS` unset.
- Free plan: no pre-deploy command exists. Set `RUN_MIGRATIONS=1`; the API runs
  `scripts/migrate.py` in the lifespan hook and **refuses to start** if a
  migration fails (no silent continue).
- One-off run from any machine with the repo:

  ```bash
  cd apps/api
  DATABASE_ADMIN_URL="postgresql+psycopg://<admin>:<pw>@<host>:5432/<db>?sslmode=require" \
  NODEDESK_APP_PASSWORD="<app password>" \
  python scripts/migrate.py
  ```

## Health checks

| Endpoint | Meaning |
| --- | --- |
| `GET /health` | liveness: process up + database answers `select 1` |
| `GET /health/ready` | readiness: 200 only when every migration is applied and the tables, roles and functions exist; otherwise **503** with the report |
| `GET /health/deep` | component detail: database, pgvector extension, applied-migration count |

`/health/ready` checks: connection, `schema_migrations` table, every
`migrations/*.sql` recorded, 28 essential tables, the three roles
(`nodedesk_owner`, `nodedesk_app`, `nodedesk_definer`) and five `app.*`
functions. It never returns credentials or SQL.

## Roles the migration creates

| Role | Purpose |
| --- | --- |
| `nodedesk_owner` | owns the objects; no login at runtime |
| `nodedesk_app` | the runtime role: login, DML only, no superuser, no BYPASSRLS; password from `NODEDESK_APP_PASSWORD` |
| `nodedesk_definer` | `NOLOGIN`: owns the SECURITY DEFINER authorisation helpers. `BYPASSRLS` when a superuser runs the migration; on a managed database it gets one permissive policy per table instead (see below) |

Migration 0013 rotates the `nodedesk_app` password to `NODEDESK_APP_PASSWORD`
on every deploy where it is set; 0001 creates the role with it on a fresh
database. Without the variable the local/test default is used.

Migration 0015 ensures both `nodedesk_owner` and `nodedesk_definer` are
`NOLOGIN`; 0001 creates the owner role this way for fresh databases.

## Logging

Every request gets a correlation id (`X-Request-ID` header, echoed back). Log
lines are one JSON object: `ts`, `level`, `logger`, `message`, `method`, `path`,
`status`, `duration_ms`, `request_id`; database errors add `sqlstate`,
`error_type`, `exception` and a `traceback`. Headers, bodies, tokens and
database URLs are never logged.


## Managed PostgreSQL (no superuser): what the migration does instead

Render's administrator has `CREATEDB` + `CREATEROLE` but is not a superuser.
Postgres only lets a superuser create a role with `BYPASSRLS`, so the schema no
longer depends on one:

- `nodedesk_definer` is created without `BYPASSRLS`; 0001 adds `BYPASSRLS` only
  when the migrating role *is* a superuser.
- 0014 adds one permissive policy per RLS table, `for all to nodedesk_definer`
  (`<table>_definer_all`). The SECURITY DEFINER helpers (`app.find_user_by_email`,
  `app.add_workspace_member`, ...) still read across tenants; no other role is
  affected, the tenant policies are untouched, and `nodedesk_definer` is
  `NOLOGIN` so nothing can connect as it.
- A non-superuser administrator is granted membership in the two roles it
  creates (`grant nodedesk_owner/nodedesk_definer to <admin> with inherit true,
  set true`) so `ALTER ... OWNER TO` works, and `nodedesk_owner` /
  `nodedesk_definer` get `CREATE` on the schemas that hold their objects.
- The built-in workflow templates are inserted before RLS is switched on
  (`FORCE ROW LEVEL SECURITY` blocks even the owner otherwise).
- **pgvector must be enabled first** on a managed host: run
  `create extension vector;` from a psql session (Render supports pgvector).
  0004 fails with a message that says exactly that if it is missing.

Verified in the test suite (`test_migrations_apply_without_a_superuser_administrator`):
a fresh cluster whose admin has only `CREATEDB` + `CREATEROLE` applies all 15
migrations, `nodedesk_definer` has no `BYPASSRLS`, 60+ definer policies exist,
the runtime role logs in with `NODEDESK_APP_PASSWORD` and still sees zero rows
without a tenant context.

## Migration runner safety

- `pg_advisory_lock(hashtext('nodedesk_migrations'))` — one run at a time; a
  second deploy or a manual run waits.
- Each migration runs in **one transaction** with its `schema_migrations` row:
  a failure rolls the file back and records nothing.
- A failed migration exits non-zero and stops the run; `scripts/entrypoint.sh`
  (`set -e`) and the app's startup hook both refuse to continue, so the
  container never serves on a half-applied schema.
- `scripts/entrypoint.sh` applies pending migrations when `RUN_MIGRATIONS=1`
  and only then `exec`s uvicorn (the Free-plan replacement for a pre-deploy
  command).
- On startup the API also runs the readiness check and raises if the schema is
  missing — a process answering `/health` on an empty database is impossible.

Tested on PostgreSQL 16.2 (the embedded server used by the suite); PostgreSQL 18
behaves the same for everything used here, but 18 itself was not available to run.
