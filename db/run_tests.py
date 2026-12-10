#!/usr/bin/env python3
"""Essais d'intégrité de la base AtelierConnect.

Python 3, bibliothèque standard uniquement.
Chaque essai travaille sur une copie neuve générée depuis schema.sql et
seed.sql, et active PRAGMA foreign_keys = ON. La base atelier.db existante
n'est ni lue ni modifiée. Le rapport est écrit dans db/test_report.md.
Code de sortie 1 si au moins un essai échoue.
"""

import hashlib
import os
import shutil
import sqlite3
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA_PATH = os.path.join(HERE, "schema.sql")
SEED_PATH = os.path.join(HERE, "seed.sql")
REPORT_PATH = os.path.join(HERE, "test_report.md")

TOTAL = 19


class CheckFail(Exception):
    """Échec d'assertion : conserve la valeur observée et la preuve exacte."""

    def __init__(self, observed, proof, correction):
        super().__init__(proof)
        self.observed = observed
        self.proof = proof
        self.correction = correction


def require(condition, observed, proof, correction):
    if not condition:
        raise CheckFail(observed, proof, correction)


def build_database(path):
    """Construit un jeu de départ neuf depuis le schéma et les fixtures SQL."""
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        with open(SCHEMA_PATH, encoding="utf-8") as fh:
            conn.executescript(fh.read())
        with open(SEED_PATH, encoding="utf-8") as fh:
            conn.executescript(fh.read())
        conn.commit()
    finally:
        conn.close()


def fresh_connection(template_path):
    """Copie le jeu de départ dans un dossier temporaire et ouvre la copie."""
    tmpdir = tempfile.mkdtemp(prefix="atelier_test_")
    copy_path = os.path.join(tmpdir, "atelier.db")
    shutil.copyfile(template_path, copy_path)
    conn = sqlite3.connect(copy_path)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn, tmpdir


def add_event(conn, event_id, code_erreur=None, uid_hash=None):
    """Insère un EVENEMENT minimal pour un essai (identifiant T-...)."""
    conn.execute(
        "INSERT INTO EVENEMENT (event_id, source_id, uid_hash, masse_avant_g, masse_apres_g,"
        " date_acquisition, source_temps, date_reception, code_erreur)"
        " VALUES (?, 'L01', ?, NULL, NULL, '2026-10-09T13:00:00Z', 'NTP',"
        " '2026-10-09T13:00:01Z', ?)",
        (event_id, uid_hash, code_erreur),
    )


def add_mouvement(conn, event_id, type_, user_id=7, emplacement_id=3, article_id=1,
                  quantite=None, statut="CONFIRMÉ",
                  corrige_id=None, date_mouvement="2026-10-09T13:00:00Z"):
    conn.execute(
        "INSERT INTO MOUVEMENT (event_id, type, user_id, emplacement_id, article_id,"
        " quantite, statut, corrige_id, date_mouvement)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (event_id, type_, user_id, emplacement_id, article_id, quantite,
         statut, corrige_id, date_mouvement),
    )


def expect_error(conn, sql, params, expected):
    """Exécute une instruction qui doit échouer avec le message attendu."""
    try:
        conn.execute(sql, params)
    except sqlite3.DatabaseError as exc:
        message = str(exc)
        require(expected in message, "message différent : " + message, message,
                "message d'erreur inattendu (attendu : %s)" % expected)
        return message
    raise CheckFail("aucune erreur levée", "instruction acceptée", "l'erreur attendue n'a pas été levée")


def stock_b03(conn):
    return conn.execute(
        "SELECT quantite, en_attente_sync, a_verifier, pct_bac, dernier_mouvement"
        " FROM v_stock_bac WHERE bac = 'B-03'"
    ).fetchone()


# --------------------------------------------------------------------------
# Essais
# --------------------------------------------------------------------------

def test_01(conn):
    row = stock_b03(conn)
    proof = "quantite=%r, en_attente_sync=%r, a_verifier=%r, pct_bac=%r, dernier_mouvement=%r" % row
    expected = (175, -30, 0, 87.5, "SORTIE -30 (2026-10-09T11:05:00Z)")
    require(row == expected, proof, proof,
            "valeur de v_stock_bac incorrecte pour B-03")
    return proof, proof


def test_02(conn):
    count = conn.execute("SELECT COUNT(*) FROM v_alertes_stock_bas").fetchone()[0]
    proof = "COUNT(*) = %d" % count
    require(count == 0, "alertes = %d" % count, proof, "une alerte existe alors que le stock est suffisant")
    return "0 alerte", proof


def test_03(conn):
    rows = conn.execute("SELECT code_erreur FROM v_tentatives_refusees").fetchall()
    proof = "lignes = %r" % (rows,)
    require(len(rows) == 1, "lignes = %d" % len(rows), proof, "nombre de tentatives refusées inattendu")
    require(rows[0][0] == "E-BADGE-INCONNU", "code_erreur = %r" % rows[0][0], proof,
            "code d'erreur inattendu")
    return "1 ligne, E-BADGE-INCONNU", proof


def test_04(conn):
    count = conn.execute("SELECT COUNT(*) FROM v_journal").fetchone()[0]
    proof = "COUNT(*) = %d" % count
    require(count == 4, "lignes = %d" % count, proof, "nombre de mouvements au journal inattendu")
    return "4 lignes", proof


def test_05(conn):
    message = expect_error(
        conn,
        "INSERT INTO EVENEMENT (event_id, date_acquisition, date_reception)"
        " VALUES ('MV-20261009-B03-000100', '2026-10-09T13:00:00Z', '2026-10-09T13:00:01Z')",
        (),
        "UNIQUE constraint failed: EVENEMENT.event_id",
    )
    return "rejeté (doublon)", message


def test_06(conn):
    add_event(conn, "T-DOUBLON-MOUVEMENT")
    message = expect_error(
        conn,
        "INSERT INTO MOUVEMENT (event_id, type, user_id, emplacement_id, article_id,"
        " quantite, statut, date_mouvement)"
        " VALUES ('MV-20261009-B03-000100', 'SORTIE', 7, 3, 1, -5, 'CONFIRMÉ',"
        " '2026-10-09T13:00:00Z')",
        (),
        "UNIQUE constraint failed: MOUVEMENT.event_id",
    )
    return "rejeté (event_id déjà utilisé)", message


def test_07(conn):
    message = expect_error(conn, "DELETE FROM MOUVEMENT", (), "append-only")
    return "rejeté", message


def test_08(conn):
    message = expect_error(conn, "DELETE FROM EVENEMENT", (), "append-only")
    return "rejeté", message


def test_09(conn):
    message = expect_error(
        conn,
        "UPDATE EVENEMENT SET code_erreur = 'X' WHERE event_id = 'MV-20261009-B03-000100'",
        (),
        "immuable",
    )
    return "rejeté", message


def test_10(conn):
    message = expect_error(
        conn, "UPDATE MOUVEMENT SET quantite = -10 WHERE mouvement_id = 2", (), "seul le statut"
    )
    return "rejeté", message


def test_11(conn):
    conn.execute("UPDATE MOUVEMENT SET statut = 'CONFIRMÉ' WHERE mouvement_id = 3")
    row = stock_b03(conn)
    proof = "quantite=%r, en_attente_sync=%r" % (row[0], row[1])
    require(row[0] == 145 and row[1] == 0, proof, proof,
            "le passage à CONFIRMÉ n'a pas déplacé les 30 pièces")
    return "quantite=145, en_attente_sync=0", proof


def test_12(conn):
    add_event(conn, "T-SORTIE-POSITIVE")
    message = expect_error(
        conn,
        "INSERT INTO MOUVEMENT (event_id, type, user_id, emplacement_id, article_id,"
        " quantite, statut, date_mouvement)"
        " VALUES ('T-SORTIE-POSITIVE', 'SORTIE', 7, 3, 1, 25, 'CONFIRMÉ',"
        " '2026-10-09T13:00:00Z')",
        (),
        "CHECK constraint failed: ck_mvt_sortie_negative",
    )
    return "rejeté (CHECK)", message


def test_13(conn):
    add_event(conn, "T-REAPPRO-NEGATIVE")
    message = expect_error(
        conn,
        "INSERT INTO MOUVEMENT (event_id, type, user_id, emplacement_id, article_id,"
        " quantite, statut, date_mouvement)"
        " VALUES ('T-REAPPRO-NEGATIVE', 'RÉAPPRO', 7, 3, 1, -10, 'CONFIRMÉ',"
        " '2026-10-09T13:00:00Z')",
        (),
        "CHECK constraint failed: ck_mvt_reappro_retour_positif",
    )
    return "rejeté (CHECK)", message


def test_14(conn):
    add_event(conn, "T-DEPLACEMENT-QTE")
    message_a = expect_error(
        conn,
        "INSERT INTO MOUVEMENT (event_id, type, user_id, emplacement_id, article_id,"
        " quantite, statut, date_mouvement)"
        " VALUES ('T-DEPLACEMENT-QTE', 'DÉPLACEMENT_OUTIL', 7, 2, 2, 1, 'CONFIRMÉ',"
        " '2026-10-09T13:00:00Z')",
        (),
        "CHECK constraint failed: ck_mvt_type_quantite",
    )
    add_event(conn, "T-SORTIE-NULLE")
    message_b = expect_error(
        conn,
        "INSERT INTO MOUVEMENT (event_id, type, user_id, emplacement_id, article_id,"
        " quantite, statut, date_mouvement)"
        " VALUES ('T-SORTIE-NULLE', 'SORTIE', 7, 3, 1, NULL, 'CONFIRMÉ',"
        " '2026-10-09T13:00:00Z')",
        (),
        "CHECK constraint failed: ck_mvt_type_quantite",
    )
    return "2 rejets (CHECK)", message_a + " / " + message_b


def test_15(conn):
    message_a = expect_error(
        conn,
        "INSERT INTO EMPLACEMENT (emplacement_id, code, type, article_id, tare_g, capacite)"
        " VALUES (4, 'B-04', 'BAC', 1, NULL, 100)",
        (),
        "CHECK constraint failed: ck_emplacement_bac",
    )
    message_b = expect_error(
        conn,
        "INSERT INTO ARTICLE (article_id, reference, designation, type, poids_unitaire_g, seuil_bas)"
        " VALUES (3, 'TEST-CONSO', 'Test conso', 'CONSOMMABLE', NULL, 10)",
        (),
        "CHECK constraint failed: ck_article_conso",
    )
    return "2 rejets (CHECK)", message_a + " / " + message_b


def test_16(conn):
    add_event(conn, "T-FK-UTILISATEUR")
    message = expect_error(
        conn,
        "INSERT INTO MOUVEMENT (event_id, type, user_id, emplacement_id, article_id,"
        " quantite, statut, date_mouvement)"
        " VALUES ('T-FK-UTILISATEUR', 'SORTIE', 999, 3, 1, -5, 'CONFIRMÉ',"
        " '2026-10-09T13:00:00Z')",
        (),
        "FOREIGN KEY constraint failed",
    )
    return "rejeté (FK)", message


def test_17(conn):
    add_event(conn, "T-SORTIE-140")
    add_mouvement(conn, "T-SORTIE-140", "SORTIE", quantite=-140)
    rows = conn.execute(
        "SELECT bac, stock, seuil, ecart FROM v_alertes_stock_bas"
    ).fetchall()
    proof = "lignes = %r" % (rows,)
    require(rows == [("B-03", 35, 50, 15)], "lignes = %r" % (rows,), proof,
            "alerte stock bas absente ou valeurs incorrectes")
    return "B-03, stock=35, seuil=50, ecart=15", proof


def test_18(conn):
    badge = hashlib.sha256(b"UID-T09").hexdigest()
    row = conn.execute(
        "SELECT actif FROM UTILISATEUR WHERE badge_uid_hash = ?", (badge,)
    ).fetchone()
    proof = "actif = %r" % (row[0] if row else None,)
    require(row is not None and row[0] == 0, "utilisateur introuvable" if row is None else proof,
            proof, "T-09 devrait avoir un badge révoqué (actif = 0)")
    return "actif=0", proof


def test_19(conn):
    add_event(conn, "T-CORRECTION")
    add_mouvement(conn, "T-CORRECTION", "AJUSTEMENT", user_id=2, quantite=25, corrige_id=2)
    row = stock_b03(conn)
    proof = "quantite=%r" % (row[0],)
    require(row[0] == 200, proof, proof, "la correction de +25 n'a pas porté le stock à 200")
    return "quantite=200", proof


TESTS = [
    (1, "v_stock_bac B-03", "quantite 175, en_attente -30, a_verifier 0, pct 87.5, dernier mouvement SORTIE -30", test_01),
    (2, "v_alertes_stock_bas", "0 ligne au jeu de départ", test_02),
    (3, "v_tentatives_refusees", "1 ligne, code E-BADGE-INCONNU", test_03),
    (4, "v_journal", "4 lignes", test_04),
    (5, "EVENEMENT event_id unique", "rejet du doublon", test_05),
    (6, "MOUVEMENT event_id unique", "rejet d'un 2e mouvement sur le même événement", test_06),
    (7, "DELETE MOUVEMENT", "rejet append-only", test_07),
    (8, "DELETE EVENEMENT", "rejet append-only", test_08),
    (9, "UPDATE EVENEMENT", "rejet immuable", test_09),
    (10, "UPDATE MOUVEMENT quantite", "rejet seul le statut", test_10),
    (11, "UPDATE MOUVEMENT statut", "mouvement 3 confirmé, stock 145, attente 0", test_11),
    (12, "SORTIE positive", "rejet CHECK", test_12),
    (13, "RÉAPPRO négative", "rejet CHECK", test_13),
    (14, "quantité selon le type", "DÉPLACEMENT_OUTIL avec quantité et SORTIE sans quantité rejetés", test_14),
    (15, "contraintes ARTICLE/EMPLACEMENT", "BAC sans tare et CONSOMMABLE sans poids rejetés", test_15),
    (16, "MOUVEMENT user_id inexistant", "rejet clé étrangère", test_16),
    (17, "alerte après SORTIE -140", "B-03 stock 35, seuil 50, ecart 15", test_17),
    (18, "badge révoqué T-09", "actif = 0", test_18),
    (19, "correction AJUSTEMENT +25", "stock confirmé 200", test_19),
]


def escape(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def main():
    results = []
    passed = 0

    with tempfile.TemporaryDirectory(prefix="atelier_baseline_") as baseline_dir:
        baseline_path = os.path.join(baseline_dir, "atelier.db")
        build_database(baseline_path)
        for number, title, expected, func in TESTS:
            conn, tmpdir = fresh_connection(baseline_path)
            try:
                observed, proof = func(conn)
                passed += 1
                correction = "-"
                observed = "PASS — " + observed
            except CheckFail as exc:
                observed = exc.observed
                proof = exc.proof
                correction = exc.correction
            except Exception as exc:  # erreur inattendue : ne jamais masquer un essai
                observed = "exception inattendue"
                proof = "%s: %s" % (type(exc).__name__, exc)
                correction = "exception inattendue pendant l'essai"
            finally:
                conn.close()
                shutil.rmtree(tmpdir, ignore_errors=True)

            results.append((number, title, expected, observed, proof, correction))

    lines = [
        "# Rapport d'essais — AtelierConnect",
        "",
        "Base : `db/schema.sql` + `db/seed.sql` — copie neuve par essai, "
        "`PRAGMA foreign_keys = ON`. `db/atelier.db` n'est pas touchée.",
        "",
        "| Essai | Attendu | Observé | Preuve | Correction |",
        "| --- | --- | --- | --- | --- |",
    ]
    for number, title, expected, observed, proof, correction in results:
        lines.append(
            "| %d. %s | %s | %s | %s | %s |"
            % (number, escape(title), escape(expected), escape(observed),
               escape(proof), escape(correction))
        )
    lines.append("")
    lines.append("%d/%d PASS" % (passed, TOTAL))
    lines.append("")

    with open(REPORT_PATH, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines))

    print("%d/%d PASS — rapport : %s" % (passed, TOTAL, REPORT_PATH))
    return 0 if passed == TOTAL else 1


if __name__ == "__main__":
    sys.exit(main())
