"""
services/get_ha_state.py — Read the state of a Home Assistant entity

Allows Kira to answer questions about the state of the home:
  "What is the outside temperature?"
  "Is the living room light on?"
  "What is the humidity in the bedroom?"

All response strings come from config/lang/<lang>.yaml via LANG.
No hardcoded language-specific text in this file.

Uses the HA REST API: GET /api/states/<entity_id>
"""

import os
import re
from typing import TYPE_CHECKING

import requests
from dotenv import load_dotenv

from services.diagnostics import report_failure
from services.ha_confirmation import read_state_response
from services.home_assistant_tls import request_options

if TYPE_CHECKING:
    from services.config_loader import KiraConfig, LangConfig

_LANG: LangConfig | None
_KIRA: KiraConfig | None

try:
    from services.config_loader import KIRA as _KIRA
    from services.config_loader import LANG as _LANG
except ImportError:
    _LANG = None
    _KIRA = None

load_dotenv()

HA_URL   = os.getenv("HA_URL_C", os.getenv("HA_URL", "https://homeassistant.local:8443")).rstrip("/").removesuffix("/api")
HA_TOKEN = os.getenv("HA_TOKEN", "")
TIMEOUT  = 5


# ── Language helpers ──────────────────────────────────────────────────────────

def _t(key: str, **kwargs) -> str:
    """
    Returns a translated string from LANG config.
    Falls back to the key itself if LANG unavailable or key missing.
    """
    if _LANG and hasattr(_LANG, "_d"):
        tpl = _LANG._d.get(key, "")
        if tpl:
            try:
                return tpl.format(**kwargs)
            except KeyError:
                return tpl
    return key


def _unit_label(unit: str) -> str:
    """Returns the spoken label for a HA unit of measurement."""
    if _LANG and hasattr(_LANG, "_d"):
        labels = _LANG._d.get("unit_labels", {})
        return labels.get(unit, unit)
    return unit


def _binary_state_label(state: str) -> str:
    """Returns the spoken label for a binary state value."""
    if _LANG and hasattr(_LANG, "_d"):
        labels = _LANG._d.get("binary_state_labels", {})
        return labels.get(state.lower(), state)
    return state


# ── Public interface ──────────────────────────────────────────────────────────

def run(entity_id: str) -> str:
    """Never substitute another device when a requested state is absent."""
    if not HA_TOKEN or not HA_URL:
        return _t("ha_unavailable")
    entity = _fetch_state(entity_id, {"Authorization": f"Bearer {HA_TOKEN}"})
    if entity is None:
        return _t("ha_state_unverified")
    return _format_state(entity)


def _fetch_state(entity_id: str, headers: dict) -> dict | None:
    if not isinstance(entity_id, str) or not re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", entity_id):
        return None
    url = f"{HA_URL}/api/states/{entity_id}"
    try:
        with requests.get(
            url, headers=headers, timeout=TIMEOUT, stream=True,
            **request_options(url, _KIRA.ha_ca_bundle if _KIRA else ""),
        ) as response:
            return read_state_response(response, entity_id)
    except (requests.RequestException, OSError, ValueError, TypeError, RecursionError) as error:
        report_failure("Home Assistant state read failed", error)
        return None


def _format_state(entity: dict) -> str:
    """
    Converts a HA state dict into a natural language sentence.
    All strings come from LANG config (multilingual).
    """
    state     = entity.get("state", "")
    attrs     = entity.get("attributes", {})
    entity_id = entity.get("entity_id", "")
    domain    = entity_id.split(".")[0] if "." in entity_id else ""
    name      = attrs.get("friendly_name", entity_id.replace("_", " "))
    unit      = attrs.get("unit_of_measurement", "")

    if not isinstance(state, str) or not state.strip() or state in ("unknown", "unavailable"):
        return _t("sensor_unavailable_reply", name=name)
    if domain in {"light", "switch", "input_boolean", "binary_sensor"} and state not in {"on", "off"}:
        return _t("sensor_unavailable_reply", name=name)

    # ── Numeric sensor (temperature, humidity, CO2...) ────────────────────────
    if domain == "sensor":
        try:
            value = float(state)
            unit_label = _unit_label(unit)
            if unit == "°C":
                return _t("sensor_celsius_reply", name=name, value=f"{value:.1f}")
            elif unit == "%":
                return _t("sensor_percent_reply", name=name, value=f"{value:.0f}")
            else:
                return _t("sensor_generic_reply", name=name, value=value, unit=unit_label)
        except ValueError:
            return _t("sensor_text_reply", name=name, state=state)

    # ── Lights ────────────────────────────────────────────────────────────────
    if domain == "light":
        brightness = attrs.get("brightness")
        if type(brightness) is int and 0 < brightness <= 255 and state == "on":
            pct = int(brightness / 255 * 100)
            return _t("light_brightness_reply", name=name, pct=pct)
        if state == "on":
            return _t("light_on_reply", name=name)
        return _t("light_off_reply", name=name)

    # ── Switches / inputs ─────────────────────────────────────────────────────
    if domain in ("switch", "input_boolean"):
        name_lower = name.lower()
        lamp_kw = (_LANG._d.get("lamp_keywords", []) if _LANG and hasattr(_LANG, "_d")
                   else ["lamp", "light", "led"])
        is_lamp = any(w in name_lower for w in lamp_kw)
        if is_lamp:
            return _t("switch_lamp_on" if state == "on" else "switch_lamp_off", name=name)
        return _t("switch_on" if state == "on" else "switch_off", name=name)

    # ── Covers (shutters, blinds) ─────────────────────────────────────────────
    if domain == "cover":
        if state == "open":
            pos = attrs.get("current_position")
            if pos is not None:
                return _t("cover_open_pct", name=name, pos=pos)
            return _t("cover_open", name=name)
        if state == "closed":
            return _t("cover_closed", name=name)
        if state == "opening":
            return _t("cover_opening", name=name)
        if state == "closing":
            return _t("cover_closing", name=name)
        return _t("cover_state", name=name, state=state)

    # ── Climate / thermostat ──────────────────────────────────────────────────
    if domain == "climate":
        current = attrs.get("current_temperature")
        target  = attrs.get("temperature")
        parts   = []
        if current is not None:
            parts.append(_t("climate_current_temp", value=current))
        if target is not None:
            parts.append(_t("climate_target_temp", value=target))
        if parts:
            return _t("climate_reply", name=name, parts=", ".join(parts))
        return _t("climate_mode", name=name, mode=state)

    # ── Local weather station ─────────────────────────────────────────────────
    if domain == "weather":
        temp = attrs.get("temperature")
        if temp is not None:
            return _t("weather_local_reply", temp=temp, cond=state)
        return _t("weather_local_cond", cond=state)

    # ── Binary sensors ────────────────────────────────────────────────────────
    if domain == "binary_sensor":
        device_class = attrs.get("device_class", "")
        state_lower  = state.lower()
        name_lower_bs = name.lower()

        # Mailbox / parcel detection
        mailbox_kw = (_LANG._d.get("mailbox_keywords", []) if _LANG and hasattr(_LANG, "_d")
                      else ["mail", "mailbox", "parcel"])
        is_mailbox = any(kw in name_lower_bs or kw in entity_id.lower()
                         for kw in mailbox_kw)
        if is_mailbox:
            is_detected = state_lower == "on"
            parcel_kw = (_LANG._d.get("parcel_keywords", []) if _LANG and hasattr(_LANG, "_d")
                         else ["parcel"])
            if any(kw in name_lower_bs or kw in entity_id.lower()
                   for kw in parcel_kw):
                key = "parcel_detected" if is_detected else "parcel_empty"
            else:
                key = "mail_detected" if is_detected else "mail_empty"
            result = _t(key)
            return result if result != key else state

        # Connectivity: gateway, LoRa
        is_conn = (
            device_class == "connectivity"
            or any(kw in entity_id.lower()
                   for kw in ["gateway", "lora", "router", "network", "status"])
        )
        if is_conn:
            if state_lower == "on":
                return _t("connectivity_on", name=name)
            return _t("connectivity_off", name=name)

        # Presence
        if device_class in ("presence", "occupancy"):
            return _t("presence_on" if state_lower == "on" else "presence_off", name=name)

        # Door / window / garage
        if device_class in ("window", "door", "garage_door"):
            return _t("opening_open" if state_lower == "on" else "opening_closed", name=name)

        # Motion
        if device_class == "motion":
            return _t("motion_on" if state_lower == "on" else "motion_off", name=name)

        state_label = _binary_state_label(state_lower)
        return _t("binary_generic_reply", name=name, state=state_label)

    # ── Fallback ──────────────────────────────────────────────────────────────
    state_label = _binary_state_label(state.lower())
    return _t("fallback_reply", name=name, state=state_label)


# ── Command-line test ─────────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys
    entity = sys.argv[1] if len(sys.argv) > 1 else "weather.home"
    print(f"Entity : {entity}")
    print(f"Result : {run(entity)}")
