# AtelierConnect — RFID tool & consumables tracking

ESP32 + RC522 reader → MQTT (Mosquitto) → `bridge.py` → SQLite → Streamlit control-room dashboard.

For the teacher's evaluation criteria, see the French [evidence guide](docs/GRILLE_EVALUATION.md).

## Install
1. Python 3.11+, then `pip install -r requirements.txt`.
2. Mosquitto on Windows: <https://mosquitto.org/download/>, then start the `mosquitto` service
   (or run `& "C:\Program Files\mosquitto\mosquitto.exe" -v`).
3. Seed demo data: `python seed.py` (roles, users, 3 tools, locations; recreates the `OUTIL` table).
4. Configure OIDC, MQTT credentials, and Mosquitto ACLs using [SECURITY.md](SECURITY.md).
   Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml`; never commit the filled file.
5. For the ESP32 sketch, install the Arduino libraries and use `esp32/atelier_esp32/README.md`.

## Run
- Start the authenticated bridge and dashboard together: `python run_demo.py` →
  dashboard on <http://localhost:8501>.
- For hardware testing before configuring OIDC, use
  `python run_demo.py --local-test`. This disables sign-in and enables admin
  tools, but forces a `127.0.0.1` bind. Never use this mode with Cloudflare
  Tunnel or expose it to another network. MQTT credentials and Mosquitto ACLs
  are still required.
- No ESP32? Enable `enable_simulator = true` in the local secrets file to show
  the dashboard simulator. Standalone device simulators also require the device
  MQTT credentials in their environment.
- Demo reset is disabled by default. Enable `allow_demo_reset = true` only for
  disposable demo data; the Admin → Démonstration page then becomes available.

## Dashboard pages
| Page | What it shows |
|---|---|
| Supervision | KPIs, acknowledgeable alarms, tool safe, live scan log, 24 h activity, bins |
| Personnes | directory, per-person profile, loan timeline, refused attempts |
| Historique | filters, CSV export, charts |
| Rapports | utilisation, most-used / idle tools, day×hour heatmap, reliability (latency, duplicates), printable report |
| Consommables | bin levels vs low-stock threshold, movement journal |
| Assistant IA | Qwen answers questions about low-stock alerts and overdue tools, with the read-only evidence shown alongside |
| Admin (OIDC allowlist) | register / revoke badges, register tools, out-of-service; optional demo reset |
| Technique | architecture, MQTT topics, bridge health, readers, raw events, ER model |

## Design decisions (good to explain)
- **Single writer**: only the bridge writes. The dashboard reads with `mode=ro`; its simulator and admin
  actions are MQTT messages (`atelier/admin/cmd`) that the bridge applies.
- **Idempotent**: unique `event_id`; an MQTT duplicate (QoS 1) never creates a second movement.
- **Append-only journal**: SQL triggers block DELETE/UPDATE; corrections are compensating movements.
- **Privacy**: badge UIDs are stored as SHA-256 hashes.
- **Measured latency**: readers send `ts` (NTP clock) → `date_acquisition` vs `date_reception`.
- **Bridge health**: retained `atelier/bridge/status` with MQTT last-will + `bridge_status.json` heartbeat.
- **HMI**: ISA-101 "high-performance HMI" principles — neutral background, colour only for deviations,
  analog bars, alarms grouped and acknowledged (ISA-18.2).

## Settings (environment variables)
`MQTT_HOST`, `MQTT_PORT`, `ATELIER_DB`, `RECENT_USER_SECONDS` (badge→tool window, 60),
`OVERDUE_HOURS` (4), `DASHBOARD_REFRESH` (3 s), `BRIDGE_MQTT_USERNAME`,
`BRIDGE_MQTT_PASSWORD`, and `ATELIER_ADMIN_TOKEN`. Dashboard OIDC, per-role MQTT
credentials, access allowlists, and the admin token belong in the ignored
`.streamlit/secrets.toml`; `run_demo.py` passes bridge-only settings to the child
process. There are no default admin credentials. Demo reset and the dashboard
simulator are disabled unless explicitly enabled in that file.

See [SECURITY.md](SECURITY.md) before exposing the dashboard or broker to a network.

## Qwen assistant (optional)

The assistant uses Ollama locally and sends only the selected read-only snapshot:
low-stock bins, or overdue tools with their recorded borrower names. It does not
send badge UIDs, run arbitrary SQL, publish MQTT commands, or change inventory.
Each reply also shows the exact snapshot rows used; overdue evidence includes
the recorded borrower, checkout time, and overdue duration, and remains visible
if Ollama cannot answer.
Questions about the lowest-stock bin or longest-overdue tool include a
deterministically calculated result from the bounded snapshot before Qwen's
explanation. Ties are reported; when low-stock results are truncated, the
ranking is explicitly limited to the displayed rows.
Follow-ups include at most the two latest completed turns for the selected
topic, alongside a fresh snapshot. Switching topics clears this model context;
the visible chat transcript remains in the current Streamlit session.
Questions outside the selected inventory topic are declined before consulting
the snapshot or model; matching requires inventory and status language, while
follow-ups are limited to recognized forms with same-topic history.
Before the first message in each topic, the Assistant IA page offers three
suggested questions; choosing one sends it through the same read-only flow as
typed input. Successful in-scope answers offer fixed topic-specific follow-up
chips; after an out-of-scope reply, the chips return to the starter questions.
Context-dependent follow-ups are shown only while same-topic context is active.
The Assistant IA page can clear the selected topic's transcript and context;
the other topic, inventory, and session feedback totals remain unchanged.
Assistant replies also offer fixed-category feedback. After submission, only
per-category counts and a per-reply submitted marker remain in Streamlit
session state; the selection clears, and feedback is not written to the
inventory database or another file. These session values disappear when the
session ends. Feedback has no free-text field and does not add questions,
answers, or borrower names to the counts.
Keep Ollama on this computer unless you have reviewed the privacy implications
of sending borrower names and inventory data to a remote model service. Install
Ollama, then download a Qwen model:

```powershell
ollama pull qwen2.5:3b
```

Set `[qwen]` in `.streamlit/secrets.toml` (see the example file) to the local
Ollama URL and installed model name. Start Ollama before opening the **Assistant
IA** page. No additional Python package or database migration is needed.

## Tests
`python db/run_tests.py` runs database checks against copies of the seeded
`db/atelier.db`; if you have scanned real/demo data, mismatches are expected.
The configuration-security tests run with `python -m unittest discover -s tests`.
`python evaluate_ai_assistant.py` runs eight synthetic grounding and scope
checks, using local Ollama when a model answer is appropriate; it does not read
or modify the inventory database. The report
separates factual failures from advisory caveats, such as Qwen omitting the
partial-list note that the UI displays independently.

## Notifications (optional)
`pip install firebase-admin`, service account JSON in `secrets/firebase.json`, then `python notifier.py`.
