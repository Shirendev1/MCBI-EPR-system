"""Numbered database changes (portal/migrations/*.sql).

Each file runs once, in its own transaction, in the order of its number, and
is then written to schema_migrations. The portal runs this when it starts.
Files that have been released are never edited; a new change is a new file.

    python portal/migrate.py            # apply what is missing
    python portal/migrate.py --status   # only show what is applied
"""
import os
import sys
from contextlib import closing
from pathlib import Path

import psycopg2

FOLDER = Path(__file__).with_name("migrations")
LOCK_ID = 6406500   # keeps two starting servers from migrating together


def applied(cur):
    cur.execute("SELECT to_regclass('schema_migrations')")
    if cur.fetchone()[0] is None:
        return set()
    cur.execute("SELECT version FROM schema_migrations")
    return {row[0] for row in cur.fetchall()}


def run(database_url):
    """Apply missing migrations; returns the versions applied now."""
    done = []
    with closing(psycopg2.connect(database_url)) as conn:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(%s)", (LOCK_ID,))
        for path in sorted(FOLDER.glob("*.sql")):
            with conn, conn.cursor() as cur:
                if path.stem in applied(cur):
                    continue
                cur.execute(path.read_text(encoding="utf-8"))
                cur.execute("INSERT INTO schema_migrations (version) VALUES (%s)",
                            (path.stem,))
            done.append(path.stem)
    return done


if __name__ == "__main__":
    url = os.environ["DATABASE_URL"]
    if "--status" in sys.argv:
        with closing(psycopg2.connect(url)) as connection:
            with connection.cursor() as cursor:
                have = applied(cursor)
        for file in sorted(FOLDER.glob("*.sql")):
            print("applied" if file.stem in have else "MISSING", file.stem)
    else:
        print("applied now:", run(url) or "nothing, already up to date")
