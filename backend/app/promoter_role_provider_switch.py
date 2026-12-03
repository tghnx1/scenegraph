"""Copy unfinished work to the current provider while retaining original provenance."""

from __future__ import annotations

import argparse
import json
import os

import psycopg
from psycopg.types.json import Jsonb

from app.event_tag_extraction import EventTagExtractionConfig
from app.promoter_role_backfill import create_run, extraction_config_hash, worker_lock
from app.promoter_roles import CLASSIFIER_VERSION


def transfer_run(connection: psycopg.Connection, run_id: int, target_hash: str) -> tuple[int, ...]:
    """Caller holds worker_lock; commit source retirement and new work atomically."""
    row = connection.execute("""
        SELECT config_hash, classifier_version, scope
        FROM promoter_role_backfill_run WHERE id = %s FOR UPDATE
    """, (run_id,)).fetchone()
    if row is None:
        raise LookupError("classification run not found")
    source_hash, version, scope = row
    if version != CLASSIFIER_VERSION:
        raise ValueError("Rule version changed; provider transfer requires the same classifier version")
    if "superseded_by" in scope:
        return tuple(scope["superseded_by"])
    if source_hash == target_hash:
        return (run_id,)
    remaining = connection.execute("""
        SELECT event_id FROM promoter_role_backfill_item
        WHERE run_id = %s AND status <> 'succeeded' ORDER BY event_id
    """, (run_id,)).fetchall()
    if not remaining:
        return ()
    replacements = (create_run(connection, tuple(int(row[0]) for row in remaining), target_hash),)
    connection.execute("""
        UPDATE promoter_role_backfill_run SET status = 'paused',
          scope = scope || %s, updated_at = now() WHERE id = %s
    """, (Jsonb({"superseded_by": list(replacements)}), run_id))
    return replacements


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", type=int, action="append", required=True)
    parser.add_argument("--apply", action="store_true", help="Transfer unfinished items; default only reports counts")
    args = parser.parse_args()
    config = EventTagExtractionConfig.from_env()
    target_hash = extraction_config_hash(config)
    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        if not args.apply:
            connection.execute("SET TRANSACTION READ ONLY")
            for run_id in args.run_id:
                counts = connection.execute("""
                    SELECT status, count(*) FROM promoter_role_backfill_item
                    WHERE run_id = %s GROUP BY status
                """, (run_id,)).fetchall()
                print(json.dumps({"run_id": run_id, "items": dict(counts), "target_provider": config.provider, "target_model": config.model}))
            return 0
        with worker_lock(connection):
            results = [(run_id, transfer_run(connection, run_id, target_hash)) for run_id in dict.fromkeys(args.run_id)]
            connection.commit()
        for source, replacements in results:
            print(json.dumps({"source_run": source, "replacement_runs": replacements}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
