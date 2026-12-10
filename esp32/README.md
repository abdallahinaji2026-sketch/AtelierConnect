# ESP32 + RC522 reader

This sketch publishes RC522 scans to the AtelierConnect MQTT bridge and prints
the bridge acknowledgements in the Arduino Serial Monitor.

## Wiring

Use 3.3 V for the RC522. Do not connect its VCC to 5 V.

| RC522 pin | ESP32 DevKit pin |
|---|---|
| SDA / SS | GPIO 5 |
| SCK | GPIO 18 |
| MOSI | GPIO 23 |
| MISO | GPIO 19 |
| RST | GPIO 22 |
| IRQ | Not connected |
| 3.3V | 3V3 |
| GND | GND |

## Arduino IDE setup

1. Install the ESP32 board support in Arduino IDE and select **ESP32 Dev Module**.
2. In Library Manager, install **MFRC522** and **PubSubClient**.
3. Open `atelier_esp32/atelier_esp32.ino`. Copy
   `atelier_esp32/secrets.h.example` to `atelier_esp32/secrets.h` and set
   `WIFI_SSID`, `WIFI_PASSWORD`, `MQTT_HOST`, `MQTT_USERNAME`, and
   `MQTT_PASSWORD` there. `MQTT_HOST` must be the Windows PC's private/LAN IPv4
   address, not `localhost`. Keep this local secrets file private; it is ignored
   by Git.
5. Use a trusted local Wi-Fi network shared by the ESP32 and PC. The Mosquitto
   broker must listen on the PC's LAN interface and Windows Firewall must allow
   inbound TCP port 1883 on the **Private** network profile. If Mosquitto is
   configured for local-only connections, update its configuration and restart
   the service.
6. Do not port-forward MQTT port 1883 on your router or expose this development
   broker to the internet.
7. Complete the OIDC and per-role MQTT settings in `.streamlit/secrets.toml`
   as described in [SECURITY.md](../SECURITY.md), then start Mosquitto with the
   matching credentials and ACL.
8. Upload the sketch and open Serial Monitor at **115200 baud**. On the PC, run
   `.\.venv\Scripts\python.exe run_demo.py` from the project directory. Scan a
   badge or tag; the bridge response should appear in Serial Monitor and the
   event should appear in the dashboard.

The sketch publishes to `atelier/<DEVICE_ID>/event` with a unique event ID,
the raw tag UID, and scan type. It listens for bridge acknowledgements on
`atelier/<DEVICE_ID>/ack`. `DEVICE_ID` defaults to `L01`; use a different ID for
each reader. MQTT publishes use QoS 0 with retries using the same event ID, so
the bridge's duplicate-event handling prevents repeated movements.

The built-in LED on GPIO 2 indicates a successful ACK with one long blink,
`unknown_tag`/`error` with three fast blinks, and three-retry timeouts with five
fast blinks. An optional active buzzer is disabled by default (`BUZZER_PIN = 0`);
set it to an otherwise unused GPIO to enable one beep for success and three for
errors or timeouts. Do not select GPIOs used by the RC522 or board boot/serial
functions.

## Offline queue acceptance test

The sketch mounts LittleFS without formatting it and persists up to 200 event
JSON records in FIFO order. Each scan is written before MQTT publish; a matching
ACK removes only the queue head. If the broker or Wi-Fi is unavailable, scanning
continues and reconnect attempts use bounded exponential backoff. Event IDs are
reused for retries, and `age_s` is refreshed from the device's monotonic clock;
after a power loss, elapsed time during the outage cannot be known without a
clock, so the last persisted age is retained.

To verify on hardware:

1. Start the bridge and broker, then connect the ESP32 and note its current
   event count in the database.
2. Disconnect the ESP32 from Wi-Fi without power-cycling it. Scan one registered
   user badge, then two registered tool tags. Serial Monitor should show three
   durably queued scans and no MQTT ACKs.
3. Restore Wi-Fi. Wait for the ESP32 to reconnect and receive an ACK for each
   queued event in FIFO order.
4. Record the three event IDs from Serial Monitor and query `EVENEMENT` for
   their `SCAN|L01|<id>` IDs. Each must occur once, ordered by receive time.
   The two tool events should each have one `MOUVEMENT`; the badge event should
   have none. Replaying a retained queue record must not create another movement.

This acceptance test requires the physical reader, LittleFS partition, Wi-Fi,
broker, bridge, and database; it has not been run as part of software tests.
