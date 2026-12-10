# AtelierConnect — preuves pour la grille d'évaluation

Ce guide renvoie aux preuves présentes dans le dépôt et distingue le code livré
des essais réellement effectués. Une fonctionnalité écrite dans le firmware
n'est pas, à elle seule, une validation sur la carte physique.

| Critère | Preuves dans le dépôt | État à annoncer honnêtement |
|---|---|---|
| Pertinence industrielle (/1) | `README.md` décrit le suivi RFID des outils et consommables d'un atelier; `PRESENTATION.md` décrit le parcours d'emprunt et de retour. | Le besoin couvert est le suivi des prêts, retours et niveaux de stock. Présenter cette valeur avec un scénario concret de l'atelier. |
| Conception et architecture (/2) | `architecture.png`, `docs/er.mmd`, `SCHEMA_MAPPING.md`, `README.md`; composants dans `esp32/`, `bridge.py`, `app.py` et `mosquitto/`. | Architecture ESP32/RC522 → MQTT → bridge Python → SQLite → Streamlit documentée. Expliquer le rôle du bridge comme écrivain unique de la base. |
| Maquette physique (/3) | `esp32/atelier_esp32/atelier_esp32.ino` et la procédure détaillée `esp32/BENCH_TEST.md`. | Le firmware et les essais attendus sont documentés. Les clignotements, la lecture RFID et le rejeu hors ligne doivent être montrés sur la vraie carte; le dossier ne prouve pas à lui seul ces essais physiques. |
| Communication IoT (/2) | `bridge.py`, le firmware, `mosquitto/mosquitto.conf.example` et `mosquitto/acl.example`. `ROADMAP.md` consigne le test logiciel isolé du flux simulé (5/5 ACK). | Les échanges MQTT, les ACK et la déduplication sont implémentés. Le test du broker réel et le test matériel restent distincts du test logiciel rapporté. |
| Base de données (/1) | `db/schema.sql`, `db/schema_original.sql`, `db/seed.sql`, `docs/er.mmd`, `db/run_tests.py` et `db/test_report.md`. | Modèle relationnel, contraintes et journal append-only documentés; le rapport de tests DB indique 19/19 essais réussis. La base locale contenant des données n'est pas publiée. |
| Application (/3) | `app.py`, `dash_data.py`, `ai_assistant.py`, `tests/` et la table des pages dans `README.md`. | Montrer Supervision, Personnes, Historique, Rapports, Consommables, Assistant IA, Admin et Technique. Qwen/Ollama est optionnel et local; ne pas le présenter comme un service distant déployé. |
| Sécurité (/2) | `SECURITY.md`, `.streamlit/secrets.toml.example`, `esp32/atelier_esp32/secrets.h.example` et les exemples d'ACL Mosquitto. | Authentification OIDC et séparation des ACL sont documentées. Limites à reconnaître : MQTT sur le LAN n'est pas chiffré par TLS dans cette configuration, et un UID RFID peut être cloné. Les secrets réels ne sont pas dans le dépôt. |
| Tests et déploiement (/1) | `tests/`, `db/test_report.md`, les résultats consignés dans `ROADMAP.md` et `scripts/start_demo.ps1`. | Les rapports existants indiquent 65 tests Python, 19 essais DB et 5 ACK du test logiciel isolé. Le script lance la démo localement; aucun déploiement de production ni validation matérielle complète n'est attesté ici. |
| Travail collaboratif (/1) | Dépôt GitHub public, documentation, tests et historique Git consultable. | Le dépôt facilite la revue, mais son historique actuel ne démontre pas encore une répartition de travail entre plusieurs personnes. Pour prouver la collaboration, utiliser des issues, branches et pull requests réelles avec les contributions de l'équipe; ne pas inventer d'historique. |
| Présentation et démonstration (/1) | `PRESENTATION.md` et `esp32/BENCH_TEST.md`. | Suivre un scénario de bout en bout et annoncer clairement si le lecteur physique est connecté. Le script de présentation dans le dépôt est un support de démonstration, pas une preuve de fonctionnement matériel. |
| Maîtrise technique individuelle (/3) | Points d'entrée : firmware (`esp32/atelier_esp32/atelier_esp32.ino`), traitement MQTT (`bridge.py`), modèle (`db/schema.sql`) et interface (`app.py`). | Être capable d'expliquer le trajet d'un scan jusqu'au mouvement SQLite puis à l'ACK, la déduplication par `event_id`, les permissions de rôle et les limites de sécurité/hardware. |

## Parcours oral conseillé

1. Présenter le problème atelier et l'architecture sur `architecture.png`.
2. Scanner un badge actif puis un outil; montrer l'emprunt et son historique.
3. Scanner un tag inconnu et expliquer le code de refus et l'ACK.
4. Montrer dans Technique les lecteurs et la latence, puis consulter le schéma.
5. Présenter `SECURITY.md` et `db/test_report.md`; distinguer les essais logiciels des essais sur carte.
6. Terminer par les limites encore ouvertes dans `ROADMAP.md`, notamment la validation du rejeu après coupure Wi-Fi sur matériel réel.
