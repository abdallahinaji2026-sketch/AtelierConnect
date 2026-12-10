#!/usr/bin/env python3
"""AtelierConnect — tool crib dashboard (Streamlit).

Direction
  Product    who has which tool, what is overdue, how full the bins are, live from RFID scans
  Character  exact, steady, workshop-practical
  World      the tool crib after hours: graphite cabinets, shadow boards, safety-orange tags
  Moments    the tool safe drawn as a shadow board, and the 24 h activity chart
  Signature  a dashed tool outline marks anything that is not on its hook

Reads SQLite read-only (dash_data.py).  Simulator and admin actions are sent
over MQTT to the bridge, which stays the only writer (dash_mqtt.py).
Visual pass guided by unslop by Damir Sokolovsky (@heydamir), CC BY 4.0.

Run:  streamlit run app.py
"""
import html
import os
import time
import uuid
from datetime import datetime
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from ai_assistant import (
    AssistantError,
    FOLLOW_UP_QUESTIONS,
    SUGGESTED_QUESTIONS,
    answer_inventory_question,
    clear_topic_conversation,
    is_supported_inventory_question,
    low_stock_snapshot,
    overdue_tools_snapshot,
    question_requires_model,
    remember_conversation_turn,
    topic_context_for,
    truncated_snapshot_notice,
)
from ai_feedback import (
    FEEDBACK_CHOICES,
    new_feedback_totals,
    record_assistant_feedback,
)
import dash_data as dd
from dash_data import fmt_duration, LOCAL_TZ, TOOL_IN, TOOL_OUT, TOOL_ARCHIVED
from dash_mqtt import MqttLink
from mqtt_config import copy_mqtt_settings

REFRESH_SECONDS = int(os.environ.get("DASHBOARD_REFRESH", "3"))
ALLOW_DEMO_RESET = os.environ.get("ALLOW_DEMO_RESET", "").casefold() == "true"
ENABLE_SIMULATOR = os.environ.get("ENABLE_SIMULATOR", "").casefold() == "true"
LOCAL_TEST_MODE = os.environ.get("ATELIER_LOCAL_TEST_MODE", "").casefold() == "true"
FEED_LIMIT = 14

# Graphite ramp, one accent (safety orange), two semantic colours.
BG0, BG, CARD, RAISED = "#0f0f10", "#141415", "#19191b", "#232325"
T1, T2, T3 = "#ededed", "#a1a1a6", "#85858b"
LINE = "rgba(237,237,237,.08)"
ACCENT, NEG, POS = "#FF6B1A", "#e5484d", "#4cc38a"
NEUTRAL_BAR = "#4a4a50"
SANS = "'IBM Plex Sans',system-ui,sans-serif"
MONO = "'IBM Plex Mono',Consolas,monospace"

st.set_page_config(page_title="AtelierConnect", page_icon=":material/sell:", layout="wide",
                   initial_sidebar_state="expanded")

st.markdown(f"""
<style>
.block-container {{ padding: 64px 32px 48px; max-width: 1600px; }}
footer, #MainMenu {{ visibility: hidden; }}
.mono {{ font-family:{MONO}; font-variant-numeric: tabular-nums; }}

.dot {{ width:6px; height:6px; border-radius:50%; background:{T3}; display:inline-block; flex:none; }}
.dot.ok {{ background:{POS}; }} .dot.neg {{ background:{NEG}; }} .dot.acc {{ background:{ACCENT}; }}

/* section header */
.sh {{ display:flex; align-items:baseline; justify-content:space-between; gap:12px; margin:32px 0 12px; }}
.sh h3 {{ font:500 15px/20px {SANS}; color:{T1}; margin:0; padding:0; }}
.sh span {{ font:400 12px/16px {MONO}; color:{T3}; }}

/* stat cards: label, figure, comparison */
.stat {{ background:{CARD}; border:1px solid {LINE}; border-radius:12px; padding:20px; height:100%; }}
.stat .l {{ font:400 13px/20px {SANS}; color:{T2}; }}
.stat .v {{ font:500 30px/1 {MONO}; color:{T1}; margin-top:12px; font-variant-numeric:tabular-nums; }}
.stat .v small {{ font-size:16px; color:{T3}; font-weight:400; }}
.stat .v.neg {{ color:{NEG}; }}
.stat .n {{ font:400 12px/16px {MONO}; color:{T3}; margin-top:8px; }}

/* alarms */
.ar {{ display:grid; grid-template-columns:8px 72px 1fr auto; gap:12px; align-items:center;
       height:44px; padding:0 16px; background:{CARD}; border:1px solid {LINE}; border-radius:8px; }}
.ar .sev {{ font:500 13px/1 {SANS}; color:{T1}; }}
.ar .msg {{ font:400 14px/20px {SANS}; color:{T1}; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
.ar .when {{ font:400 12px/1 {MONO}; color:{T3}; }}
.ar.acked .sev, .ar.acked .msg {{ color:{T3}; }}
.calm {{ display:flex; align-items:center; gap:8px; height:44px; padding:0 16px; border:1px solid {LINE};
         border-radius:8px; font:400 14px/1 {SANS}; color:{T2}; }}

/* shadow board: the tool safe */
.board {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(208px,1fr)); gap:12px; padding:16px;
          background:{CARD}; border:1px solid {LINE}; border-radius:16px; }}
.slot {{ background:{RAISED}; border:1px solid {LINE}; border-radius:8px; padding:16px; min-height:112px;
         display:flex; flex-direction:column; gap:4px; }}
.slot .top {{ display:flex; justify-content:space-between; align-items:flex-start; gap:8px; }}
.slot .name {{ font:500 15px/20px {SANS}; color:{T1}; }}
.slot .ref {{ font:400 12px/16px {MONO}; color:{T3}; }}
.slot .state {{ font:400 13px/20px {SANS}; color:{T2}; margin-top:auto; }}
.slot.out, .slot.late {{ background:transparent; border:1px dashed rgba(237,237,237,.28); }}
.slot.out .name, .slot.late .name {{ color:{T2}; }}
.slot.out .state b {{ color:{ACCENT}; font-weight:500; }}
.slot.late {{ border-color:rgba(229,72,77,.7); }}
.slot.late .state b {{ color:{NEG}; font-weight:500; }}
.slot.off {{ opacity:.5; }}
.etag {{ font:500 11px/1 {MONO}; color:{T2}; padding:4px 6px; border:1px solid rgba(237,237,237,.14);
         border-radius:4px; letter-spacing:.02em; white-space:nowrap; }}

/* scan log */
.log {{ background:{CARD}; border:1px solid {LINE}; border-radius:12px; padding:4px 16px; }}
.lr {{ display:grid; grid-template-columns:64px 1.3fr 1.2fr 44px 72px; gap:12px; align-items:center;
       height:36px; border-bottom:1px solid {LINE}; font:400 14px/1 {SANS}; color:{T1}; }}
.lr:last-child {{ border-bottom:none; }}
.lr > span {{ overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
.lr.h {{ font-size:12px; color:{T3}; }}
.lr .tm, .lr .dv {{ font:400 12px/1 {MONO}; color:{T3}; font-variant-numeric:tabular-nums; }}
.lr .tl {{ color:{T2}; }}
.lr .st {{ text-align:right; font-size:13px; }}
.lr.new {{ background:{RAISED}; margin:0 -16px; padding:0 16px; }}
.st-out {{ color:{ACCENT}; }} .st-in {{ color:{T1}; }} .st-badge {{ color:{T3}; }} .st-bad {{ color:{NEG}; }}

/* bins and ranked lists */
.list {{ background:{CARD}; border:1px solid {LINE}; border-radius:12px; padding:4px 20px; }}
.bin {{ padding:16px 0; border-bottom:1px solid {LINE}; }}
.bin:last-child {{ border-bottom:none; }}
.bin .row {{ display:flex; justify-content:space-between; align-items:baseline; gap:12px; }}
.bin .n {{ font:500 14px/20px {SANS}; color:{T1}; }}
.bin .q {{ font:500 16px/1 {MONO}; color:{T1}; font-variant-numeric:tabular-nums; }}
.bin .q small {{ font-size:13px; color:{T3}; font-weight:400; }}
.bin.low .q {{ color:{NEG}; }}
.bin .m {{ font:400 12px/16px {MONO}; color:{T3}; margin-top:8px; }}
.track {{ position:relative; height:4px; background:{RAISED}; border-radius:2px; margin-top:12px; }}
.track i {{ position:absolute; left:0; top:0; height:4px; border-radius:2px; background:{T2}; }}
.track b {{ position:absolute; top:-4px; width:1px; height:12px; background:{T1}; opacity:.6; }}
.bin.low .track i, .rank .track i.neg {{ background:{NEG}; }}
.rank .track i.acc {{ background:{ACCENT}; }}
.rank {{ padding:12px 0; border-bottom:1px solid {LINE}; }}
.rank:last-child {{ border-bottom:none; }}
.rank .row {{ display:flex; justify-content:space-between; font:400 14px/20px {SANS}; color:{T1}; }}
.rank .row span:last-child {{ font-family:{MONO}; color:{T2}; font-variant-numeric:tabular-nums; }}
.rank .track {{ margin-top:8px; }}

/* key/value list */
.kv {{ display:flex; justify-content:space-between; align-items:center; height:40px;
       border-bottom:1px solid {LINE}; font:400 14px/1 {SANS}; color:{T2}; }}
.kv:last-child {{ border-bottom:none; }}
.kv span:last-child {{ font-family:{MONO}; color:{T1}; font-variant-numeric:tabular-nums; }}

/* person header */
.person {{ display:flex; gap:16px; align-items:center; background:{CARD}; border:1px solid {LINE};
           border-radius:12px; padding:20px; }}
.avatar {{ width:48px; height:48px; border-radius:8px; background:{RAISED}; color:{T1};
           font:500 16px/48px {MONO}; text-align:center; }}
.person .n {{ font:500 20px/28px {SANS}; color:{T1}; }}
.person .m {{ font:400 13px/20px {SANS}; color:{T2}; }}
.person .m b {{ font-weight:500; color:{NEG}; }}

/* sidebar */
[data-testid="stSidebar"] .sbh {{ font:500 14px/20px {SANS}; color:{T1}; margin:8px 0 4px; }}
.legend {{ display:grid; gap:8px; font:400 13px/20px {SANS}; color:{T2}; }}
.legend div {{ display:flex; align-items:center; gap:8px; }}
.legend i {{ width:20px; height:12px; border-radius:3px; display:inline-block; }}
</style>
""", unsafe_allow_html=True)

# --------------------------------------------------------------------------- shared

def esc(v):
    return html.escape("" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v))


def fmt_pct(x):
    return ("%.1f" % x).replace(".", ",") + " %"


@st.cache_resource
def get_link(host, port, username, password, admin_token):
    return MqttLink(host, port, username, password, admin_token)


LINK = None


def _secret_section(name):
    return st.secrets.get(name, {})


def _configured_emails(name):
    values = _secret_section("access").get(name, [])
    if not isinstance(values, list):
        return set()
    return {str(value).strip().casefold() for value in values if str(value).strip()}


def current_user_is_admin():
    if LOCAL_TEST_MODE:
        return True
    email = str(getattr(st.user, "email", "") or "").strip().casefold()
    return bool(email and email in _configured_emails("admin_emails"))


def require_authentication():
    if LOCAL_TEST_MODE:
        if st.get_option("server.address") != "127.0.0.1":
            st.error("Le mode local exige que Streamlit écoute uniquement sur 127.0.0.1.")
            st.stop()
        return

    secrets_path = Path(__file__).resolve().parent / ".streamlit" / "secrets.toml"
    if not secrets_path.is_file():
        st.error("OIDC sign-in is not configured. Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and complete it.")
        st.stop()

    auth = _secret_section("auth")
    required_auth = ("redirect_uri", "cookie_secret", "client_id",
                     "client_secret", "server_metadata_url")
    if any(not str(auth.get(key, "")).strip() or
           str(auth.get(key, "")).startswith("REPLACE_")
           for key in required_auth):
        st.error("Complete the OIDC settings in `.streamlit/secrets.toml` before starting the dashboard.")
        st.stop()
    if len(str(auth.get("cookie_secret", ""))) < 32:
        st.error("The OIDC cookie secret must contain at least 32 characters.")
        st.stop()

    allowed_emails = _configured_emails("allowed_emails")
    admin_emails = _configured_emails("admin_emails")
    if (not allowed_emails or not admin_emails or
            not admin_emails.issubset(allowed_emails) or
            any(email.endswith("@example.com") for email in allowed_emails)):
        st.error("Configure explicit `allowed_emails` and `admin_emails` lists in `.streamlit/secrets.toml`; admin addresses must also be allowed.")
        st.stop()

    if not st.user.is_logged_in:
        st.title("AtelierConnect")
        st.info("Sign in with an authorized account to open the dashboard.")
        if st.button("Sign in", type="primary"):
            st.login()
        st.stop()

    email = str(getattr(st.user, "email", "") or "").strip().casefold()
    if not email or email not in allowed_emails:
        st.error("This account is not authorized to use AtelierConnect.")
        st.stop()
    if getattr(st.user, "email_verified", None) is not True:
        st.error("The identity provider did not verify this email address.")
        st.stop()

    with st.sidebar:
        st.caption("Signed in as %s" % email)
        if st.button("Sign out", key="sign_out"):
            st.logout()


def mqtt_settings():
    config = copy_mqtt_settings(_secret_section("mqtt"))
    required = ("host", "port", "dashboard_username", "dashboard_password", "admin_token")
    if any(not str(config.get(key, "")).strip() for key in required):
        st.error("Complete the MQTT settings in `.streamlit/secrets.toml` before starting the dashboard.")
        st.stop()
    if any(str(config[key]).startswith("REPLACE_") for key in required):
        st.error("Replace MQTT placeholders in `.streamlit/secrets.toml` before starting the dashboard.")
        st.stop()
    token = str(config["admin_token"])
    if len(token) < 32:
        st.error("The MQTT admin token must contain at least 32 characters.")
        st.stop()
    if len(str(config["dashboard_password"])) < 16:
        st.error("The dashboard MQTT password must contain at least 16 characters.")
        st.stop()
    try:
        port = int(config["port"])
    except (TypeError, ValueError):
        st.error("The MQTT port must be an integer between 1 and 65535.")
        st.stop()
    if not 1 <= port <= 65535:
        st.error("The MQTT port must be between 1 and 65535.")
        st.stop()
    config["port"] = port
    return config


def demo_people():
    try:
        import seed
        return [(nom, uid) for _id, nom, uid, _role in seed.USERS]
    except Exception:
        return [("Alice Dupont", "04A1B2C3"), ("Bob Martin", "04B2C3D4")]


def html_block(s):
    st.markdown(s, unsafe_allow_html=True)


def section(title, meta=""):
    html_block("<div class='sh'><h3>%s</h3><span>%s</span></div>" % (esc(title), esc(meta)))


def stat(col, label, value, note="", neg=False):
    col.markdown("<div class='stat'><div class='l'>%s</div><div class='v %s'>%s</div>"
                 "<div class='n'>%s</div></div>" % (esc(label), "neg" if neg else "", value, esc(note) or "&nbsp;"),
                 unsafe_allow_html=True)


def style_fig(fig, height=300):
    fig.update_layout(
        plot_bgcolor=CARD, paper_bgcolor=CARD, height=height, margin=dict(l=16, r=16, t=16, b=16),
        font=dict(color=T3, family="IBM Plex Mono, Consolas, monospace", size=11), barmode="stack", bargap=0.35,
        xaxis=dict(showgrid=False, title="", linecolor="rgba(237,237,237,.12)", ticks=""),
        yaxis=dict(showgrid=True, gridcolor="rgba(237,237,237,.06)", title="", rangemode="tozero",
                   zeroline=False, tickformat="d"),
        legend=dict(orientation="h", y=1.08, x=0, font=dict(size=12, color=T2)),
        hoverlabel=dict(bgcolor=RAISED, bordercolor=RAISED, font=dict(family="IBM Plex Mono", color=T1)),
    )
    return fig


def chart(fig, height=300):
    st.plotly_chart(style_fig(fig, height), width="stretch", config={"displayModeBar": False})


def header(d, title, sub=""):
    bs = dd.bridge_status()
    st.session_state["bridge_alive"] = bs.get("alive", False)
    devices = d.get("devices") if isinstance(d, dict) else None
    known_devices = (
        devices["Appareil"].dropna().unique()
        if isinstance(devices, pd.DataFrame) and "Appareil" in devices
        else ()
    )
    health = dd.device_status_table(bs, known_devices=known_devices)
    reader_online = bool(
        not health.empty and health["État"].eq("En ligne").any()
    )
    with st.container(horizontal=True, vertical_alignment="center", gap="small", wrap=True):
        st.markdown("**:orange[AtelierConnect]**")
        st.badge(
            "Lecteur en ligne" if reader_online else "Lecteur hors ligne",
            icon=":material/wifi:" if reader_online else ":material/wifi_off:",
            color="green" if reader_online else "red",
        )
        if LOCAL_TEST_MODE:
            st.badge("Mode local", icon=":material/home_work:", color="orange")
        st.caption(
            "%s · %s · %s"
            % (
                "Bridge en ligne" if bs.get("alive") else "Bridge arrêté",
                "MQTT connecté" if LINK.connected else "MQTT injoignable",
                datetime.now().strftime("%H:%M:%S"),
            )
        )
    st.title(title)
    if sub:
        st.caption(sub)
    if LOCAL_TEST_MODE:
        st.caption(
            "Sécurité : l’authentification est désactivée sur cette instance locale. "
            "Ne pas exposer le tableau de bord au réseau, à un tunnel ou à Internet."
        )
    return bs


def safe_load():
    try:
        return dd.load_data()
    except Exception as exc:  # noqa: BLE001 - show, don't crash the screen
        st.error("Lecture de la base impossible : %s" % exc)
        return None


def auto_fragment(fn):
    """Run fn as an auto-refreshing fragment when auto-refresh is on."""
    every = REFRESH_SECONDS if st.session_state.get("auto", True) else None
    st.fragment(run_every=every)(fn)()


STATUS = {
    "sortie": ("st-out", "Sortie"), "retour": ("st-in", "Retour"), "badge": ("st-badge", "Badge"),
    "scan": ("st-badge", "Scan"), "inconnu": ("st-bad", "Inconnu"), "révoqué": ("st-bad", "Révoqué"),
    "hors service": ("st-bad", "Hors service"), "erreur": ("st-bad", "Erreur"),
}


def ranked_list(series, accent_first=True, fmt=str):
    """A ranked list with thin bars: the secondary data block next to a main chart."""
    if series.empty:
        return "<div class='list'><div class='rank'><div class='row'><span>Aucune donnée</span></div></div></div>"
    top = max(series.max(), 1)
    rows = []
    for i, (label, v) in enumerate(series.items()):
        cls = "acc" if accent_first and i == 0 else ""
        rows.append("<div class='rank'><div class='row'><span>%s</span><span>%s</span></div>"
                    "<div class='track'><i class='%s' style='width:%.1f%%'></i></div></div>"
                    % (esc(label), esc(fmt(v)), cls, 100.0 * v / top))
    return "<div class='list'>%s</div>" % "".join(rows)


# --------------------------------------------------------------------------- alarms

def build_alarms(d, bs):
    now_local = pd.Timestamp.now(tz=LOCAL_TZ)
    alarms = []  # (key, severity, message, since)
    if not bs.get("alive"):
        alarms.append(("bridge", "Haute", "Bridge arrêté, les scans ne sont plus enregistrés", None))
    for _, t in d["tools"][d["tools"]["En retard"]].iterrows():
        alarms.append(("late:%s" % t["outil_id"], "Haute",
                       "%s non rendu depuis %s, chez %s" % (t["Outil"], fmt_duration(t["Durée (s)"]), t["Pris par"] or "?"),
                       pd.Timestamp(t["Depuis"]).tz_convert(LOCAL_TZ) if t["Depuis"] else None))
    usable = len(d["tools"]) - d["tools_archived"]
    if usable > 0 and d["tools_in"] == 0:
        alarms.append(("empty", "Haute", "Coffre vide, aucun outil disponible", None))
    for _, b in d["low_stock"].iterrows():
        alarms.append(("low:%s" % b["bac"], "Moyenne", "Bac %s sous le seuil : %s pièces pour un seuil de %s"
                       % (b["bac"], b["stock"], b["seuil"]), None))
    ev = d["events"]
    recent = ev[(ev["Résultat"] != "ok") & (ev["Heure"] > now_local - pd.Timedelta(minutes=10))]
    if not recent.empty:
        # One grouped alarm instead of a flood (ISA-18.2): the key follows the
        # newest refusal, so a new refusal re-raises an acknowledged alarm.
        e = recent.iloc[0]
        msg = ("Accès refusé sur %s : %s (%s)" % (e["Appareil"], e["Nom"], e["Résultat"]) if len(recent) == 1 else
               "%d accès refusés en 10 min, le dernier sur %s : %s (%s)"
               % (len(recent), e["Appareil"], e["Nom"], e["Résultat"]))
        alarms.append(("ref:%s" % e["event_id"], "Haute" if len(recent) >= 3 else "Moyenne", msg, e["Heure"]))
    return alarms


def _ack(keys):
    st.session_state.setdefault("acked", set()).update(keys)


def alarm_panel(d, bs):
    alarms = build_alarms(d, bs)
    acked = st.session_state.setdefault("acked", set())
    acked &= {a[0] for a in alarms}  # cleared alarms re-alarm next time
    unacked = [a for a in alarms if a[0] not in acked]
    section("Alarmes", "%d active%s, %d à acquitter" % (len(alarms), "s" if len(alarms) > 1 else "", len(unacked)))
    if not alarms:
        html_block("<div class='calm'><i class='dot ok'></i>Aucune alarme active</div>")
        return
    now_local = pd.Timestamp.now(tz=LOCAL_TZ)
    for key, sev, msg, since in alarms:
        is_new = key not in acked
        when = ("%s · il y a %s" % (since.strftime("%H:%M"), fmt_duration((now_local - since).total_seconds()))
                if since is not None else "en cours")
        c1, c2 = st.columns([10, 1.2], vertical_alignment="center", gap="small")
        c1.markdown("<div class='ar %s'><i class='dot %s'></i><span class='sev'>%s</span>"
                    "<span class='msg'>%s</span><span class='when'>%s</span></div>"
                    % ("" if is_new else "acked", "neg" if sev == "Haute" else "acc", esc(sev), esc(msg), esc(when)),
                    unsafe_allow_html=True)
        if is_new:
            c2.button("Acquitter", key="ack_" + key, width="stretch", on_click=_ack, args=([key],))
        else:
            c2.markdown("<div class='ph-sub' style='text-align:center'>Acquittée</div>", unsafe_allow_html=True)
    if len(unacked) > 1:
        st.button("Tout acquitter", key="ack_all", type="tertiary", on_click=_ack, args=([a[0] for a in alarms],))


# --------------------------------------------------------------------------- pages

def page_live():
    auto_fragment(_live)


def _live():
    d = safe_load()
    if d is None:
        return
    tools = d["tools"]
    total = len(tools)
    late = int(tools["En retard"].sum())
    sub = ("Dernier scan il y a %s" % fmt_duration(d["last_event_age"])) if d["last_event_age"] is not None \
        else "En attente du premier scan"
    bs = header(d, "Supervision", sub)
    device_health = dd.device_status_table(
        bs, known_devices=d["devices"]["Appareil"].dropna().unique()
    )
    offline_devices = device_health[device_health["État"] == "Hors ligne"]
    if not offline_devices.empty:
        names = ", ".join(offline_devices["Appareil"].astype(str))
        st.error(
            "Lecteur(s) hors ligne ou silencieux depuis plus de 60 s : %s" % names,
            title="État des lecteurs",
            icon=":material/wifi_off:",
        )

    c = st.columns(4)
    stat(c[0], "Au coffre", "%d<small> / %d</small>" % (d["tools_in"], total),
         "%d hors service" % d["tools_archived"] if d["tools_archived"] else "tous les outils en service")
    stat(c[1], "Sortis", d["tools_out"], "en cours d'emprunt")
    stat(c[2], "En retard", late, "au-delà de %s" % fmt_duration(dd.OVERDUE_HOURS * 3600), neg=late > 0)
    stat(c[3], "Accès refusés aujourd'hui", d["refused_today"],
         "%+d vs hier" % (d["refused_today"] - d["refused_yday"]), neg=d["refused_today"] > 0)

    alarm_panel(d, bs)

    left, right = st.columns([1.45, 1], gap="large")
    with left:
        section("Coffre à outils", "%d outils, %d sortis" % (total, d["tools_out"]))
        if tools.empty:
            st.info("Aucun outil enregistré. Lancez `python seed.py` ou ajoutez-en dans Admin.")
        else:
            rank = [0 if l else (1 if e == TOOL_OUT else (3 if e == TOOL_ARCHIVED else 2))
                    for l, e in zip(tools["En retard"], tools["Etat"])]
            view = tools.assign(_o=rank).sort_values(["_o", "Outil"])
            slots = []
            for _, t in view.iterrows():
                who = esc(t["Pris par"] or "?")
                if t["Etat"] == TOOL_ARCHIVED:
                    cls, state = "off", "Hors service"
                elif t["En retard"]:
                    cls, state = "late", "<b>En retard</b> · %s · %s" % (who, esc(fmt_duration(t["Durée (s)"])))
                elif t["Etat"] == TOOL_OUT:
                    cls, state = "out", "<b>Sorti</b> · %s · %s" % (who, esc(fmt_duration(t["Durée (s)"])))
                else:
                    cls, state = "in", "Au coffre"
                slots.append("<div class='slot %s'><div class='top'><span class='name'>%s</span>"
                             "<span class='etag'>%s</span></div><div class='ref'>%s</div>"
                             "<div class='state'>%s</div></div>"
                             % (cls, esc(t["Outil"]), esc(t["Tag"]), esc(t["Référence"]), state))
            html_block("<div class='board'>%s</div>" % "".join(slots))
            st.caption("Sélectionnez une ligne pour afficher l'historique complet de l'outil.")
            selectable_tools = tools.sort_values("Outil").reset_index(drop=True)
            selection = st.dataframe(
                selectable_tools[["Outil", "Etat", "Pris par", "Durée (s)"]],
                width="stretch",
                hide_index=True,
                key="live_tool_history_selection",
                on_select="rerun",
                selection_mode="single-row",
                alt="Outils sélectionnables pour consulter leur historique d'emprunt",
            )
            selected_rows = selection.selection.rows
            if selected_rows:
                selected_tool = selectable_tools.iloc[selected_rows[0]]["Outil"]
                history = dd.tool_loan_history(
                    d["movements"], selected_tool, now=d["now"]
                )
                section("Historique — %s" % selected_tool)
                if history.empty:
                    st.info("Aucun emprunt enregistré pour cet outil.")
                else:
                    history_view = history.assign(
                        Sortie=lambda frame: frame["Sortie"].dt.strftime("%d/%m/%Y %H:%M:%S"),
                        Retour=lambda frame: frame["Retour"].dt.strftime("%d/%m/%Y %H:%M:%S").fillna("en cours"),
                        Durée=lambda frame: frame["Durée (s)"].map(fmt_duration),
                    )
                    st.dataframe(
                        history_view[["Utilisateur", "Sortie", "Retour", "Durée", "En cours"]],
                        width="stretch",
                        hide_index=True,
                        alt="Historique des emprunts avec personne, heures de sortie et retour, durée",
                    )

    with right:
        section("Derniers scans", "%d derniers" % FEED_LIMIT)
        feed = d["events"].head(FEED_LIMIT)
        if feed.empty:
            st.info("Aucun scan. Utilisez le simulateur dans la barre latérale.")
        else:
            newest = feed.iloc[0]["event_id"]
            if st.session_state.get("last_newest") != newest:
                if st.session_state.get("last_newest") is not None:
                    st.toast("Scan : %s" % feed.iloc[0]["Nom"], icon=":material/sensors:")
                st.session_state["last_newest"] = newest
                st.session_state["hl_until"] = time.time() + 5
            hl = time.time() < st.session_state.get("hl_until", 0)
            rows = ["<div class='lr h'><span>Heure</span><span>Qui</span><span>Outil</span>"
                    "<span>Lect.</span><span style='text-align:right'>Résultat</span></div>"]
            for i, (_, e) in enumerate(feed.iterrows()):
                who = "Tag inconnu" if e["Résultat"] == "inconnu" else e["Nom"]
                tool = e["Outil"] if isinstance(e["Outil"], str) else "—"
                cls, label = STATUS.get(e["Action"], STATUS["badge"])
                rows.append("<div class='lr %s'><span class='tm'>%s</span><span>%s</span><span class='tl'>%s</span>"
                            "<span class='dv'>%s</span><span class='st %s'>%s</span></div>"
                            % ("new" if i == 0 and hl else "", esc(e["Heure"].strftime("%H:%M:%S")), esc(who),
                               esc(tool), esc(e["Appareil"]), cls, label))
            html_block("<div class='log'>%s</div>" % "".join(rows))

    a, b = st.columns([2, 1], gap="large")
    with a:
        diff = d["ev_1h"] - d["ev_prev_1h"]
        section("Activité sur 24 h", "%d scans dans l'heure, %+d vs heure précédente" % (d["ev_1h"], diff))
        now_l = pd.Timestamp.now(tz=LOCAL_TZ)
        hours = pd.date_range((now_l - pd.Timedelta(hours=23)).floor("h"), now_l.floor("h"), freq="h")
        ev = d["events"][d["events"]["Heure"] >= hours[0]]
        h = ev["Heure"].dt.floor("h")
        ok = ev[ev["Résultat"] == "ok"].groupby(h).size().reindex(hours, fill_value=0)
        bad = ev[ev["Résultat"] != "ok"].groupby(h).size().reindex(hours, fill_value=0)
        fig = go.Figure()
        fig.add_bar(x=hours, y=ok.values, name="Acceptés", marker_color=NEUTRAL_BAR, marker_line_width=0)
        fig.add_bar(x=hours, y=bad.values, name="Refusés", marker_color=NEG, marker_line_width=0)
        fig.update_xaxes(tickformat="%H:%M", dtick=3 * 3600 * 1000)
        chart(fig, 300)
    with b:
        section("Bacs de consommables")
        bins_panel(d["stock"])


def bins_panel(stock, detail=False):
    if stock.empty:
        st.info("Aucun bac configuré.")
        return
    rows = []
    for _, r in stock.iterrows():
        cap = r["capacite"] or 0
        qty = r["quantite"] or 0
        seuil = r["seuil_bas"] if r["seuil_bas"] is not None and not pd.isna(r["seuil_bas"]) else None
        low = seuil is not None and qty < seuil
        pct = max(0.0, min(100.0, 100.0 * qty / cap)) if cap else 0.0
        mark = "<b style='left:%.1f%%'></b>" % (100.0 * seuil / cap) if cap and seuil is not None else ""
        meta = "%s · seuil %s · %d %%" % (r["reference"], seuil if seuil is not None else "—", round(pct))
        extra = ""
        if detail:
            notes = []
            if r["en_attente_sync"]:
                notes.append("%+d en attente de synchro" % r["en_attente_sync"])
            if r["a_verifier"]:
                notes.append("%+d à vérifier" % r["a_verifier"])
            extra = "<div class='m'>%s</div><div class='m'>Dernier mouvement : %s</div>" % (
                esc(", ".join(notes) or "Rien en attente"), esc(r["dernier_mouvement"] or "—"))
        rows.append("<div class='bin %s'><div class='row'><span class='n'>%s · %s</span>"
                    "<span class='q'>%s<small> / %s</small></span></div>"
                    "<div class='track'><i style='width:%.1f%%'></i>%s</div><div class='m'>%s</div>%s</div>"
                    % ("low" if low else "", esc(r["bac"]), esc(r["designation"]), esc(qty), esc(cap or "—"),
                       pct, mark, esc(meta), extra))
    html_block("<div class='list'>%s</div>" % "".join(rows))


# ---- people -----------------------------------------------------------------

def page_people():
    d = safe_load()
    if d is None:
        return
    users, ev = d["users"], d["events"]
    header(d, "Personnes", "%d personnes enregistrées" % len(users))
    lo = dd.loans(d["movements"])
    if users.empty:
        st.info("Aucune personne enregistrée.")
        return

    overview = []
    for _, u in users.iterrows():
        mine = ev[ev["uid_hash"] == u["badge_uid_hash"]]
        ul = lo[lo["user_id"] == u["user_id"]]
        last = mine["Heure"].max() if not mine.empty else pd.NaT
        overview.append({
            "Nom": u["Nom"], "Rôle": u["Rôle"], "Badge": "Actif" if u["actif"] else "Révoqué",
            "En main": int(ul["En cours"].sum()), "Emprunts": len(ul),
            "Refus": int((mine["Résultat"] != "ok").sum()),
            "Dernière activité": last.strftime("%d/%m/%Y %H:%M") if pd.notna(last) else "—",
        })

    left, right = st.columns([1, 1.6], gap="large")
    with left:
        section("Annuaire")
        st.dataframe(pd.DataFrame(overview)[["Nom", "Rôle", "Badge", "En main"]], width="stretch",
                     hide_index=True, height=38 + 35 * len(overview))
        name = st.selectbox("Fiche", users["Nom"].tolist(), key="person")
    u = users[users["Nom"] == name].iloc[0]
    mine = ev[ev["uid_hash"] == u["badge_uid_hash"]]
    ul = lo[lo["user_id"] == u["user_id"]]
    done = ul[~ul["En cours"]]
    held = ul[ul["En cours"]]
    refused = mine[mine["Résultat"] != "ok"]
    perms = d["roles"].set_index("role_id")["permissions"].get(u["role_id"], "")
    initials = "".join(p[0] for p in str(name).split()[:2]).upper()
    with right:
        section("Fiche individuelle")
        html_block("<div class='person'><div class='avatar'>%s</div><div><div class='n'>%s</div>"
                   "<div class='m'>%s · %s · %s</div></div></div>"
                   % (esc(initials), esc(name), esc(str(u["Rôle"]).capitalize()),
                      "badge actif" if u["actif"] else "<b>badge révoqué</b>",
                      esc(perms.replace(",", ", ").lower() or "aucun droit")))
        st.write("")
        c = st.columns(4)
        stat(c[0], "En main", len(held), ", ".join(held["Outil"]) or "aucun outil")
        stat(c[1], "Emprunts rendus", len(done))
        stat(c[2], "Durée moyenne", esc(fmt_duration(done["Durée (s)"].mean() if not done.empty else None)),
             ("max %s" % fmt_duration(done["Durée (s)"].max())) if not done.empty else "")
        stat(c[3], "Accès refusés", len(refused), neg=len(refused) > 0)

        if not ul.empty:
            section("Chronologie des emprunts")
            tl = ul.copy()
            tl["Fin"] = tl["Retour"].fillna(pd.Timestamp.now(tz=LOCAL_TZ))
            tl["Statut"] = ["En cours" if x else "Rendu" for x in tl["En cours"]]
            for col in ("Sortie", "Fin"):
                tl[col] = pd.to_datetime(tl[col]).dt.tz_localize(None)
            fig = px.timeline(tl, x_start="Sortie", x_end="Fin", y="Outil", color="Statut",
                              color_discrete_map={"Rendu": NEUTRAL_BAR, "En cours": ACCENT})
            fig.update_traces(marker_line_width=0)
            chart(fig, 96 + 44 * tl["Outil"].nunique())
            hist = ul.sort_values("Sortie", ascending=False).assign(
                Sortie=lambda x: x["Sortie"].dt.strftime("%d/%m/%Y %H:%M"),
                Retour=lambda x: x["Retour"].dt.strftime("%d/%m/%Y %H:%M").fillna("en cours"),
                Durée=lambda x: x["Durée (s)"].map(fmt_duration))
            st.dataframe(hist[["Outil", "Sortie", "Retour", "Durée"]], width="stretch", hide_index=True)
        if not refused.empty:
            section("Accès refusés")
            st.dataframe(refused.assign(Heure=refused["Heure"].dt.strftime("%d/%m/%Y %H:%M:%S"))[
                ["Heure", "Appareil", "Résultat"]], width="stretch", hide_index=True)


# ---- history ----------------------------------------------------------------

def page_history():
    d = safe_load()
    if d is None:
        return
    header(d, "Historique", "Tous les scans enregistrés par le bridge")
    ev = d["events"]
    if ev.empty:
        st.info("Aucune donnée pour l'instant.")
        return
    dates = ev["Heure"].dt.date.dropna()
    c = st.columns([1.4, 1, 1, 1, 1])
    period = c[0].date_input("Période", (dates.min(), dates.max()), key="h_period", format="DD/MM/YYYY")
    user_f = c[1].selectbox("Personne", ["Toutes"] + sorted(ev["Nom"].dropna().unique()), key="h_user")
    tool_f = c[2].selectbox("Outil", ["Tous"] + sorted(set(d["tools"]["Outil"]) | set(ev["Outil"].dropna())), key="h_tool")
    dev_f = c[3].selectbox("Lecteur", ["Tous"] + sorted(ev["Appareil"].dropna().unique()), key="h_dev")
    res_f = c[4].selectbox("Résultat", ["Tous", "ok", "inconnu", "révoqué", "hors service", "erreur"], key="h_res")

    m = pd.Series(True, index=ev.index)
    if isinstance(period, (tuple, list)) and len(period) == 2:
        day = ev["Heure"].dt.date
        m &= (day >= period[0]) & (day <= period[1])
    if user_f != "Toutes":
        m &= ev["Nom"] == user_f
    if tool_f != "Tous":
        m &= (ev["Outil"] == tool_f) | (ev["Nom"] == tool_f)
    if dev_f != "Tous":
        m &= ev["Appareil"] == dev_f
    if res_f != "Tous":
        m &= ev["Résultat"] == res_f
    f = ev[m]

    k = st.columns(4)
    stat(k[0], "Scans", len(f), "sur la sélection")
    stat(k[1], "Sorties", int((f["Action"] == "sortie").sum()))
    stat(k[2], "Retours", int((f["Action"] == "retour").sum()))
    nref = int((f["Résultat"] != "ok").sum())
    stat(k[3], "Refusés", nref, ("%s des scans" % fmt_pct(100.0 * nref / len(f))) if len(f) else "", neg=nref > 0)

    if not f.empty:
        a, b = st.columns([2, 1], gap="large")
        with a:
            by_h = f["Heure"].dt.hour.value_counts().reindex(range(24), fill_value=0)
            peak = int(by_h.idxmax())
            section("Scans par heure de la journée", "pic à %02d h" % peak)
            colors = [ACCENT if h == peak else NEUTRAL_BAR for h in range(24)]
            fig = go.Figure(go.Bar(x=["%02d h" % h for h in range(24)], y=by_h.values, marker_color=colors,
                                   marker_line_width=0))
            chart(fig, 300)
        with b:
            section("Sorties par personne")
            co = d["movements"][(d["movements"]["Action"] == "sortie") & d["movements"]["event_id"].isin(f["event_id"])]
            html_block(ranked_list(co["Utilisateur"].value_counts()))

    section("Événements", "%d lignes" % len(f))
    table = f.assign(Heure=f["Heure"].dt.strftime("%d/%m/%Y %H:%M:%S"))[
        ["Heure", "Appareil", "Nom", "Outil", "Action", "Résultat", "UID"]]
    st.dataframe(table, width="stretch", hide_index=True, height=360)
    st.download_button("Exporter en CSV", table.to_csv(index=False).encode("utf-8-sig"),
                       "atelierconnect_evenements.csv", "text/csv", icon=":material/download:")


# ---- reports ----------------------------------------------------------------

def compute_report(d, days):
    now = pd.Timestamp.now(tz=LOCAL_TZ)
    start = now - pd.Timedelta(days=days) if days else d["events"]["Heure"].min()
    if pd.isna(start):
        start = now - pd.Timedelta(days=7)
    ev = d["events"][d["events"]["Heure"] >= start]
    lo = dd.loans(d["movements"])
    lo_p = lo[lo["Sortie"] >= start]
    tools = d["tools"]
    span = max((now - start).total_seconds(), 1)
    busy = 0.0
    for _, l in lo.iterrows():  # loan time overlapping the period
        s, e = max(l["Sortie"], start), (l["Retour"] if pd.notna(l["Retour"]) else now)
        busy += max((e - s).total_seconds(), 0)
    n_tools = max(len(tools) - d["tools_archived"], 1)
    used = lo_p["Outil"].value_counts()
    idle = tools[~tools["Outil"].isin(used.index)].assign(
        **{"Dernière utilisation": lambda x: x["Dernière utilisation"].map(
            lambda v: v.strftime("%d/%m/%Y") if pd.notna(v) else "jamais")})
    lat = ev["Latence (s)"].dropna()
    return {
        "start": start, "now": now, "events": ev, "loans": lo_p, "used": used,
        "idle": idle[["Outil", "Référence", "Etat", "Dernière utilisation"]],
        "util": 100.0 * busy / (span * n_tools),
        "refusal": 100.0 * (ev["Résultat"] != "ok").mean() if len(ev) else 0.0,
        "lat_p50": lat.median() if len(lat) else None,
        "lat_p95": lat.quantile(.95) if len(lat) else None,
        "lat_max": lat.max() if len(lat) else None, "lat_n": len(lat),
        "avg_loan": lo_p.loc[~lo_p["En cours"], "Durée (s)"].mean() if len(lo_p) else None,
    }


def report_html(r, d):
    def tbl(df):
        return df.to_html(index=False, border=0, classes="t") if not df.empty else "<p class='muted'>Aucune donnée</p>"
    used = r["used"].rename_axis("Outil").reset_index(name="Emprunts")
    people = r["loans"]["Utilisateur"].value_counts().rename_axis("Personne").reset_index(name="Emprunts")
    out = d["tools"][d["tools"]["Etat"] == TOOL_OUT].assign(
        Durée=lambda x: x["Durée (s)"].map(fmt_duration),
        Statut=lambda x: x["En retard"].map({True: "en retard", False: "dans les temps"}))
    return f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><title>Rapport AtelierConnect</title>
<style>body{{font:14px/1.5 'IBM Plex Sans',system-ui,sans-serif;color:#171717;max-width:800px;margin:48px auto;padding:0 24px}}
h1{{font-size:28px;font-weight:500;margin:0}} h2{{font-size:15px;font-weight:500;margin:40px 0 12px;padding-bottom:8px;border-bottom:1px solid #e5e5e5}}
.k{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-top:24px}} .k div{{border:1px solid #e5e5e5;border-radius:12px;padding:16px;color:#525252}}
.k b{{display:block;font:500 24px 'IBM Plex Mono',Consolas,monospace;color:#171717;margin-top:8px}}
table.t{{border-collapse:collapse;width:100%}} .t th{{font-weight:500;color:#525252}} .t th,.t td{{text-align:left;padding:8px;border-bottom:1px solid #eee}}
.muted{{color:#737373}}</style></head><body>
<h1>Rapport d'activité de l'atelier</h1>
<p class="muted">Du {r['start']:%d/%m/%Y %H:%M} au {r['now']:%d/%m/%Y %H:%M} · AtelierConnect</p>
<div class="k"><div>Scans<b>{len(r['events'])}</b></div><div>Emprunts<b>{len(r['loans'])}</b></div>
<div>Taux d'utilisation<b>{fmt_pct(r['util'])}</b></div><div>Taux de refus<b>{fmt_pct(r['refusal'])}</b></div></div>
<h2>Outils actuellement sortis</h2>{tbl(out[['Outil', 'Pris par', 'Durée', 'Statut']])}
<h2>Outils les plus empruntés</h2>{tbl(used)}
<h2>Emprunts par personne</h2>{tbl(people)}
<h2>Outils inutilisés sur la période</h2>{tbl(r['idle'])}
<h2>Fiabilité</h2><p>Latence entre le scan et l'enregistrement : médiane {fmt_duration(r['lat_p50'])},
95e centile {fmt_duration(r['lat_p95'])}, sur {r['lat_n']} mesures. Durée moyenne d'emprunt : {fmt_duration(r['avg_loan'])}.</p>
</body></html>"""


def page_reports():
    d = safe_load()
    if d is None:
        return
    bs = header(d, "Rapports", "Usage des outils et fiabilité du système")
    choice = st.segmented_control("Période", ["24 h", "7 jours", "30 jours", "Tout"], default="7 jours",
                                  key="rep_period", label_visibility="collapsed")
    days = {"24 h": 1, "7 jours": 7, "30 jours": 30, "Tout": None}.get(choice or "7 jours")
    r = compute_report(d, days)

    c = st.columns(4)
    stat(c[0], "Emprunts", len(r["loans"]), "sur la période")
    stat(c[1], "Durée moyenne d'emprunt", esc(fmt_duration(r["avg_loan"])), "emprunts rendus")
    stat(c[2], "Taux d'utilisation", esc(fmt_pct(r["util"])), "temps sorti sur temps disponible")
    stat(c[3], "Taux de refus", esc(fmt_pct(r["refusal"])), "sur %d scans" % len(r["events"]))

    a, b = st.columns([2, 1], gap="large")
    with a:
        ev = r["events"]
        section("Affluence par jour et par heure", "%d scans" % len(ev))
        if ev.empty:
            st.info("Aucun scan sur la période.")
        else:
            days_fr = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"]
            z = (ev.assign(j=ev["Heure"].dt.dayofweek, h=ev["Heure"].dt.hour).groupby(["j", "h"]).size()
                 .unstack(fill_value=0).reindex(index=range(7), columns=range(24), fill_value=0))
            fig = go.Figure(go.Heatmap(z=z.values, x=["%02d h" % h for h in range(24)], y=days_fr, xgap=3, ygap=3,
                                       colorscale=[[0, RAISED], [0.0001, "#5a3a28"], [1, ACCENT]], showscale=False,
                                       hovertemplate="%{y} %{x} : %{z} scans<extra></extra>"))
            fig.update_yaxes(autorange="reversed", showgrid=False)
            fig.update_xaxes(dtick=3)
            chart(fig, 320)
    with b:
        section("Outils les plus empruntés")
        html_block(ranked_list(r["used"]))

    a, b = st.columns([2, 1], gap="large")
    with a:
        section("Outils inutilisés", "candidats à retirer du coffre")
        st.dataframe(r["idle"], width="stretch", hide_index=True)
    with b:
        section("Fiabilité", "depuis le démarrage du bridge")
        rows = [
            ("Bridge", "en ligne depuis %s" % fmt_duration(bs.get("uptime")) if bs.get("alive") else "arrêté"),
            ("Messages reçus", bs.get("messages", "—")),
            ("Doublons absorbés", bs.get("duplicates", "—")),
            ("Messages invalides", bs.get("invalid", "—")),
            ("Latence médiane", fmt_duration(r["lat_p50"])),
            ("Latence au 95e centile", fmt_duration(r["lat_p95"])),
            ("Latence maximale", fmt_duration(r["lat_max"])),
        ]
        html_block("<div class='list'>%s</div>" % "".join(
            "<div class='kv'><span>%s</span><span>%s</span></div>" % (esc(k), esc(v)) for k, v in rows))

    section("Rapport imprimable", "fichier HTML, à imprimer en PDF depuis le navigateur")
    st.download_button("Télécharger le rapport", report_html(r, d).encode("utf-8"),
                       "rapport_atelierconnect_%s.html" % datetime.now().strftime("%Y%m%d"), "text/html",
                       icon=":material/download:")


# ---- consumables ------------------------------------------------------------

def page_stock():
    auto_fragment(_stock)


def _stock():
    d = safe_load()
    if d is None:
        return
    header(d, "Consommables", "Stock calculé à partir du journal des mouvements, pesée automatique prévue en V2")
    a, b = st.columns([1, 2], gap="large")
    with a:
        section("Bacs", "%d bac%s" % (len(d["stock"]), "s" if len(d["stock"]) > 1 else ""))
        bins_panel(d["stock"], detail=True)
        if not d["low_stock"].empty:
            section("Sous le seuil")
            st.dataframe(d["low_stock"], width="stretch", hide_index=True)
    with b:
        section("Journal des mouvements", "corrections par mouvement compensatoire, jamais par effacement")
        st.dataframe(d["journal"], width="stretch", hide_index=True)


# ---- admin ------------------------------------------------------------------

def admin_result(ack):
    st.session_state["admin_msg"] = ("success" if ack.get("ok") else "error", ack.get("message", "?"))
    st.rerun()


def page_admin():
    if not current_user_is_admin():
        st.error("This account is not authorized to administer AtelierConnect.")
        return
    d = safe_load()
    if d is None:
        return
    header(d, "Administration", "Badges, outils et démonstration")

    msg = st.session_state.pop("admin_msg", None)
    if msg:
        getattr(st, msg[0])(msg[1])
    if not st.session_state.get("bridge_alive"):
        st.warning("Le bridge n'est pas lancé, les actions ne seront pas appliquées. Lancez `python bridge.py`.")
    st.caption("Chaque action part en MQTT sur `atelier/admin/cmd`. Le bridge reste le seul à écrire dans la base.")

    tabs = st.tabs(["Personnes et badges", "Outils et tags"] +
                   (["Démonstration"] if ALLOW_DEMO_RESET else []))
    t1, t2 = tabs[:2]
    users, roles, tools = d["users"], d["roles"], d["tools"]
    with t1:
        a, b = st.columns(2, gap="large")
        with a:
            section("Enregistrer un badge")
            with st.form("add_user", clear_on_submit=True):
                nom = st.text_input("Nom")
                uid = st.text_input("UID du badge", placeholder="04A1B2C3",
                                    help="Lu sur le lecteur ou dans terminal_sim.py. Seul son hash SHA-256 est stocké.")
                role = st.selectbox("Rôle", roles["nom"].tolist())
                if st.form_submit_button("Enregistrer", type="primary", icon=":material/badge:"):
                    rid = int(roles.loc[roles["nom"] == role, "role_id"].iloc[0])
                    admin_result(LINK.admin("add_user", nom=nom, uid=uid, role_id=rid))
        with b:
            section("Révoquer ou réactiver")
            if not users.empty:
                who = st.selectbox("Personne", users["Nom"].tolist(), key="adm_user")
                u = users[users["Nom"] == who].iloc[0]
                st.markdown("Badge actuellement **%s**" % ("actif" if u["actif"] else "révoqué"))
                if u["actif"]:
                    if st.button("Révoquer le badge", type="primary", icon=":material/block:"):
                        admin_result(LINK.admin("set_user_active", user_id=int(u["user_id"]), actif=0))
                elif st.button("Réactiver le badge", icon=":material/check_circle:"):
                    admin_result(LINK.admin("set_user_active", user_id=int(u["user_id"]), actif=1))
        section("Personnes enregistrées")
        st.dataframe(users.assign(Badge=users["actif"].map({1: "Actif", 0: "Révoqué"}))[["Nom", "Rôle", "Badge"]],
                     width="stretch", hide_index=True)
    with t2:
        a, b = st.columns(2, gap="large")
        with a:
            section("Enregistrer un outil")
            with st.form("add_tool", clear_on_submit=True):
                des = st.text_input("Désignation", placeholder="Scie sauteuse Makita")
                ref = st.text_input("Référence", placeholder="OUT-SCIE-01")
                tag = st.text_input("UID du tag RFID", placeholder="04CC22DD")
                if st.form_submit_button("Enregistrer", type="primary", icon=":material/sell:"):
                    admin_result(LINK.admin("add_tool", designation=des, reference=ref, uid=tag))
        with b:
            section("Maintenance")
            if not tools.empty:
                tname = st.selectbox("Outil", tools["Outil"].tolist(), key="adm_tool")
                t = tools[tools["Outil"] == tname].iloc[0]
                st.markdown("État actuel : **%s**" % {TOOL_IN: "au coffre", TOOL_OUT: "sorti",
                                                       TOOL_ARCHIVED: "hors service"}.get(t["Etat"], t["Etat"]))
                if t["Etat"] == TOOL_OUT:
                    st.info("Outil sorti. Il doit être rendu par un scan avant une mise en maintenance.")
                elif t["Etat"] == TOOL_ARCHIVED:
                    if st.button("Remettre en service", icon=":material/build:"):
                        admin_result(LINK.admin("set_tool_state", outil_id=int(t["outil_id"]), etat=TOOL_IN))
                elif st.button("Mettre hors service", type="primary", icon=":material/build:",
                               help="Casse, étalonnage, réparation : les scans de cet outil seront refusés"):
                    admin_result(LINK.admin("set_tool_state", outil_id=int(t["outil_id"]), etat=TOOL_ARCHIVED))
        section("Inventaire")
        st.dataframe(tools[["Outil", "Référence", "Tag", "Etat", "Pris par"]], width="stretch", hide_index=True)
    if ALLOW_DEMO_RESET:
        with tabs[2]:
            section("Réinitialiser la démonstration")
            st.markdown("Supprime les scans enregistrés par le bridge (`SCAN|…`) et remet les outils au coffre. "
                        "Le jeu de données de référence (`db/seed.sql`) est conservé.")
            sure = st.checkbox("Je confirme la réinitialisation")
            if st.button("Réinitialiser", type="primary", disabled=not sure, icon=":material/restart_alt:"):
                st.session_state.pop("acked", None)
                admin_result(LINK.admin("reset_demo", timeout=8))


# ---- technical --------------------------------------------------------------

def page_tech():
    d = safe_load()
    if d is None:
        return
    bs = header(d, "Technique", "Architecture, messages et santé du système")
    a, b = st.columns([1.3, 1], gap="large")
    with a:
        section("Architecture")
        img = dd.ROOT / "architecture.png"
        if img.exists():
            st.image(str(img), width="stretch")
        st.markdown(
            "ESP32 + RC522 → MQTT (Mosquitto) → `bridge.py` → SQLite → tableau de bord\n\n"
            "- **Un seul écrivain.** Seul le bridge écrit. Le tableau de bord lit en `mode=ro` et `query_only`, "
            "ses actions (simulateur, admin) passent par MQTT.\n"
            "- **Idempotence.** `event_id` est unique, un doublon MQTT (QoS 1) ne crée jamais de second mouvement.\n"
            "- **Journal en ajout seul.** Des triggers SQL interdisent DELETE et UPDATE, une correction est un "
            "mouvement compensatoire.\n"
            "- **Vie privée.** Les UID de badge sont stockés hachés en SHA-256.\n"
            "- **Horodatage.** `age_s` reconstruit l'heure de scan depuis l'heure serveur de réception; `ts` reste accepté.\n"
            "- **Interface.** Principes ISA-101 : fond neutre, couleur réservée aux écarts, alarmes groupées "
            "et acquittées.")
    with b:
        section("Sujets MQTT")
        st.code('atelier/<lecteur>/event  <- {"id","uid","type":"scan","ts"}\n'
                'atelier/<lecteur>/ack    -> {"id","status","name"}\n'
                'atelier/<lecteur>/status <- {"uptime_s","rssi","queue","fw"} (retained, LWT offline)\n'
                'atelier/admin/cmd        <- {"id","token","action",...}\n'
                'atelier/admin/ack        -> {"id","ok","message"}\n'
                'atelier/bridge/status    -> online | offline  (retained, LWT)\n'
                'bridge_status.json       -> heartbeat + device statuses', language="text")
        section("Santé du bridge")
        rows = [
            ("État", "en ligne" if bs.get("alive") else "arrêté"),
            ("Broker", bs.get("broker", "—")),
            ("En ligne depuis", fmt_duration(bs.get("uptime"))),
            ("Messages reçus", bs.get("messages", "—")),
            ("Acceptés, refusés", "%s, %s" % (bs.get("accepted", "—"), bs.get("refused", "—"))),
            ("Doublons absorbés", bs.get("duplicates", "—")),
            ("Messages invalides", bs.get("invalid", "—")),
            ("Commandes admin", bs.get("admin_commands", "—")),
            ("Statut MQTT retenu", LINK.bridge_status or "—"),
        ]
        html_block("<div class='list'>%s</div>" % "".join(
            "<div class='kv'><span>%s</span><span>%s</span></div>" % (esc(k), esc(v)) for k, v in rows))

    a, b = st.columns([1.3, 1], gap="large")
    with a:
        section("Événements bruts", "20 derniers")
        raw = d["events"].head(20)
        st.dataframe(raw.assign(Heure=raw["Heure"].dt.strftime("%d/%m/%Y %H:%M:%S"))[
            ["Heure", "Appareil", "event_id", "UID", "source_temps", "Latence (s)", "code"]],
            width="stretch", hide_index=True)
    with b:
        section("Santé des lecteurs")
        health = dd.device_status_table(
            bs, known_devices=d["devices"]["Appareil"].dropna().unique()
        )
        if health.empty:
            st.info("Aucun état de lecteur reçu pour l'instant.")
        else:
            st.dataframe(
                health,
                width="stretch",
                hide_index=True,
                alt="État, dernière réception, RSSI et taille de file des lecteurs",
            )
        section("Activité des lecteurs")
        dev = d["devices"]
        if dev.empty:
            st.info("Aucun lecteur n'a encore envoyé de scan.")
        else:
            st.dataframe(dev.assign(Statut=dev["En ligne"].map({True: "En ligne", False: "Hors ligne"}))[
                ["Appareil", "Statut", "Vu il y a", "Événements", "Refusés"]], width="stretch",
                hide_index=True, alt="Activité des lecteurs fondée sur les scans en base")
        summary = dd.latency_summary(d["events"], limit=50)
        section("Latence scan → base", "%d mesure(s) valide(s) parmi les 50 événements récents" % summary["count"])
        latency_cols = st.columns(2)
        latency_cols[0].metric(
            "Moyenne",
            "%.2f s" % summary["average"] if summary["average"] is not None else "—",
        )
        latency_cols[1].metric(
            "Maximum",
            "%.2f s" % summary["max"] if summary["max"] is not None else "—",
        )
        section("Lignes par table")
        st.dataframe(pd.DataFrame(sorted(d["table_counts"].items()), columns=["Table", "Lignes"]),
                     width="stretch", hide_index=True)
    section("Modèle de données")
    st.graphviz_chart(
        "digraph G { rankdir=LR; bgcolor=\"transparent\"; "
        "node [shape=box style=\"rounded,filled\" fillcolor=\"#19191b\" color=\"#3a3a3e\" fontcolor=\"#ededed\" "
        "fontname=\"IBM Plex Mono\" fontsize=11 penwidth=1]; "
        "edge [color=\"#5a5a60\" fontcolor=\"#85858b\" fontsize=9 fontname=\"IBM Plex Mono\" arrowsize=.6]; "
        "MOUVEMENT [color=\"#FF6B1A\"]; "
        "UTILISATEUR -> ROLE [label=role_id]; EMPLACEMENT -> ARTICLE [label=article_id]; "
        "OUTIL -> ARTICLE [label=article_id]; OUTIL -> EMPLACEMENT [label=emplacement_id]; "
        "MOUVEMENT -> EVENEMENT [label=event_id]; MOUVEMENT -> UTILISATEUR [label=user_id]; "
        "MOUVEMENT -> EMPLACEMENT [label=emplacement_id]; MOUVEMENT -> ARTICLE [label=article_id]; "
        "MOUVEMENT -> MOUVEMENT [label=corrige_id]; MOUVEMENT -> UTILISATEUR [label=valide_par]; }",
        width="stretch")


# --------------------------------------------------------------------------- sidebar: simulator

def sim_send(label, uid, msg_id=None):
    ack = LINK.scan(uid, msg_id=msg_id)
    st.session_state["sim_last"] = (uid, ack.get("id"))
    st.session_state["sim_msg"] = (label, ack)


def sidebar(tools, devices):
    sb = st.sidebar
    sb.toggle("Actualisation toutes les %d s" % REFRESH_SECONDS, value=True, key="auto")
    known_devices = (
        devices["Appareil"].dropna().unique()
        if isinstance(devices, pd.DataFrame) and "Appareil" in devices
        else ()
    )
    health = dd.device_status_table(dd.bridge_status(), known_devices=known_devices)
    if health.empty:
        sb.badge("État du lecteur inconnu", icon=":material/help:", color="gray")
    else:
        reader_online = bool(health["État"].eq("En ligne").any())
        sb.badge(
            "Lecteur en ligne" if reader_online else "Lecteur hors ligne",
            icon=":material/wifi:" if reader_online else ":material/wifi_off:",
            color="green" if reader_online else "red",
        )
    sb.divider()
    if not ENABLE_SIMULATOR:
        sb.caption("Base %s en lecture seule" % dd.DB_PATH.name)
        return
    sb.markdown("<div class='sbh'>Simulateur de lecteur</div>", unsafe_allow_html=True)
    sb.caption("Publie en MQTT comme un ESP32, sous le nom de lecteur SIM. "
               "Badgez une personne puis scannez un outil dans la minute.")
    people = demo_people()
    who = sb.selectbox("Personne", [n for n, _ in people] + ["UID manuel"], key="sim_who")
    uid = dict(people).get(who) or sb.text_input("UID du badge", key="sim_uid", placeholder="04A1B2C3")
    tool = sb.selectbox("Outil", tools["Outil"].tolist() if not tools.empty else ["—"], key="sim_tool")
    tag = tools.set_index("Outil")["Tag"].get(tool) if not tools.empty else None

    if sb.button("Badger puis scanner l'outil", width="stretch", type="primary", icon=":material/swap_horiz:",
                 disabled=not (uid and tag), help="Une sortie si l'outil est au coffre, un retour s'il est sorti"):
        sim_send("Badge %s" % who, uid)
        time.sleep(0.3)
        sim_send("%s, %s" % (who, tool), tag)
    c1, c2 = sb.columns(2)
    if c1.button("Badge", width="stretch", icon=":material/badge:", disabled=not uid):
        sim_send("Badge %s" % who, uid)
    if c2.button("Outil", width="stretch", icon=":material/sell:", disabled=not tag):
        sim_send("Outil %s" % tool, tag)
    c3, c4 = sb.columns(2)
    if c3.button("Inconnue", width="stretch", icon=":material/help:", help="Une carte qui n'est pas enregistrée"):
        sim_send("Carte inconnue", "DE" + os.urandom(3).hex().upper())
    last = st.session_state.get("sim_last")
    if c4.button("Doublon", width="stretch", icon=":material/content_copy:", disabled=last is None,
                 help="Renvoie le dernier message avec le même id. Le bridge doit l'ignorer."):
        sim_send("Doublon du dernier message", last[0], msg_id=last[1])

    m = st.session_state.get("sim_msg")
    if m:
        label, ack = m
        if ack.get("status") == "ok":
            sb.success("%s : accepté" % label, icon=":material/check:")
        elif ack.get("status") in ("unknown_tag", "error"):
            sb.error("%s : refusé (%s)" % (label, ack.get("status")), icon=":material/block:")
        else:
            sb.warning("%s : %s" % (label, ack.get("message", "?")), icon=":material/warning:")

    sb.divider()
    sb.markdown(
        "<div class='sbh'>Coffre à outils</div><div class='legend'>"
        "<div><i style='background:%s;border:1px solid %s'></i>Au coffre</div>"
        "<div><i style='border:1px dashed rgba(237,237,237,.4)'></i>Sorti, l'emplacement reste vide</div>"
        "<div><i style='border:1px dashed %s'></i>En retard, au-delà de %s</div></div>"
        % (RAISED, LINE, NEG, fmt_duration(dd.OVERDUE_HOURS * 3600)), unsafe_allow_html=True)
    sb.caption("Base %s en lecture seule" % dd.DB_PATH.name)


# --------------------------------------------------------------------------- AI assistant

def _assistant_evidence_frame(topic, snapshot):
    if topic == "low_stock":
        rows = [
            {
                "Bac": item["bin"],
                "Article": item["item"],
                "Stock": item["stock"],
                "Seuil": item["threshold"],
                "Manque": item["shortage"],
            }
            for item in snapshot["alerts"]
        ]
        columns = ["Bac", "Article", "Stock", "Seuil", "Manque"]
    else:
        rows = [
            {
                "Outil": item["tool"],
                "Référence": item["reference"],
                "Emprunteur": item["borrower"] or "—",
                "Sorti le (heure locale)": (
                    pd.to_datetime(item["checked_out_at"], utc=True)
                    .tz_convert(LOCAL_TZ)
                    .strftime("%d/%m/%Y %H:%M")
                ),
                "En retard de": fmt_duration(item["overdue_seconds"]),
            }
            for item in snapshot["overdue_tools"]
        ]
        columns = [
            "Outil",
            "Référence",
            "Emprunteur",
            "Sorti le (heure locale)",
            "En retard de",
        ]
    return pd.DataFrame(rows, columns=columns)


def _render_assistant_evidence(topic, snapshot):
    frame = _assistant_evidence_frame(topic, snapshot)
    if topic == "low_stock":
        total = snapshot["total_alerts"]
    else:
        total = snapshot["total_overdue"]

    st.caption(
        "Instantané UTC %s · %d résultat(s)" % (snapshot["generated_at"], total)
    )
    if frame.empty:
        st.info("Aucune ligne dans cet instantané.")
        return

    description = (
        "Lignes de stock bas utilisées pour répondre"
        if topic == "low_stock"
        else "Outils en retard et emprunteurs enregistrés utilisés pour répondre"
    )
    st.dataframe(
        frame,
        width="stretch",
        hide_index=True,
        height=240,
        alt=description,
    )


def _render_assistant_feedback(message, messages, totals):
    if message["role"] != "assistant" or message.get("error"):
        return
    if message.get("feedback_submitted"):
        st.caption("Avis enregistré pour cette session.")
        return

    feedback_key = "ai_assistant_feedback_%s" % message["id"]
    with st.form(
        "ai_assistant_feedback_form_%s" % message["id"],
        clear_on_submit=True,
    ):
        choice = st.selectbox(
            "Votre avis sur cette réponse",
            ["Sélectionner…"] + list(FEEDBACK_CHOICES),
            key=feedback_key,
        )
        submitted = st.form_submit_button("Envoyer l’avis")

    if not submitted:
        return
    try:
        recorded = record_assistant_feedback(
            messages, totals, message["id"], choice
        )
    except ValueError as exc:
        st.error(str(exc))
        return
    if not recorded:
        st.error("Impossible d’enregistrer l’avis pour cette réponse.")
        return
    st.success("Merci. Cet avis est comptabilisé uniquement dans cette session.")


def _set_assistant_question(question):
    st.session_state["ai_assistant_question"] = question


def page_ai_assistant():
    dashboard_data = safe_load()
    header(dashboard_data, "Assistant IA")
    st.caption(
        "Posez une question sur les stocks bas ou les outils en retard ; "
        "les réponses restent en lecture seule et citent les données utilisées."
    )

    with st.container(horizontal=True, horizontal_alignment="center"):
        with st.container(width=960):
            qwen = st.secrets.get("qwen", {})
            ollama_url = str(qwen.get("ollama_url", "http://127.0.0.1:11434"))
            model = str(qwen.get("model", "qwen2.5:3b"))
            topic_labels = {
                "Stock bas": "low_stock",
                "Outils en retard": "overdue_tools",
            }
            selected_topic = st.selectbox(
                "Sujet",
                list(topic_labels),
                key="ai_assistant_topic",
            )
            topic = topic_labels[selected_topic]
            context = topic_context_for(st.session_state, topic)
            messages = st.session_state.setdefault("ai_assistant_messages", [])
            for message in messages:
                message.setdefault("id", uuid.uuid4().hex)
            feedback_totals = st.session_state.setdefault(
                "ai_assistant_feedback_totals", new_feedback_totals()
            )

            if any(message.get("topic") == topic for message in messages):
                if st.button(
                    "Effacer la conversation de ce sujet",
                    key="ai_assistant_reset_%s" % topic,
                    help="Efface les messages et le contexte de ce sujet uniquement.",
                ):
                    clear_topic_conversation(st.session_state, topic)
                    st.rerun()

            st.markdown("**Questions d’exemple**")
            example_columns = st.columns(3, gap="small")
            for index, example in enumerate(SUGGESTED_QUESTIONS[topic]):
                example_columns[index].button(
                    example,
                    key="ai_assistant_example_%s_%d" % (topic, index),
                    on_click=_set_assistant_question,
                    args=(example,),
                    width="stretch",
                    help="Remplit le champ de question sans l’envoyer.",
                )

            with st.form("ai_assistant_question_form", clear_on_submit=True):
                question_input = st.text_area(
                    "Votre question",
                    key="ai_assistant_question",
                    height=90,
                    placeholder="Écrivez votre question ici…",
                )
                submitted = st.form_submit_button(
                    "Poser la question",
                    type="primary",
                    disabled=not question_input.strip(),
                    width="stretch",
                )

            question = question_input.strip() if submitted else None
            if question:
                messages.append(
                    {
                        "id": uuid.uuid4().hex,
                        "role": "user",
                        "content": question,
                        "topic": topic,
                    }
                )
                snapshot = None
                is_supported_question = False
                try:
                    is_supported_question = is_supported_inventory_question(
                        question, topic, history=context
                    )
                    if topic == "low_stock":
                        snapshot = low_stock_snapshot(dd.DB_PATH)
                        source_label = "alertes de stock bas"
                    else:
                        snapshot = overdue_tools_snapshot(dd.DB_PATH)
                        source_label = "outils en retard"

                    if question_requires_model(
                        question, topic, snapshot, history=context
                    ):
                        with st.spinner("Qwen analyse les données sélectionnées…"):
                            answer = answer_inventory_question(
                                question,
                                topic,
                                snapshot,
                                ollama_url,
                                model,
                                history=context,
                            )
                    else:
                        answer = answer_inventory_question(
                            question,
                            topic,
                            snapshot,
                            ollama_url,
                            model,
                            history=context,
                        )
                    assistant_message = {
                        "id": uuid.uuid4().hex,
                        "role": "assistant",
                        "content": answer,
                        "topic": topic,
                    }
                except AssistantError as exc:
                    assistant_message = {
                        "id": uuid.uuid4().hex,
                        "role": "assistant",
                        "content": str(exc),
                        "error": True,
                        "topic": topic,
                    }

                if snapshot is not None:
                    source = "Source : %s · instantané %s" % (
                        source_label,
                        snapshot["generated_at"],
                    )
                    assistant_message.update(
                        {"source": source, "evidence": snapshot}
                    )
                if not assistant_message.get("error"):
                    remember_conversation_turn(context, question, answer)
                    if is_supported_question:
                        assistant_message.update(
                            {
                                "followups": FOLLOW_UP_QUESTIONS[topic],
                                "followup_label": "Questions de suivi",
                            }
                        )
                    else:
                        assistant_message.update(
                            {
                                "followups": {
                                    suggested_question: suggested_question
                                    for suggested_question in SUGGESTED_QUESTIONS[topic]
                                },
                                "followup_label": "Questions suggérées",
                            }
                        )
                messages.append(assistant_message)

            topic_messages = [
                message
                for message in messages
                if message.get("topic") == topic
            ]
            latest_answer = next(
                (
                    message
                    for message in reversed(topic_messages)
                    if message.get("role") == "assistant"
                ),
                None,
            )
            latest_question = next(
                (
                    message
                    for message in reversed(topic_messages)
                    if message.get("role") == "user"
                ),
                None,
            )
            if latest_answer:
                if latest_question:
                    st.caption("Question : " + latest_question["content"])
                st.subheader("Réponse")
                if latest_answer.get("error"):
                    st.error(latest_answer["content"])
                else:
                    st.markdown(latest_answer["content"])
                if "evidence" in latest_answer:
                    notice = truncated_snapshot_notice(
                        topic, latest_answer["evidence"]
                    )
                    if notice:
                        st.warning(notice)
                if source := latest_answer.get("source"):
                    st.caption(source)
                if "evidence" in latest_answer:
                    _render_assistant_evidence(
                        topic, latest_answer["evidence"]
                    )
                _render_assistant_feedback(
                    latest_answer, messages, feedback_totals
                )

                followups = latest_answer.get("followups", {})
                if followups and not latest_answer.get("error"):
                    st.markdown("**" + latest_answer.get(
                        "followup_label", "Questions de suivi"
                    ) + "**")
                    followup_columns = st.columns(
                        min(4, len(followups)), gap="small"
                    )
                    for index, (label, prompt) in enumerate(followups.items()):
                        followup_columns[index % len(followup_columns)].button(
                            label,
                            key="ai_assistant_followup_%s_%d"
                            % (latest_answer["id"], index),
                            on_click=_set_assistant_question,
                            args=(prompt,),
                            width="stretch",
                        )
            else:
                st.info("La réponse apparaîtra ici après l’envoi de votre question.")

            latest_answer_index = next(
                (
                    index
                    for index in range(len(topic_messages) - 1, -1, -1)
                    if topic_messages[index].get("role") == "assistant"
                ),
                -1,
            )
            previous_messages = topic_messages[:max(0, latest_answer_index - 1)]
            if previous_messages:
                with st.expander("Échanges précédents"):
                    for message in previous_messages:
                        with st.chat_message(message["role"]):
                            if message.get("error"):
                                st.error(message["content"])
                            else:
                                st.markdown(message["content"])
                            if source := message.get("source"):
                                st.caption(source)
                            if "evidence" in message:
                                _render_assistant_evidence(
                                    topic, message["evidence"]
                                )
                            _render_assistant_feedback(
                                message, messages, feedback_totals
                            )

            total_feedback = sum(feedback_totals.values())
            if total_feedback:
                feedback_summary = " · ".join(
                    "%s: %d" % (label, feedback_totals[category])
                    for label, category in FEEDBACK_CHOICES.items()
                    if feedback_totals[category]
                )
                st.caption(
                    "Bilan de cette session (non conservé après fermeture) : "
                    + feedback_summary
                )


# --------------------------------------------------------------------------- main

def main():
    require_authentication()
    mqtt = mqtt_settings()
    global LINK
    LINK = get_link(
        str(mqtt["host"]),
        int(mqtt["port"]),
        str(mqtt["dashboard_username"]),
        str(mqtt["dashboard_password"]),
        str(mqtt["admin_token"]),
    )

    if not dd.DB_PATH.exists():
        st.error("Base de données introuvable : `%s`. Lancez `python seed.py`." % dd.DB_PATH)
        return
    pages = [
        st.Page(page_live, title="Suivi", icon=":material/monitoring:", default=True),
        st.Page(page_people, title="Équipe", icon=":material/group:", url_path="personnes"),
        st.Page(page_history, title="Journal", icon=":material/history:", url_path="historique"),
        st.Page(page_reports, title="Rapports", icon=":material/insights:", url_path="rapports"),
        st.Page(page_stock, title="Stock", icon=":material/inventory_2:", url_path="consommables"),
        st.Page(
            page_ai_assistant,
            title="Assistant IA",
            icon=":material/chat:",
            url_path="assistant-ia",
            help="Consultez les alertes de stock bas et les outils en retard ; l’assistant reste en lecture seule.",
        ),
        st.Page(page_tech, title="Technique", icon=":material/lan:", url_path="technique"),
    ]
    if current_user_is_admin():
        pages.append(st.Page(page_admin, title="Admin",
                             icon=":material/admin_panel_settings:", url_path="admin"))
    nav = st.navigation(pages, position="top")
    try:
        dashboard_data = dd.load_data()
        tools = dashboard_data["tools"]
        devices = dashboard_data["devices"]
    except Exception:
        tools = pd.DataFrame(columns=["Outil", "Tag", "Etat"])
        devices = pd.DataFrame(columns=["Appareil", "En ligne"])
    sidebar(tools, devices)
    nav.run()


main()
