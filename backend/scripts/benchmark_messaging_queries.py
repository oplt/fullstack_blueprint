"""Benchmark messaging queue queries on a disposable PostgreSQL database.

Usage (never point this at production):

    createdb messaging_bench
    cd backend && DATABASE_URL=postgresql+asyncpg://.../messaging_bench \
        .venv/bin/python -m alembic upgrade head
    DATABASE_URL=postgresql+asyncpg://.../messaging_bench \
        .venv/bin/python scripts/benchmark_messaging_queries.py \
        --owners 200 --terminal 200000 --active 5000

The script seeds only synthetic rows, runs EXPLAIN (ANALYZE, BUFFERS), then
creates the candidate partial indexes, reruns the same queries and drops them.
It never drops tables or existing data.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys

import asyncpg

ACTIVE = ("pending", "generating", "ready_to_send", "sending")
CANDIDATE_INDEXES = {
    "ix_bench_active_link_order": (
        "ON messaging_jobs (link_id, created_at, id) "
        "WHERE status IN ('pending','generating','ready_to_send','sending')"
    ),
    "ix_bench_claim_due": (
        "ON messaging_jobs (next_attempt_at, created_at, id) "
        "WHERE status IN ('pending','ready_to_send')"
    ),
}

CLAIM_SQL = """
SELECT id FROM messaging_jobs j
WHERE j.status IN ('pending','ready_to_send')
  AND j.claim_token IS NULL
  AND j.lease_expires_at IS NULL
  AND (
      (j.status = 'pending' AND j.generation_attempt_count < $1)
      OR (j.status = 'ready_to_send' AND j.delivery_attempt_count < $2)
  )
  AND j.next_attempt_at <= clock_timestamp()
  AND j.deadline_at > clock_timestamp()
  AND NOT EXISTS (
      SELECT 1 FROM messaging_jobs e
      WHERE e.link_id = j.link_id
        AND e.id <> j.id
        AND e.status IN ('pending','generating','ready_to_send','sending')
        AND (
            e.created_at < j.created_at
            OR (e.created_at = j.created_at AND e.id < j.id)
        )
  )
ORDER BY j.created_at, j.id
LIMIT 1
FOR UPDATE SKIP LOCKED
"""

QUERIES = {
    "claim": CLAIM_SQL,
    "owner_daily_quota": """
        SELECT count(*) FROM messaging_jobs j
        JOIN messaging_links l ON l.id = j.link_id
        WHERE l.user_id = 'bench-user-1'
          AND j.created_at >= now() - interval '1 day'
    """,
    "installation_minute_quota": """
        SELECT count(*) FROM messaging_jobs
        WHERE installation_id = 'bench-installation'
          AND provider = 'telegram'
          AND created_at >= now() - interval '1 minute'
    """,
    "link_counts": """
        SELECT
            count(*) FILTER (WHERE direction = 'inbound'
                AND created_at >= now() - interval '1 minute'),
            count(*) FILTER (WHERE status IN ('pending','generating','ready_to_send','sending'))
        FROM messaging_jobs
        WHERE link_id = 'bench-link-1'
          AND (
              created_at >= now() - interval '1 minute'
              OR status IN ('pending','generating','ready_to_send','sending')
          )
    """,
    "global_active_count": """
        SELECT count(*) FROM messaging_jobs
        WHERE status IN ('pending','generating','ready_to_send','sending')
    """,
    "diagnostics_counts": """
        SELECT status, count(*) FROM messaging_jobs GROUP BY status
    """,
}


async def seed(conn: asyncpg.Connection, owners: int, terminal: int, active: int) -> None:
    await conn.execute("TRUNCATE messaging_receipts, messaging_inbox, messaging_jobs CASCADE")
    await conn.execute("TRUNCATE messaging_links, messaging_installations, users CASCADE")
    await conn.execute(
        """
        INSERT INTO users
            (id,email,password_hash,is_active,is_verified,is_admin,mfa_enabled,created_at)
        SELECT 'bench-user-' || n, 'bench-' || n || '@example.test', 'x',
               true, true, false, false, now()
        FROM generate_series(1, $1) n
        """,
        owners,
    )
    await conn.execute(
        """
        INSERT INTO messaging_installations
            (id, provider, owner_user_id, tenant_id, label, status, health_status, generation,
             account_scope, remote_account_id, created_at, updated_at, webhook_status)
        VALUES ('bench-installation','telegram','bench-user-1','deployment','bench','active',
                'healthy',1,'bench-account','bench-account',now(),now(),'configured')
        """
    )
    await conn.execute(
        """
        INSERT INTO messaging_links
            (id, user_id, provider, address, status, generation, binding_epoch,
             installation_id, installation_scope, created_at, last_inbound_at)
        SELECT 'bench-link-' || n, 'bench-user-' || n, 'telegram', '1000' || n,
               'active', 1, 0, 'bench-installation', 'bench-account', now(), now()
        FROM generate_series(1, $1) n
        """,
        owners,
    )
    await conn.execute(
        """
        INSERT INTO messaging_jobs
            (id, link_id, installation_id, installation_scope, installation_generation,
             binding_epoch, recipient_address, provider, event_key, direction, text, status,
             attempt_count, next_attempt_at, deadline_at, created_at)
        SELECT 'terminal-' || n, 'bench-link-' || (1 + n % $1), 'bench-installation',
               'bench-account', 1, 0, '1000' || (1 + n % $1), 'telegram',
               'terminal:' || n, 'outbound', 'bench', 'accepted', 1,
               now(), now() + interval '1 day', now() - interval '2 days'
        FROM generate_series(1, $2) n
        """,
        owners,
        terminal,
    )
    await conn.execute(
        """
        INSERT INTO messaging_jobs
            (id, link_id, installation_id, installation_scope, installation_generation,
             binding_epoch, recipient_address, provider, event_key, direction, text, status,
             generation_attempt_count, delivery_attempt_count, attempt_count,
             next_attempt_at, deadline_at, created_at)
        SELECT 'active-' || n, 'bench-link-' || (1 + n % $1), 'bench-installation',
               'bench-account', 1, 0, '1000' || (1 + n % $1), 'telegram',
               'active:' || n, 'inbound', 'bench',
               CASE WHEN n % 2 = 0 THEN 'pending' ELSE 'ready_to_send' END,
               CASE WHEN n % 2 = 0 THEN 0 ELSE 5 END,
               0, 0, now(), now() + interval '1 day', now()
        FROM generate_series(1, $2) n
        """,
        owners,
        active,
    )
    await conn.execute("ANALYZE messaging_jobs, messaging_links, messaging_installations")


async def explain(conn: asyncpg.Connection, sql: str, params: tuple = ()) -> float:
    # EXPLAIN is applied to an internal benchmark query, never user input.
    # nosemgrep: python.lang.security.audit.sqli.asyncpg-sqli.asyncpg-sqli
    rows = await conn.fetch("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, *params)
    plan = json.loads(rows[0]["QUERY PLAN"])
    return float(plan[0]["Execution Time"])


async def run_queries(conn: asyncpg.Connection, repeats: int) -> dict[str, dict[str, float]]:
    results = {}
    for name, sql in QUERIES.items():
        params = (5, 5) if name == "claim" else ()
        times = sorted([await explain(conn, sql, params) for _ in range(repeats)])
        # Nearest-rank p95 for small repeat counts.
        p95 = times[min(len(times) - 1, max(0, int(len(times) * 0.95) - 1))]
        results[name] = {
            "p50_ms": round(statistics.median(times), 3),
            "p95_ms": round(p95, 3),
        }
    return results


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--owners", type=int, default=200)
    parser.add_argument("--terminal", type=int, default=200_000)
    parser.add_argument("--active", type=int, default=5_000)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--seed", action="store_true")
    args = parser.parse_args()
    if not args.database_url:
        parser.error("--database-url is required; use a disposable database only")
    dsn = args.database_url.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)
    try:
        if args.seed:
            await seed(conn, args.owners, args.terminal, args.active)
        await conn.execute("ANALYZE")
        before = await run_queries(conn, args.repeats)
        for name, definition in CANDIDATE_INDEXES.items():
            # Names and definitions are fixed benchmark constants; asyncpg cannot bind identifiers.
            await conn.execute(  # nosemgrep
                f"CREATE INDEX {name} {definition}"  # nosemgrep
            )
        await conn.execute("ANALYZE messaging_jobs")
        after = await run_queries(conn, args.repeats)
        for name in CANDIDATE_INDEXES:
            # Names are fixed benchmark constants; asyncpg cannot bind identifiers.
            await conn.execute(  # nosemgrep
                f"DROP INDEX IF EXISTS {name}"  # nosemgrep
            )
        sys.stdout.write(
            json.dumps(
                {
                    "rows": {
                        "terminal": args.terminal,
                        "active": args.active,
                        "owners": args.owners,
                    },
                    "before_ms": before,
                    "after_candidate_indexes_ms": after,
                },
                indent=2,
            )
            + "\n"
        )
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
