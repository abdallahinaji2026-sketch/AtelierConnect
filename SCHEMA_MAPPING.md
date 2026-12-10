# AtelierConnect — design to real DB mapping

## Mapping

| Design entity | Real table | Key columns |
|---|---|---|
| ROLE | `ROLE` | `role_id` PK, `nom`, `permissions` |
| UTILISATEUR | `UTILISATEUR` | `user_id` PK, `nom`, `badge_uid_hash` (SHA-256), `role_id` FK→ROLE, `actif` |
| ARTICLE | `ARTICLE` | `article_id` PK, `reference`, `designation`, `type` (CONSOMMABLE/OUTIL), `poids_unitaire_g`, `seuil_bas` |
| EMPLACEMENT | `EMPLACEMENT` | `emplacement_id` PK, `code`, `type` (BAC/ZONE/COFFRE), `article_id` FK→ARTICLE, `tare_g`, `capacite` |
| OUTIL | `OUTIL` | `outil_id` PK, `article_id` FK→ARTICLE, `tag_uid`, `emplacement_id` FK→EMPLACEMENT, `etat` (au_coffre/sorti/archivé) |
| EVENEMENT | `EVENEMENT` | `event_id` PK, `source_id` (device), `uid_hash`, `date_acquisition`, `date_reception`, `code_erreur` |
| MOUVEMENT | `MOUVEMENT` | `mouvement_id` PK, `event_id` FK→EVENEMENT, `type`, `user_id` FK→UTILISATEUR, `emplacement_id` FK→EMPLACEMENT, `article_id` FK→ARTICLE, `quantite`, `statut`, `date_mouvement`, `corrige_id` FK→MOUVEMENT, `valide_par` FK→UTILISATEUR |

## Where things are stored (not obvious)

- **Scan type** (user badge vs tool scan): encoded as a prefix in `EVENEMENT.event_id` → `SCAN|<device>|<id>`. There is no `type` column.
- **Result**: `EVENEMENT.code_erreur` → `NULL` = ok, `unknown_tag`, `badge_revoked`, `movement_error`.
- **Tool movements**: rows in `MOUVEMENT` with `type = 'DÉPLACEMENT_OUTIL'` and `quantite = NULL`. Direction (checkout/return) is inferred from `OUTIL.etat` transitions; `MOUVEMENT` has no direction column.
- **Tool state**: `OUTIL.etat` toggles `au_coffre` ↔ `sorti`.

## ER diagram (real DB)

```mermaid
erDiagram
    ROLE ||--o{ UTILISATEUR : "role_id"
    ARTICLE ||--o{ EMPLACEMENT : "article_id (bacs)"
    ARTICLE ||--o{ OUTIL : "article_id"
    ARTICLE ||--o{ MOUVEMENT : "article_id"
    EMPLACEMENT ||--o{ OUTIL : "emplacement_id"
    EMPLACEMENT ||--o{ MOUVEMENT : "emplacement_id"
    UTILISATEUR ||--o{ MOUVEMENT : "user_id"
    UTILISATEUR ||--o{ MOUVEMENT : "valide_par"
    EVENEMENT ||--|| MOUVEMENT : "event_id"
    MOUVEMENT ||--o{ MOUVEMENT : "corrige_id"
```
