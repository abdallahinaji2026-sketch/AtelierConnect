-- AtelierConnect : jeu de données de démonstration / essais
-- À exécuter après db/schema.sql. Dates ISO 8601 UTC, identifiants explicites.

PRAGMA foreign_keys = ON;

BEGIN TRANSACTION;

-- ---------- Rôles ----------
INSERT INTO ROLE (role_id, nom, permissions) VALUES
    (1, 'technicien', 'SORTIE,RETOUR'),
    (2, 'magasinier', 'RÉAPPRO,AJUSTEMENT,SORTIE,RETOUR'),
    (3, 'responsable', 'VALIDER_AJUSTEMENT,ENREGISTRER_BADGE');

-- ---------- Utilisateurs (hash SHA-256 des UID, jamais l'UID en clair) ----------
INSERT INTO UTILISATEUR (user_id, nom, badge_uid_hash, role_id, actif) VALUES
    (1, 'M-01', '8c98ac8105476adf974717cf00817db5987a2dd2be094d6b466798b1810f24c0', 2, 1),
    (2, 'R-01', '36ff1408f656308d0db7b5066b8d5b844f6964954e2fb76fe70718d21df55c4c', 3, 1),
    (7, 'T-07', '2045f7d49c3d2abf93025ed345f387626b313cb701f7c8697f2df6aa4e2534e8', 1, 1),
    (9, 'T-09', 'd6e713a4f19e3b79a9001b4650d106876d53c1179af259094ae84589829f7dbc', 1, 0);

-- ---------- Articles ----------
INSERT INTO ARTICLE (article_id, reference, designation, type, poids_unitaire_g, seuil_bas) VALUES
    (1, 'VIS-M6-20', 'Vis M6x20', 'CONSOMMABLE', 4.0, 50),
    (2, 'CLE-DYN-01', 'Clé dynamométrique', 'OUTIL', NULL, NULL);

-- ---------- Emplacements ----------
INSERT INTO EMPLACEMENT (emplacement_id, code, type, article_id, tare_g, capacite) VALUES
    (1, 'C-01', 'COFFRE', NULL, NULL, NULL),
    (2, 'Z-02', 'ZONE', NULL, NULL, NULL),
    (3, 'B-03', 'BAC', 1, 350, 200);

-- ---------- Outils (suivis via ARTICLE de type OUTIL) ----------
-- Table OUTIL supprimée : les déplacements d'outil restent tracés dans MOUVEMENT
-- via article_id + emplacement_id, sans quantité.

-- ---------- E1 : ajustement initial (base de stock) ----------
INSERT INTO EVENEMENT (event_id, source_id, uid_hash, masse_avant_g, masse_apres_g,
                       date_acquisition, source_temps, date_reception, code_erreur) VALUES
    ('MV-20261009-B03-000100', 'L01',
     '8c98ac8105476adf974717cf00817db5987a2dd2be094d6b466798b1810f24c0',
     350, 1150, '2026-10-09T08:00:00Z', 'NTP', '2026-10-09T08:00:01Z', NULL);

INSERT INTO MOUVEMENT (mouvement_id, event_id, type, user_id, emplacement_id, article_id,
                       quantite, statut, corrige_id, date_mouvement,
                       valide_par, date_validation) VALUES
    (1, 'MV-20261009-B03-000100', 'AJUSTEMENT', 1, 3, 1,
     200, 'CONFIRMÉ', NULL, '2026-10-09T08:00:00Z',
     2, '2026-10-09T08:05:00Z');

-- ---------- E2 : sortie confirmée ----------
INSERT INTO EVENEMENT (event_id, source_id, uid_hash, masse_avant_g, masse_apres_g,
                       date_acquisition, source_temps, date_reception, code_erreur) VALUES
    ('MV-20261009-B03-000123', 'L01',
     '2045f7d49c3d2abf93025ed345f387626b313cb701f7c8697f2df6aa4e2534e8',
     1150, 1050, '2026-10-09T10:42:07Z', 'NTP', '2026-10-09T10:42:08Z', NULL);

INSERT INTO MOUVEMENT (mouvement_id, event_id, type, user_id, emplacement_id, article_id,
                       quantite, statut, corrige_id, date_mouvement,
                       valide_par, date_validation) VALUES
    (2, 'MV-20261009-B03-000123', 'SORTIE', 7, 3, 1,
     -25, 'CONFIRMÉ', NULL, '2026-10-09T10:42:07Z',
     NULL, NULL);

-- ---------- E3 : sortie non synchronisée (horloge locale) ----------
INSERT INTO EVENEMENT (event_id, source_id, uid_hash, masse_avant_g, masse_apres_g,
                       date_acquisition, source_temps, date_reception, code_erreur) VALUES
    ('MV-20261009-B03-000124', 'L01',
     '2045f7d49c3d2abf93025ed345f387626b313cb701f7c8697f2df6aa4e2534e8',
     1050, 930, '2026-10-09T11:05:00Z', 'local', '2026-10-09T11:40:00Z', NULL);

INSERT INTO MOUVEMENT (mouvement_id, event_id, type, user_id, emplacement_id, article_id,
                       quantite, statut, corrige_id, date_mouvement,
                       valide_par, date_validation) VALUES
    (3, 'MV-20261009-B03-000124', 'SORTIE', 7, 3, 1,
     -30, 'NON_SYNCHRONISÉ', NULL, '2026-10-09T11:05:00Z',
     NULL, NULL);

-- ---------- E4 : badge inconnu, aucun mouvement ----------
INSERT INTO EVENEMENT (event_id, source_id, uid_hash, masse_avant_g, masse_apres_g,
                       date_acquisition, source_temps, date_reception, code_erreur) VALUES
    ('EV-20261009-B03-000125', 'L01',
     '1a63df6d6e8d31343e0a4b9ab01015062ed17530bd1245b85dc402bcdd420e8a',
     NULL, NULL, '2026-10-09T11:50:00Z', 'NTP', '2026-10-09T11:50:01Z', 'E-BADGE-INCONNU');

-- ---------- E5 : déplacement d'outil (quantité NULL) ----------
INSERT INTO EVENEMENT (event_id, source_id, uid_hash, masse_avant_g, masse_apres_g,
                       date_acquisition, source_temps, date_reception, code_erreur) VALUES
    ('MV-20261009-C01-000126', 'L01',
     '2045f7d49c3d2abf93025ed345f387626b313cb701f7c8697f2df6aa4e2534e8',
     NULL, NULL, '2026-10-09T12:00:00Z', 'NTP', '2026-10-09T12:00:01Z', NULL);

INSERT INTO MOUVEMENT (mouvement_id, event_id, type, user_id, emplacement_id, article_id,
                       quantite, statut, corrige_id, date_mouvement,
                       valide_par, date_validation) VALUES
    (4, 'MV-20261009-C01-000126', 'DÉPLACEMENT_OUTIL', 7, 2, 2,
     NULL, 'CONFIRMÉ', NULL, '2026-10-09T12:00:00Z',
     NULL, NULL);

COMMIT;
