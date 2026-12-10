-- Stock baseline = first AJUSTEMENT movement per bin; stock is never stored, only computed.
-- AtelierConnect : schéma SQLite (7 tables du carnet de projet RFID)
-- Portable vers PostgreSQL : remplacer INTEGER PRIMARY KEY par GENERATED ... AS IDENTITY
-- et les triggers par des fonctions plpgsql.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS ROLE (
    role_id      INTEGER PRIMARY KEY,
    nom          TEXT NOT NULL UNIQUE,
    permissions  TEXT NOT NULL            -- liste séparée par des virgules (types de mouvement + droits)
);

CREATE TABLE IF NOT EXISTS UTILISATEUR (
    user_id         INTEGER PRIMARY KEY,
    nom             TEXT NOT NULL,
    badge_uid_hash  TEXT NOT NULL UNIQUE, -- SHA-256 de l'UID, jamais l'UID en clair
    role_id         INTEGER NOT NULL REFERENCES ROLE(role_id),
    actif           INTEGER NOT NULL DEFAULT 1 CHECK (actif IN (0,1))   -- badge révoqué = 0
);

CREATE TABLE IF NOT EXISTS ARTICLE (
    article_id       INTEGER PRIMARY KEY,
    reference        TEXT NOT NULL UNIQUE,
    designation      TEXT NOT NULL,
    type             TEXT NOT NULL CHECK (type IN ('CONSOMMABLE','OUTIL')),
    poids_unitaire_g REAL,                -- consommables seulement
    seuil_bas        INTEGER,             -- consommables seulement
    -- A. un consommable doit avoir un poids unitaire et un seuil bas
    CONSTRAINT ck_article_conso CHECK (
        type <> 'CONSOMMABLE'
        OR (poids_unitaire_g IS NOT NULL AND seuil_bas IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS EMPLACEMENT (
    emplacement_id INTEGER PRIMARY KEY,
    code           TEXT NOT NULL UNIQUE,  -- ex. B-03
    type           TEXT NOT NULL CHECK (type IN ('BAC','ZONE','COFFRE')),
    article_id     INTEGER REFERENCES ARTICLE(article_id),   -- bacs seulement
    tare_g         REAL,                                     -- bacs seulement
    capacite       INTEGER,               -- B. capacité du bac en pièces (pour le pourcentage à l'écran)
    -- B. un bac doit référencer un article et une tare
    CONSTRAINT ck_emplacement_bac CHECK (
        type <> 'BAC'
        OR (article_id IS NOT NULL AND tare_g IS NOT NULL)
    )
);

-- Journal brut des messages reçus : preuve + anti-doublon
CREATE TABLE IF NOT EXISTS EVENEMENT (
    event_id         TEXT PRIMARY KEY,    -- ex. MV-20261009-B03-000123
    source_id        TEXT,
    uid_hash         TEXT,
    masse_avant_g    REAL,
    masse_apres_g    REAL,
    date_acquisition TEXT NOT NULL,       -- ISO 8601 UTC
    source_temps     TEXT CHECK (source_temps IN ('NTP','local') OR source_temps IS NULL),
    date_reception   TEXT NOT NULL,
    code_erreur      TEXT
);

-- Source unique de vérité du stock
CREATE TABLE IF NOT EXISTS MOUVEMENT (
    mouvement_id   INTEGER PRIMARY KEY,
    event_id       TEXT NOT NULL UNIQUE REFERENCES EVENEMENT(event_id),
    type           TEXT NOT NULL CHECK (type IN ('SORTIE','RETOUR','RÉAPPRO','AJUSTEMENT','DÉPLACEMENT_OUTIL')),
    user_id        INTEGER NOT NULL REFERENCES UTILISATEUR(user_id),
    emplacement_id INTEGER NOT NULL REFERENCES EMPLACEMENT(emplacement_id),
    article_id     INTEGER NOT NULL REFERENCES ARTICLE(article_id),
    quantite       INTEGER,               -- signé ; NULL pour un déplacement d'outil
    statut         TEXT NOT NULL CHECK (statut IN ('CONFIRMÉ','NON_SYNCHRONISÉ','À_VÉRIFIER','REJETÉ')),
    corrige_id     INTEGER REFERENCES MOUVEMENT(mouvement_id),
    date_mouvement TEXT NOT NULL,
    valide_par     INTEGER REFERENCES UTILISATEUR(user_id),  -- C. qui a approuvé un ajustement > 5 %
    date_validation TEXT,                                    -- C. horodatage ISO 8601 UTC de cette approbation
    -- C. un déplacement d'outil n'a pas de quantité ; tout autre mouvement en a une
    CONSTRAINT ck_mvt_type_quantite CHECK (
        (type = 'DÉPLACEMENT_OUTIL' AND quantite IS NULL)
        OR (type <> 'DÉPLACEMENT_OUTIL' AND quantite IS NOT NULL)
    ),
    -- C. une sortie est toujours négative
    CONSTRAINT ck_mvt_sortie_negative CHECK (type <> 'SORTIE' OR quantite < 0),
    -- C. une réappro ou un retour est toujours positif
    CONSTRAINT ck_mvt_reappro_retour_positif CHECK (
        type NOT IN ('RÉAPPRO','RETOUR') OR quantite > 0
    ),
    -- C. seul un ajustement peut être validé
    CONSTRAINT ck_mvt_valide_par CHECK (valide_par IS NULL OR type = 'AJUSTEMENT')
);

CREATE INDEX IF NOT EXISTS ix_mvt_emplacement ON MOUVEMENT(emplacement_id, date_mouvement);
CREATE INDEX IF NOT EXISTS ix_mvt_user        ON MOUVEMENT(user_id, date_mouvement);

-- Rien n'est effacé : une correction est un nouveau mouvement (corrige_id).
-- Seul le statut d'un mouvement peut évoluer (ex. À_VÉRIFIER -> CONFIRMÉ après comptage).
-- valide_par et date_validation restent modifiables (approbation ultérieure du responsable).
CREATE TRIGGER IF NOT EXISTS mouvement_no_delete BEFORE DELETE ON MOUVEMENT
BEGIN SELECT RAISE(ABORT, 'journal append-only : suppression interdite'); END;

CREATE TRIGGER IF NOT EXISTS mouvement_statut_seul BEFORE UPDATE ON MOUVEMENT
WHEN NEW.mouvement_id IS NOT OLD.mouvement_id OR NEW.event_id IS NOT OLD.event_id
  OR NEW.type IS NOT OLD.type OR NEW.user_id IS NOT OLD.user_id
  OR NEW.emplacement_id IS NOT OLD.emplacement_id OR NEW.article_id IS NOT OLD.article_id
  OR NEW.quantite IS NOT OLD.quantite
  OR NEW.corrige_id IS NOT OLD.corrige_id OR NEW.date_mouvement IS NOT OLD.date_mouvement
BEGIN SELECT RAISE(ABORT, 'seul le statut peut changer'); END;

CREATE TRIGGER IF NOT EXISTS evenement_no_delete BEFORE DELETE ON EVENEMENT
BEGIN SELECT RAISE(ABORT, 'journal append-only : suppression interdite'); END;

CREATE TRIGGER IF NOT EXISTS evenement_no_update BEFORE UPDATE ON EVENEMENT
BEGIN SELECT RAISE(ABORT, 'événement immuable'); END;

-- ---------- Vues (le stock n'est jamais stocké, il est calculé) ----------

-- Écran « Stock par bac »
CREATE VIEW IF NOT EXISTS v_stock_bac AS
SELECT e.emplacement_id,
       e.code AS bac,
       e.capacite,
       a.reference,
       a.designation,
       a.seuil_bas,
       COALESCE(SUM(CASE WHEN m.statut = 'CONFIRMÉ'        THEN m.quantite END), 0) AS quantite,
       COALESCE(SUM(CASE WHEN m.statut = 'NON_SYNCHRONISÉ' THEN m.quantite END), 0) AS en_attente_sync,
       COALESCE(SUM(CASE WHEN m.statut = 'À_VÉRIFIER'      THEN m.quantite END), 0) AS a_verifier,
       CASE WHEN e.capacite IS NULL OR e.capacite = 0 THEN NULL
            ELSE ROUND(100.0 * COALESCE(SUM(CASE WHEN m.statut = 'CONFIRMÉ' THEN m.quantite END), 0)
                       / e.capacite, 1)
       END AS pct_bac,
       (SELECT m2.type || ' ' || COALESCE(m2.quantite, '') || ' (' || m2.date_mouvement || ')'
          FROM MOUVEMENT m2
         WHERE m2.emplacement_id = e.emplacement_id
         ORDER BY m2.date_mouvement DESC, m2.mouvement_id DESC LIMIT 1) AS dernier_mouvement
FROM EMPLACEMENT e
JOIN ARTICLE a ON a.article_id = e.article_id
LEFT JOIN MOUVEMENT m ON m.emplacement_id = e.emplacement_id
WHERE e.type = 'BAC'
GROUP BY e.emplacement_id, e.code, e.capacite, a.reference, a.designation, a.seuil_bas;

-- Écran « Journal des mouvements » (filtrer par bac, personne, date)
CREATE VIEW IF NOT EXISTS v_journal AS
SELECT m.mouvement_id, m.date_mouvement, m.type, m.statut,
       a.reference AS article, e.code AS lieu, m.quantite,
       u.nom AS auteur, ev.code_erreur, m.corrige_id
FROM MOUVEMENT m
JOIN UTILISATEUR u ON u.user_id = m.user_id
JOIN ARTICLE a     ON a.article_id = m.article_id
JOIN EMPLACEMENT e ON e.emplacement_id = m.emplacement_id
JOIN EVENEMENT ev  ON ev.event_id = m.event_id;

-- Écran « Alertes stock bas »
CREATE VIEW IF NOT EXISTS v_alertes_stock_bas AS
SELECT bac, reference AS article, quantite AS stock, seuil_bas AS seuil,
       seuil_bas - quantite AS ecart
FROM v_stock_bac
WHERE seuil_bas IS NOT NULL AND quantite < seuil_bas;

-- Tentatives sans mouvement (badge inconnu, révoqué...) : preuve pour les essais
CREATE VIEW IF NOT EXISTS v_tentatives_refusees AS
SELECT ev.date_reception, ev.event_id, ev.source_id, ev.code_erreur
FROM EVENEMENT ev
LEFT JOIN MOUVEMENT m ON m.event_id = ev.event_id
WHERE m.mouvement_id IS NULL;
