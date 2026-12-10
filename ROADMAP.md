# AtelierConnect — état réel et prochaines étapes

## Fonctionnalités présentes (décembre 2026)

- Dashboard Streamlit avec données lues en mode SQLite read-only, alarmes,
  personnes, historique, rapports, consommables et page technique.
- Le simulateur de lecteur est présent dans le code, mais désactivé par défaut
  (`enable_simulator = false` dans la configuration locale actuelle).
- Administration par allowlist OIDC, pas par PIN : badges ajoutés/révoqués,
  outils enregistrés et état de maintenance envoyé au bridge par MQTT.
- Réinitialisation de démonstration désactivée par défaut
  (`allow_demo_reset = false`).
- ESP32/RC522 : ACK corrélé à l'ID en attente, retours LED sur GPIO 2, buzzer
  optionnel désactivé par défaut, file FIFO LittleFS plafonnée à 200 événements,
  rejeu séquentiel après ACK et reconnexion avec backoff. Le temps passé hors
  tension ne peut pas être reconstitué.
- Le firmware publie son état toutes les 30 s; le bridge conserve les statuts
  et marque un lecteur silencieux après 60 s.
- Checkout/retour après badge actif puis scan outil dans la fenêtre
  `RECENT_USER_SECONDS`; le bridge applique `SORTIE` et `RETOUR` depuis
  `ROLE.permissions` et journalise les refus.
- Qwen via Ollama répond aux questions limitées au stock bas et aux outils en
  retard; les réponses montrent l’instantané DB utilisé.
- `scripts/start_demo.ps1` démarre le service Mosquitto s'il est arrêté, affiche
  l'URL du dashboard et lance `run_demo.py`. Il ne lance pas le notifier ni le
  simulateur et ne remplace pas une vérification d'état complète.
- Technique affiche l'état des lecteurs et la latence moyenne/maximale des
  50 événements récents ayant un horodatage de scan exploitable. Supervision
  permet de sélectionner un outil et de lire son historique d'emprunt.
- Le notifier accepte `--test`; Firebase reste prioritaire et Telegram peut
  prendre le relais avec `TELEGRAM_BOT_TOKEN` et `TELEGRAM_CHAT_ID` définis dans
  l'environnement.

## Résultats de tests observés

- Suite Python : **65 tests passés** après les changements de notifier,
  permissions, âge des événements, latence et historique des outils.
- `db/run_tests.py` génère maintenant une base temporaire depuis
  `db/schema.sql` + `db/seed.sql` pour chaque essai; il ne lit ni ne modifie
  `db/atelier.db`. Résultat observé après isolation : **19/19 essais DB**.
- Le flux `fake_device.py` a reçu **5/5 ACK** sur un broker local isolé et une
  copie temporaire de la DB : badge, checkout, retour, tag inconnu et doublon.
  Le doublon n’a pas ajouté de ligne. Ce test ne valide ni le broker réel ni le
  matériel ESP32.
- Si Firebase n'est pas configuré, le notifier s'arrête avec un message clair,
  sauf si les deux variables Telegram sont définies. Les envois réels ne sont
  pas validés par les tests automatisés; ceux-ci mockent l'appel réseau.

## Prochaines étapes prioritaires

1. **Valider sur l’ESP32 réel.** Exécuter le test d’acceptation documenté dans
   `esp32/README.md` : couper le Wi-Fi, scanner trois tags, reconnecter, puis
   confirmer l’ordre, l’unicité des événements et l’absence de mouvements en
   double. Vérifier également les ACK LED, le LWT et les rapports de santé.
2. **Répéter le démarrage à froid.** Tester `.\scripts\start_demo.ps1` sur la
   machine de démonstration et confirmer le broker, le bridge et l’URL. Le
   script n’effectue pas encore une sonde complète de disponibilité.
3. **Vérifier la livraison des notifications.** `--test` est couvert avec un
   réseau simulé; tester Firebase ou Telegram uniquement avec des identifiants
   de démonstration configurés dans l’environnement.
4. **Contrôler la configuration Mosquitto effective.** Vérifier bind, ACL,
   authentification et secrets sur la machine cible. TLS n’est pas implémenté;
   l’UID RFID haché ne constitue pas une authentification forte.

## Améliorations hors démonstration

- Ajouter un relais/servo pour verrouiller physiquement le coffre.
- Ajouter un OLED ou activer un buzzer sur une broche appropriée si souhaité.
- Ajouter HX711 et cellule de charge pour automatiser le comptage d’un bac.
- Évaluer une direction sortie/retour explicite dans le modèle; ne pas modifier
  le schéma dans le cadre de la présente fiabilisation.
- Préparer une vidéo de secours et expliquer les limites des badges RFID.

## Si le temps est court

Priorité : test physique de la file offline/ACK, démarrage à froid, puis
vérification de la configuration Mosquitto et vidéo de secours. Les tests
automatisés ne remplacent pas la validation du lecteur réel.
