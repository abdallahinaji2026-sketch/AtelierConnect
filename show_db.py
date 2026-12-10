#!/usr/bin/env python3
"""Read-only inspector for db/atelier.db: schema + sample rows."""
import sqlite3
import sys
from pathlib import Path

# Fix Windows console encoding for accented names/values.
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

DB_PATH = Path(__file__).resolve().parent / "db" / "atelier.db"


def connect_readonly():
    uri = "file:%s?mode=ro" % DB_PATH.as_posix()
    conn = sqlite3.connect(uri, uri=True, timeout=2)
    conn.row_factory = sqlite3.Row
    return conn


def quote_ident(name):
    return '"' + name.replace('"', '""') + '"'


def main():
    if not DB_PATH.exists():
        print("Database not found: %s" % DB_PATH)
        return 1

    conn = connect_readonly()
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]

        for table in tables:
            print("=" * 78)
            print("TABLE: %s" % table)
            print("-" * 78)

            columns = conn.execute(
                "PRAGMA table_info(%s)" % quote_ident(table)
            ).fetchall()
            fks = conn.execute(
                "PRAGMA foreign_key_list(%s)" % quote_ident(table)
            ).fetchall()

            fk_map = {}
            for fk in fks:
                fk_map.setdefault(fk["from"], []).append(fk)

            print("%-24s %-12s %-6s %-6s %s" % ("COLUMN", "TYPE", "NOTNULL", "PK", "FK"))
            for col in columns:
                fk_text = ""
                for fk in fk_map.get(col["name"], []):
                    fk_text = "FK -> %s(%s)" % (fk["table"], fk["to"])
                print(
                    "%-24s %-12s %-6s %-6s %s"
                    % (
                        col["name"],
                        col["type"] or "",
                        "NOT NULL" if col["notnull"] else "",
                        "PK" if col["pk"] else "",
                        fk_text,
                    )
                )

            count = conn.execute(
                "SELECT COUNT(*) FROM %s" % quote_ident(table)
            ).fetchone()[0]
            print("ROW COUNT: %d" % count)

            rows = conn.execute(
                "SELECT * FROM %s LIMIT 5" % quote_ident(table)
            ).fetchall()
            if rows:
                print("FIRST 5 ROWS:")
                col_names = [c["name"] for c in columns]
                print(" | ".join(col_names))
                print("-" * 78)
                for row in rows:
                    print(" | ".join("" if row[c] is None else str(row[c]) for c in col_names))
            else:
                print("FIRST 5 ROWS: (none)")
            print()

        print("Done. %d table(s) inspected." % len(tables))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
