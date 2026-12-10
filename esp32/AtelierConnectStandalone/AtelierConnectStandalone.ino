// Install MFRC522 and PubSubClient in Arduino IDE Library Manager; WiFi, SPI and LittleFS are in the ESP32 core.
#include <MFRC522.h>
#include <LittleFS.h>
#include <PubSubClient.h>
#include <SPI.h>
#include <WiFi.h>
#include <esp_system.h>
#include <time.h>
const char* WIFI_SSID = "REPLACE_WITH_WIFI_NAME";
const char* WIFI_PASSWORD = "REPLACE_WITH_WIFI_PASSWORD";
const char* MQTT_HOST = "REPLACE_WITH_PC_LAN_IP";
const char* MQTT_USERNAME = "atelier_l01";
const char* MQTT_PASSWORD = "REPLACE_WITH_DEVICE_PASSWORD";

const uint16_t MQTT_PORT = 1883;
const char* DEVICE_ID = "L01";

constexpr uint8_t RFID_SS_PIN = 5;
constexpr uint8_t RFID_RST_PIN = 22;
constexpr uint8_t RFID_SCK_PIN = 18;
constexpr uint8_t RFID_MISO_PIN = 19;
constexpr uint8_t RFID_MOSI_PIN = 23;
constexpr uint8_t STATUS_LED_PIN = 2;
constexpr uint8_t BUZZER_PIN = 0;
constexpr uint16_t LED_LONG_ON_MS = 600;
constexpr uint16_t LED_FAST_ON_MS = 120;
constexpr uint16_t LED_FAST_OFF_MS = 120;
constexpr uint16_t BUZZER_ON_MS = 100;
constexpr uint16_t BUZZER_OFF_MS = 100;
constexpr uint16_t MAX_QUEUED_EVENTS = 200;
constexpr uint32_t ACK_TIMEOUT_MS = 3000;
constexpr uint32_t QUEUE_RETRY_DELAY_MS = 5000;
constexpr uint32_t WIFI_CONNECT_TIMEOUT_MS = 15000;
constexpr uint32_t MIN_BACKOFF_MS = 1000;
constexpr uint32_t MAX_BACKOFF_MS = 30000;
constexpr uint32_t STATUS_INTERVAL_MS = 30000;
const char* FW_VERSION = "1.1";
const char* EVENT_QUEUE_PATH = "/events.jsonl";
const char* EVENT_QUEUE_TEMP_PATH = "/events.tmp";
const char* EVENT_QUEUE_BACKUP_PATH = "/events.bak";

WiFiClient networkClient;
PubSubClient mqttClient(networkClient);
MFRC522 reader(RFID_SS_PIN, RFID_RST_PIN);

String eventTopic;
String ackTopic;
String deviceStatusTopic;
String pendingEventId;
String pendingAckStatus;
String lastUid;
uint32_t bootNonce;
uint32_t eventCounter = 0;
uint32_t lastScanAt = 0;
bool ackReceived = false;
bool queueReady = false;
bool queueSending = false;
uint8_t sendAttempts = 0;
uint32_t ackDeadline = 0;
uint32_t nextQueueAttemptAt = 0;
String queueEventIds[MAX_QUEUED_EVENTS];
uint32_t queueScanAtMs[MAX_QUEUED_EVENTS];
uint32_t queueBaseAgeSeconds[MAX_QUEUED_EVENTS];
uint16_t queueClockCount = 0;
uint32_t lastStatusPublishAt = 0;
bool statusPublished = false;
bool wifiAttemptActive = false;
bool wifiWasConnected = false;
uint32_t wifiAttemptStartedAt = 0;
uint32_t nextWifiAttemptAt = 0;
uint32_t wifiBackoffMs = MIN_BACKOFF_MS;
uint32_t nextMqttAttemptAt = 0;
uint32_t mqttBackoffMs = MIN_BACKOFF_MS;

void blinkLed(uint8_t count, uint16_t onMs, uint16_t offMs) {
  for (uint8_t i = 0; i < count; ++i) {
    digitalWrite(STATUS_LED_PIN, HIGH);
    delay(onMs);
    digitalWrite(STATUS_LED_PIN, LOW);
    if (i + 1 < count) delay(offMs);
  }
}

void beepBuzzer(uint8_t count) {
  if (BUZZER_PIN == 0) return;

  for (uint8_t i = 0; i < count; ++i) {
    digitalWrite(BUZZER_PIN, HIGH);
    delay(BUZZER_ON_MS);
    digitalWrite(BUZZER_PIN, LOW);
    if (i + 1 < count) delay(BUZZER_OFF_MS);
  }
}

void indicateAckStatus(const String& status) {
  if (status == "ok") {
    blinkLed(1, LED_LONG_ON_MS, 0);
    beepBuzzer(1);
  } else if (status == "unknown_tag" || status == "error") {
    blinkLed(3, LED_FAST_ON_MS, LED_FAST_OFF_MS);
    beepBuzzer(3);
  } else {
    Serial.printf("Unexpected MQTT ACK status: %s\n", status.c_str());
    blinkLed(3, LED_FAST_ON_MS, LED_FAST_OFF_MS);
    beepBuzzer(3);
  }
}

bool jsonStringField(const String& json, const String& key, String& value) {
  String marker = "\"";
  marker += key;
  marker += "\"";
  int keyAt = json.indexOf(marker);
  if (keyAt < 0) return false;

  int colonAt = json.indexOf(':', keyAt + marker.length());
  if (colonAt < 0) return false;
  int quoteAt = json.indexOf('"', colonAt + 1);
  if (quoteAt < 0) return false;
  int endAt = json.indexOf('"', quoteAt + 1);
  if (endAt < 0) return false;

  value = json.substring(quoteAt + 1, endAt);
  return true;
}

bool jsonUnsignedField(const String& json, const String& key, uint32_t& value) {
  String marker = "\"";
  marker += key;
  marker += "\"";
  int keyAt = json.indexOf(marker);
  if (keyAt < 0) return false;
  int valueAt = json.indexOf(':', keyAt + marker.length()) + 1;
  if (valueAt <= 0) return false;
  while (valueAt < static_cast<int>(json.length()) &&
         (json[valueAt] == ' ' || json[valueAt] == '\t')) {
    ++valueAt;
  }
  int endAt = valueAt;
  while (endAt < static_cast<int>(json.length()) &&
         json[endAt] >= '0' && json[endAt] <= '9') {
    ++endAt;
  }
  if (endAt == valueAt) return false;

  uint32_t parsed = 0;
  for (int i = valueAt; i < endAt; ++i) {
    const uint32_t digit = static_cast<uint32_t>(json[i] - '0');
    if (parsed > (0xFFFFFFFFUL - digit) / 10UL) return false;
    parsed = parsed * 10UL + digit;
  }
  while (endAt < static_cast<int>(json.length()) &&
         (json[endAt] == ' ' || json[endAt] == '\t')) {
    ++endAt;
  }
  if (endAt < static_cast<int>(json.length()) &&
      json[endAt] != ',' && json[endAt] != '}') {
    return false;
  }
  value = parsed;
  return true;
}

bool validQueueRecord(const String& payload, String& eventId,
                      uint32_t& baseAgeSeconds) {
  if (payload.length() < 2 || payload[0] != '{' ||
      payload[payload.length() - 1] != '}') {
    return false;
  }

  String uid;
  String eventType;
  return jsonStringField(payload, "id", eventId) && eventId.length() > 0 &&
         jsonStringField(payload, "uid", uid) && uid.length() > 0 &&
         jsonStringField(payload, "type", eventType) && eventType == "scan" &&
         jsonUnsignedField(payload, "age_s", baseAgeSeconds);
}

bool replaceJsonUnsignedField(String& json, const String& key, uint32_t value) {
  String marker = "\"";
  marker += key;
  marker += "\"";
  int keyAt = json.indexOf(marker);
  if (keyAt < 0) return false;
  int valueAt = json.indexOf(':', keyAt + marker.length()) + 1;
  if (valueAt <= 0) return false;
  while (valueAt < static_cast<int>(json.length()) &&
         (json[valueAt] == ' ' || json[valueAt] == '\t')) {
    ++valueAt;
  }
  int endAt = valueAt;
  while (endAt < static_cast<int>(json.length()) &&
         json[endAt] >= '0' && json[endAt] <= '9') {
    ++endAt;
  }
  if (endAt == valueAt) return false;
  json = json.substring(0, valueAt) + String(value) + json.substring(endAt);
  return true;
}

int queueClockIndex(const String& eventId) {
  for (uint16_t i = 0; i < queueClockCount; ++i) {
    if (queueEventIds[i] == eventId) return static_cast<int>(i);
  }
  return -1;
}

void rememberQueuedEvent(const String& eventId, uint32_t scanAtMs,
                         uint32_t baseAgeSeconds) {
  int index = queueClockIndex(eventId);
  if (index < 0) {
    if (queueClockCount >= MAX_QUEUED_EVENTS) return;
    index = queueClockCount++;
  }
  queueEventIds[index] = eventId;
  queueScanAtMs[index] = scanAtMs;
  queueBaseAgeSeconds[index] = baseAgeSeconds;
}

void forgetQueuedEventAt(uint16_t index) {
  if (index >= queueClockCount) return;
  for (uint16_t i = index; i + 1 < queueClockCount; ++i) {
    queueEventIds[i] = queueEventIds[i + 1];
    queueScanAtMs[i] = queueScanAtMs[i + 1];
    queueBaseAgeSeconds[i] = queueBaseAgeSeconds[i + 1];
  }
  --queueClockCount;
}

void clearQueueAttempt() {
  queueSending = false;
  ackReceived = false;
  sendAttempts = 0;
  pendingEventId = "";
  pendingAckStatus = "";
}

bool recoverQueueFile() {
  if (!LittleFS.exists(EVENT_QUEUE_PATH) &&
      LittleFS.exists(EVENT_QUEUE_BACKUP_PATH) &&
      !LittleFS.rename(EVENT_QUEUE_BACKUP_PATH, EVENT_QUEUE_PATH)) {
    Serial.println("Could not recover LittleFS event queue backup");
    return false;
  }
  if (LittleFS.exists(EVENT_QUEUE_BACKUP_PATH)) {
    LittleFS.remove(EVENT_QUEUE_BACKUP_PATH);
  }
  if (LittleFS.exists(EVENT_QUEUE_TEMP_PATH)) {
    LittleFS.remove(EVENT_QUEUE_TEMP_PATH);
  }
  return true;
}

bool loadEventQueue() {
  if (!recoverQueueFile()) return false;
  if (!LittleFS.exists(EVENT_QUEUE_PATH)) {
    File empty = LittleFS.open(EVENT_QUEUE_PATH, FILE_WRITE);
    if (!empty) return false;
    empty.close();
  }

  File queue = LittleFS.open(EVENT_QUEUE_PATH, FILE_READ);
  if (!queue) {
    Serial.println("Could not read LittleFS event queue");
    return false;
  }
  queueClockCount = 0;
  while (queue.available()) {
    String payload = queue.readStringUntil('\n');
    payload.trim();
    if (payload.length() == 0) continue;

    String eventId;
    uint32_t baseAgeSeconds = 0;
    if (!validQueueRecord(payload, eventId, baseAgeSeconds)) {
      Serial.println("Invalid record in LittleFS event queue; refusing to discard it");
      queue.close();
      return false;
    }
    if (queueClockCount >= MAX_QUEUED_EVENTS) {
      Serial.println("LittleFS event queue exceeds 200 records; refusing new scans");
      queue.close();
      return false;
    }
    rememberQueuedEvent(eventId, millis(), baseAgeSeconds);
  }
  queue.close();
  Serial.printf("LittleFS event queue ready; %u queued event(s)\n", queueClockCount);
  return true;
}

bool readQueueHead(String& payload, String& eventId) {
  File queue = LittleFS.open(EVENT_QUEUE_PATH, FILE_READ);
  if (!queue) return false;
  payload = queue.readStringUntil('\n');
  queue.close();
  payload.trim();
  uint32_t baseAgeSeconds = 0;
  return validQueueRecord(payload, eventId, baseAgeSeconds);
}

bool rewriteQueueFile(bool discardHead, const String& replacementHead) {
  File input = LittleFS.open(EVENT_QUEUE_PATH, FILE_READ);
  if (!input) return false;
  File output = LittleFS.open(EVENT_QUEUE_TEMP_PATH, FILE_WRITE);
  if (!output) {
    input.close();
    return false;
  }

  bool first = true;
  bool writeFailed = false;
  while (input.available()) {
    String line = input.readStringUntil('\n');
    line.trim();
    if (first) {
      first = false;
      if (discardHead) continue;
      if (replacementHead.length() > 0) line = replacementHead;
    }
    if (line.length() > 0) {
      const size_t expectedBytes = line.length() + 2;
      if (output.println(line) != expectedBytes) {
        writeFailed = true;
        break;
      }
    }
  }
  output.flush();
  input.close();
  output.close();
  if (writeFailed) {
    LittleFS.remove(EVENT_QUEUE_TEMP_PATH);
    return false;
  }

  LittleFS.remove(EVENT_QUEUE_BACKUP_PATH);
  if (!LittleFS.rename(EVENT_QUEUE_PATH, EVENT_QUEUE_BACKUP_PATH)) {
    LittleFS.remove(EVENT_QUEUE_TEMP_PATH);
    return false;
  }
  if (!LittleFS.rename(EVENT_QUEUE_TEMP_PATH, EVENT_QUEUE_PATH)) {
    LittleFS.rename(EVENT_QUEUE_BACKUP_PATH, EVENT_QUEUE_PATH);
    return false;
  }
  LittleFS.remove(EVENT_QUEUE_BACKUP_PATH);
  return true;
}

bool removeQueueHead() {
  String payload;
  String eventId;
  if (!readQueueHead(payload, eventId)) return false;
  if (!rewriteQueueFile(true, "")) return false;
  int index = queueClockIndex(eventId);
  if (index >= 0) forgetQueuedEventAt(static_cast<uint16_t>(index));
  return true;
}

bool dropOldestQueuedEvent() {
  String payload;
  String eventId;
  if (!readQueueHead(payload, eventId)) return false;
  if (!rewriteQueueFile(true, "")) return false;
  int index = queueClockIndex(eventId);
  if (index >= 0) forgetQueuedEventAt(static_cast<uint16_t>(index));
  Serial.printf("Event queue full; dropped oldest event %s\n", eventId.c_str());
  if (queueSending && pendingEventId == eventId) clearQueueAttempt();
  return true;
}

bool appendQueuedEvent(const String& payload, const String& eventId,
                       uint32_t scanAtMs) {
  if (!queueReady) return false;
  if (queueClockCount >= MAX_QUEUED_EVENTS && !dropOldestQueuedEvent()) {
    Serial.println("Could not make room in LittleFS event queue; scan not sent");
    return false;
  }
  File queue = LittleFS.open(EVENT_QUEUE_PATH, FILE_APPEND);
  if (!queue) {
    Serial.println("Could not append to LittleFS event queue; scan not sent");
    return false;
  }
  const size_t expectedBytes = payload.length() + 2;
  const size_t written = queue.println(payload);
  queue.flush();
  queue.close();
  if (written != expectedBytes) {
    Serial.println("LittleFS event queue write was incomplete; scan not sent");
    queueReady = false;
    return false;
  }
  rememberQueuedEvent(eventId, scanAtMs, 0);
  return true;
}

bool updateQueueHeadAge(String& payload, const String& eventId) {
  const int index = queueClockIndex(eventId);
  if (index < 0) return false;
  const uint32_t elapsedSeconds = (millis() - queueScanAtMs[index]) / 1000;
  const uint32_t ageSeconds = queueBaseAgeSeconds[index] + elapsedSeconds;
  if (!replaceJsonUnsignedField(payload, "age_s", ageSeconds)) return false;
  if (!rewriteQueueFile(false, payload)) return false;
  queueBaseAgeSeconds[index] = ageSeconds;
  queueScanAtMs[index] = millis();
  return true;
}

void onMqttMessage(char* topic, byte* payload, unsigned int length) {
  if (String(topic) != ackTopic) return;

  String body;
  body.reserve(length);
  for (unsigned int i = 0; i < length; ++i) {
    body += static_cast<char>(payload[i]);
  }
  Serial.printf("MQTT ACK: %s\n", body.c_str());

  String ackId;
  String ackStatus;
  if (jsonStringField(body, "id", ackId) &&
      jsonStringField(body, "status", ackStatus) &&
      queueSending && ackId == pendingEventId) {
    pendingAckStatus = ackStatus;
    ackReceived = true;
    Serial.printf("MQTT ACK status: %s\n", pendingAckStatus.c_str());
  }
}

void scheduleWifiRetry(uint32_t now) {
  nextWifiAttemptAt = now + wifiBackoffMs;
  wifiBackoffMs = wifiBackoffMs >= MAX_BACKOFF_MS / 2
                      ? MAX_BACKOFF_MS
                      : wifiBackoffMs * 2;
}

void startWifiAttempt() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  wifiAttemptActive = true;
  wifiAttemptStartedAt = millis();
  Serial.printf("Starting Wi-Fi connection to %s\n", WIFI_SSID);
}

void maintainWifi() {
  const uint32_t now = millis();
  if (WiFi.status() == WL_CONNECTED) {
    wifiAttemptActive = false;
    wifiBackoffMs = MIN_BACKOFF_MS;
    if (!wifiWasConnected) {
      wifiWasConnected = true;
      Serial.printf("Wi-Fi connected; ESP32 IP: %s\n",
                    WiFi.localIP().toString().c_str());
      configTime(0, 0, "pool.ntp.org", "time.nist.gov");
    }
    return;
  }

  wifiWasConnected = false;
  if (wifiAttemptActive) {
    if (now - wifiAttemptStartedAt >= WIFI_CONNECT_TIMEOUT_MS) {
      Serial.println("Wi-Fi connection timed out; retry scheduled");
      WiFi.disconnect();
      wifiAttemptActive = false;
      scheduleWifiRetry(now);
    }
    return;
  }
  if (static_cast<int32_t>(now - nextWifiAttemptAt) >= 0) {
    startWifiAttempt();
  }
}

void scheduleMqttRetry(uint32_t now) {
  nextMqttAttemptAt = now + mqttBackoffMs;
  mqttBackoffMs = mqttBackoffMs >= MAX_BACKOFF_MS / 2
                      ? MAX_BACKOFF_MS
                      : mqttBackoffMs * 2;
}

void publishDeviceStatus(bool force = false) {
  if (!mqttClient.connected()) return;
  const uint32_t now = millis();
  if (!force && statusPublished && now - lastStatusPublishAt < STATUS_INTERVAL_MS) {
    return;
  }

  String payload = "{\"uptime_s\":";
  payload += String(now / 1000);
  payload += ",\"rssi\":";
  payload += String(static_cast<int32_t>(WiFi.RSSI()));
  payload += ",\"queue\":";
  payload += String(queueClockCount);
  payload += ",\"fw\":\"";
  payload += FW_VERSION;
  payload += "\"}";
  if (mqttClient.publish(deviceStatusTopic.c_str(), payload.c_str(), true)) {
    lastStatusPublishAt = now;
    statusPublished = true;
    Serial.printf("Device status published: %s\n", payload.c_str());
  } else {
    Serial.println("Device status publish failed");
  }
}

void maintainMqtt() {
  if (WiFi.status() != WL_CONNECTED || mqttClient.connected()) return;

  const uint32_t now = millis();
  if (static_cast<int32_t>(now - nextMqttAttemptAt) < 0) return;

  String clientId = "atelier-";
  clientId += WiFi.macAddress();
  clientId.replace(":", "");

  Serial.printf("Connecting to MQTT %s:%u ...\n", MQTT_HOST, MQTT_PORT);
  if (mqttClient.connect(clientId.c_str(), MQTT_USERNAME, MQTT_PASSWORD,
                         deviceStatusTopic.c_str(), 1, true, "offline")) {
    mqttBackoffMs = MIN_BACKOFF_MS;
    mqttClient.subscribe(ackTopic.c_str(), 1);
    Serial.printf("MQTT connected; subscribed to %s\n", ackTopic.c_str());
    publishDeviceStatus(true);
  } else {
    Serial.printf("MQTT connection failed, state=%d\n", mqttClient.state());
    scheduleMqttRetry(now);
  }
}

String makeEventId() {
  String mac = WiFi.macAddress();
  mac.replace(":", "");
  mac.toLowerCase();

  String id = mac;
  id += "-";
  id += String(bootNonce, HEX);
  id += "-";
  id += String(eventCounter++);
  return id;
}

String utcTimestamp() {
  struct tm timeInfo;
  if (!getLocalTime(&timeInfo, 50) || timeInfo.tm_year < (2020 - 1900)) {
    return "";
  }

  char timestamp[25];
  if (strftime(timestamp, sizeof(timestamp), "%Y-%m-%dT%H:%M:%SZ", &timeInfo) == 0) {
    return "";
  }
  return String(timestamp);
}

String makePayload(const String& eventId, const String& uid) {
  String payload = "{\"id\":\"";
  payload += eventId;
  payload += "\",\"uid\":\"";
  payload += uid;
  payload += "\",\"type\":\"scan\"";

  String timestamp = utcTimestamp();
  if (timestamp.length() > 0) {
    payload += ",\"ts\":\"";
    payload += timestamp;
    payload += "\"";
  }
  payload += ",\"age_s\":0";
  payload += "}";
  return payload;
}

void finishWithoutAck() {
  Serial.printf("No acknowledgement after 3 attempts for %s; retaining in queue\n",
                pendingEventId.c_str());
  blinkLed(5, LED_FAST_ON_MS, LED_FAST_OFF_MS);
  beepBuzzer(3);
  clearQueueAttempt();
  nextQueueAttemptAt = millis() + QUEUE_RETRY_DELAY_MS;
}

void serviceEventQueue() {
  const uint32_t now = millis();
  if (ackReceived && queueSending) {
    ackReceived = false;
    String payload;
    String headId;
    if (readQueueHead(payload, headId) && headId == pendingEventId) {
      const String status = pendingAckStatus;
      if (removeQueueHead()) {
        indicateAckStatus(status);
        clearQueueAttempt();
        nextQueueAttemptAt = now;
      } else {
        Serial.println("ACK received but queue head could not be removed; retrying");
        clearQueueAttempt();
        nextQueueAttemptAt = now + QUEUE_RETRY_DELAY_MS;
      }
    } else {
      Serial.println("ACK did not match the LittleFS queue head; retaining queue");
      clearQueueAttempt();
      nextQueueAttemptAt = now + QUEUE_RETRY_DELAY_MS;
    }
  }

  if (queueSending && static_cast<int32_t>(now - ackDeadline) >= 0) {
    queueSending = false;
    if (sendAttempts >= 3) {
      finishWithoutAck();
    } else {
      nextQueueAttemptAt = now + 100;
    }
  }

  if (queueSending || !mqttClient.connected() || queueClockCount == 0 ||
      static_cast<int32_t>(now - nextQueueAttemptAt) < 0) {
    return;
  }

  String payload;
  String eventId;
  if (!readQueueHead(payload, eventId)) {
    Serial.println("Could not read LittleFS queue head; no event sent");
    nextQueueAttemptAt = now + 1000;
    return;
  }
  if (!updateQueueHeadAge(payload, eventId)) {
    Serial.println("Could not persist queued event age; no event sent");
    nextQueueAttemptAt = now + 1000;
    return;
  }

  pendingEventId = eventId;
  pendingAckStatus = "";
  ackReceived = false;
  ++sendAttempts;
  Serial.printf("Sending queued scan %s (attempt %u/3)\n",
                pendingEventId.c_str(), sendAttempts);
  if (!mqttClient.publish(eventTopic.c_str(), payload.c_str())) {
    Serial.println("MQTT publish failed; event remains queued");
    if (sendAttempts >= 3) {
      finishWithoutAck();
    } else {
      nextQueueAttemptAt = now + 100;
    }
    return;
  }
  queueSending = true;
  ackDeadline = now + ACK_TIMEOUT_MS;
}

String readUid() {
  String uid;
  uid.reserve(reader.uid.size * 2);

  for (byte i = 0; i < reader.uid.size; ++i) {
    if (reader.uid.uidByte[i] < 0x10) uid += "0";
    uid += String(reader.uid.uidByte[i], HEX);
  }
  uid.toUpperCase();
  return uid;
}

void setup() {
  Serial.begin(115200);
  delay(200);
  pinMode(STATUS_LED_PIN, OUTPUT);
  digitalWrite(STATUS_LED_PIN, LOW);
  if (BUZZER_PIN != 0) {
    pinMode(BUZZER_PIN, OUTPUT);
    digitalWrite(BUZZER_PIN, LOW);
  }

  if (String(WIFI_SSID).startsWith("REPLACE_") ||
      String(WIFI_PASSWORD).startsWith("REPLACE_") ||
      String(MQTT_HOST).startsWith("REPLACE_") ||
      String(MQTT_PASSWORD).startsWith("REPLACE_")) {
    Serial.println("Fill in the Wi-Fi and MQTT placeholders at the top of this sketch before use.");
    while (true) delay(1000);
  }

  eventTopic = "atelier/";
  eventTopic += DEVICE_ID;
  eventTopic += "/event";
  ackTopic = "atelier/";
  ackTopic += DEVICE_ID;
  ackTopic += "/ack";
  deviceStatusTopic = "atelier/";
  deviceStatusTopic += DEVICE_ID;
  deviceStatusTopic += "/status";
  bootNonce = esp_random();

  if (!LittleFS.begin(false)) {
    Serial.println("LittleFS mount failed; RFID scans disabled to avoid losing events.");
  } else {
    queueReady = loadEventQueue();
    if (!queueReady) {
      Serial.println("LittleFS event queue unavailable; RFID scans disabled.");
    }
  }

  SPI.begin(RFID_SCK_PIN, RFID_MISO_PIN, RFID_MOSI_PIN, RFID_SS_PIN);
  reader.PCD_Init();

  mqttClient.setServer(MQTT_HOST, MQTT_PORT);
  mqttClient.setCallback(onMqttMessage);
  mqttClient.setBufferSize(512);
  mqttClient.setSocketTimeout(1);
  mqttClient.setKeepAlive(15);

  WiFi.setAutoReconnect(true);
  startWifiAttempt();

  Serial.println("AtelierConnect reader initialized; scans are durably queued before sending.");
}

void loop() {
  maintainWifi();
  maintainMqtt();
  if (mqttClient.connected()) mqttClient.loop();
  publishDeviceStatus();

  if (!queueReady) {
    delay(10);
    return;
  }
  serviceEventQueue();

  if (!reader.PICC_IsNewCardPresent() || !reader.PICC_ReadCardSerial()) {
    delay(5);
    return;
  }

  String uid = readUid();
  reader.PICC_HaltA();
  reader.PCD_StopCrypto1();

  uint32_t now = millis();
  if (uid == lastUid && now - lastScanAt < 2000) {
    Serial.println("Duplicate scan ignored (2-second debounce)");
    return;
  }
  lastUid = uid;
  lastScanAt = now;

  Serial.printf("Card UID: %s\n", uid.c_str());
  String eventId = makeEventId();
  String payload = makePayload(eventId, uid);
  if (appendQueuedEvent(payload, eventId, now)) {
    Serial.printf("Scan %s durably queued; pending queue size: %u\n",
                  eventId.c_str(), queueClockCount);
  }
}
