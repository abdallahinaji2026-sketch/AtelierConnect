# Security setup

The application is intended to run behind authentication. Do not expose the
Streamlit port or the unauthenticated MQTT protocol to the public internet.

## Dashboard identity

1. Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml`.
2. Register an OIDC application with an identity provider. Add the configured
   `redirect_uri` (initially `http://localhost:8501/oauth2callback`) to its
   allowed callback URLs and fill in the provider values in the local secrets
   file.
3. Set exact `allowed_emails` and `admin_emails` lists. Administrators must also
   be in `allowed_emails`.
4. Generate a random `cookie_secret` and `admin_token` locally. Keep the
   secrets file out of source control.

The dashboard binds to `127.0.0.1`. For later internet access, place it behind
Cloudflare Access or another authenticated TLS proxy, and keep the origin port
private.

For initial hardware checks only, `python run_demo.py --local-test` skips OIDC
and exposes admin tools while forcing a loopback bind. This mode is not safe
behind Cloudflare Tunnel or any other proxy; stop it and use OIDC before any
remote access. MQTT authentication remains required.

## MQTT broker on a trusted LAN

The example Mosquitto configuration disables anonymous access and applies
separate topic ACLs to the bridge, dashboard, and reader. Copy the example
configuration and ACL to the Mosquitto data directory, adjust the file paths,
and create a password for each ACL user. In an elevated PowerShell window, the
first account can be created with:

```powershell
& "C:\Program Files\mosquitto\mosquitto_passwd.exe" -c "C:\ProgramData\mosquitto\passwd" atelier_bridge
```

Add subsequent accounts with the same command but omit `-c`; that option
recreates the password file. Enter passwords at the interactive prompt; do not
put them in command-line arguments. Use distinct strong passwords for the
bridge, dashboard, and each physical reader.

Copy the matching usernames/passwords into `.streamlit/secrets.toml` and the
ignored ESP32 `secrets.h`. Restart Mosquitto after applying its configuration.
Allow inbound TCP 1883 only on the Windows **Private** network profile; do not
add a router port-forward. This LAN-only mode does not encrypt MQTT traffic.
Before any remote/internet-connected reader is used, configure MQTT over TLS
with certificate verification and unique credentials for each device.

## Data, maintenance, and RFID limitations

- On Windows, run the bridge and dashboard as a dedicated account where
  practical. To restrict the database directory to your current account and
  SYSTEM, run PowerShell from the project directory:

  ```powershell
  $account = "$env:USERDOMAIN\$env:USERNAME"
  icacls .\db /inheritance:r
  icacls .\db /grant:r "$($account):(OI)(CI)F" "NT AUTHORITY\SYSTEM:(OI)(CI)F"
  ```

  If the app runs as a different service account, grant that account access
  instead. Check the resulting permissions with `icacls .\db`.
- Back up SQLite using its online backup API rather than copying the live DB
  file. From PowerShell, create an encrypted/off-machine backup location and run:

  ```powershell
  New-Item -ItemType Directory -Force .\db\backups | Out-Null
  $env:BACKUP_PATH = (Join-Path (Resolve-Path .\db\backups) "atelier-$((Get-Date).ToString('yyyyMMdd-HHmmss')).db")
  .\.venv\Scripts\python.exe -c "import os,sqlite3; src=sqlite3.connect('file:db/atelier.db?mode=ro',uri=True); dst=sqlite3.connect(os.environ['BACKUP_PATH']); src.backup(dst); dst.close(); src.close()"
  Remove-Item Env:\BACKUP_PATH
  ```

  Keep backups outside the web-served directory, protect them with encryption,
  and periodically restore one to a separate test location before relying on it.
- Demo reset is disabled unless `ALLOW_DEMO_RESET=true` is explicitly set.
  Leave it disabled for operational data.
- The RC522 workflow trusts tag UIDs. Hashing UIDs in SQLite protects the stored
  representation but does not prevent UID cloning. For production identity,
  replace UID-only tags/readers with cryptographic cards and reader-side
  authentication.
- Install from the generated, hashed `requirements.txt` lockfile and refresh it
  only after reviewing dependency updates.
- If real Wi-Fi credentials were shared or committed outside this private
  workspace, rotate them. The firmware now reads credentials from an ignored
  local `secrets.h` file.
