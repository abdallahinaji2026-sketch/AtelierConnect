# AtelierConnect — demo script (~5 min)

Before: start the host services from the project folder with
`.\scripts\start_demo.ps1`, then open <http://localhost:8501>. The launcher
starts the Mosquitto service if needed and runs `run_demo.py`.

The current local settings have the dashboard simulator and demo reset disabled.
Use the ESP32/RC522 for the live flow. For a hardware-free demo, enable
`enable_simulator = true` in `.streamlit/secrets.toml` before starting the app.
The Admin page is protected by the configured OIDC email allowlist; it does not
use a PIN.

The header has three indicators: bridge, MQTT and readers. The reader indicator
turns active after a scan.

## 1. Introduction (30 s)

"AtelierConnect tracks workshop tools and consumables with RFID. An ESP32 with
an RC522 reads a badge or a tool tag, publishes it over MQTT, a bridge writes
it to SQLite, and this control-room screen shows the state live."

## 2. Live checkout (1 min 30) — Supervision page

- Scan Alice's badge, then scan the drill within 60 seconds. The drill is
  checked out to Alice and the dashboard updates.
- Scan the drill again within the badge window to record its return.
- Scan an unknown tag. The bridge records `unknown_tag`; GPIO 2 blinks three
  times for an unknown/error ACK. A successful ACK produces one long blink.
- A missing ACK after three attempts produces five fast blinks. The firmware
  retries the same event ID; the bridge also ignores a repeated event ID.

## 3. People & history (45 s)

- Personnes → Alice: current loans, loan timeline and refused attempts.
- Supervision → click a tool row: completed and active loan history with
  borrower, checkout/return times and duration.
- Historique → filter by tool and export CSV.

## 4. Reports (45 s)

- Show the most-used and idle tools and the activity heatmap.
- Open the reliability panel and download the printable report.

## 5. Admin & safety (45 s)

- Sign in with an authorized OIDC account.
- Revoke a badge and scan it; or mark an available tool out of service and scan
  it. Admin actions are sent over MQTT; the bridge remains the DB writer.
- Reset is hidden by default. Enable `allow_demo_reset = true` only for
  disposable demo data; the reset removes recorded `SCAN|…` activity.

## 6. Technical & closing (30 s) — Technique page

- Show the architecture, MQTT topics, bridge health, events and data model.
- The Technique page reports average and maximum scan-to-database delay from
  the 50 newest events with usable scan timestamps, plus ESP32 online state,
  last-seen time, RSSI and queue size.
- The firmware contains a LittleFS FIFO (up to 200 events), ACK-gated replay,
  reconnect backoff and 30-second health reports. The Wi-Fi outage/replay
  acceptance test has not been verified on physical hardware. Offline time
  while the ESP32 is powered off cannot be reconstructed.
- The optional buzzer is disabled by default. There is no OLED, physical safe
  lock or automatic bin weighing.

## Backup plan

The sidebar simulator is disabled by default. Enable it in the local secrets
file before startup for a hardware-free demo; otherwise use the real reader.

## Offline-reader acceptance test (not yet verified on hardware)

Start the bridge and dashboard, disconnect Wi-Fi, scan three tags, reconnect,
then verify the three original event IDs arrive once each and in queue order,
with no duplicate `EVENEMENT` or `MOUVEMENT` rows.

## Notification check

The notifier uses Firebase when configured, otherwise it can use Telegram
credentials from `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. Run
`python notifier.py --test` only when the configured channel is safe to receive
a test message; the command sends one message and exits.
