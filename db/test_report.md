# Rapport d'essais — AtelierConnect

Base : `db/schema.sql` + `db/seed.sql` — copie neuve par essai, `PRAGMA foreign_keys = ON`. `db/atelier.db` n'est pas touchée.

| Essai | Attendu | Observé | Preuve | Correction |
| --- | --- | --- | --- | --- |
| 1. v_stock_bac B-03 | quantite 175, en_attente -30, a_verifier 0, pct 87.5, dernier mouvement SORTIE -30 | PASS — quantite=175, en_attente_sync=-30, a_verifier=0, pct_bac=87.5, dernier_mouvement='SORTIE -30 (2026-10-09T11:05:00Z)' | quantite=175, en_attente_sync=-30, a_verifier=0, pct_bac=87.5, dernier_mouvement='SORTIE -30 (2026-10-09T11:05:00Z)' | - |
| 2. v_alertes_stock_bas | 0 ligne au jeu de départ | PASS — 0 alerte | COUNT(*) = 0 | - |
| 3. v_tentatives_refusees | 1 ligne, code E-BADGE-INCONNU | PASS — 1 ligne, E-BADGE-INCONNU | lignes = [('E-BADGE-INCONNU',)] | - |
| 4. v_journal | 4 lignes | PASS — 4 lignes | COUNT(*) = 4 | - |
| 5. EVENEMENT event_id unique | rejet du doublon | PASS — rejeté (doublon) | UNIQUE constraint failed: EVENEMENT.event_id | - |
| 6. MOUVEMENT event_id unique | rejet d'un 2e mouvement sur le même événement | PASS — rejeté (event_id déjà utilisé) | UNIQUE constraint failed: MOUVEMENT.event_id | - |
| 7. DELETE MOUVEMENT | rejet append-only | PASS — rejeté | journal append-only : suppression interdite | - |
| 8. DELETE EVENEMENT | rejet append-only | PASS — rejeté | journal append-only : suppression interdite | - |
| 9. UPDATE EVENEMENT | rejet immuable | PASS — rejeté | événement immuable | - |
| 10. UPDATE MOUVEMENT quantite | rejet seul le statut | PASS — rejeté | seul le statut peut changer | - |
| 11. UPDATE MOUVEMENT statut | mouvement 3 confirmé, stock 145, attente 0 | PASS — quantite=145, en_attente_sync=0 | quantite=145, en_attente_sync=0 | - |
| 12. SORTIE positive | rejet CHECK | PASS — rejeté (CHECK) | CHECK constraint failed: ck_mvt_sortie_negative | - |
| 13. RÉAPPRO négative | rejet CHECK | PASS — rejeté (CHECK) | CHECK constraint failed: ck_mvt_reappro_retour_positif | - |
| 14. quantité selon le type | DÉPLACEMENT_OUTIL avec quantité et SORTIE sans quantité rejetés | PASS — 2 rejets (CHECK) | CHECK constraint failed: ck_mvt_type_quantite / CHECK constraint failed: ck_mvt_type_quantite | - |
| 15. contraintes ARTICLE/EMPLACEMENT | BAC sans tare et CONSOMMABLE sans poids rejetés | PASS — 2 rejets (CHECK) | CHECK constraint failed: ck_emplacement_bac / CHECK constraint failed: ck_article_conso | - |
| 16. MOUVEMENT user_id inexistant | rejet clé étrangère | PASS — rejeté (FK) | FOREIGN KEY constraint failed | - |
| 17. alerte après SORTIE -140 | B-03 stock 35, seuil 50, ecart 15 | PASS — B-03, stock=35, seuil=50, ecart=15 | lignes = [('B-03', 35, 50, 15)] | - |
| 18. badge révoqué T-09 | actif = 0 | PASS — actif=0 | actif = 0 | - |
| 19. correction AJUSTEMENT +25 | stock confirmé 200 | PASS — quantite=200 | quantite=200 | - |

19/19 PASS
