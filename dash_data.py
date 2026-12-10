"""Read-only data layer for the AtelierConnect dashboard.

Everything here opens SQLite with mode=ro + query_only: the dashboard can
never take a write lock or change what bridge.py writes.  Writes (admin,
simulator) go through MQTT to the bridge, see dash_mqtt.py.
"""
import hashlib
import json
import math
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("ATELIER_DB", ROOT / "db" / "atelier.db"))
STATUS_FILE = Path(os.environ.get("BRIDGE_STATUS_FILE", ROOT / "bridge_status.json"))
OVERDUE_HOURS = float(os.environ.get("OVERDUE_HOURS", "4"))
DEVICE_ONLINE_SECONDS = int(os.environ.get("DEVICE_ONLINE_SECONDS", "120"))
DEVICE_SILENT_SECONDS = 60
BRIDGE_ALIVE_SECONDS = 15

TOOL_MOVEMENT_TYPE = "DÉPLACEMENT_OUTIL"
TOOL_IN, TOOL_OUT, TOOL_ARCHIVED = "au_coffre", "sorti", "archivé"
UNKNOWN_CODES = ("unknown_tag", "E-BADGE-INCONNU")
REVOKED_CODES = ("badge_revoked",)
UNAVAILABLE_CODES = ("tool_unavailable",)
PERMISSION_CODES = ("permission_refusee",)

LOCAL_TZ = datetime.now().astimezone().tzinfo
ISO = "%Y-%m-%dT%H:%M:%SZ"


# --------------------------------------------------------------------------- helpers

def uid_hash(uid):
    text = str(uid).strip().upper()
    text = "".join(ch for ch in text if ch not in " \t\r\n:-")
    if text.startswith("0X"):
        text = text[2:]
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_utc(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def to_local(series):
    return pd.to_datetime(series, errors="coerce", utc=True).dt.tz_convert(LOCAL_TZ)


def fmt_duration(seconds):
    if seconds is None or pd.isna(seconds):
        return "—"
    seconds = max(int(seconds), 0)
    if seconds < 60:
        return "%d s" % seconds
    mins = seconds // 60
    if mins < 60:
        return "%d min" % mins
    hours = mins // 60
    if hours < 48:
        return "%d h %02d" % (hours, mins % 60)
    return "%d j %d h" % (hours // 24, hours % 24)


def result_label(code):
    if code is None or code == "" or (isinstance(code, float) and pd.isna(code)):
        return "ok"
    if code in UNKNOWN_CODES:
        return "inconnu"
    if code in REVOKED_CODES:
        return "révoqué"
    if code in UNAVAILABLE_CODES:
        return "hors service"
    if code in PERMISSION_CODES:
        return "permission refusée"
    return "erreur"


def connect_readonly():
    conn = sqlite3.connect("file:%s?mode=ro" % DB_PATH.as_posix(), uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def read_df(conn, sql, params=()):
    cur = conn.execute(sql, params)
    return pd.DataFrame([tuple(r) for r in cur.fetchall()], columns=[d[0] for d in cur.description])


def scalar(conn, sql, params=()):
    row = conn.execute(sql, params).fetchone()
    return int(row[0]) if row is not None and row[0] is not None else 0


def bridge_status():
    """Heartbeat written by bridge.py every 5 s."""
    try:
        data = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"alive": False}
    hb = parse_utc(data.get("heartbeat"))
    age = (datetime.now(timezone.utc) - hb).total_seconds() if hb else None
    data["age"] = age
    data["alive"] = age is not None and age < BRIDGE_ALIVE_SECONDS
    started = parse_utc(data.get("started"))
    data["uptime"] = (datetime.now(timezone.utc) - started).total_seconds() if started and data["alive"] else None
    return data


def device_status_table(status, known_devices=(), now=None):
    """Return normalized device health rows, treating silence over 60 s as offline."""
    now = now or datetime.now(timezone.utc)
    devices = status.get("devices", {})
    if not isinstance(devices, dict):
        devices = {}
    devices = dict(devices)
    for device in known_devices:
        devices.setdefault(str(device), {})
    rows = []
    for device, report in sorted(devices.items()):
        if not isinstance(report, dict):
            continue
        last_seen = parse_utc(report.get("last_seen"))
        age = (now - last_seen).total_seconds() if last_seen else None
        online = (
            report.get("online") is True
            and age is not None
            and 0 <= age <= DEVICE_SILENT_SECONDS
        )
        rows.append(
            {
                "Appareil": device,
                "État": "En ligne" if online else "Hors ligne",
                "Dernière vue UTC": (
                    last_seen.strftime(ISO) if last_seen is not None else "—"
                ),
                "Silence": fmt_duration(age),
                "RSSI (dBm)": report.get("rssi", "—"),
                "File": report.get("queue", "—"),
            }
        )
    return pd.DataFrame(
        rows,
        columns=[
            "Appareil",
            "État",
            "Dernière vue UTC",
            "Silence",
            "RSSI (dBm)",
            "File",
        ],
    )


def latency_summary(events, limit=50):
    """Summarize valid scan-to-receive delays from the newest events."""
    if limit <= 0 or events.empty or "Latence (s)" not in events.columns:
        return {"count": 0, "average": None, "max": None}
    recent = events.sort_values("ts", ascending=False, kind="stable") if "ts" in events else events
    values = pd.to_numeric(recent["Latence (s)"].head(limit), errors="coerce")
    values = values[values.map(
        lambda value: pd.notna(value) and math.isfinite(value) and value >= 0
    )]
    return {
        "count": int(values.size),
        "average": float(values.mean()) if not values.empty else None,
        "max": float(values.max()) if not values.empty else None,
    }


# --------------------------------------------------------------------------- main load

def load_data():
    conn = connect_readonly()
    try:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        views = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='view'")}
        has_outil = "OUTIL" in tables
        now = datetime.now(timezone.utc)
        midnight = datetime.now(LOCAL_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
        t_1h = (now - timedelta(hours=1)).strftime(ISO)
        t_2h = (now - timedelta(hours=2)).strftime(ISO)
        t_today = midnight.astimezone(timezone.utc).strftime(ISO)
        t_yday = (midnight - timedelta(days=1)).astimezone(timezone.utc).strftime(ISO)
        d = {"tables": tables, "now": now}

        # ---- people
        users = read_df(conn, """
            SELECT u.user_id, u.nom AS "Nom", r.nom AS "Rôle", u.actif, u.badge_uid_hash, u.role_id
              FROM UTILISATEUR u LEFT JOIN ROLE r ON r.role_id = u.role_id ORDER BY u.nom
        """)
        d["users"] = users
        d["roles"] = read_df(conn, "SELECT role_id, nom, permissions FROM ROLE ORDER BY nom")

        # ---- tool movements with direction.
        # MOUVEMENT has no direction column: the latest movement of a tool that
        # is "sorti" is a checkout, and directions alternate before it.
        if has_outil:
            movements = read_df(conn, """
                WITH ranked AS (
                    SELECT m.mouvement_id, m.event_id, m.article_id, m.user_id, m.date_mouvement,
                           ROW_NUMBER() OVER (PARTITION BY m.article_id
                               ORDER BY m.date_mouvement DESC, m.mouvement_id DESC) AS rn
                      FROM MOUVEMENT m WHERE m.type = :tt
                ), tool_state AS (
                    SELECT article_id, MAX(CASE WHEN etat = :out THEN 1 ELSE 0 END) AS is_out
                      FROM OUTIL GROUP BY article_id
                )
                SELECT r.mouvement_id, r.event_id, r.date_mouvement AS ts, r.user_id, u.nom AS "Utilisateur",
                       r.article_id, a.designation AS "Outil",
                       CASE WHEN ts.article_id IS NULL THEN 'scan'
                            WHEN (ts.is_out = 1 AND r.rn % 2 = 1) OR (ts.is_out = 0 AND r.rn % 2 = 0)
                            THEN 'sortie' ELSE 'retour' END AS "Action"
                  FROM ranked r
                  JOIN UTILISATEUR u ON u.user_id = r.user_id
                  JOIN ARTICLE a ON a.article_id = r.article_id
                  LEFT JOIN tool_state ts ON ts.article_id = r.article_id
                 ORDER BY r.date_mouvement DESC, r.mouvement_id DESC
            """, {"tt": TOOL_MOVEMENT_TYPE, "out": TOOL_OUT})
        else:
            movements = read_df(conn, """
                SELECT m.mouvement_id, m.event_id, m.date_mouvement AS ts, m.user_id, u.nom AS "Utilisateur",
                       m.article_id, a.designation AS "Outil", 'scan' AS "Action"
                  FROM MOUVEMENT m JOIN UTILISATEUR u ON u.user_id = m.user_id
                  JOIN ARTICLE a ON a.article_id = m.article_id WHERE m.type = :tt
                 ORDER BY m.date_mouvement DESC, m.mouvement_id DESC
            """, {"tt": TOOL_MOVEMENT_TYPE})
        movements["Heure"] = to_local(movements["ts"])
        d["movements"] = movements
        mv_by_event = movements.set_index("event_id")[["Utilisateur", "Outil", "Action"]].to_dict("index") \
            if not movements.empty else {}

        # ---- tools
        tools = pd.DataFrame(columns=["outil_id", "article_id", "Outil", "Référence", "Tag", "Etat"])
        if has_outil:
            tools = read_df(conn, """
                SELECT o.outil_id, o.article_id, a.designation AS "Outil", a.reference AS "Référence",
                       o.tag_uid AS "Tag", o.etat AS "Etat"
                  FROM OUTIL o JOIN ARTICLE a ON a.article_id = o.article_id
                 ORDER BY a.designation
            """)
        last_mv = movements.drop_duplicates("article_id").set_index("article_id") if not movements.empty else None
        holder, since, last_use = [], [], []
        for _, r in tools.iterrows():
            lm = last_mv.loc[r["article_id"]] if last_mv is not None and r["article_id"] in last_mv.index else None
            last_use.append(lm["Heure"] if lm is not None else pd.NaT)
            if r["Etat"] == TOOL_OUT and lm is not None:
                holder.append(lm["Utilisateur"])
                since.append(parse_utc(lm["ts"]))
            else:
                holder.append(None)
                since.append(None)
        tools["Pris par"] = holder
        tools["Depuis"] = since
        tools["Dernière utilisation"] = last_use
        tools["Durée (s)"] = [(now - s).total_seconds() if isinstance(s, datetime) else None for s in since]
        tools["En retard"] = [e == TOOL_OUT and s is not None and s > OVERDUE_HOURS * 3600
                              for e, s in zip(tools["Etat"], tools["Durée (s)"])]
        d["tools"] = tools

        # ---- events
        events = read_df(conn, """
            SELECT event_id, date_reception AS ts, date_acquisition AS ts_acq, source_temps,
                   source_id AS "Appareil", uid_hash, code_erreur AS code
              FROM EVENEMENT ORDER BY date_reception DESC, rowid DESC
        """)
        names = dict(zip(users["badge_uid_hash"], users["Nom"]))
        if has_outil:
            names.update({uid_hash(t): n for t, n in zip(tools["Tag"], tools["Outil"])})
        events["Heure"] = to_local(events["ts"])
        events["Nom"] = [names.get(h) or "Inconnu" for h in events["uid_hash"]]
        events["Résultat"] = [result_label(c) for c in events["code"]]
        events["Outil"] = [mv_by_event.get(e, {}).get("Outil") for e in events["event_id"]]
        events["Action"] = [mv_by_event.get(e, {}).get("Action") or ("badge" if r == "ok" else r)
                            for e, r in zip(events["event_id"], events["Résultat"])]
        events["UID"] = [(h[:10] + "…") if isinstance(h, str) and h else "—" for h in events["uid_hash"]]
        acq = pd.to_datetime(events["ts_acq"], errors="coerce", utc=True)
        rec = pd.to_datetime(events["ts"], errors="coerce", utc=True)
        latency = (rec - acq).dt.total_seconds()
        has_scan_time = events["source_temps"].eq("NTP") | (
            events["source_temps"].eq("local") & events["ts_acq"].ne(events["ts"])
        )
        events["Latence (s)"] = latency.where(has_scan_time & latency.ge(0))
        d["events"] = events

        # ---- KPIs
        refused = "code_erreur IS NOT NULL AND code_erreur <> ''"
        d["tools_in"] = int((tools["Etat"] == TOOL_IN).sum())
        d["tools_out"] = int((tools["Etat"] == TOOL_OUT).sum())
        d["tools_archived"] = int((tools["Etat"] == TOOL_ARCHIVED).sum())
        d["ev_1h"] = scalar(conn, "SELECT COUNT(*) FROM EVENEMENT WHERE date_reception >= ?", (t_1h,))
        d["ev_prev_1h"] = scalar(conn, "SELECT COUNT(*) FROM EVENEMENT WHERE date_reception >= ? AND date_reception < ?", (t_2h, t_1h))
        d["refused_today"] = scalar(conn, "SELECT COUNT(*) FROM EVENEMENT WHERE %s AND date_reception >= ?" % refused, (t_today,))
        d["refused_yday"] = scalar(conn, "SELECT COUNT(*) FROM EVENEMENT WHERE %s AND date_reception >= ? AND date_reception < ?" % refused, (t_yday, t_today))
        last = parse_utc(events["ts"].iloc[0]) if not events.empty else None
        d["last_event_age"] = max(int((now - last).total_seconds()), 0) if last else None

        # ---- devices
        devices = read_df(conn, """
            SELECT source_id AS "Appareil", MAX(date_reception) AS last, COUNT(*) AS "Événements",
                   SUM(CASE WHEN %s THEN 1 ELSE 0 END) AS "Refusés"
              FROM EVENEMENT GROUP BY source_id ORDER BY last DESC
        """ % refused)
        ages = [(now - p).total_seconds() if p else None for p in (parse_utc(x) for x in devices["last"])]
        devices["age"] = ages
        devices["En ligne"] = [a is not None and a < DEVICE_ONLINE_SECONDS for a in ages]
        devices["Vu il y a"] = [fmt_duration(a) for a in ages]
        d["devices"] = devices

        # ---- consumables
        d["stock"] = read_df(conn, "SELECT * FROM v_stock_bac") if "v_stock_bac" in views else pd.DataFrame()
        d["low_stock"] = read_df(conn, "SELECT * FROM v_alertes_stock_bas") if "v_alertes_stock_bas" in views else pd.DataFrame()
        d["journal"] = read_df(conn, "SELECT * FROM v_journal ORDER BY date_mouvement DESC, mouvement_id DESC") \
            if "v_journal" in views else pd.DataFrame()

        d["table_counts"] = {}
        for t in sorted(tables):
            try:
                d["table_counts"][t] = scalar(conn, 'SELECT COUNT(*) FROM "%s"' % t.replace('"', '""'))
            except sqlite3.Error:
                d["table_counts"][t] = 0
        return d
    finally:
        conn.close()


def loans(movements, now=None):
    """Pair each 'sortie' with the next 'retour' of the same tool.

    Open loans (no return yet) get Retour = NaT and a duration up to now.
    """
    cols = ["Outil", "article_id", "user_id", "Utilisateur", "Sortie", "Retour", "Durée (s)", "En cours"]
    if movements.empty:
        return pd.DataFrame(columns=cols)
    now_local = pd.Timestamp(now or datetime.now(timezone.utc)).tz_convert(LOCAL_TZ)
    rows = []
    # mouvement_id breaks ties: a checkout and its return can share a second.
    for _, grp in movements.sort_values(["Heure", "mouvement_id"]).groupby("article_id"):
        open_ = None
        for _, r in grp.iterrows():
            if r["Action"] == "sortie":
                open_ = r
            elif r["Action"] == "retour" and open_ is not None:
                rows.append([open_["Outil"], open_["article_id"], open_["user_id"], open_["Utilisateur"],
                             open_["Heure"], r["Heure"], (r["Heure"] - open_["Heure"]).total_seconds(), False])
                open_ = None
        if open_ is not None:
            rows.append([open_["Outil"], open_["article_id"], open_["user_id"], open_["Utilisateur"],
                         open_["Heure"], pd.NaT, (now_local - open_["Heure"]).total_seconds(), True])
    return pd.DataFrame(rows, columns=cols)


def tool_loan_history(movements, tool_name, now=None):
    """Return a tool's completed and active loan records, newest first."""
    history = loans(movements, now=now)
    history = history[history["Outil"] == tool_name]
    return history.sort_values("Sortie", ascending=False, kind="stable").reset_index(drop=True)
