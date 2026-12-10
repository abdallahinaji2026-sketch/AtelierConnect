# AtelierConnect — base SQLite

## Construire
```
rm -f db/atelier.db
sqlite3 db/atelier.db < db/schema.sql
sqlite3 db/atelier.db < db/seed.sql
```
PowerShell : `sqlite3 db/atelier.db ".read db/schema.sql"` puis `".read db/seed.sql"`.

## Tester
```
python db/run_tests.py
```
Rapport `db/test_report.md` ; sortie 1 si échec ; la base est reconstruite si absente.

## Hypothèses
- schema_original.sql recopié dans db/ (l'ancienne copie racine est dans archive/).
- date_mouvement = date_acquisition ; date_reception = acquisition + 1 s sauf E3 (11:40:00Z).
- E4/E5 sans source_temps explicite : NTP. uid_hash E1/E2/E3/E5 = badge de l'utilisateur acteur.
- capacite seulement pour les bacs (NULL ailleurs).
- Table OUTIL absente de schema.sql : DÉPLACEMENT_OUTIL n'a pas d'outil_id, article_id identifie l'outil.
  ATTENTION : bridge.py et app.py ont besoin de OUTIL (tag RFID + état au_coffre/sorti).
  `python seed.py` la recrée (CREATE TABLE IF NOT EXISTS) : lancez-le après schema.sql + seed.sql.
- CHECK nommées ck_* pour des messages d'erreur explicites ; pct_bac sur stock CONFIRMÉ (NULL si capacite NULL/0).
- seed.sql non idempotent : rejouer sur une base neuve.
