# Checklist de test sur banc — AtelierConnect

À faire avec un badge et un tag de test, un ESP32/RC522, et le broker de la
démonstration. Ne pas utiliser un badge réel ni faire le test hors ligne pendant
une démonstration en cours. Les contrôles ci-dessous restent à valider sur la
carte physique.

## Démarrer la démonstration

Depuis la racine du projet, dans PowerShell :

```powershell
.\scripts\start_demo.ps1
```

Le script démarre le service Mosquitto s'il est arrêté, puis `run_demo.py`.
Ouvrir <http://localhost:8501>. Arrêter la démonstration avec `Ctrl+C` dans
cette fenêtre avant d'effectuer une remise à zéro.

## Vérifications sur la carte

1. **Flasher et ouvrir le moniteur série**
   - **À faire :** connecter la carte. Depuis la racine du projet, relever le
     port et téléverser le firmware :
     ```powershell
     $cli = Join-Path $env:LOCALAPPDATA 'Programs\arduino-cli\arduino-cli.exe'
     & $cli board list
     & $cli compile --fqbn esp32:esp32:esp32 .\esp32\atelier_esp32
     & $cli upload -p COMx --fqbn esp32:esp32:esp32 .\esp32\atelier_esp32
     & $cli monitor -p COMx --config baudrate=115200
     ```
     Remplacer `COMx` par le port réel. La compilation utilise le `secrets.h`
     local de la carte; ne pas le copier dans les journaux ou dans Git.
   - **Je dois voir :** le téléversement se terminer sans erreur, puis les
     messages de démarrage et de connexion Wi-Fi/MQTT dans le moniteur série.
   - **Si non :** vérifier le port, le câble USB, la sélection `ESP32 Dev
     Module` et la configuration locale; ne pas publier les fichiers secrets.

2. **Tag inconnu**
   - **À faire :** présenter un tag RFID qui n'est pas enregistré.
   - **Je dois voir :** trois clignotements rapides sur GPIO 2; le moniteur
     série affiche le statut ACK `unknown_tag`, et l'événement apparaît dans
     l'historique comme refusé.
   - **Si non :** vérifier que le bridge est connecté au broker et que le tag
     n'est pas enregistré; rechercher l'ACK correspondant à l'événement sans
     afficher ni partager d'identifiants.

3. **Emprunt (checkout)**
   - **À faire :** présenter un badge actif autorisé, puis le tag d'un outil
     connu dans les 60 secondes.
   - **Je dois voir :** un long clignotement après l'ACK `ok`; l'outil passe à
     « sorti » dans Supervision et le mouvement est attribué au porteur.
   - **Si non :** vérifier que le badge est actif, que son rôle permet `SORTIE`,
     que l'outil est connu et que le scan arrive dans la fenêtre de 60 secondes.

4. **Retour du même outil**
   - **À faire :** dans la fenêtre de 60 secondes, présenter à nouveau le tag du
     même outil.
   - **Je dois voir :** un ACK `ok`, un long clignotement et l'outil de nouveau
     « au coffre »; son historique contient l'emprunt et le retour.
   - **Si non :** vérifier que le premier emprunt a bien été enregistré et que
     le badge autorisé a été présenté avant le scan de retour.

5. **File hors ligne et rejeu**
   - **À faire :** couper le Wi-Fi de l'appareil (par exemple, désactiver son
     point d'accès), scanner trois tags différents, puis rétablir le Wi-Fi.
   - **Je dois voir :** la file reste en attente hors ligne; après reconnexion,
     les trois événements originaux arrivent dans l'ordre, chacun une seule
     fois dans `EVENEMENT`, sans mouvement en double.
   - **Si non :** laisser la carte et le bridge en marche, noter les messages
     série et comparer les IDs d'événement à l'historique avant de réessayer.
     Cette étape valide le comportement réel du lecteur, du Wi-Fi et du broker;
     le test logiciel seul ne la remplace pas.

6. **Persistance après redémarrage hors ligne**
   - **À faire :** Wi-Fi toujours coupé, scanner un tag puis redémarrer la carte
     sans effacer/reformater LittleFS; rétablir ensuite le Wi-Fi.
   - **Je dois voir :** l'événement en attente survit au redémarrage et est
     envoyé une fois après reconnexion.
   - **Si non :** vérifier les messages LittleFS au démarrage et éviter de
     reflasher avec effacement complet pendant ce test; un effacement de la
     partition efface aussi la file.

7. **Alerte lecteur débranché**
   - **À faire :** carte en ligne, attendre un rapport de santé, puis débrancher
     l'ESP32. Ouvrir Supervision.
   - **Je dois voir :** après plus de 60 secondes sans rapport, une bannière
     rouge signale le lecteur hors ligne/silencieux.
   - **Si non :** vérifier le dernier statut du lecteur dans Technique, la
     connexion MQTT du bridge et que `L01` apparaît parmi les lecteurs connus;
     rafraîchir le dashboard après la période de silence.

8. **Refus d'un rôle sans permission `SORTIE`**
   - **À faire :** dans Administration, enregistrer un badge de test actif avec
     le rôle `responsable` (ses permissions actuelles ne comprennent pas
     `SORTIE`), puis présenter ce badge et un tag d'outil connu.
   - **Je dois voir :** l'ACK `error`, trois clignotements rapides, le code
     `permission_refusee` dans l'historique et le refus dans le dashboard.
   - **Si non :** vérifier le rôle réellement affecté au badge, le statut actif,
     et que les événements de badge et d'outil arrivent dans les 60 secondes.
     Utiliser uniquement un badge de test.

9. **Notification de test**
   - **À faire :** dans une autre fenêtre PowerShell, depuis la racine du
     projet, lancer :
     ```powershell
     .\.venv\Scripts\python.exe .\notifier.py --test
     ```
     La configuration Firebase doit exister ou les variables d'environnement
     Telegram doivent déjà être définies. N'inscrire aucun secret dans cette
     procédure ni dans les journaux.
   - **Je dois voir :** le terminal confirme la livraison et le canal configuré
     reçoit le message de test.
   - **Si non :** lire le message d'erreur expurgé, vérifier localement la
     configuration du canal et le réseau; ne pas afficher ni envoyer ses
     identifiants.

## Remise à zéro sûre des données de démonstration

Depuis la racine du projet, arrêter d'abord `run_demo.py` avec `Ctrl+C`. La
commande ci-dessous crée une sauvegarde cohérente SQLite dans `%TEMP%`, puis
active explicitement la remise à zéro. Celle-ci supprime les événements et
mouvements `SCAN|…` et remet les outils sortis au coffre; elle ne modifie pas le
schéma.

```powershell
$backup = Join-Path $env:TEMP ("atelier-before-reset-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".db")
& .\.venv\Scripts\python.exe -c "import sqlite3,sys; s=sqlite3.connect('file:db/atelier.db?mode=ro',uri=True); d=sqlite3.connect(sys.argv[1]); s.backup(d); d.close(); s.close()" $backup
if ($LASTEXITCODE -ne 0) { throw 'La sauvegarde SQLite a échoué; remise à zéro annulée.' }
Write-Host "Sauvegarde créée : $backup"
$env:ALLOW_DEMO_RESET = 'true'
try {
    & .\.venv\Scripts\python.exe .\reset_demo.py
    if ($LASTEXITCODE -ne 0) { throw 'La remise à zéro a échoué.' }
}
finally {
    Remove-Item Env:\ALLOW_DEMO_RESET -ErrorAction SilentlyContinue
}
```

Conserver la sauvegarde jusqu'à la fin de la démonstration. Ne lancer cette
remise à zéro que lorsque la perte des événements `SCAN|…` est voulue.
