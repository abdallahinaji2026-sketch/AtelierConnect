#!/usr/bin/env python3
"""Reset AtelierConnect demo state: tools in safe, remove test events/movements.

Only rows created by the bridge (event_id starting with 'SCAN|') are removed;
the reference journal from db/seed.sql is kept.  Out-of-service tools stay
out of service.  Also callable from the bridge (admin command "reset_demo").
"""
import os
import sqlite3
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

DB_PATH = Path(os.environ.get("ATELIER_DB", Path(__file__).resolve().parent / "db" / "atelier.db"))

NO_DELETE_TRIGGERS = (
    ("mouvement_no_delete", "MOUVEMENT"),
    ("evenement_no_delete", "EVENEMENT"),
)


def reset(db_path=DB_PATH):
    """Return (movements_removed, events_removed, tools_in_safe, tools_total)."""
    conn = sqlite3.connect(db_path, timeout=10)
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        mv_before = conn.execute(
            "SELECT COUNT(*) FROM MOUVEMENT WHERE event_id LIKE 'SCAN|%'").fetchone()[0]
        ev_before = conn.execute(
            "SELECT COUNT(*) FROM EVENEMENT WHERE event_id LIKE 'SCAN|%'").fetchone()[0]

        # Append-only triggers block deletion: drop them, delete, then restore
        # them so the schema is left exactly as it was.
        for name, _table in NO_DELETE_TRIGGERS:
            conn.execute("DROP TRIGGER IF EXISTS %s" % name)
        try:
            with conn:
                conn.execute("DELETE FROM MOUVEMENT WHERE event_id LIKE 'SCAN|%'")
                conn.execute("DELETE FROM EVENEMENT WHERE event_id LIKE 'SCAN|%'")
                conn.execute("UPDATE OUTIL SET etat = 'au_coffre' WHERE etat = 'sorti'")
            tools = conn.execute("SELECT COUNT(*) FROM OUTIL WHERE etat = 'au_coffre'").fetchone()[0]
            total = conn.execute("SELECT COUNT(*) FROM OUTIL").fetchone()[0]
        finally:
            for name, table in NO_DELETE_TRIGGERS:
                conn.execute(
                    "CREATE TRIGGER IF NOT EXISTS %s BEFORE DELETE ON %s "
                    "BEGIN SELECT RAISE(ABORT, 'journal append-only : suppression interdite'); END;"
                    % (name, table)
                )
            conn.commit()
        return mv_before, ev_before, tools, total
    finally:
        conn.close()


def main():
    if os.environ.get("ALLOW_DEMO_RESET", "").casefold() != "true":
        print("Demo reset is disabled. Set ALLOW_DEMO_RESET=true for an intentional local reset.")
        return 2
    if not DB_PATH.exists():
        print("Database not found: %s" % DB_PATH)
        return 1
    mv, ev, tools, total = reset(DB_PATH)
    print("Removed %d test movement(s) and %d test event(s)." % (mv, ev))
    print("Tools in safe: %d / %d" % (tools, total))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
