#!/usr/bin/env python3
"""Seed AtelierConnect demo data for the RFID bridge.

The script is additive and can be run more than once: roles, users, tools and
locations are inserted only when their natural key is missing.  Explicit 101+
IDs keep the existing db/run_tests.py fixture IDs (3, 4, ...) free.

The current db/schema.sql no longer contains OUTIL (tools were folded into
ARTICLE), but the bridge needs a tag UID and a per-tool status.  This script
recreates the missing OUTIL table if needed.  No existing table or column is
altered.
"""

import hashlib
import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("ATELIER_DB", ROOT / "db" / "atelier.db"))
SCHEMA_PATH = ROOT / "db" / "schema.sql"

OUTIL_DDL = """
CREATE TABLE IF NOT EXISTS OUTIL (
    outil_id       INTEGER PRIMARY KEY,
    article_id     INTEGER NOT NULL REFERENCES ARTICLE(article_id),
    tag_uid        TEXT NOT NULL UNIQUE,
    emplacement_id INTEGER REFERENCES EMPLACEMENT(emplacement_id),
    etat           TEXT NOT NULL DEFAULT 'au_coffre'
                   CHECK (etat IN ('au_coffre','sorti','archivé'))
);
"""

ROLES = [
    # role_id, nom, permissions
    (101, "etudiant", "SORTIE,RETOUR"),
    (102, "enseignant", "SORTIE,RETOUR,VALIDER_AJUSTEMENT"),
]

USERS = [
    # user_id, nom, badge UID (clair), role
    (101, "Alice Dupont", "04A1B2C3", "etudiant"),
    (102, "Bob Martin", "04B2C3D4", "enseignant"),
]

LOCATIONS = [
    # emplacement_id, code, type
    (101, "ATELIER", "ZONE"),
    (102, "COFFRE-OUTILS", "COFFRE"),
]

TOOLS = [
    # article_id/outil_id, reference, designation, tag UID, location code
    (101, "OUT-PERCEUSE-01", "Perceuse Bosch", "04C3D4E5", "COFFRE-OUTILS"),
    (102, "OUT-CLE-DYN-02", "Clé dynamométrique", "04D4E5F6", "COFFRE-OUTILS"),
    (103, "OUT-MULTIMETRE-01", "Multimètre Fluke", "04E5F6A7", "COFFRE-OUTILS"),
]


def normalize_uid(uid):
    """Upper-case a UID and remove common separators (spaces, ':', '-')."""
    text = str(uid).strip().upper()
    text = "".join(ch for ch in text if ch not in " \t\r\n:-")
    return text[2:] if text.startswith("0X") else text


def hash_uid(uid):
    return hashlib.sha256(normalize_uid(uid).encode("utf-8")).hexdigest()


def ensure_schema(conn):
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    if "ROLE" not in tables:
        if not SCHEMA_PATH.exists():
            raise SystemExit("Schema not found: %s" % SCHEMA_PATH)
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    # Additive repair for the table the bridge needs.
    conn.executescript(OUTIL_DDL)


def insert_role(conn, role_id, nom, permissions):
    conn.execute(
        "INSERT OR IGNORE INTO ROLE (role_id, nom, permissions) VALUES (?, ?, ?)",
        (role_id, nom, permissions),
    )
    row = conn.execute(
        "SELECT role_id FROM ROLE WHERE nom = ?", (nom,)
    ).fetchone()
    if row is None:
        raise RuntimeError("role %r could not be inserted (ID conflict)" % nom)
    return row["role_id"]


def insert_user(conn, user_id, nom, uid, role_id):
    badge = hash_uid(uid)
    conn.execute(
        "INSERT OR IGNORE INTO UTILISATEUR"
        " (user_id, nom, badge_uid_hash, role_id, actif) VALUES (?, ?, ?, ?, 1)",
        (user_id, nom, badge, role_id),
    )
    row = conn.execute(
        "SELECT user_id, nom FROM UTILISATEUR WHERE badge_uid_hash = ?", (badge,)
    ).fetchone()
    if row is None:
        raise RuntimeError("user %r could not be inserted (ID conflict)" % nom)
    return row


def insert_location(conn, emplacement_id, code, type_):
    conn.execute(
        "INSERT OR IGNORE INTO EMPLACEMENT"
        " (emplacement_id, code, type, article_id, tare_g, capacite)"
        " VALUES (?, ?, ?, NULL, NULL, NULL)",
        (emplacement_id, code, type_),
    )
    row = conn.execute(
        "SELECT emplacement_id FROM EMPLACEMENT WHERE code = ?", (code,)
    ).fetchone()
    if row is None:
        raise RuntimeError("location %r could not be inserted (ID conflict)" % code)
    return row["emplacement_id"]


def insert_tool(conn, tool_id, reference, designation, tag_uid, emplacement_id):
    conn.execute(
        "INSERT OR IGNORE INTO ARTICLE"
        " (article_id, reference, designation, type, poids_unitaire_g, seuil_bas)"
        " VALUES (?, ?, ?, 'OUTIL', NULL, NULL)",
        (tool_id, reference, designation),
    )
    article = conn.execute(
        "SELECT article_id, type FROM ARTICLE WHERE reference = ?", (reference,)
    ).fetchone()
    if article is None:
        raise RuntimeError("article %r could not be inserted (ID conflict)" % reference)
    if article["type"] != "OUTIL":
        raise RuntimeError(
            "ARTICLE %s already exists but is not an OUTIL" % reference
        )
    tag = normalize_uid(tag_uid)
    conn.execute(
        "INSERT OR IGNORE INTO OUTIL"
        " (outil_id, article_id, tag_uid, emplacement_id, etat)"
        " VALUES (?, ?, ?, ?, 'au_coffre')",
        (tool_id, article["article_id"], tag, emplacement_id),
    )
    tool = conn.execute(
        "SELECT outil_id, article_id FROM OUTIL WHERE tag_uid = ?", (tag,)
    ).fetchone()
    if tool is None:
        raise RuntimeError("tool %r could not be inserted (ID conflict)" % reference)
    if tool["article_id"] != article["article_id"]:
        raise RuntimeError("tag %s already belongs to another article" % tag)
    return article["article_id"]


def main():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")

    try:
        ensure_schema(conn)

        with conn:
            role_ids = {
                nom: insert_role(conn, role_id, nom, permissions)
                for role_id, nom, permissions in ROLES
            }
            for user_id, nom, uid, role_name in USERS:
                insert_user(conn, user_id, nom, uid, role_ids[role_name])

            location_ids = {
                code: insert_location(conn, emplacement_id, code, type_)
                for emplacement_id, code, type_ in LOCATIONS
            }
            for tool_id, reference, designation, tag_uid, location_code in TOOLS:
                insert_tool(
                    conn,
                    tool_id,
                    reference,
                    designation,
                    tag_uid,
                    location_ids[location_code],
                )

        counts = {}
        for table in ("ROLE", "UTILISATEUR", "OUTIL", "EMPLACEMENT"):
            counts[table] = conn.execute(
                "SELECT COUNT(*) FROM %s" % table
            ).fetchone()[0]

        print("Database: %s" % DB_PATH)
        print(
            "Demo data ready: %d roles, %d users, %d tools, %d locations "
            "(table totals: %s)"
            % (
                len(ROLES),
                len(USERS),
                len(TOOLS),
                len(LOCATIONS),
                ", ".join("%s=%d" % item for item in counts.items()),
            )
        )
        print("User badge UIDs:")
        for _user_id, nom, uid, _role in USERS:
            print("  %-14s %s" % (nom, normalize_uid(uid)))
        print("Tool tag UIDs:")
        for _tool_id, reference, designation, tag_uid, _loc in TOOLS:
            print("  %-22s %s  (%s)" % (designation, normalize_uid(tag_uid), reference))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
