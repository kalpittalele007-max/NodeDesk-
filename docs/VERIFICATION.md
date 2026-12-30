# Phase 1 verification checklist

Run `cd apps/api && python -m pytest` (21 tests). The suite starts an embedded
PostgreSQL, applies `migrations/0001_foundation.sql` as the bootstrap role, and
runs every API call as the runtime role `nodedesk_app`.

| # | Acceptance criterion | Evidence |
| --- | --- | --- |
| 1 | Application starts locally | `uvicorn app.main:app` boots; `GET /health` → 200 |
| 2 | Frontend communicates with FastAPI | `apps/web/lib/api.ts`; login/signup/dashboard call `/auth/*`, `/organizations*` |
| 3 | Database migrations run successfully | `scripts/migrate.py`; row in `schema_migrations` |
| 4 | Authentication works | `test_health_auth.py::test_signup_login_me`, `test_wrong_password_rejected`, `test_protected_route_requires_token` |
| 5 | Organisation creation works | `test_organization_creation_creates_owner_membership` |
| 6 | Workspace creation works | `test_workspace_creation_and_listing` |
| 7 | Membership permissions work | `test_workspace_member_permissions` (viewer can read, cannot edit, cannot add members) |
| 8 | Non-admin runtime DB role verified | `test_runtime_role_is_not_privileged`, `test_runtime_role_cannot_run_ddl`, `test_runtime_role_does_not_own_any_table` |
| 9 | RLS blocks unauthorised tenant reads | `test_rls_blocks_cross_tenant_reads`, `test_no_tenant_context_means_no_rows` |
| 10 | RLS blocks unauthorised tenant writes | `test_rls_blocks_cross_tenant_writes`, `test_audit_log_is_append_only_for_runtime_role` |
| 11 | Two workspaces cannot access each other's records | `test_api_hides_other_tenants_workspace`, `test_api_cannot_edit_other_tenants_workspace` |
| 12 | Redis and Celery worker connectivity | compose services `redis`, `worker`, `beat`; `worker.heartbeat` task |
| 13 | Failed jobs are visible and recoverable | **partial** — no jobs exist yet; arrives with the Phase 2 outbox + dead-letter tables |
| 14 | Responsive interface works | CSS single-column collapse below 900 px; provisional design, needs the reference template |
| 15 | No fake live integrations displayed | dashboard shows every module as "Not built yet — Phase N" |

## Commands used

```bash
cd apps/api && python -m pytest                 # 21 passed
cd apps/web && npm run build                    # compiled + type-checked
```

## What the tests actually prove (not just "it compiles")

- A query with **no** tenant context returns zero rows from every business table.
- With another tenant's user id in `app.current_user_id`, a `SELECT` of their
  workspace, organisation, user row or audit log returns zero rows.
- An `UPDATE` on another tenant's workspace affects zero rows.
- An `INSERT` into another tenant's organisation fails with SQLSTATE `42501`.
- The runtime role cannot `CREATE TABLE` or `ALTER TABLE … DISABLE ROW LEVEL SECURITY`.
- `audit_logs` accepts inserts but has no update/delete policy, so the runtime
  role cannot rewrite history.
- `relrowsecurity` **and** `relforcerowsecurity` are true on all eight business tables.
