"""
Kira Voice Assistant — Main FastAPI server.
Handles audio transcription, LLM routing, Home Assistant control and TTS synthesis.
"""

import asyncio
import atexit
import importlib
import json
import logging
import os
import re
import secrets
import sqlite3
import subprocess
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from types import ModuleType
from typing import Any

import requests
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from httpx import HTTPError
from ollama import ResponseError

from backends import llm, memory, stt
from backends import tts as tts_backend
from services.answer_reuse import AnswerReuse
from services.chat_stream import chat_phase, current_stream
from services.conversation_context import ConversationContext
from services.conversation_memory import ConversationMemory
from services.diagnostics import report_failure
from services.explicit_memory import ExplicitMemoryCapacityError, MemoryCommands
from services.ha_confirmation import (
    confirm_states,
    conversation_action_result,
    read_state_response,
)
from services.home_assistant_tls import request_options as ha_request_options
from services.home_command_routing import HomeCommandRouting
from services.home_state_routing import StateOverview, state_targets
from services.inference_profile import is_text_chat, spoken_summary, text_chat
from services.inference_progress import notify_inference_started
from services.information_routing import requires_search
from services.light_followup import LightReferences, Service, Targets, light_followup
from services.light_overview import LightOverview, light_overview
from services.natural_memory import Assertion, MemoryPolicy, NaturalMemory, person_names
from services.quick_replies import QuickReplies
from services.request_scheduler import (
    ExecutionSettings,
    RequestBusy,
    RequestScheduler,
    SerialWorker,
)
from services.semantic_memory import SelectedMemory, SemanticMemory, select_evidence
from services.spoken_response import spoken_text
from services.stage_timing import observation, record_model, timed
from services.thread_context import current_thread, scope
from services.voice_context import VoiceFocus, general_topic
from services.voice_input_filter import VoiceInputFilter
from services.voice_preview import VoiceAdmission, VoicePreviews
from services.voice_sentences import VoiceSentences, direct_answer
from transport.chat_memory import memory_change
from transport.chat_response import chat_response
from transport.inference_response import inference_response
from transport.speech_response import PCM_TYPE, speech_response
from transport.thread_request import read_thread, valid_preview
from transport.voice_response import VOICE_TYPE, voice_response

# ------------------------- Centralized YAML configuration ------------------------- 
# Loaded before all everything else — provides KIRA, LANG, PERSONAS, PHONETIC, ROOM_GROUPS
load_dotenv()  # Load the .env file first for the secrets.
try:
    from services.config_loader import KIRA, LANG, PERSONAS, PHONETIC, ROOM_GROUPS
    print("✅ Config YAML chargée")
except ImportError as _ce:
    raise RuntimeError(
        "❌ config_loader.py is required but could not be imported. "
        "❌ Check that the file exists and that all dependencies are installed."
    ) from _ce

HOME_COMMAND_ROUTING = HomeCommandRouting.from_resources(
    LANG._d, PERSONAS.assistant_variants
)

# Persistent state must be available before context construction and warm-up.
memory.init()
LIGHT_REFERENCES = LightReferences()
NATURAL_MEMORY = NaturalMemory()
SEMANTIC_MEMORY = SemanticMemory()
atexit.register(memory.close)

EXECUTION_SETTINGS = ExecutionSettings.load()
REQUEST_SCHEDULER = RequestScheduler(EXECUTION_SETTINGS)
SPEECH_WORKER = SerialWorker("homecortex-speech")
VOICE_PREVIEWS = VoicePreviews()
VOICE_ADMISSION = VoiceAdmission()
TTS_WORKER = SerialWorker("homecortex-tts")
LOCAL_LLM_WORKER = SerialWorker("homecortex-local-llm")
atexit.register(SPEECH_WORKER.close)
atexit.register(TTS_WORKER.close)
atexit.register(LOCAL_LLM_WORKER.close)
atexit.register(REQUEST_SCHEDULER.close)

# ------------------------- Speaker identification -------------------------
#  Enable/Disable from kira.yaml → speaker.enabled
speaker_backend: ModuleType | None
try:
    from backends import speaker as _speaker_module
    speaker_backend = _speaker_module
    if KIRA.speaker_enabled:
        SPEECH_WORKER.call(speaker_backend.init)
        print("✅ Speaker ID initialized")
    else:
        speaker_backend = None
        print("ℹ️  Speaker ID disabled (kira.yaml → speaker.enabled: false)")
except (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error, HTTPError, ResponseError, subprocess.SubprocessError) as _e:
    speaker_backend = None
    report_failure("Optional inference operation failed", _e)

# ──────────────────────────────────────────────
# CONFIG LOADING AT STARTUP
# ──────────────────────────────────────────────

def load_prompt_from_file(file_name="prompt.txt"):
    """
    Load the system prompt for the LLM (kept complete).
    WARNING: do NOT use this full text as the initial_prompt for Whisper.
    Whisper hallucinates the prompt if the audio is short or ambiguous.
    """
    if os.path.exists(file_name):
        with open(file_name, "r", encoding="utf-8") as f:
            return f.read().strip()
    return "Kira est une assistante vocale domotique en français."

def load_whisper_hint() -> str:
    """
    Minimal hint for Whisper — helps with home automation vocabulary.
    Includes HA entity names so Whisper transcribes them correctly.
    PAS de phrases complètes → risque d'hallucination.
    """
    base = "allume, éteins, éteindre, éteint, ouvre, ferme, coupe, active, volet, lumière, salon, escalier, entrée, LoRa, gateway, Zigbee"
    # Ajouter les noms d'entités HA si dispo (chargés après ce hint au démarrage)
    # → sera mis à jour dynamiquement après load_ha_entities()
    return base

def load_ha_entities(file_name="config/ha_entities.json") -> list[str]:
    """
    Load HA entities from the REST API at startup.

    Fallback to ha_entities.json if HA is unreachable.
    Automatically caches in ha_entities.json for the next offline startup.
    """
    try:
        from services.ha_entities_loader import load_ha_entities as _dynamic_load
        return _dynamic_load(fallback_file=file_name)
    except ImportError:
        print(f"⚠️  services.ha_entities_loader not found — fallback to {file_name}")
        if not os.path.exists(file_name):
            print(f"⚠️  {file_name} not found — fuzzy matching disabled.")
            return []
        with open(file_name, "r", encoding="utf-8") as f:
            data = json.load(f)
        entities = [e for e in data.get("entities", []) if not e.startswith("_")]
        print(f"✅ {len(entities)} HA entity(ies) loaded (static file)")
        return entities


def load_satellites_config(file_name="config/satellites.json") -> tuple[dict, list[str]]:
    """
    Load :
    - the token table → {id, room, location}
    - the list of known rooms (for injection detection in HA commands)

    Format satellites.json :
    {
      "rooms": ["salon", "chambre", "cuisine", ...],   ← known rooms in the house
      "satellites": [
        { "token": "...", "id": 1, "room": "entrée", "location": "hall d'entrée" },
        ...
      ]
    }
    """
    if not os.path.exists(file_name):
        print(f"⚠️  File {file_name} not found — satellite authentication disabled.")
        return {}, []
    with open(file_name, "r", encoding="utf-8") as f:
        data = json.load(f)

    # Table satellites
    table = {}
    for sat in data.get("satellites", []):
        table[sat["token"]] = {
            "id":       sat["id"],
            "room":     sat["room"],
            "location": sat.get("location", sat["room"]),
        }

    # List of known rooms
    rooms = data.get("rooms", [])

    # Load chat clients as well (kira-web, kira-chat CLI, etc.)
    for client in data.get("chat_clients", []):
        tok = client.get("token", "")
        if tok:
            table[tok] = {
                "id":       client.get("id", -1),
                "room":     client.get("default_room", "chat"),
                "location": client.get("description", "chat interface"),
                "is_chat":  True,
                "manage_memory": client.get("manage_memory") is True,
                "name":     client.get("name", "chat"),
            }
            print("Chat client configuration loaded")

    sat_count = len([v for v in table.values() if not v.get("is_chat")])
    print(f"✅ {sat_count} satellite(s) loaded: {[v['room'] for v in table.values() if not v.get('is_chat')]}")
    print(f"✅ {len(rooms)} known room(s): {rooms}")
    return table, rooms

SYSTEM_PROMPT_FULL = load_prompt_from_file(f"prompt_{LANG.language}.txt")  # For the LLM (full)
WHISPER_HINT       = load_whisper_hint()        # For Whisper (minimal, anti-hallucination)
SATELLITES_TABLE, HA_ROOMS = load_satellites_config()
HA_ENTITIES = load_ha_entities()

try:
    from services.ha_entities_loader import get_entity_id_map as _get_map
    HA_ENTITY_ID_MAP = _get_map()
    print(f"✅ {len(HA_ENTITY_ID_MAP)} entity_id mapped")
except (ImportError, OSError, ValueError, TypeError, KeyError, RuntimeError, requests.RequestException) as _e:
    HA_ENTITY_ID_MAP = {}
    print(f"⚠️  entity_id_map : {_e}")

# Map alias → entity_id (from core.entity_registry)
try:
    from services.ha_entities_loader import get_alias_map as _get_alias_map
    HA_ALIAS_MAP = _get_alias_map()
    print(f"✅ {len(HA_ALIAS_MAP)} alias loaded")
except (ImportError, OSError, ValueError, TypeError, KeyError, RuntimeError, requests.RequestException) as _e:
    HA_ALIAS_MAP = {}
    print(f"⚠️  alias_map : {_e}")

# Map room → entities in this room (to resolve "lamp" → "Entrance Lamp")
try:
    from services.ha_entities_loader import get_room_entity_map as _get_room_map
    HA_ROOM_ENTITY_MAP = _get_room_map()
except (ImportError, OSError, ValueError, TypeError, KeyError, RuntimeError, requests.RequestException) as _e:
    HA_ROOM_ENTITY_MAP = {}
    print(f"⚠️  room_entity_map : {_e}")

# Room groups — voice commands that control all lights in a room
# "turn on bedroom 1" → turns on/off all lights in bedroom 1
# Loaded from HA_ALIAS_MAP: if "bedroom 1" is a HA group → direct
# Otherwise, use the list of entity_id below
# Room groups from config/room_groups.yaml via ROOM_GROUPS
ROOM_LIGHT_GROUPS = {}
if ROOM_GROUPS and ROOM_GROUPS.groups:
    for _alias, _eids in ROOM_GROUPS.groups.items():
        ROOM_LIGHT_GROUPS[_alias] = _eids if isinstance(_eids, list) else [_eids]
        
print(f"✅ {len(ROOM_LIGHT_GROUPS)} room light group(s) configured")

# Proactive scheduler from kira.yaml → proactive.enabled
if KIRA.proactive_enabled:
    try:
        _start_scheduler = importlib.import_module("services.proactive").start_scheduler
        _proactive_scheduler = _start_scheduler(SATELLITES_TABLE)
    except (ImportError, OSError, ValueError, TypeError, KeyError, RuntimeError, requests.RequestException) as _e:
        print(f"⚠️  Proactive scheduler not started: {_e}")
else:
    print("ℹ️  Proactive announcements disabled (kira.yaml → proactive.enabled: false)")

# Enrich Whisper hint with HA entity names
# Examples: "Lampe Petit Salon, Volet Salon" → Whisper transcribes proper names better
if HA_ENTITIES:
    # Filter out first and last names from the Whisper hint
    # to prevent Whisper from hallucinating HA commands with first names
    FAMILY_NAMES = set(PERSONAS.family_names)
    safe_entities = [
        e for e in HA_ENTITIES
        if not any(name in e.lower() for name in FAMILY_NAMES)
    ]
    # Also include aliases (short terms like "petit salon", "chambre un")
    alias_terms = [
        k for k in HA_ALIAS_MAP
        if not any(name in k for name in FAMILY_NAMES)
        and len(k) > 2
    ] if HA_ALIAS_MAP else []
    all_hints    = sorted(set(list(safe_entities[:10]) + alias_terms[:15]))[:20]
    entity_hints = ", ".join(all_hints)
    WHISPER_HINT = f"allume, éteins, ouvre, ferme, coupe, active, volet, lumière, LoRa, gateway, Zigbee, {entity_hints}"
    print(f"✅ Whisper hint : {len(safe_entities)} entités + {len(alias_terms)} alias")  # token → {id, room, location}  +  liste pièces

# ──────────────────────────────────────────────
# SATELLITE CONVERSATIONAL MEMORY
# Key = satellite_id, Value = deque of messages
# ──────────────────────────────────────────────
MEMORY_SIZE = 10   # Number of turns retained (user + assistant)

def get_memory(satellite_id: int) -> deque:
    thread = current_thread.get()
    return deque(thread.history) if thread else CONVERSATION_MEMORY.get(satellite_id)


def push_memory(satellite_id: int, role: str, content: str) -> None:
    if current_thread.get() is None:
        CONVERSATION_MEMORY.append(satellite_id, role, content)


def _save_exchange(identity: int, text: str, reply: str) -> None:
    if current_thread.get() is None:
        push_memory(identity, "user", text)
        push_memory(identity, "assistant", reply)
        memory.save_exchange(identity, text, reply)


CONVERSATION_MEMORY = ConversationMemory(memory, max_turns=MEMORY_SIZE)

# ──────────────────────────────────────────────
# DYNAMIC SERVICES (tools)
# ──────────────────────────────────────────────
SERVICES_DYNAMIQUES: dict[str, Callable[..., Any]] = {}

def charger_capacites():
    """
    Loads tools from config/tools_config_<lang>.json. 
    Format: {"active_tools": [...], "definitions": [...]}
    """
    
    lang = LANG.language
    tools_file = f"config/tools_config_{lang}.json"

    if not os.path.exists(tools_file):
        raise FileNotFoundError(
            f"Missing tools config file for language '{lang}': {tools_file}"
        )

    print(f"✅ Tools config: {tools_file}")

    with open(tools_file, "r", encoding="utf-8") as f:
        config = json.load(f)

    active_tools = config["active_tools"]
    definitions = config["definitions"]

    tools_ollama = []

    for tool_def in definitions:
        name = tool_def["function"]["name"]

        if name not in active_tools:
            continue

        try:
            module = importlib.import_module(f"services.{name}")
            SERVICES_DYNAMIQUES[name] = module.run
            tools_ollama.append(tool_def)
            print(f"✅ Loaded capacity: {name}")
        except (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error, HTTPError, ResponseError, subprocess.SubprocessError) as e:
            raise RuntimeError(
                f"Failed to load service '{name}'"
            ) from e

    return tools_ollama

KIRA_TOOLS = charger_capacites()

# ──────────────────────────────────────────────
# ENVIRONMENT — secrets only from .env
# All functional parameters are in kira.yaml
# ──────────────────────────────────────────────
os.environ["PATH"] += os.pathsep + "/opt/homebrew/bin"
# load_dotenv() already called at the top of the file

# Secrets (never in kira.yaml)
API_TOKEN = os.getenv("KIRA_API_TOKEN")
HA_TOKEN  = os.getenv("HA_TOKEN")
HA_URL    = os.getenv("HA_URL")

# Functional parameters from kira.yaml
USE_LLM = 1 if KIRA.llm_enabled else 0

# Warm-up runs after the shared conversation prefix and tool schemas are available.

# Name variants from kira.yaml → personas.assistant_variants
MOTS_KIRA = PERSONAS.assistant_variants

@timed("llm")
def _chat_llm(messages, tools=None):
    notify_inference_started()
    stream = current_stream()
    if isinstance(stream, VoiceSentences):
        stream.enabled = not tools
        stream.mark("model_ms")
    if stream is not None:
        chat_phase("thinking")
        operation = lambda: llm.chat_stream(messages, tools, stream)
        result = operation() if llm.backend_name() == "ollama" else LOCAL_LLM_WORKER.call(operation)
    elif llm.backend_name() == "ollama":
        result = llm.chat(messages, tools=tools)
    else:
        result = LOCAL_LLM_WORKER.call(llm.chat, messages, tools=tools)
    record_model(result.get("raw", {}))
    return result


async def _dispatch(identity: Any, operation: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        turn = operation is _process_audio or operation is _run_pipeline
        return await REQUEST_SCHEDULER.run(
            identity, operation, *args,
            before_slot=VOICE_ADMISSION.yield_to_speech if turn else None, **kwargs,
        )
    except RequestBusy as error:
        raise HTTPException(status_code=503, detail="Service temporarily busy", headers={"Retry-After": "1"}) from error


async def _prepare_voice(delay: int) -> int:
    logger = logging.getLogger("uvicorn.error")
    started = asyncio.get_running_loop().time()
    try:
        loaded = await asyncio.to_thread(TTS_WORKER.call, tts_backend.warmup)
    except (OSError, EOFError, RuntimeError, ValueError) as error:
        retry = min(delay * 2, 300)
        logger.warning(
            "Voxtral warmup failed. Retrying in %d seconds", retry,
            extra={"event": "voice_warmup", "error_type": type(error).__name__},
        )
        return retry
    if loaded:
        elapsed = asyncio.get_running_loop().time() - started
        logger.info("Voxtral worker ready in %.1f ms", elapsed * 1000)
    return 10


async def _monitor_voice(delay: int) -> None:
    while True:
        await asyncio.sleep(delay)
        delay = await _prepare_voice(delay)


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    monitor = None
    try:
        async with asyncio.TaskGroup() as tasks:
            if tts_backend.backend_name() == "voxtral":
                delay = await _prepare_voice(10)
                monitor = tasks.create_task(_monitor_voice(delay))
            try:
                yield
            finally:
                if monitor is not None:
                    monitor.cancel()
    finally:
        await REQUEST_SCHEDULER.aclose()
        LOCAL_LLM_WORKER.close()
        if monitor is not None:
            await asyncio.to_thread(TTS_WORKER.call, tts_backend.close_voice)
        TTS_WORKER.close()
        SPEECH_WORKER.close()
        memory.close()


app = FastAPI(lifespan=_lifespan)


@app.middleware("http")
async def measure_processing_stages(request: Request, call_next):
    if request.url.path not in {"/transcribe", "/chat", "/chat/stream", "/chat/thread/stream", "/chat/thread/voice", "/tts"}:
        return await call_next(request)
    with observation() as timings:
        response = await call_next(request)
    response.headers["Server-Timing"] = timings.header()
    return response

# ──────────────────────────────────────────────
# SATELLITE AUTHENTICATION
# ──────────────────────────────────────────────

def authenticate_satellite(request: Request) -> dict | None:
    """Keep the legacy fallback closed when no administrator credential is configured."""
    token = request.headers.get("X-Token", "")
    if SATELLITES_TABLE:
        satellite = SATELLITES_TABLE.get(token)
        if satellite is not None:
            return satellite
    elif API_TOKEN and secrets.compare_digest(token.encode("utf-8"), API_TOKEN.encode("utf-8")):
        return {"id": 0, "room": "unknown", "location": "unknown"}
    logging.getLogger(__name__).warning(
        "Satellite authentication rejected", extra={"event": "satellite_authentication"}
    )
    return None

# ──────────────────────────────────────────────
# HOME ASSISTANT
# ──────────────────────────────────────────────

# Whisper phonetic corrections → correct technical terms that are often misheard by Whisper.
# Whisper often confuses technical proper nouns with common words
# Phonetic corrections from config/phonetic.yaml via PHONETIC
WHISPER_PHONETIC_FIXES = PHONETIC.corrections


def normalize_for_ha(text: str, room: str = "") -> str:
    """Apply room defaults only when no explicit device name was spoken."""
    if HOME_COMMAND_ROUTING.is_command(text) and not HOME_COMMAND_ROUTING.is_generic_command(text):
        return text

    if not HA_ENTITIES:
        return text   # No entities loaded → send as is

    # ──------------------------- Direct resolution by alias ──-------------------------
    # Aliases defined in HA (Assist) are the source of truth
    # "petit salon" → switch.lampe_petit_salon directly, without fuzzy-match
    if HA_ALIAS_MAP:
        # SSeparate action and entity
        parts = text.split(",", 1)
        action      = parts[0].strip()
        entity_part = parts[1].strip() if len(parts) > 1 else text

        entity_lower = entity_part.lower().strip()

        # Look for the alias in the map
        if entity_lower in HA_ALIAS_MAP:
            entity_id = HA_ALIAS_MAP[entity_lower]
            print(f"  HA alias : '{entity_part}' → {entity_id}")
            # Send action + original alias — HA Assist understands aliases
            return f"{action}, {entity_part}" if len(parts) > 1 else text

        # Look also without articles
        import re as _re_alias
        entity_no_article = _re_alias.sub(r"^(le |la |les |l'|un |une )", "", entity_lower).strip()
        if entity_no_article in HA_ALIAS_MAP:
            entity_id = HA_ALIAS_MAP[entity_no_article]
            print(f"  HA alias (without article) : '{entity_part}' → {entity_id}")
            return f"{action}, {entity_no_article}" if len(parts) > 1 else entity_no_article

    # ──------------------------- Resolution by room ──-------------------------
    # If the command is short and ambiguous (e.g., "allume lampe", "éteins lumière")
    # and we know the room of the satellite → use the entities of that room
    lower_text = text.lower()
    generic_terms = ["lampe", "lumière", "volet", "store", "prise", "chauffage", "clim"]
    is_generic    = any(t in lower_text for t in generic_terms)
    has_room_hint = any(r in lower_text for r in HA_ROOMS)  # e.g., "salon" already in the text

    if is_generic and not has_room_hint and room and room in HA_ROOM_ENTITY_MAP:
        room_entities = HA_ROOM_ENTITY_MAP[room]
        # Search for the right domain according to the generic term used:
        domain_filter = None
        if any(t in lower_text for t in ["lampe", "lumière", "spot", "led"]):
            domain_filter = "light"
        elif any(t in lower_text for t in ["volet", "store", "rideau"]):
            domain_filter = "cover"
        elif any(t in lower_text for t in ["prise", "interrupteur"]):
            domain_filter = "switch"
        elif any(t in lower_text for t in ["chauffage", "thermostat", "clim"]):
            domain_filter = "climate"

        candidates = [
            e for e in room_entities
            if domain_filter is None or e["domain"] == domain_filter
        ]

        if len(candidates) == 1:
            # Only one matching entity → certain match
            matched_name = candidates[0]["name"]
            # Extract the action verb
            verb = text.strip().split()[0] if text.strip() else ""
            print(f"  HA room resolve [{room}] : '{text}' -> '{verb}, {matched_name}'")
            return f"{verb}, {matched_name}"
        elif len(candidates) > 1:
            _best = None
            for _cand in candidates:
                _cname = _cand["name"].lower()
                if _cname in lower_text:
                    _best = _cand
                    break
            # Vérifier aussi dans HA_ALIAS_MAP
            if not _best and HA_ALIAS_MAP:
                for _alias, _eid in sorted(HA_ALIAS_MAP.items(), key=lambda x: len(x[0]), reverse=True):
                    if _alias in lower_text:
                        # Trouver le candidat correspondant
                        for _cand in candidates:
                            if _cand["entity_id"] == _eid:
                                _best = _cand
                                break
                        if _best:
                            break
                matched_name = _best["name"] if _best else candidates[0]["name"]
                verb = text.strip().split()[0] if text.strip() else ""
                print(f"  HA room resolve [{room}] multi : '{text}' -> '{verb}, {matched_name}'")
                return f"{verb}, {matched_name}"

    # Apply Whisper phonetic corrections
    import re as _re
    text_fixed = text
    for wrong, correct in PHONETIC.corrections.items():
        text_fixed = _re.sub(rf"(?i)\b{_re.escape(wrong)}\b", correct, text_fixed)
    if text_fixed != text:
        print(f"  Phonetic correction : '{text}' → '{text_fixed}'")
        text = text_fixed

    import re
    from difflib import get_close_matches

    # Separate the verb/action from the entity name (split at the comma)
    # "Turn off, Small Living Room Lamp" → action="turn off", entity_part="Small Living Room Lamp"
    parts = text.split(",", 1)
    action      = parts[0].strip()
    entity_part = parts[1].strip() if len(parts) > 1 else ""

    if not entity_part:
        # No comma → try on the whole text after the first word
        words = text.split(" ", 1)
        action      = words[0]
        entity_part = words[1].strip() if len(words) > 1 else ""

    if not entity_part:
        return text

    # Normalization of the entity part:
    # 1. Remove articles ("les ", "le ", "la ", "l'", "des ")
    entity_clean = re.sub(r"(?i)^(les?|la|l'|des?)\s+", "", entity_part).strip()

    # 2. Fuzzy match on known entities (case-insensitive)
    entity_lower  = entity_clean.lower()
    entities_lower = {e.lower(): e for e in HA_ENTITIES}

    # Attempting an exact match first
    if entity_lower in entities_lower:
        matched = entities_lower[entity_lower]
        print(f"  HA normalize (exact): '{entity_part}' → '{matched}'")
        return f"{action}, {matched}"

    # Fuzzy match : search for the nearest match
    close = get_close_matches(entity_lower, entities_lower.keys(), n=1, cutoff=0.6)
    if close:
        matched = entities_lower[close[0]]
        print(f"  HA normalize (fuzzy {close[0]!r}): '{entity_part}' → '{matched}'")
        return f"{action}, {matched}"

    # No match → return the original text (HA will still try)
    print(f"  HA normalize (no match): '{entity_part}' — sending as is")
    return text


def _ha_observed_state(entity_id: str, timeout: float) -> str | None:
    url = f"{HA_URL}/states/{entity_id}"
    try:
        with requests.get(
            url, headers={"Authorization": f"Bearer {HA_TOKEN}"}, timeout=timeout,
            stream=True, **ha_request_options(url, KIRA.ha_ca_bundle),
        ) as response:
            data = read_state_response(response, entity_id)
            if data and data.get("state") in ("on", "off"):
                return data["state"]
    except (requests.RequestException, OSError, ValueError, TypeError, RecursionError):
        logging.getLogger(__name__).warning("Home Assistant state confirmation failed")
    return None


def _control_light_entities(entity_ids: list[str], service: str) -> dict:
    if service not in {"turn_on", "turn_off"} or not isinstance(entity_ids, (list, tuple)) or not 0 < len(entity_ids) <= 64 or any(
        not isinstance(entity_id, str)
        or re.fullmatch(r"(?:light|switch)\.[a-z0-9_]+", entity_id) is None
        for entity_id in entity_ids
    ):
        return {"success": False, "speech": HOME_COMMAND_ROUTING.action_failed_reply}
    accepted: list[str] = []
    for entity_id in dict.fromkeys(entity_ids):
        domain = entity_id.split(".")[0]
        url = f"{HA_URL}/services/{domain}/{service}"
        try:
            with requests.post(
                url, headers={"Authorization": f"Bearer {HA_TOKEN}", "Content-Type": "application/json"},
                json={"entity_id": entity_id}, timeout=3,
                **ha_request_options(url, KIRA.ha_ca_bundle),
            ) as response:
                if response.status_code in (200, 201):
                    accepted.append(entity_id)
        except requests.RequestException:
            logging.getLogger(__name__).warning("Light service request failed")
    expected = "on" if service == "turn_on" else "off"
    observed: dict[str, str | None] = {}

    def read(entity: str, timeout: float) -> str | None:
        observed[entity] = _ha_observed_state(entity, timeout)
        return observed[entity]

    confirmed = bool(accepted) and confirm_states(accepted, expected, read)
    complete = len(accepted) == len(set(entity_ids))
    success = complete and confirmed
    speech = HOME_COMMAND_ROUTING.action_completed_reply
    if not success:
        speech = LANG._d["ha_action_unconfirmed"] if complete else HOME_COMMAND_ROUTING.action_failed_reply
    return {
        "success": success,
        "speech": speech,
        "confirmed": {eid for eid in accepted if observed.get(eid) == expected},
    }


def _control_room_lights(text: str) -> dict | None:
    command = HOME_COMMAND_ROUTING.room_light_command(text, ROOM_LIGHT_GROUPS)
    if command is None:
        return None
    service, room = command
    return _control_light_entities(ROOM_LIGHT_GROUPS[room], service)


def ask_home_assistant(text: str, room: str) -> dict:
    """
    Send the command to HA while preserving the case and Whisper syntax.
    HA /conversation/process is case-insensitive and knows its entities.
    Only the wake-word is cleaned, the room is NOT injected into the text
    (HA handles better with the exact entity name than with 'in the living room').
    """
    # Interface chat → pas de room resolve forcé
    if room in ("chat", ""):
        room = ""

    url     = f"{HA_URL}/conversation/process"
    headers = {"Authorization": f"Bearer {HA_TOKEN}", "Content-Type": "application/json"}

    group_result = _control_room_lights(text)
    if group_result is not None:
        return group_result

    named_command = HOME_COMMAND_ROUTING.named_light_command(text, HA_ALIAS_MAP)
    if named_command is not None:
        service, entity_id = named_command
        return _control_light_entities([entity_id], service)

    import re

    # 1. Clean the wake-word (case-insensitive, preserve the case of the rest)
    text_for_ha = text
    for mot in MOTS_KIRA:
        text_for_ha = re.sub(rf'(?i)\b{mot}\b[,]?\s*', '', text_for_ha).strip()

    # 2. Fuzzy-match HA entities to correct plurals / Whisper errors
    text_for_ha = normalize_for_ha(text_for_ha, room=room)
    # Clean double commas
    import re as _re_clean
    text_for_ha = _re_clean.sub(',  *,', ',', text_for_ha).strip()
    text_for_ha = text_for_ha.rstrip('.,') + ''  # keep punctuation clean

    print(f"→ HA [{room}] : '{text_for_ha}'")
    try:
        r = requests.post(url, headers=headers, json={"text": text_for_ha, "language": "fr"},
                          timeout=5, **ha_request_options(url, KIRA.ha_ca_bundle))
        if r.status_code != 200:
            print(f"DEBUG HA : Code {r.status_code} - {r.text}")
            return {"success": False, "speech": f"Erreur HA {r.status_code}"}
        success, speech = conversation_action_result(r.json())
        speech = speech or (HOME_COMMAND_ROUTING.action_completed_reply if success else LANG._d["ha_action_unconfirmed"])
        if not success:
            logging.getLogger(__name__).warning("Home Assistant did not confirm the requested action")
            # HA cannot resolve → try with "all" to target the group
            if HOME_COMMAND_ROUTING.is_generic_command(text) and (
                "plusieurs" in speech.lower() or "ambig" in speech.lower()
            ):
                print("  HA ambiguity detected — retry with 'all'")
                retry_text = text_for_ha.rsplit(',', 1)[0] + f', all lights {room}'
                try:
                    r2 = requests.post(url, headers=headers,
                                       json={"text": retry_text, "language": "fr"},
                                       timeout=5, **ha_request_options(url, KIRA.ha_ca_bundle))
                    if r2.status_code == 200:
                        success2, speech2 = conversation_action_result(r2.json())
                        speech2 = speech2 or LANG._d["ha_action_unconfirmed"]
                        if success2:
                            print(f"  HA retry OK : {retry_text}")
                            return {"success": True, "speech": speech2}
                except (OSError, ValueError, TypeError, requests.RequestException) as error:
                    logging.getLogger(__name__).warning("Home Assistant retry failed", extra={"error_type": type(error).__name__})
        return {"success": success, "speech": speech}
    except (OSError, ValueError, TypeError, KeyError, requests.RequestException) as e:
        print(f"DEBUG HA : Connection error : {e}")
        return {"success": False, "speech": "The HA is not responding."}

# ──────────────────────────────────────────────
# TRANSCRIPTION
# ──────────────────────────────────────────────

@timed("whisper")
def transcribe_audio(audio_data: bytes) -> str | None:
    """Transcribes audio via the configured STT backend. Returns None if only noise is present."""
    return SPEECH_WORKER.call(stt.transcribe, audio_data, initial_prompt=WHISPER_HINT)

# ──────────────────────────────────────────────
# ROUTING + EXÉCUTION (One single call Ollama)
# ──────────────────────────────────────────────

# The system prompt LLM = content of prompt.txt + dynamic context (date + room)
# The prompt.txt is the source of truth for Kira's personality.
# Suffix loaded from prompt_suffix.txt — contains {date}, {room}, {location},
# {language_name} and {default_city} dynamically replaced on each LLM call.


def _load_suffix() -> str:
    """
    Load the system suffix from prompt_suffix_<lang>.txt.
    Fallback: prompt_suffix.txt, then minimal value.
    """
    lang = getattr(LANG, "language", "fr")
    # Try the language-specific file first
    for candidate in [f"prompt_suffix_{lang}.txt", "prompt_suffix.txt"]:
        raw = load_prompt_from_file(candidate)
        if raw:
            print(f"✅ Suffix prompt : {candidate}")
            return raw
    # Fallback minimal multilingue
    print("⚠️  prompt_suffix_<lang>.txt absent — fallback minimal")
    return """{date} | {room}
Respond ALWAYS in {language_name}. No markdown. One sentence max two.
Use tools for HA commands and weather. Never comment on tool usage.
"""

SYSTEM_PROMPT_SUFFIX = _load_suffix()

CONVERSATION_CONTEXT = ConversationContext(
    base_prompt=SYSTEM_PROMPT_FULL,
    suffix_template=SYSTEM_PROMPT_SUFFIX,
    speaker_template=LANG.speaker_context,
    language_name=LANG.language_name,
    default_city=KIRA.weather_default_city,
    spoken_instruction=LANG._d.get("voice_conversation_instruction", ""),
    chat_instruction=LANG._d.get("chat_conversation_instruction", ""),
)


def _warmup_inference():
    """Prepare inference in this process before uvicorn accepts any requests."""
    import time

    from httpx import HTTPError
    from ollama import ResponseError

    operations = [("whisper", lambda: SPEECH_WORKER.call(stt.warmup, initial_prompt=WHISPER_HINT))]
    if USE_LLM == 1:
        operations.append(
            (
                "conversation",
                lambda: llm.warmup(
                    messages=CONVERSATION_CONTEXT.warmup_messages(
                        date=datetime.now().strftime("%d/%m/%Y %H:%M"),
                        memory_context=memory.build_memory_context(),
                    ),
                    tools=KIRA_TOOLS,
                ),
            )
        )
    logger = logging.getLogger("uvicorn.error")
    for stage, operation in operations:
        started = time.perf_counter()
        try:
            ready = operation()
        except (
            ImportError,
            OSError,
            RuntimeError,
            ValueError,
            TypeError,
            HTTPError,
            ResponseError,
        ) as error:
            logger.warning(
                "Inference warm-up failed; first request will retry",
                extra={
                    "event": "inference_warmup",
                    "stage": stage,
                    "error_type": type(error).__name__,
                },
            )
        else:
            logger.info(
                "Inference warm-up completed: %s, ready=%s, elapsed_ms=%.1f",
                stage,
                ready,
                (time.perf_counter() - started) * 1000,
            )


_warmup_inference()

def detect_expect_reply(reply: str) -> bool:
    """
    Detects whether Kira's response is a question requiring a reply from the user.
    Short responses (confirmations) are never questions.

    The ESP32 uses this flag to immediately listen again without a wake word.

    RRules:
      - Response < 15 chars → False (ex: "On", "Off", "Done.")
      - Ends with "?" → True
      - Contains typical interrogative words → True
      - Empty or pure confirmation → False
    """
    if not reply or len(reply.strip()) < 15:
        return False
    lower = reply.strip().lower()
    if any(p in lower for p in LANG.no_reply_patterns):
        return False
    if reply.strip().endswith("?"):
        return True
    import re
    return any(re.search(p, lower) for p in LANG.question_regex_patterns)




def _voice_prompt(
    question: str, history: list[dict], direct: bool,
) -> tuple[list[dict], VoiceFocus | None, str]:
    if not direct or not LANG._d.get("voice_focus"):
        return history, None, ""
    focus = VoiceFocus(question, history, LANG._d)
    if focus.complete:
        return history, None, ""
    personal = focus.personal or any(name in question.lower() for name in PERSONAS.family_names)
    return focus.history(history), focus, "" if personal else focus.rules["instruction"]


def router_llm(user_text: str, satellite: dict) -> tuple[str, str, bool]:
    """
    Single LLM call with system prompt, satellite history, and tools.
    Returns (category, reply_content, expect_reply).
    """
    now      = datetime.now().strftime("%d/%m/%Y %H:%M")
    sat_id   = satellite["id"]

    person_text = PERSONAS.person_lookup_text(user_text)
    known_reply = (
        PERSONAS.prompt_person_reply(person_text, SYSTEM_PROMPT_FULL)
        or PERSONAS.known_person_reply(person_text)
    )
    if known_reply:
        print("  ⚡ Bypass known person: deterministic local response")
        _save_exchange(sat_id, user_text, known_reply)
        return "SPEECH", known_reply, False

    history = list(get_memory(sat_id))
    reuse = AnswerReuse(memory, LANG._d)
    key = None
    search_required = "web_search" in SERVICES_DYNAMIQUES and requires_search(user_text, LANG._d)
    protected = [*PERSONAS.family_names, *HA_ALIAS_MAP, *HA_ROOMS, *HOME_COMMAND_ROUTING.actions]
    if current_thread.get() is None and KIRA.response_reuse_enabled and not search_required and reuse.eligible(user_text, protected):
        key = reuse.key(user_text, {
            "identity": sat_id, "room": satellite["room"],
            "location": satellite.get("location", satellite["room"]),
            "speaker": satellite.get("speaker", ""), "language": LANG.language,
            "text_chat": is_text_chat(), "date": now.split(" ", 1)[0],
            "prompt": CONVERSATION_CONTEXT.static_prefix,
            "voice_style": LANG._d.get("voice_conversation_instruction", ""),
            "chat_style": LANG._d.get("chat_conversation_instruction", ""),
            "memory": memory.build_factual_memory_context(sat_id),
            "model": KIRA._d.get("llm", {}),
        })
        cached = reuse.lookup(sat_id, key)
        if cached is not None:
            _save_exchange(sat_id, user_text, cached)
            reuse.confirm_reuse(sat_id, key)
            return "SPEECH", cached, False
    stream = current_stream()
    direct = False
    if isinstance(stream, VoiceSentences):
        stream.personalized = bool(satellite.get("speaker")) or HOME_COMMAND_ROUTING.is_command(user_text)
        direct = not search_required and not stream.personalized and direct_answer(
            user_text, LANG._d, [*HA_ALIAS_MAP, *HA_ROOMS]
        )
    history, focus, instruction = _voice_prompt(user_text, history, direct)
    if isinstance(stream, VoiceSentences):
        stream.direct = bool(instruction)
    memory_context = (
        memory.build_memory_context(sat_id, focus=focus) if focus else memory.build_memory_context(sat_id)
    )
    messages = CONVERSATION_CONTEXT.messages(
        user_text=user_text, satellite=satellite, history=history,
        memory_context=memory_context, date=now, spoken=not is_text_chat(),
        direct_instruction=instruction,
    )
    if search_required:
        return _execute_tools({"tool_calls": [{"function": {
            "name": "web_search", "arguments": {"query": user_text},
        }}]}, messages, sat_id)

    response = _chat_llm(messages, tools=None if direct else KIRA_TOOLS)

    # ── Case 1: LLM wants to use a tool ──
    if response.get("tool_calls"):
        return _execute_tools(response, messages, sat_id)

    # ── Case 2: direct textual response ──
    reply = response.get("content", "").strip()
    lower = user_text.lower()

    # Protected names → always SPEECH
    is_about_person = any(name in lower for name in PERSONAS.family_names)
    is_question     = any(q in lower for q in LANG.person_question_patterns)

    if is_about_person or is_question:
        category = "SPEECH"
    else:
        category = "HA" if HOME_COMMAND_ROUTING.is_command(user_text) else "SPEECH"

    if category == "HA":
        push_memory(sat_id, "user",      user_text)
        push_memory(sat_id, "assistant", reply)
        return "HA", "", False

    expects_reply = detect_expect_reply(reply)
    _save_exchange(sat_id, user_text, reply)
    if key is not None and not expects_reply:
        reuse.remember(sat_id, key, reply)
    return "SPEECH", reply, expects_reply


def _search_tool_reply(result: dict, question: str) -> str:
    if result.get("status") != "found":
        return result.get("message") or LANG.tool_no_result
    reply = result.get("answer", "")
    sources = result.get("sources", [])
    # Instant answers can be foreign prose even when the search query is localized.
    evidence = sources
    if LANG.language == "fr" and re.search(r"[^\W\d_]{3}", reply):
        if not any(source.get("excerpt") == reply for source in sources):
            evidence = [{"excerpt": reply}, *sources]
        reply = ""
    if not reply:
        prompt_key = "search_reformulation" if is_text_chat() else "search_spoken_reformulation"
        with spoken_summary(enabled=not is_text_chat()):
            followup = _chat_llm([
                {"role": "system", "content": LANG._d.get(prompt_key, LANG._d["search_reformulation"])},
                {"role": "user", "content": json.dumps(
                    {"question": question, "evidence": evidence}, ensure_ascii=False,
                )},
            ])
        reply = followup.get("content", "").strip()
    if not reply:
        if not sources or LANG.language == "fr":
            return LANG.tool_no_result
        query_words = set(re.findall(r"\w+", question.casefold()))
        source = max(sources, key=lambda item: (
            item["url"].split("/")[2].split(".")[-2].casefold() in query_words,
            sum(char.isdecimal() for char in item["excerpt"]),
        ))
        excerpt = source["excerpt"]
        if len(excerpt) > 320:
            excerpt = excerpt[:320].rsplit(" ", 1)[0] + "..."
        reply = LANG._d["search_excerpt"].format(source=source["url"].split("/")[2], excerpt=excerpt)
        sources = [source]
    references = ", ".join(
        "[" + source["url"].split("/")[2] + "](" + source["url"] + ")"
        for source in sources
    )
    if references:
        reply += "\n" + LANG._d["search_sources"].format(sources=references)
    return reply


def _execute_tools(response: dict, messages: list, sat_id: int) -> tuple[str, str, bool]:
    """Executes the tool_calls and returns the final response."""
    for call in response.get("tool_calls", []):
        # Normalisation : Ollama and llama_cpp have different structures
        if hasattr(call, "function"):          # objet Ollama
            func_name = call.function.name
            args      = call.function.arguments
        else:                                  # dict llama_cpp / OpenAI
            func_name = call["function"]["name"]
            args      = call["function"]["arguments"]

        if func_name not in SERVICES_DYNAMIQUES:
            return "SPEECH", LANG.tool_unknown, False

        chat_phase("searching" if func_name == "web_search" else "tool")
        logging.getLogger(__name__).info("Assistant tool requested", extra={"tool": func_name})
        resultat = SERVICES_DYNAMIQUES[func_name](**args)

        # Tools that return natural text → direct response without LLM
        DIRECT_REPLY_TOOLS = {"get_ha_state", "get_weather", "web_search"}
        if func_name == "web_search" and isinstance(resultat, dict):
            reply = _search_tool_reply(resultat, messages[-1]["content"])
        elif func_name in DIRECT_REPLY_TOOLS:
            reply = str(resultat).strip()
            if not reply or len(reply) < 3:
                reply = LANG.tool_no_result
        else:
            # Other tools → LLM reformulation in the correct language
            lang_system = {
                "role":    "system",
                "content": LANG.tool_reformulation.format(
                    language_name=LANG.language_name)
            }
            followup_msgs = [lang_system] + messages[1:] + [
                {"role": "assistant", "content": "", "tool_calls": response["tool_calls"]},
                {"role": "tool",      "content": str(resultat), "name": func_name}
            ]
            followup = _chat_llm(followup_msgs)
            reply    = followup.get("content", "").strip()

        stream = current_stream()
        if stream is not None:
            stream.check()
        _save_exchange(sat_id, messages[-1]["content"], reply)
        return "SPEECH", reply, detect_expect_reply(reply)

    return "SPEECH", "", False



def personalize(reply: str, satellite: dict) -> str:
    """Adds the first name if the speaker is identified — delegates to LANG.personalize()"""
    spk = satellite.get("speaker", "")
    if not spk or not reply:
        return reply
    return LANG.personalize(reply, spk)


def execute_category(category: str, user_text: str, satellite: dict) -> tuple[str, str]:
    """Exécution des catégories HA (et fallback si LLM désactivé)."""
    if category == "HA":
        chat_phase("tool")
        ha_res = ask_home_assistant(user_text, satellite["room"])
        reply  = personalize(ha_res["speech"], satellite)
        sat_id = satellite["id"]
        _save_exchange(sat_id, user_text, reply)
        return reply, "ok" if ha_res["success"] else "error"

    # SPEECH without LLM enabled → default response from the language
    return LANG.idle_response, "no_action"

# ──────────────────────────────────────────────
# MAIN ENDPOINT
# ──────────────────────────────────────────────

@app.post("/transcribe")
async def process_kira(request: Request):
    satellite = authenticate_satellite(request)
    if satellite is None:
        raise HTTPException(status_code=403, detail="Invalid satellite token")
    audio_data = await request.body()
    return await inference_response(
        lambda: _dispatch(satellite["id"], _process_audio, audio_data, satellite),
        enabled=request.headers.get("X-Kira-Progress") == "audio-v1",
        language=LANG.language,
        delay_seconds=KIRA.voice_progress_delay_seconds,
    )


def _explicit_memory_response(user_text: str, satellite: dict) -> dict | None:
    commands = MemoryCommands(LANG._d, PERSONAS.assistant_variants)
    command = commands.parse(user_text)
    if command is None:
        return None
    identity = satellite["id"]
    policy = MemoryPolicy.from_config(KIRA._d)
    members = policy.channels if identity in policy.channels else (identity,)
    for member in members:
        NATURAL_MEMORY.discard_pending(member)
    values = {}
    try:
        if command.operation == "remember":
            SEMANTIC_MEMORY.invalidate(members, lambda: memory.save_explicit_note(identity, command.content))
            result = "saved"
        elif command.operation == "replace":
            changed = SEMANTIC_MEMORY.invalidate(members, lambda: memory.replace_explicit_note(identity, command.content))
            result = "replaced" if changed else "empty"
        elif command.operation == "forget":
            changed = SEMANTIC_MEMORY.invalidate(members, lambda: memory.forget_explicit_note(identity))
            result = "forgotten" if changed else "empty"
        elif command.operation == "recall":
            notes = memory.list_explicit_notes(identity)
            result = "recalled" if notes else "empty"
            values = {"items": "\n".join(notes[:5])} if notes else {}
        else:
            result = "invalid"
    except ExplicitMemoryCapacityError:
        result = "full"
    except sqlite3.Error:
        logging.getLogger(__name__).warning(
            "Explicit memory operation failed", extra={"operation": command.operation},
        )
        result = "failed"
    reply = commands.reply(result, **values)
    response = _make_response(user_text, satellite["room"], reply, "no_action", "SPEECH", False)
    response["memory_result"] = result
    return response


def _current_lights() -> LightOverview:
    from services.ha_entities_loader import EXCLUDED_PREFIXES, read_inventory

    return light_overview(read_inventory(), LANG._d, ROOM_LIGHT_GROUPS, EXCLUDED_PREFIXES)


def _apply_light_followup(service: Service, selected: Targets, policy: dict) -> tuple[str, str, Targets]:
    restoring = service == "turn_on"
    if not selected:
        return "no_action", policy["no_restore" if restoring else "refresh"], ()
    chat_phase("tool")
    current = _current_lights()
    stream = current_stream()
    if stream is not None:
        stream.check()
    if restoring:
        if not set(selected).issubset(current.inactive.union(current.targets)):
            return "no_action", policy["restore_changed"], ()
        selected = tuple(pair for pair in selected if pair in current.inactive)
        if not selected:
            return "no_action", policy["already_on"], ()
    elif not set(selected).issubset(current.targets):
        return "no_action", policy["refresh"], ()
    result = _control_light_entities([eid for eid, _ in selected], service)
    if restoring:
        if not result["success"]:
            return "error", policy["restore_failed"], ()
        names = ", ".join(name for _, name in selected)
        return "ok", policy["restored"].format(names=names), ()
    confirmed = tuple(pair for pair in selected if pair[0] in result.get("confirmed", ()))
    if result["success"]:
        return "ok", result["speech"], confirmed
    if confirmed:
        names = ", ".join(name for _, name in confirmed)
        return "error", policy["partial_off"].format(names=names), confirmed
    return "error", policy["failed"], ()


def _light_followup_response(text: str, satellite: dict) -> dict | None:
    identity = satellite["id"]
    policy = LANG._d.get("lights_on_overview", {})
    command = light_followup(text, HOME_COMMAND_ROUTING, policy)
    selected = LIGHT_REFERENCES.take(identity, command.service if command else None)
    if command is None:
        return None
    if command.singular and len(selected) != 1:
        selected = ()
    ack, reply, confirmed_off = _apply_light_followup(command.service, selected, policy)
    _save_exchange(identity, text, reply)
    category = "SPEECH" if ack == "no_action" else "HA"
    response = _make_response(text, satellite["room"], reply, ack, category, False, satellite)
    if confirmed_off:
        LIGHT_REFERENCES.remember(identity, text, response["reply"], confirmed_off, service="turn_on")
    return response


def _device_state_response(text: str, satellite: dict) -> dict | None:
    targets = state_targets(
        text, LANG._d, HOME_COMMAND_ROUTING, HA_ENTITY_ID_MAP, HA_ALIAS_MAP, ROOM_LIGHT_GROUPS,
    )
    if targets is None:
        return None
    policy = LANG._d["device_state"]
    reply = policy["clarify"]
    overview = None
    if targets:
        chat_phase("tool")
        try:
            if targets is StateOverview.LIGHTS_ON:
                overview = _current_lights()
                reply = overview.reply
            else:
                from services.get_ha_state import run

                reply = " ".join(run(entity_id) for entity_id in targets)
        except (OSError, ValueError, TypeError, KeyError, requests.RequestException) as error:
            report_failure("Device state verification failed", error)
            reply = LANG._d["ha_state_unverified"]
    stream = current_stream()
    if stream is not None:
        stream.check()
    identity = satellite["id"]
    _save_exchange(identity, text, reply)
    response = _make_response(text, satellite["room"], reply, "no_action", "SPEECH", not targets, satellite)
    if overview and overview.targets:
        LIGHT_REFERENCES.remember(identity, text, response["reply"], overview.targets)
    return response


def _natural_memory_response(user_text: str, satellite: dict) -> dict | None:
    policy = MemoryPolicy.from_config(KIRA._d)
    identity = satellite["id"]
    if not policy.enabled or identity not in policy.channels:
        return None
    version = SEMANTIC_MEMORY.version()
    names = person_names(PERSONAS.known_people)
    subject = satellite.get("speaker") or policy.default_person
    candidate = NATURAL_MEMORY.observe(user_text, scope(identity), subject, LANG._d, names, capture=not policy.semantic)
    if candidate is None and policy.semantic:
        if QuickReplies(LANG._d, PERSONAS.assistant_variants).match(user_text) or HOME_COMMAND_ROUTING.is_command(user_text):
            return None
        request = SEMANTIC_MEMORY.prepare(scope(identity), user_text, NATURAL_MEMORY.subject(scope(identity), subject), names, LANG._d)
        if request is not None:
            if (
                isinstance(current_stream(), VoiceSentences)
                and not satellite.get("speaker")
                and direct_answer(user_text, LANG._d, [*HA_ALIAS_MAP, *HA_ROOMS])
                and not requires_search(user_text, LANG._d)
                and general_topic(user_text, LANG._d, [*names, *PERSONAS.family_names], request.personal_markers)
            ):
                return None
            try:
                notify_inference_started()
                extracted = LOCAL_LLM_WORKER.call(llm.extract_memory, request.messages())
                record_model(extracted.get("raw", {}))
                candidate = select_evidence(extracted.get("content", ""), request)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, HTTPError, ResponseError) as error:
                logging.getLogger(__name__).warning("Conversational memory extraction failed", extra={"error_type": type(error).__name__})
                return None
        if isinstance(candidate, SelectedMemory) and candidate.needs_person:
            pending_content = candidate.content
            if not SEMANTIC_MEMORY.commit(version, lambda: NATURAL_MEMORY.defer(scope(identity), pending_content)):
                return None
            candidate = "clarify"
    if candidate == "clarify":
        return _make_response(user_text, satellite["room"], LANG._d["natural_memory"]["clarify"], "no_action", "SPEECH", True)
    if isinstance(candidate, Assertion):
        try:
            SEMANTIC_MEMORY.commit(version, lambda: memory.save_explicit_note(identity, candidate.content, subject=candidate.subject, source="conversation"))
        except (sqlite3.Error, ExplicitMemoryCapacityError):
            logging.getLogger(__name__).warning("Natural memory persistence failed")
            return _make_response(user_text, satellite["room"], LANG._d["natural_memory"]["failed"], "no_action", "SPEECH", False)
    return None


def _clear_conversation(identity: int) -> None:
    SEMANTIC_MEMORY.invalidate((identity,), lambda: CONVERSATION_MEMORY.clear(identity))
    NATURAL_MEMORY.discard_pending(identity)
    LIGHT_REFERENCES.clear(identity)


def _record_learning_turn(satellite: dict, response: dict, version: int) -> None:
    policy = MemoryPolicy.from_config(KIRA._d)
    if policy.semantic and satellite["id"] in policy.channels and response.get("status") == "success" and response.get("ha_ack") == "no_action" and "memory_result" not in response:
        SEMANTIC_MEMORY.record(scope(satellite["id"]), response.get("heard", ""), response.get("reply", ""), version)


def _date_reply(now: datetime) -> str:
    return LANG.date_format.format(
        weekday=LANG.weekdays[now.weekday()],
        day=now.day,
        month=LANG.months[now.month - 1],
        year=now.year,
    )


def _quick_reply_response(user_text: str, satellite: dict) -> dict | None:
    quick = QuickReplies(LANG._d, PERSONAS.assistant_variants)
    kind = quick.match(user_text)
    if kind is None:
        return None
    if kind == "time":
        now = datetime.now()
        reply = LANG.time_reply(now.hour, now.minute)
    elif kind == "date":
        reply = _date_reply(datetime.now())
    else:
        reply = quick.replies[kind]
    reply = personalize(reply, satellite)
    identity = satellite["id"]
    _save_exchange(identity, user_text, reply)
    response = _make_response(user_text, satellite["room"], reply, "no_action", "SPEECH", False)
    response["end_conversation"] = kind in {"thanks", "goodbye"}
    if kind == "identity" and LANG.language == "fr" and reply == quick.replies[kind]:
        response["local_reply"] = "identity"
    return response


def _process_audio(audio_data: bytes, satellite: dict, transcript: str | None = None) -> dict:
    version = SEMANTIC_MEMORY.version()
    response = _process_audio_turn(audio_data, satellite, transcript)
    _record_learning_turn(satellite, response, version)
    if response.get("status") == "success" and not KIRA.voice_followup_enabled:
        response["end_conversation"] = True
    return response


def _process_audio_turn(audio_data: bytes, satellite: dict, transcript: str | None = None) -> dict:
    _src = "💬 Chat" if satellite.get("id") == -1 else "📍 Satellite"
    print(f"\n{_src} from : {satellite['room']} (id={satellite['id']})")

    import time as _time
    _t_start   = _time.time()

    print(f"  ⏱ Audio received : {len(audio_data):,} bytes")

    try:
        _t0       = _time.time()
        user_text = transcript if transcript is not None else transcribe_audio(audio_data)
        print(f"  ⏱ Whisper STT    : {_time.time()-_t0:.2f}s")

        if user_text is None:
            print("STT : noise only, ignored.")
            return {"status": "ignored", "reason": "noise"}

        if HOME_COMMAND_ROUTING.is_wake_only(user_text):
            return {"status": "ignored", "reason": "noise"}

        if VoiceInputFilter(LANG._d).ignores(user_text):
            logging.getLogger(__name__).info("Nonconversational voice transcription ignored")
            return {"status": "ignored", "reason": "noise"}

        followup = _light_followup_response(user_text, satellite)
        if followup is not None:
            return followup
        explicit = _explicit_memory_response(user_text, satellite)
        if explicit is not None:
            return explicit
        quick = _quick_reply_response(user_text, satellite)
        if quick is not None:
            return quick
        logging.getLogger(__name__).info("Voice transcription completed", extra={"characters": len(user_text)})
        memory.track_query(user_text, extra={"room": satellite.get("room", "")})

        category      = "SPEECH"
        reply_content = ""
        ha_ack        = "no_action"
        expect_reply  = False

        # ── Speaker identification (non blocking — just for personalization) ─
        _speaker_name = None
        _speaker_conf = 0.0
        if speaker_backend and KIRA.speaker_enabled:
            try:
                _speaker_name, _speaker_conf = SPEECH_WORKER.call(speaker_backend.identify, audio_data)
                if _speaker_name:
                    print(f"  🎙️  Speaker : {_speaker_name} ({_speaker_conf:.0%})")
                else:
                    print(f"  🎙️  Unknown speaker ({_speaker_conf:.0%})")
            except (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error, HTTPError, ResponseError, subprocess.SubprocessError) as _se:
                report_failure("Optional inference operation failed", _se)

        # Enrich satellite with the first name for all bypasses and the LLM
        if _speaker_name:
            satellite = dict(satellite)
            satellite["speaker"]            = _speaker_name
            satellite["speaker_confidence"] = _speaker_conf

        state = _device_state_response(user_text, satellite)
        if state is not None:
            return state
        natural = _natural_memory_response(user_text, satellite)
        if natural is not None:
            return natural

        lower_pre = user_text.lower()
        # ------------------------ Bypass time and date -------------------------
        # MUST be before is_state_words because "est-il" in "heure est-il" breaks the regex
        if any(kw in lower_pre for kw in LANG.time_keywords):
            _now = datetime.now()
            _h, _m = _now.hour, _now.minute
            if any(kw in lower_pre for kw in LANG.time_hour_keywords):
                _result = LANG.time_reply(_h, _m)
            elif any(kw in lower_pre for kw in LANG.time_date_keywords):
                _result = _date_reply(_now)
            else:
                _result = LANG.datetime_format.format(
                    hour=_h, minute=str(_m).zfill(2),
                    weekday=LANG.weekdays[_now.weekday()],
                    day=_now.day, month=LANG.months[_now.month-1], year=_now.year)
            _result = personalize(_result, satellite)
            print(f"  ⚡ Bypass heure : {_result}")
            _save_exchange(satellite["id"], user_text, _result)
            print(f"  ⏱ TOTAL /transcribe : {_time.time()-_t_start:.2f}s")
            return {
                "status": "success", "heard": user_text,
                "room": satellite["room"], "reply": _result,
                "ha_ack": "no_action", "category": "SPEECH", "expect_reply": False,
            }

        # ------------------------ Weather Bypass -------------------------
        if any(kw in lower_pre for kw in LANG.weather_keywords):
            _city = KIRA.weather_default_city
            for _c in LANG.weather_cities:
                if _c in lower_pre: _city = _c.capitalize(); break
            _days = 2 if LANG.weather_tomorrow in lower_pre else 3 if LANG.weather_day_after in lower_pre else 1
            try:
                from services.get_weather import run as _gw
                _result = personalize(_gw(city=_city, days=_days), satellite)
                print(f"  ⚡ Weather Bypass : {_city}")
                _save_exchange(satellite["id"], user_text, _result)
                print(f"  ⏱ TOTAL /transcribe : {_time.time()-_t_start:.2f}s")
                return {
                    "status": "success", "heard": user_text,
                    "room": satellite["room"], "reply": _result,
                    "ha_ack": "no_action", "category": "SPEECH", "expect_reply": False,
                }
            except (OSError, ValueError, TypeError, KeyError, requests.RequestException) as _e:
                print(f"  Weather Bypass error : {_e}")

        if HOME_COMMAND_ROUTING.needs_action(user_text, HA_ALIAS_MAP):
            return _make_response(
                user_text, satellite["room"], HOME_COMMAND_ROUTING.missing_action_reply,
                "no_action", "SPEECH", False, satellite=satellite,
            )

        # ------------------------- Pre-routing HA without LLM -------------------------
        # Direct detection by keywords BEFORE calling the LLM
        lower_pre    = user_text.lower()

        # Bypass HA: only explicit action VERBS
        # Only entity names (Living Room Lamp, Shutter...) go to LLM
        # because Whisper may have lost the verb at the beginning of the sentence

        protected_pre = list(PERSONAS.family_names)
        is_person_pre   = any(n in lower_pre for n in protected_pre)
        is_question_pre = any(q in lower_pre for q in LANG.person_question_patterns)
        has_verb_pre = HOME_COMMAND_ROUTING.is_command(user_text)

        # Do not trigger the HA bypass if it's a state question
        # Use precise patterns to avoid false positives
        # "turn off living room lamp" ≠ "is it off"
        import re as _re_state
        is_state_words = bool(_re_state.search(LANG.state_regex, lower_pre))

        if (not is_person_pre and not is_question_pre
                and has_verb_pre and not is_state_words):
            print("  ⚡ Bypass LLM HA direct")
            _t0 = _time.time()
            category = "HA"
            reply_content, ha_ack = execute_category("HA", user_text, satellite)
            print("  ⏱ LLM total      : 0.00s → category=HA (bypass)")
            print(f"  ⏱ execute_cat    : {_time.time()-_t0:.2f}s")
        elif USE_LLM == 1:
            try:
                _t0 = _time.time()

                # Speaker already identified before the bypasses — satellite enriched
                category, reply_content, expect_reply = router_llm(user_text, satellite)
                print(f"  ⏱ LLM total      : {_time.time()-_t0:.2f}s → category={category}")
            except (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error, HTTPError, ResponseError, subprocess.SubprocessError) as e:
                report_failure("Optional inference operation failed", e)
                if isinstance(current_stream(), VoiceSentences):
                    raise
                category = "SPEECH"

        if not reply_content:
            _t0 = _time.time()
            reply_content, ha_ack = execute_category(category, user_text, satellite)
            print(f"  ⏱ execute_cat    : {_time.time()-_t0:.2f}s")

        # Personalize the final response with the first name if identified
        reply_content = personalize(reply_content, satellite)

        if expect_reply:
            print("❓ expect_reply=True : Kira is waiting for a response")

        print(f"  ⏱ TOTAL /transcribe : {_time.time()-_t_start:.2f}s")

        return {
            "status":       "success",
            "heard":        user_text,
            "room":         satellite["room"],
            "reply":        reply_content,
            "ha_ack":       ha_ack,
            "category":     category,
            "expect_reply": expect_reply,
        }

    except (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error, HTTPError, ResponseError, subprocess.SubprocessError) as e:
        logging.getLogger(__name__).warning("Voice processing failed", extra={"error_type": type(e).__name__})
        raise HTTPException(status_code=500, detail='Voice processing failed') from e



# ──────────────────────────────────────────────
# UTILITY ENDPOINTS
# ──────────────────────────────────────────────

@app.get("/satellites")
async def list_satellites(request: Request):
    """Liste les satellites enregistrés (admin uniquement)."""
    if request.headers.get("X-Token") != API_TOKEN:
        raise HTTPException(status_code=403)
    return {
        "satellites": [
            {"id": v["id"], "room": v["room"], "location": v["location"]}
            for v in SATELLITES_TABLE.values()
        ]
    }

@app.delete("/memory/{satellite_id}")
async def clear_memory(satellite_id: int, request: Request):
    """Clears the history of a satellite (admin)."""
    if not API_TOKEN or request.headers.get("X-Token") != API_TOKEN:
        raise HTTPException(status_code=403)
    await _dispatch(satellite_id, _clear_conversation, satellite_id)
    return {"status": "cleared", "satellite_id": satellite_id}

@app.get("/debug-auth")
async def debug_auth(request: Request):
    """
    Diagnostic endpoint to check authentication without sending audio.
    Usage from the terminal:
      curl -H "X-Token: ${KIRA_API_TOKEN}" "${HOMECORTEX_URL}/debug-auth"
    From the ESP32: GET /debug-auth with the same X-Token header as /transcribe.

    """
    token = request.headers.get("X-Token", "")
    token_preview = token[:8] + "..." if len(token) > 8 else "[empty]"

    sat = authenticate_satellite(request)

    return {
        "token_received":  token_preview,
        "token_length":    len(token),
        "header_present":  "X-Token" in request.headers,
        "authenticated":   sat is not None,
        "satellite":       sat,
        "satellites_loaded": len(SATELLITES_TABLE),
        "satellites_rooms":  [v["room"] for v in SATELLITES_TABLE.values()],
        "hint": (
            "Token recognized ✅" if sat
            else "Token not recognized ❌ — check that the ESP32 token matches the one in config/satellites.json"
        )
    }


@app.post("/tts")
async def synthesize_speech(request: Request):
    """
    Dynamic speech synthesis — returns raw WAV binary.

    Request:
      POST /tts
      X-Token: <satellite_token>
      Content-Type: text/plain
      Body: UTF-8 text to be spoken

    Response:
      Content-Type: audio/wav
      Body: WAV 16kHz mono 16-bit (header 44 bytes + raw PCM)
      → The ESP32 skips the 44 bytes and sends the rest directly via I2S
    """
    satellite = authenticate_satellite(request)
    if satellite is None:
        raise HTTPException(status_code=403, detail="Invalid satellite token")

    body = await request.body()
    if len(body) > 32000:
        raise HTTPException(status_code=413, detail="Speech request too large")
    try:
        text = spoken_text(body.decode("utf-8").strip(), LANG._d)
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="Invalid speech encoding") from exc

    if not text:
        raise HTTPException(status_code=400, detail="Empty text")

    logging.getLogger(__name__).info("Speech synthesis requested", extra={"characters": len(text)})
    if request.headers.get("accept") == PCM_TYPE and tts_backend.backend_name() == "voxtral":
        if len(text) > 8000:
            raise HTTPException(status_code=413, detail="Speech request too large")
        return speech_response(
            lambda emit: _dispatch(satellite["id"], TTS_WORKER.call, tts_backend.stream_pcm, text, emit)
        )
    try:
        wav_bytes = await _dispatch(satellite["id"], TTS_WORKER.call, tts_backend.synthesize, text)
        return Response(
            content=wav_bytes,
            media_type="audio/wav",
            headers={"Content-Length": str(len(wav_bytes))},
        )
    except HTTPException:
        raise
    except (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error, HTTPError, ResponseError, subprocess.SubprocessError) as e:
        logging.getLogger(__name__).warning("TTS processing failed", extra={"error_type": type(e).__name__})
        raise HTTPException(status_code=500, detail='TTS processing failed') from e


@app.delete("/tts/cache")
async def clear_tts_cache(request: Request):
    """Clears the TTS cache — forces regeneration of all phrases."""
    if not API_TOKEN or request.headers.get("X-Token") != API_TOKEN:
        raise HTTPException(status_code=403)
    await _dispatch(("admin", "tts-cache"), TTS_WORKER.call, tts_backend.cache_clear)
    return {"status": "ok", "message": "TTS cache cleared"}


@app.get("/memory/stats")
async def memory_stats(request: Request):
    """
    Most frequent questions — shows what Kira has learned.
    Admin access only.

    Example response:
      {"stats": [
        {"intent": "weather", "canonical": "weather geneva", "count": 47},
        {"intent": "light", "canonical": "light living room on", "count": 23}
      ]}
    """
    if not API_TOKEN or request.headers.get("X-Token") != API_TOKEN:
        raise HTTPException(status_code=403)
    return {
        "stats":         memory.get_stats(limit=20),
        "total_queries": sum(s["count"] for s in memory.get_stats(100)),
        "habits_active": bool(memory.build_adaptive_context().strip()),
    }


def _memory_manager(request: Request) -> int:
    client = authenticate_satellite(request)
    if (
        not client
        or not client.get("is_chat")
        or client.get("manage_memory") is not True
    ):
        raise HTTPException(403, "Memory management permission required")
    identity = client.get("id")
    if type(identity) is not int or not identity or not -(2**63) <= identity < 2**63:
        raise HTTPException(403, "Registered chat identity required")
    return identity


@app.get("/chat/memory")
async def chat_memories(request: Request) -> Response:
    identity = _memory_manager(request)
    offset = request.query_params.get("offset", "0")
    if not re.fullmatch(r"[0-9]{1,9}", offset):
        raise HTTPException(400, "Invalid memory offset")
    try:
        result = await _dispatch(
            identity, memory.list_chat_memories, identity, int(offset)
        )
    except sqlite3.Error as error:
        raise HTTPException(503, "Memory unavailable") from error
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


def _change_memory(identity: int, key: str, revision: str, content: str | None) -> int:
    policy = MemoryPolicy.from_config(KIRA._d)
    members = policy.channels if identity in policy.channels else (identity,)

    def write() -> int:
        status = memory.change_chat_memory(identity, key, revision, content)
        if status != 204:
            raise HTTPException(status, "Memory change rejected")
        for member in members:
            NATURAL_MEMORY.discard_pending(member)
        return status

    return SEMANTIC_MEMORY.invalidate(members, write)


@app.patch("/chat/memory/{key}")
@app.delete("/chat/memory/{key}")
async def update_chat_memory(key: str, request: Request) -> Response:
    identity = _memory_manager(request)
    revision, content = await memory_change(request, key)
    try:
        status = await _dispatch(
            identity, _change_memory, identity, key, revision, content
        )
    except ValueError as error:
        raise HTTPException(400, "Invalid memory input") from error
    except sqlite3.Error as error:
        raise HTTPException(503, "Memory unavailable") from error
    return Response(status_code=status, headers={"Cache-Control": "no-store"})


@app.get("/memory/facts")
async def list_facts(request: Request):
    """List all memorized facts (admin)."""
    if not API_TOKEN or request.headers.get("X-Token") != API_TOKEN:
        raise HTTPException(status_code=403)
    return {"facts": await _dispatch(("admin", "memory-facts"), memory.list_facts_with_ids)}

@app.delete("/memory/facts/{fact_id}")
async def delete_fact(fact_id: int, request: Request):
    """Delete a memorized fact (admin)."""
    if not API_TOKEN or request.headers.get("X-Token") != API_TOKEN:
        raise HTTPException(status_code=403)
    await _dispatch(("admin", "memory-facts"), memory.delete_fact, fact_id)
    return {"status": "deleted", "id": fact_id}


@app.post("/alert")
async def proactive_alert(request: Request):
    """
    Trigger a proactive voice announcement on one or more satellites.
    Called by the APScheduler scheduler or by an external HA webhook.

    Body JSON :
      {
        "text":         "Good evening, do you want to turn on the lights?",
        "room":         "living room",   // target room (optional if satellite_ip provided)
        "satellite_ip": "192.0.2.20"   // direct IP of the ESP32 (optional)
      }

    Authentication: X-Token admin only.

    Flow :
      1. Generate the WAV via Piper/ElevenLabs (tts_backend.synthesize)
      2. POST the binary WAV directly to the target ESP32
         via its /play endpoint (to be implemented on the firmware side)
      3. The ESP32 plays the WAV via I2S without wake word
    """
    token = request.headers.get("X-Token", "")
    if not API_TOKEN or not secrets.compare_digest(token, API_TOKEN):
        raise HTTPException(status_code=403, detail="Admin token required")

    try:
        body = await request.json()
    except (OSError, ValueError, TypeError, KeyError, requests.RequestException):
        raise HTTPException(status_code=400, detail="Invalid JSON body")

    if (not isinstance(body, dict) or not isinstance(body.get("text", ""), str)
            or not isinstance(body.get("room", "unknown"), str)
            or (body.get("satellite_ip") is not None and not isinstance(body["satellite_ip"], str))):
        raise HTTPException(status_code=400, detail="Announcement text, room and address must be strings")
    text         = body.get("text", "").strip()
    room         = body.get("room", "unknown")
    satellite_ip = body.get("satellite_ip")

    if not text:
        raise HTTPException(status_code=400, detail="Missing 'text' field")

    logging.getLogger(__name__).info("Announcement requested")

    # Generate the WAV
    try:
        wav_bytes = await _dispatch(-3000, TTS_WORKER.call, tts_backend.synthesize, text)
    except (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error, HTTPError, ResponseError, subprocess.SubprocessError) as e:
        report_failure("Speech synthesis failed", e)
        raise HTTPException(status_code=500, detail="Speech synthesis failed") from None

    # Find the satellite IP if not provided
    if not satellite_ip:
        for sat in SATELLITES_TABLE.values():
            if sat.get("room") == room:
                satellite_ip = sat.get("ip")
                break

    if not satellite_ip:
        # No IP → return the WAV for the caller to dispatch it themselves
        return Response(
            content=wav_bytes,
            media_type="audio/wav",
            headers={
                "Content-Length": str(len(wav_bytes)),
                "X-Room":         room,
            },
        )

    # Send directly to the ESP32 via POST /play
    try:
        r = await _dispatch(
            -3000, requests.post,
            f"http://{satellite_ip}/play",
            data=wav_bytes,
            headers={
                "Content-Type":   "audio/wav",
                "Content-Length": str(len(wav_bytes)),
            },
            timeout=10,
        )
        if r.status_code != 200:
            print(f"⚠️  ESP32 [{satellite_ip}] HTTP {r.status_code}")
            return {"status": "warning", "esp32_code": r.status_code}
        return {"status": "ok", "room": room, "wav_bytes": len(wav_bytes)}
    except (OSError, ValueError, TypeError, KeyError, requests.RequestException) as e:
        print(f"❌ ESP32 [{satellite_ip}] error : {e}")
        raise HTTPException(status_code=502, detail=f"ESP32 unreachable : {e}")


@app.post("/chat/thread/voice/prepare")
async def prepare_voice_prefix(request: Request) -> Response:
    satellite = authenticate_satellite(request)
    if not satellite or not satellite.get("is_chat") or not satellite["id"]:
        raise HTTPException(status_code=403, detail="Registered chat client required")
    async for chunk in request.stream():
        if chunk:
            raise HTTPException(status_code=400, detail="Expected empty request")
    now = asyncio.get_running_loop().time()
    instruction = LANG._d.get("voice_focus", {}).get("instruction")
    if (
        USE_LLM == 1 and llm.backend_name() == "ollama" and instruction
        and not REQUEST_SCHEDULER.pending and not VOICE_ADMISSION.starting
        and now >= VOICE_ADMISSION.prepare_after
    ):
        # Only the static prefix is shared. No client records enter this request.
        VOICE_ADMISSION.prepare_after = now + 15
        messages = CONVERSATION_CONTEXT.messages(
            user_text=".", satellite={"room": ""}, history=[], date="",
            memory_context="", spoken=True, direct_instruction=instruction,
        )
        try:
            with spoken_summary():
                await _dispatch(("voice-prefix", 0), llm.prepare_voice, messages[:1])
        except (HTTPError, ResponseError, OSError, TypeError, ValueError, RuntimeError) as error:
            raise HTTPException(status_code=503, detail="Voice preparation unavailable") from error
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@app.post("/chat/thread/stream")
@app.post("/chat/thread/voice")
@app.post("/chat/thread/voice/preview")
async def threaded_chat(request: Request) -> Response:
    satellite = authenticate_satellite(request)
    if not satellite or not satellite.get("is_chat") or not satellite["id"]:
        raise HTTPException(status_code=403, detail="Registered chat client required")
    identity = satellite["id"]
    preview = request.url.path.endswith("/preview")
    thread, content = await read_thread(request, preview or request.url.path.endswith("/voice"))
    if preview:
        if not isinstance(content, bytes) or thread.history or not valid_preview(content):
            raise HTTPException(status_code=400, detail="Invalid voice preview")
        if REQUEST_SCHEDULER.pending or VOICE_ADMISSION.starting:
            return Response(status_code=204, headers={"Cache-Control": "no-store"})
        try:
            await VOICE_PREVIEWS.prepare(
                VOICE_PREVIEWS.key(identity, thread.name, content),
                lambda: _dispatch(identity, transcribe_audio, content),
            )
        except (ValueError, OSError, RuntimeError, EOFError) as error:
            raise HTTPException(status_code=503, detail="Preview unavailable") from error
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    async def process() -> dict:
        with current_thread.set(thread):
            if isinstance(content, bytes):
                transcript = await VOICE_PREVIEWS.take(VOICE_PREVIEWS.key(identity, thread.name, content))
                stream = current_stream()
                if isinstance(stream, VoiceSentences):
                    stream.mark("preview_wait_ms")
                result = await _dispatch(identity, _process_audio, content, satellite, transcript)
                if isinstance(stream, VoiceSentences) and stream.direct and stream.text:
                    VOICE_ADMISSION.retain_prefix()
                return result
            with text_chat():
                return await _dispatch(identity, _run_pipeline, content, satellite)

    if isinstance(content, bytes):
        if request.headers.get("accept") == VOICE_TYPE and tts_backend.backend_name() == "voxtral":
            return voice_response(
                process,
                lambda text: spoken_text(text, LANG._d),
                lambda text, emit: _dispatch(
                    ("voice-output", identity), TTS_WORKER.call, tts_backend.stream_pcm, text, emit,
                ),
                admission=VOICE_ADMISSION,
            )
        return JSONResponse(await process())
    return chat_response(process)


@app.post("/chat/stream")
@app.post("/chat")
async def chat_text(request: Request):
    """
    Authenticate text requests and share routing with the voice pipeline.

    The progressive transport preserves the ordinary JSON endpoint for existing clients.
    """
    # ──------------------------- Auth ──-------------------------
    token     = request.headers.get("X-Token", "")
    satellite: dict | None
    if API_TOKEN and secrets.compare_digest(token.encode("utf-8"), API_TOKEN.encode("utf-8")):
        satellite = {"id": 0, "room": "chat", "location": "text interface", "is_chat": True}
    else:
        satellite = authenticate_satellite(request)
    if satellite is None:
        raise HTTPException(status_code=403,
            detail="Invalid token. Configure an authorized chat client")

    if satellite.get("is_chat"):
        print(f"💬 Chat connection [{satellite.get('name', 'chat')}] authenticated")

    # ──------------------------- Parse body ──-------------------------
    try:
        payload = bytearray()
        async for chunk in request.stream():
            payload.extend(chunk)
            if len(payload) > 80 << 10:
                raise HTTPException(status_code=413, detail="Chat request exceeds its bound")
        body = json.loads(payload)
    except (OSError, ValueError, TypeError, KeyError, requests.RequestException):
        raise HTTPException(status_code=400, detail="Invalid JSON body")

    if not isinstance(body, dict) or not isinstance(body.get("text", ""), str):
        raise HTTPException(status_code=400, detail="Text must be a string")
    text = body.get("text", "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Missing 'text' field")
    try:
        text_size = len(text.encode("utf-8"))
    except UnicodeError as error:
        raise HTTPException(status_code=400, detail="Chat text must contain valid Unicode") from error
    if text_size > 65536:
        raise HTTPException(status_code=400, detail="Chat text exceeds its bound")

    if body.get("room") is not None and not isinstance(body["room"], str):
        raise HTTPException(status_code=400, detail="Room must be a string")
    if len(body.get("room") or "") > 128:
        raise HTTPException(status_code=400, detail="Chat room exceeds its bound")

    # Override room if specified in the body
    if body.get("room") and body["room"] not in ("", "chat"):
        satellite = dict(satellite)
        satellite["room"]     = body["room"]
        satellite["location"] = body["room"]

    logging.getLogger(__name__).info("Chat turn received", extra={"characters": len(text)})

    async def process():
        with text_chat():
            return await _dispatch(satellite["id"], _run_pipeline, text, satellite)

    if request.url.path == "/chat/stream":
        return chat_response(process)
    try:
        return await process()
    except HTTPException:
        raise
    except (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error, HTTPError, ResponseError, subprocess.SubprocessError) as e:
        logging.getLogger(__name__).warning("Chat processing failed", extra={"error_type": type(e).__name__})
        raise HTTPException(status_code=500, detail='Chat processing failed') from e


def _run_pipeline(user_text: str, satellite: dict) -> dict:
    stream = current_stream()
    if stream is not None:
        stream.check()
    version = SEMANTIC_MEMORY.version()
    response = _run_pipeline_turn(user_text, satellite)
    if stream is None or not stream.cancelled.is_set():
        _record_learning_turn(satellite, response, version)
    return response


def _run_pipeline_turn(user_text: str, satellite: dict) -> dict:
    """
    Common pipeline for /transcribe and /chat.
    Called after STT in /transcribe, directly in /chat.
    Contains ALL bypasses and the LLM — a single source of truth.
    """
    import time as _time
    _t_start = _time.time()

    sat_id = satellite["id"]
    room   = satellite["room"]
    lower  = user_text.lower()

    followup = _light_followup_response(user_text, satellite)
    if followup is not None:
        return followup
    explicit = _explicit_memory_response(user_text, satellite)
    if explicit is not None:
        return explicit
    state = _device_state_response(user_text, satellite)
    if state is not None:
        memory.track_query(user_text, extra={"room": room})
        return state
    natural = _natural_memory_response(user_text, satellite)
    if natural is not None:
        return natural
    quick = _quick_reply_response(user_text, satellite)
    if quick is not None:
        return quick

    memory.track_query(user_text, extra={"room": room})

    # ------------------------ Bypass : time and date -------------------------
    if any(kw in lower for kw in LANG.time_keywords):
        now = datetime.now()
        _h, _m = now.hour, now.minute
        if any(kw in lower for kw in LANG.time_hour_keywords):
            result = LANG.time_reply(_h, _m)
        elif any(kw in lower for kw in LANG.time_date_keywords):
            result = _date_reply(now)
        else:
            result = LANG.datetime_format.format(
                hour=_h, minute=str(_m).zfill(2),
                weekday=LANG.weekdays[now.weekday()],
                day=now.day, month=LANG.months[now.month-1], year=now.year)
        result = personalize(result, satellite)
        print(f"  ⚡ Bypass time : {result}")
        _save_exchange(sat_id, user_text, result)
        return _make_response(user_text, room, result, "no_action", "SPEECH", False, satellite=satellite)

    # ------------------------ Bypass : weather -------------------------
    if any(kw in lower for kw in LANG.weather_keywords):
        city = KIRA.weather_default_city
        for c in LANG.weather_cities:
            if c in lower: city = c.capitalize(); break
        days = 2 if LANG.weather_tomorrow in lower else 3 if LANG.weather_day_after in lower else 1
        try:
            chat_phase("tool")
            from services.get_weather import run as _gw
            result = _gw(city=city, days=days)
            print(f"  ⚡ Bypass weather : {city}")
            _save_exchange(sat_id, user_text, result)
            return _make_response(user_text, room, result, "no_action", "SPEECH", False, satellite=satellite)
        except (OSError, ValueError, TypeError, KeyError, requests.RequestException) as e:
            print(f"  ⚡ Bypass weather error : {e}")

    if HOME_COMMAND_ROUTING.needs_action(user_text, HA_ALIAS_MAP):
        return _make_response(
            user_text, room, HOME_COMMAND_ROUTING.missing_action_reply,
            "no_action", "SPEECH", False, satellite=satellite,
        )

    # ------------------------- Pré-routing HA sans LLM -------------------------
    protected = list(PERSONAS.family_names)

    import re as _re_state2
    is_state_phrase = bool(_re_state2.search(LANG.state_regex, lower))
    is_person   = any(n in lower for n in protected)
    has_verb = HOME_COMMAND_ROUTING.is_command(user_text)

    if has_verb and not is_person and not is_state_phrase:
        print("  ⚡ Bypass LLM HA direct")
        reply_content, ha_ack = execute_category("HA", user_text, satellite)
        print(f"  ⏱ /chat total : {_time.time()-_t_start:.2f}s → HA")
        return _make_response(user_text, room, reply_content, ha_ack, "HA", False)

    # ------------------------ LLM -------------------------
    category = "SPEECH"
    reply_content = ""
    ha_ack = "no_action"
    expect_reply = False


    if USE_LLM == 1:
        try:
            category, reply_content, expect_reply = router_llm(user_text, satellite)
        except (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error, HTTPError, ResponseError, subprocess.SubprocessError) as e:
            if current_stream() is not None:
                raise
            report_failure("Optional inference operation failed", e)

    if not reply_content:
        reply_content, ha_ack = execute_category(category, user_text, satellite)

    print(f"  ⏱ /chat total : {_time.time()-_t_start:.2f}s → {category}")
    return _make_response(user_text, room, reply_content, ha_ack, category, expect_reply, satellite=satellite)


def _make_response(heard, room, reply, ha_ack, category, expect_reply,
                   satellite: dict | None = None) -> dict:
    # Personalize with the first name if satellite provided and speaker identified
    if satellite:
        reply = personalize(reply, satellite)
    return {
        "status":        "success",
        "heard":         heard,
        "room":          room,
        "reply":         reply,
        "ha_ack":        ha_ack,
        "category":      category,
        "expect_reply":  expect_reply,
        "tts_available": tts_backend.backend_name() != "none",
    }


@app.post("/enroll")
async def enroll_speaker(request: Request):
    """
    Register or update a person's voice profile.
    Uses 10-30 seconds of WAV audio to create the pyannote embedding.

    Two modes:
      A) Multipart form: WAV file uploaded directly
      B) JSON body with audio in base64

    Examples:
      curl -X POST http://host:8000/enroll \
           -H "X-Token: ${KIRA_API_TOKEN}" \
           -F "name=Emmanuel" \
           -F "audio=@sample_emmanuel.wav"

      curl -X POST http://host:8000/enroll \
           -H "X-Token: ${KIRA_API_TOKEN}" \
           -H "Content-Type: application/json" \
           -d '{"name": "Emmanuel", "audio_b64": "<base64 wav>"}'
    """
    token = request.headers.get("X-Token", "")
    if token != API_TOKEN:
        raise HTTPException(status_code=403, detail="Admin token required")

    if not speaker_backend:
        raise HTTPException(status_code=503,
            detail="Speaker ID not available — pip install pyannote.audio + SPEAKER_ENABLED=1")

    content_type = request.headers.get("content-type", "")

    # Mode A : multipart form (WAV file)
    if "multipart" in content_type:
        from starlette.datastructures import UploadFile
        form = await request.form()
        name  = str(form.get("name", "")).strip()
        audio = form.get("audio")
        if not name:
            raise HTTPException(status_code=400, detail="Missing 'name' field")
        if not isinstance(audio, UploadFile):
            raise HTTPException(status_code=400, detail="Missing 'audio' field")
        wav_bytes = await audio.read()

    # Mode B : JSON with base64
    else:
        import base64
        body = await request.json()
        name = body.get("name", "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="Missing 'name' field")
        if "audio_b64" in body:
            wav_bytes = base64.b64decode(body["audio_b64"])
        else:
            raise HTTPException(status_code=400,
                detail="Provide 'audio_b64' (base64) or multipart with 'audio'")

    if len(wav_bytes) < 1000:
        raise HTTPException(status_code=400,
            detail="Audio too short — minimum 10 seconds recommended")

    result = SPEECH_WORKER.call(speaker_backend.enroll, name, wav_bytes)
    if result.get("status") == "error":
        raise HTTPException(status_code=500, detail=result.get("detail", "Enrollment failed"))

    print(f"✅ Enrollment : {name} ({result.get('n_samples', 1)} sample(s))")
    return result


@app.get("/speakers")
async def list_speakers(request: Request):
    """List registered voice profiles."""
    token = request.headers.get("X-Token", "")
    if token != API_TOKEN:
        raise HTTPException(status_code=403)
    if not speaker_backend:
        return {"profiles": [], "speaker_enabled": False}
    return {
        "profiles": SPEECH_WORKER.call(speaker_backend.list_profiles),
        "speaker_enabled": KIRA.speaker_enabled,
    }


@app.delete("/speakers/{name}")
async def delete_speaker(name: str, request: Request):
    """Delete a voice profile."""
    token = request.headers.get("X-Token", "")
    if token != API_TOKEN:
        raise HTTPException(status_code=403, detail="Admin token required")
    if not speaker_backend:
        raise HTTPException(status_code=503)
    ok = SPEECH_WORKER.call(speaker_backend.delete_profile, name)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Profile '{name}' not found")
    return {"status": "ok", "deleted": name}


@app.get("/admin/model/status")
async def model_runtime_status(request: Request):
    token = request.headers.get("X-Token", "")
    if not API_TOKEN or not secrets.compare_digest(token.encode("utf-8"), API_TOKEN.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Admin token required")
    return {**llm.runtime_profile(), "pid": os.getpid()}


@app.get("/health")
async def health():
    return {
        "status":     "ok",
        "satellites": len(SATELLITES_TABLE),
        "model_stt":  stt.backend_name(),
        "model_llm":  llm.backend_name(),
        "memory_facts":   len(memory.get_facts()),
        "memory_queries": sum(s["count"] for s in memory.get_stats(100)),
        "model_tts":  tts_backend.backend_name(),
    }


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
