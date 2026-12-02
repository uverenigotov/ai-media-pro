"""Worker entry point for the publication queue.

The default command is read-only dry-run. Actual delivery requires an explicitly
provided platform handler in application code; no social API adapters exist yet.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any, Callable

from publishing.queue import claim_due_jobs, list_due_jobs, mark_failed, mark_published
from publishing.store import initialize

Handler = Callable[[dict[str, Any]], dict[str, Any]]


def run_once(
    db_path: str | Path,
    handler: Handler,
    *,
    worker_id: str,
    limit: int = 10,
) -> dict[str, int]:
    """Claim due jobs and pass them to an explicitly supplied platform adapter."""
    claimed = claim_due_jobs(db_path, worker_id, limit=limit)
    counts = {"claimed": len(claimed), "published": 0, "failed": 0}
    for job in claimed:
        try:
            result = handler(job)
            mark_published(
                db_path, job["job_id"], worker_id=worker_id,
                remote_post_id=result.get("remote_post_id"),
                remote_url=result.get("remote_url"),
            )
            counts["published"] += 1
        except Exception:
            # Do not persist exception text: it may contain tokens or private API data.
            mark_failed(
                db_path, job["job_id"], worker_id=worker_id,
                error_code="adapter_error",
                safe_error_message="Адаптер площадки завершился ошибкой. Требуется проверка.",
                retryable=False,
            )
            counts["failed"] += 1
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="AI MEDIA PRO publication queue worker")
    parser.add_argument("--db", default=os.getenv("PUBLISHING_DB_PATH", "data/publishing.sqlite3"))
    parser.add_argument("--dry-run", action="store_true", help="Only list due jobs; never claim or publish them")
    parser.add_argument("--limit", type=int, default=50)
    args = parser.parse_args()
    db_path = Path(args.db)
    initialize(db_path)
    from publishing.queue import initialize_queue
    initialize_queue(db_path)
    if not args.dry_run:
        parser.error("Реальные адаптеры ещё не подключены. Используйте --dry-run для безопасной проверки очереди.")
    due = list_due_jobs(db_path, limit=args.limit)
    print(f"Готово к обработке: {len(due)}")
    for job in due:
        print(f"{job['job_id']} | {job['platform']} | {job['title'] or 'Без заголовка'}")
    print("Только просмотр: задачи не изменены и публикации не выполнялись.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
