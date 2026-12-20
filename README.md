[![Python](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-green.svg)](https://fastapi.tiangolo.com)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026+-orange.svg)](https://home-assistant.io)
[![License](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Language](https://img.shields.io/badge/Language-French%20%7C%20Adaptable-purple.svg)](#language)

# 🎙️ HomeCortex — Local Voice AI for Smart Home
![homecortex](imgs/homecortex.jpg)

> **A fully local, privacy first voice assistant backend for Home Assistant.**  
> No cloud. No subscriptions. No data leaving your network.

> [!NOTE]
> The v1.2.1 release provides an automated, configuration-first deployment
> flow and a local Go/React Control Plane. ElevenLabs, weather and web-search
> integrations remain optional network services selected by the operator.

## Install HomeCortex v1.2.1

Ollama is a required external prerequisite. Install and start
[Ollama](https://ollama.com/download) before running HomeCortex.

### Option A — stable Git release (recommended)

```bash
git clone --branch v1.2.1 --depth 1 https://github.com/colussim/HomeCortex.git
cd HomeCortex

./scripts/create-init.sh ./init
# Edit init/.env, init/config/ and init/prompts/.
./install.sh --init-dir ./init --validate-only
./install.sh --init-dir ./init
```

To move to a later stable release:

```bash
git fetch --tags
git checkout v1.2.2
./update.sh --init-dir ./init
```

### Option B — GitHub Release archive

This package includes the prebuilt macOS ARM64 Control Plane:

```bash
curl -LO https://github.com/colussim/HomeCortex/releases/download/v1.2.1/HomeCortex-v1.2.1-macos-arm64.tar.gz
tar -xzf HomeCortex-v1.2.1-macos-arm64.tar.gz
cd HomeCortex-v1.2.1

./scripts/create-init.sh "$HOME/HomeCortex-init"
# Edit the private kit outside the extracted release directory.
./install.sh --init-dir "$HOME/HomeCortex-init"
```

Keeping the private initialization kit outside an extracted archive makes
future archive-based updates safer:

```bash
./update.sh --init-dir "$HOME/HomeCortex-init"
```

### Option C — development branch

```bash
git clone https://github.com/colussim/HomeCortex.git
cd HomeCortex
git switch main
```

The `main` branch may contain changes that have not yet been released. Use a
version tag or GitHub Release for stable installations.

The current development Control Plane serves the React dashboard at
`https://127.0.0.1:3210` with TLS 1.2 or later and administrator authentication.
Trust its specific local CA and use the private administrator token to establish
a browser session. Existing stable release artifacts retain their documented
transport until upgraded. The server generates local trust material under the
runtime root in `.control-plane`. Never publish that directory.

The dashboard follows the shared Obsidian Aurora design system, supports five
appearance templates and switches between French and English. Configuration
writes use revisions to prevent overwriting another administrator's changes.

The **Models** page lists installed Ollama models, disk size, loaded memory and
context. It can download official local model tags, activate an installed model,
and delete an unused model after confirmation. The configured model and the
actual core model are shown separately. Configured, active and loaded models
cannot be deleted. Activation preserves the private prompts and configured
context, verifies the restarted core and Ollama, and attempts guarded rollback
on failure. A model change interrupts core requests during restart.

Activation is disabled by default. On a qualified macOS installation, set
`HOME_CORTEX_MODEL_ACTIVATION_ENABLED=true` in the private Control Plane launcher.
Only the existing `io.homecortex.core` process owned by the current user, with the
expected application directory and virtual environment, may receive the restart
signal. This option does not enable general service management. The Python core
must provide the authenticated `/admin/model/status` endpoint from the same
source revision. Other platforms retain catalog, download and deletion controls.

One model operation can run at a time. Downloads display current layer byte
progress and support cancellation. Operations are held in memory, with a
45 minute download limit and a 3 minute activation or deletion limit. Rollback
has a separate 3 minute limit. A hard process termination loses operation state
and does not automatically resume or restore it. Inspect actual runtime and
configuration after an interrupted activation. Cancelled downloads can leave
partial Ollama blobs. Existing installed tags are never overwritten by download.
Models requiring a cloud service or custom registry are rejected.

Natural voice dialogue can enable `conversation.followup_enabled: true` in the
private runtime configuration. The published default stays false. TAB5 0.3.5
already supports an eight second followup window after speaking, bounded to
twelve turns per wake. Silence, thanks and complete goodbye phrases close it.
The server owns conversation context and oral presentation in both languages.

`conversation.response_reuse_enabled: true` retains eligible direct knowledge
answers for 24 hours, at most 32 per authenticated identity. A normalized repeat
with the same relevant context can skip inference. Corrections, changed memory,
speakers, rooms and presentation change the key. A durable history cursor rejects
reuse after any intervening exchange. History retention and usage counters do not
invalidate an immediate repeat. Actions, current device state,
time, weather, search and tool results are excluded. Cached model output does
not become verified memory. Clearing conversation history clears this cache.
The existing TTS cache remains separate. `conversation.progress_delay_seconds`
defaults to 2.5, so a fast fresh answer does not announce thinking. Reuse is exact,
rather than model training or semantic matching. Speaking over ongoing playback
requires separate acoustic work and is not part of this continuation window.

Text chat can select a faster Ollama inference profile through
`llm.chat_ollama_think` in the private runtime `config/kira.yaml`. The development
configuration sets it to `false` while keeping `llm.ollama_think: true` for voice.
Omitting the chat setting or using `null` inherits the voice setting. Only models
that support the selected thinking control should use an explicit override.
The selection applies to the complete text turn, including tool followups.
It preserves authentication, conversation ordering and voice model ownership.
Legacy chat routes still return a complete JSON response. The development
dashboard uses authenticated progressive chat, with visible response fragments,
localized tool status and a Stop response control. Only a completed reply can
be read aloud. Stopped drafts are marked unfinished and do not become completed
model exchanges. An action already started can still complete after stopping.
Deploy the Python Core and Go dashboard together for this transport.

The conversation screen includes Kira’s Nordic Tab5 portrait with optional facial
animation. Select **Read aloud** on a reply to hear the configured Kira voice.
Mouth movement follows the played audio, with approximate articulation, blinks
and subtle head movement. **Stop reading** cancels synthesis or playback. The
animation checkbox and system reduced motion preference provide a static
portrait. Speech failures preserve the written reply. This uses the existing
voice provider configuration and administrator authentication.

Personalize the private `prompt_fr.txt` and `prompt_en.txt` before activation.
The supplied templates contain anonymous owner and family placeholders that the
model can repeat literally. Keep personal details outside the published source.

Device status questions in text chat and voice share a direct Home Assistant
reader. French accents, apostrophes and case do not affect matching. A unique
display name from the startup inventory takes precedence over a room command
group and older aliases. A selected group reports each member separately.
Recognized status questions bypass model answers and answer reuse. Ambiguous
targets prompt for clarification. Failed or unavailable readings never imply
that a device is off. Restart the core after renaming devices or changing aliases.

Ask “Which lights are on?” in chat or by voice to check the whole home.
Each request uses one fresh Home Assistant inventory. Kira lists lights that
are on, skips aggregate groups and qualifies partial readings. The count includes
room lighting switches and switches identified by a lighting keyword. The
language resources exclude screens, diffusers and indicators by name and ID.
A switch labeled only as an LED no longer qualifies by keyword.

Say “Turn them off” as the next turn in the same conversation within two
minutes. Kira checks the exact identifiers and labels again and sends commands
only for lights named in that answer (up to 30). A light switched on later
is never added. Ambiguous labels, an expired or changed selection, missing
history or a restart require a new list. Kira checks the resulting states
before reporting success. Thread references are transient and separate from
saved memories.

After that shutoff, say “Turn them back on” in the next turn of the same
conversation within two minutes. Kira retains only individual lights with an
accepted command and a confirmed off reading. It checks their identifiers and
names again, skips lights already on and stops if a target cannot be verified.
The restore command switches power on once. Brightness and color follow the
device settings.

Upgrade the Python core together with both language resources, tool descriptions
and prompt suffixes. Merge the `lights_on_overview`, `device_state` and `ha_state_unverified`
keys into private language files and retain household overrides. Remove obsolete
example entity IDs from private tool descriptions and prompt suffixes. The
state reader requires an exact Home Assistant identifier.

Named and grouped light commands confirm the expected Home Assistant state
before returning a completed acknowledgement. A bounded state readback never
replays the service request. If the request was accepted but its result remains
unconfirmed, the localized reply says so. Missing conversation results and partial
failures also cannot default to completion. The HC indicator on TAB5 describes
HomeCortex health. Its background check is deferred while a conversation is active.

Private `family.known_people` entries can declare a `canonical_name` and explicit
`aliases` for a complete person question subject. Voice and text resolve an
unambiguous alias through the same existing prompt rule. Partial names and
conflicting aliases do not create a binding. The recognized text remains intact.
Prompt and inference configuration changes take effect after a core restart.

Technical charging specification requests select the existing web search path,
including conversational requests such as asking for battery characteristics.
The routing vocabulary lives in the English and French resources. Product
variants remain in the original query. Questions about private battery state or
charging history retain their normal routing rather than a public lookup.
Search evidence and source links remain distinct from connected vehicle data.
An invalid optional instant answer falls through to HTML evidence under the
same deadline. Provider failures still produce an explicit unavailable result.

The Home Assistant health observer uses `ha.ca_bundle` from the runtime
`config/kira.yaml`, matching the Python client trust configuration. Relative CA
paths resolve from the runtime root. An empty or omitted value uses system trust.
An unreadable or invalid configured CA fails the observation. HTTPS, certificate
and hostname verification remain mandatory. The observer rejects redirects and
keeps this private authority scoped to Home Assistant requests.

Optional Go telemetry exports HTTP durations, status codes and sanitized route
traces to OpenObserve through verified OTLP HTTPS. It is disabled by default.
Set `HOME_CORTEX_TELEMETRY_ENABLED=true`,
`HOME_CORTEX_TELEMETRY_ENDPOINT=https://collector.example/api/default`,
`HOME_CORTEX_TELEMETRY_AUTH_FILE` and optionally
`HOME_CORTEX_TELEMETRY_CA_FILE` in the service environment. The authorization
file must be a regular private file with mode 0600, at most 4096 bytes, containing
one Basic or Bearer authorization header for a dedicated ingestion identity.
Never use an administrator credential for ingestion. No token belongs in shell
arguments, browser storage, configuration exports or application logs.

Telemetry exports no request body, transcript, response body, raw URL, query,
header, household identity, hostname or configuration content. Trace batches are
bounded to 256 queued observations and 64 spans per export. Exports time out after
five seconds and do not retry. Metrics export every thirty seconds. An unavailable
collector does not block request handling. Failed exports can be dropped. Session
and API authentication remain independent of collector availability.

For local verification, run `make quality-web QUALITY_BASE_REF=<commit>` and
`make lint-go test-go test-sast-go sast-go` with the pinned tools available.
Go uses language 1.27.0, compiler 1.27.5, golangci-lint 2.15.0 and OpenGrep 1.33.1.
The Go command retains overall coverage and specific security pattern results.
These commands do not establish a complete consolidated project Quality Gate.
Python has its independent `make quality-python QUALITY_BASE_REF=<commit>`
profile. Keep local evidence under `.local/reports` and review each scope
separately. Automatic QualiBoreal publication remains disabled.

Detailed documentation:

Operational guides are maintained locally and excluded from Git publication.

Web search falls back from instant answers to bounded search excerpts when an
instant answer is unavailable. Kira summarizes those excerpts locally and appends
their HTTPS citations. Search result pages are not downloaded.
Configured charging time and technical specification questions require the
enabled search tool before a model can answer from memory.
If the model produces no summary, Kira returns a short attributed search excerpt.
Charging questions can use one focused source search within the same deadline.
Voice search summaries use a conversational presentation prompt with short
sentences and supported practical implications. Written answers retain their
HTTPS references. Speech synthesis omits only the generated reference footer,
so the satellite does not recite its domains. Other answer content, numbers,
units and qualifications are preserved. Text chat keeps its existing summary
prompt. This presentation does not add simulated emotions or hidden reasoning.
The optional `llm.spoken_summary_ollama_think` control applies only to spoken
evidence summaries on Ollama. An absent or null value inherits the general voice
setting. The qualified configuration selects `false` to produce a final summary
within the existing token budget. General voice reasoning, text chat and startup
warmup retain their own settings. Verify model support before selecting an override.

The optional `tts.playback_lead_in_ms` setting adds up to 500 milliseconds of
silence before generated speech, preserving the original samples and sample
rate. Its default is zero. Cached provider audio is retained without the added
silence.

Identity, clock, date, standalone thanks and familiar compliments have shortcuts in
the English and French resources. They bypass the language model and speaker
inference. Clock replies use the current server time on every request and
display a precise 24 hour reading. For speech the server spells out the time
in the selected language, including the original minute on replay. Deploy
the `clock` section with both locale files and merge the French transcription
variants under `quick_replies.time.phrases`.

Ask “What day is it?” to get the local weekday and full date. Chat keeps the
numeric day and year. Speech reads the original date in words, including
the first day of a month. Deploy `quick_replies.date` and `date_speech`
in both locales with the updated Core. Compound requests retain their
normal routing. Thanks replies explicitly close the voice
session. The existing speech cache can reuse fixed replies in the selected voice.
The configured beauty compliments use a short familiar reply without model
progress, including repeated requests. Repetition alone does not create a new
shortcut. Add complete phrases and their fixed replies under `quick_replies`
in both language resources. Compound requests keep their normal routing.
With TAB5 0.3.5, the `identity` local cue selects a dedicated 16 kHz WAV inside
the signed application. Its fixed answer identifies Kira as the home assistant
without repeating the wake help question. It retains the WAV playback path with
250 milliseconds of leading silence and 150 milliseconds of trailing silence.
Other languages, personalized replies and older clients retain speech synthesis.
The previous `introduction` cue belongs to the earlier greeting implementation.
Version 0.3.5 replaces the rejected synthetic recording with a 2.722 second
recording. It preserves the identity words and playback implementation. The
generation settings belong only to this prerecorded asset and do not change
the runtime voice profile or other replies.
The voice boundary rejects configured complete media signoffs such as
`Merci d'avoir regardé cette vidéo`. A silent or noisy followup can otherwise
be transcribed as this unrelated sentence and trigger another spoken response.
The versioned French and English `voice_input_filter.ignored_transcriptions`
resources match complete normalized phrases only. Rejected speech returns the
existing `ignored` / `noise` envelope before progress, memory or model processing.
The TAB5 closes that empty turn without another announcement. Ordinary thanks,
real followups, typed chat and questions quoting these words keep their routes.
This is a focused transcription safeguard, not acoustic echo cancellation or a
guarantee that every ambient sound or recognition error will be rejected.

TAB5 firmware 0.2.38 supports an eight second speech onset window after a spoken
answer, with a maximum of twelve turns per wake. Automatic continuation is
disabled by default following a physical report of repeated speech and distorted
playback. Each successful voice response closes the session until
`conversation.followup_enabled` is explicitly set to the boolean `true` in the
private runtime configuration. Qualify microphone, playback and silent timeout
on the actual device before enabling it. Quick replies remain available while
continuation is disabled. The firmware correction archive and installation
instructions are under `satellite/tab5`.

- [Installation and initialization kit](docs/INSTALLATION.md)
- [Control Plane API and dashboard](docs/CONTROL-PLANE.md)
- [Release history and changelog](CHANGELOG.md)
- [Mac Studio audit and initial performance baseline](docs/operations/macstudio-audit-2026-11-24.md)
- [Household reconfiguration and first room pilot](docs/operations/household-reconfiguration.md)
- [Explicit conversation memory and correction commands](docs/operations/explicit-memory.md)
- [Home Assistant HTTPS client and device security](docs/operations/home-assistant-https.md)
- [Local Python security rules and verification evidence](docs/development/python-security.md)
- [Python qualification and measurement policy](docs/development/python-quality.md)
- [Bounded search evidence and speech playback start](docs/operations/search-and-playback-start.md)
- [Mac Studio boot services and Semaphore deployment](docs/deployment/macstudio-boot-and-semaphore.md)
- [Mac Studio Ollama preload and residency correction](docs/operations/macstudio-llm-residency.md)
- [First-response context and Whisper warm-up measurements](docs/operations/context-whisper-latency.md)
- [SQLite initialization and verified restart persistence](docs/operations/sqlite-memory-persistence.md)
- [Concurrent satellites, admission limits and measured responsiveness](docs/operations/satellite-concurrency.md)
- [Complete voice timing and ElevenLabs transport optimization](docs/operations/voice-response-latency.md)
- [Matched first-call comparison and native context preparation](docs/operations/ollama-first-call.md)



---

## ✨ What is HomeCortex?

HomeCortex is an open-source, self-hosted AI backend for smart homes. It connects ESP32-S3 voice satellites to Home Assistant, processes natural language locally using LLMs, and generates natural voice responses all without sending a single byte to the cloud.

Kira is the default voice assistant powered by HomeCortex.

Built around Whisper (STT), Ollama (LLM), and Piper or ElevenLabs (TTS), HomeCortex runs on Apple Silicon (Mac M1/M2) and ARM-based edge systems, communicating with distributed ESP32-S3 voice satellites over WiFi.

The platform is designed with a privacy-first and edge-native architecture, enabling low-latency voice interactions, local AI inference, and fully self-hosted automation workflows.

Although primarily designed for French language interactions, the platform also supports English and can be extended to additional languages.

HomeCortex explores the convergence of edge computing, embedded systems, local LLM inference, and real-time voice driven AI applications for next generation smart environments.


---

## 🎯 Design Goals

- Privacy-first local AI
- Low-latency voice interaction
- Modular backend architecture
- Edge-compatible satellite devices
- Apple Silicon optimized inference
- Seamless Home Assistant integration

---

## 🏗️ Architecture

<p align="center">

  <img src="imgs/kira_architecture_v7.svg" width="900">

</p>


---

## 🧠 Memory Architecture

HomeCortex implements a lightweight persistent memory system built on SQLite (`data/kira_memory.db`).

The architecture combines shared legacy facts, explicit conversation notes,
episodic history, adaptive interaction patterns, speaker profiles and TTS caching
within a local database.

The database persists locally across server restarts. Optional inference and
speech providers retain their configured network behavior.

---

### Natural learning across chat and voice

Kira owns the persistent notebook. Chat and voice are authenticated interfaces
of the same assistant. Enable natural capture only for the selected interfaces:

```yaml
memory:
  natural:
    enabled: true
    shared_channels: []
    default_person: ""
    semantic: true
```

Replace the empty list with the actual registered channel identities before
enabling. An empty list with capture enabled is rejected. Include the Control
Plane chat identity 0 when using its authenticated proxy. The admin token takes
precedence over a duplicate satellite registration on the text endpoint only. Defaults keep capture
disabled and existing channels private. Restart the core after changing members.

Configure `family.known_people` aliases even when household identity facts already
appear in prompts. Prompt text does not enroll a person for memory attribution.

With `semantic: true`, the local Ollama model selects useful information from
ordinary new conversation turns. It can connect a statement about a newly adopted
dog with a later answer naming that dog, resolve references and preserve a
correction. No remember command or preference prefix is required. The selected
quotes remain verbatim user evidence, not a generated factual summary.

This mode analyzes the current turn and up to two previous conversation pairs
observed since activation. It does not harvest earlier stored histories. Each
turn is bounded to 1500 characters and one memory can retain up to three user
quotes with 350 quoted characters in total. An earlier assistant question may
be preserved as explicitly labelled context for a short answer. Assistant
statements and tool results cannot serve as factual evidence. Recorded timestamps
anchor relative dates in stored quotes.

The analyzer uses the existing local Ollama model with no tools, deterministic
generation, a 384 token limit and a 12 second provider timeout. It does not download
another model or send conversations to an additional provider. It currently
requires a loopback Ollama endpoint. The extra inference adds latency on eligible
turns. Social replies, direct home commands and recognized pure questions bypass
it. An extraction failure leaves normal conversation available and does not
claim persistence. Grounding checks reject invented quotes and unsupported owners.
Semantic selection remains probabilistic and is not a guarantee of perfect recall.

With `semantic: false`, the existing English and French statement rules remain
available with their previous bounded behavior. Natural learning is disabled in
the shipped public configuration until the operator explicitly enables it.

A recognized speaker provides personal attribution. Otherwise Kira asks which
known household member is speaking. The answer is resolved on that channel for
15 minutes. Pending statements expire after two minutes. These attributed facts
are user assertions, not authenticated speaker identity or automation permission.
A configured default person is optional and applies to all unrecognized speakers
on the selected channels. Leave it empty for a household with multiple people.

The shared notebook holds up to 200 notes. Each response receives its 20 most
recent notes, followed by legacy reference facts within a bounded context.
Private channels retain their existing 20 note capacity and five note context.
Conversation history stays separate for each channel. Shared notes survive core
restarts. Repeat answer keys include the current factual context, so a visible
memory change invalidates an earlier reusable answer. Configured persona identity
answers retain their existing deterministic precedence.

`What do you remember?`, `Correct my last memory: ...` and
`Forget my last memory` operate on the same notebook from either interface.
Duplicates for the same subject are refreshed. New assertions are ordered by
recency and remain separate from other subjects. Previous history is never
retrospectively harvested. Model generated replies are never promoted to facts.
Remembering an action does not authorize its execution. Corrections, forgetting
and history clearing invalidate pending analysis so it cannot recreate a removed
record after that operation. Fictitious scenarios, recognized secrets and opted
out statements are excluded from selection.

### Semantic Memory — Facts

Semantic memory stores persistent facts about the household, users, devices, and preferences.

Shared legacy facts remain distinct from conversation notes. Notes are private
to an authenticated channel unless the operator explicitly assigns channels to
one shared notebook. Explicit retain, recall, correction and forgetting commands
persist the supplied content without a model interpretation. Model responses are never
saved as facts. Existing automatic facts remain stored for inspection but are
excluded from model memory context. Repeated interaction statistics remain a
separate adaptive observation layer.

Examples:

```text
"Emmanuel prefers 19°C at night"
"The guest bedroom light is controlled by the switch near the door"
```

Eligible shared facts and recent notes authorized for the current channel are
provided as model reference context under the selected language heading:

```text
WHAT YOU KNOW ABOUT THE HOME
```

This preserves context across sessions without allowing stored content to
authorize device actions. Explicit notes are managed through conversation
commands rather than the legacy fact administration endpoints below.

#### Memory API

```bash
# View stored facts
curl -H "X-Token: ${KIRA_API_TOKEN}" \
http://localhost:8000/memory/facts

# Delete a fact by ID
curl -X DELETE -H "X-Token: ${KIRA_API_TOKEN}" \
http://localhost:8000/memory/facts/3
```

---

### Episodic Memory — Conversation History

The last *N* exchanges per satellite are stored in SQLite
(default: `20`, configurable through `config/kira.yaml → memory.max_history`).

During each LLM inference call, recent conversation history is prepended to the messages context window, enabling conversational continuity even after server restarts.

Each satellite maintains an independent conversation history:

```text
Bedroom conversations remain isolated from kitchen interactions.
```

This prevents contextual leakage across rooms and preserves localized conversational context.

---

### Adaptive Context — Learned Habits

HomeCortex continuously tracks recurrent interaction patterns through the `query_stats` table.

Once a pattern exceeds a configurable repetition threshold
(default: `10` occurrences), it is automatically promoted into the runtime system context as a learned habit.

Example:

```text
LEARNED HABITS:
- Favorite weather city: Geneva (47 requests)
- Frequent action: living room light (23 requests)
```

This adaptive layer enables HomeCortex to:

- reduce clarification requests,
- improve intent prediction,
- infer preferred defaults automatically,
- provide more natural long-term interactions.

---

### Unified SQLite Schema

```sql
facts
(
    id,
    content,
    source,
    created,
    updated
)

history
(
    id,
    satellite_id,
    role,
    content,
    created
)

explicit_notes
(
    id,
    satellite_id,
    content,
    created,
    updated,
    memory_scope,
    subject,
    source,
    updated_by
)

homecortex_memory_migrations
(
    version,
    applied
)

query_stats
(
    id,
    intent,
    canonical,
    count,
    last_seen,
    extra
)

speaker_profiles
(
    id,
    name,
    embedding,
    n_samples,
    created,
    updated
)

tts_cache
(
    hash,
    text,
    wav,
    backend,
    hits,
    created,
    last_hit
)
```

By default, `speaker_profiles` and `tts_cache` share the same SQLite database file.

The storage layout can be separated through:

```text
config/kira.yaml → memory.db
config/kira.yaml → tts.cache_db
```

---

## 🛰️ ESP32-S3 Satellites

HomeCortex communicates with distributed ESP32-S3 voice satellites over WiFi.

The satellite firmware is developed separately in:

- [ESP-myhome-EchoEar](https://github.com/colussim/ESP-myhome-EchoEar)

Current hardware platforms include:

### ESP-VoCat v1.2 (Espressif)

The current reference satellite is based on the official ESP-VoCat v1.2 development board by Espressif.

Features:

- ESP32-S3 dual-core MCU
- Integrated audio codec
- I2S microphone + speaker pipeline
- Wake word detection
- Voice Activity Detection (VAD)
- Low-latency WiFi streaming

This platform is used for rapid prototyping and real-world home deployment.

---

### DIY Satellite Platform (in development)

A fully custom satellite hardware platform is currently under development.

Goals include:

- smaller form factor,
- improved acoustic design,
- optimized microphone array,
- lower idle power consumption,
- easier room integration,
- fully open hardware design.

The long-term objective is to create lightweight edge-native voice nodes optimized for always-on distributed AI interaction.

---

## ✨ Features

- 🎤 **Low-latency local speech recognition** using Whisper MLX optimized for Apple Silicon
- 🧠 **Fully local LLM inference** powered by Ollama (`qwen2.5:3b` recommended)
- 🔊 **Natural speech synthesis** with Piper or Voxtral locally, or ElevenLabs in the cloud
- 🏠 **Home Assistant integration** for contextual device control and state retrieval
- 🎙️ **Speaker identification** using pyannote.audio for personalized interactions
- 💬 **Integrated web dashboard and chat** with a Go Control Plane and React UI
- 📅 **Proactive assistant capabilities** including scheduled reminders and weather briefings
- 🌍 **Multi-language support** with runtime FR/EN configuration

---

## 🧠 Hardware Strategy

HomeCortex follows a two-phase deployment strategy designed to balance rapid development, low-latency inference,and future edge-AI portability.

### Phase 1 — Apple Silicon Development Platform (current)

Apple Silicon systems (Mac Mini / Mac Studio M-series) provide an excellent platform for real-time local AI workloads:

| Capability | Engineering Benefit |
|---|---|
| **Apple GPU / Metal** | Accelerated Whisper inference through MLX |
| **Unified Memory Architecture** | Simultaneous STT + LLM + backend execution |
| **Ollama Metal Acceleration** | Local LLM inference on the Apple GPU |
| **Low Power Consumption** | Suitable for 24/7 always-on deployment |
| **macOS Stability** | Reliable long-running home server environment |


### Phase 2 — Edge AI Migration (Arduino VENTUNO Q)

The backend architecture is designed to remain hardware-agnostic,
allowing migration from Apple Silicon to embedded AI platforms
without major software refactoring.

```text
 Apple Silicon                          Edge AI Platform
───────────────────            ─────────────────────────────

 STT  : Whisper MLX     ───►   faster-whisper
 LLM  : Ollama          ───►   llama.cpp (GGUF)
 TTS  : Piper / EL      ───►   Coqui XTTS v2

 Runtime abstraction layer
 Environment-based backend selection

 Target:
 Qualcomm Dragonwing IQ8 (40 TOPS NPU)
 Arduino VENTUNO Q
```

This architecture enables experimentation across heterogeneous AI hardware targets while preserving a unified application layer.

---

## 🌍 Language Support

HomeCortex is primarily optimized for French interactions, including
Home Assistant entity aliases, wake phrases, and conversational prompts.

However, the overall architecture remains fully language-agnostic and can be adapted to other languages without modifying the backend logic.

### Supported Components

- **Whisper** provides multilingual speech recognition (99+ languages)
- **Ollama** enables multilingual LLM inference (Qwen2.5, Mistral, Llama 3.x)
- **Home Assistant aliases** can be defined in any language
- **Prompt behavior** is configurable through external prompt templates
- **TTS providers** can be swapped independently of the inference pipeline

### Speech Recognition Vocabulary Injection

To improve speech recognition accuracy in smart-home environments,
Whisper contextual hints (`WHISPER_HINT`) are dynamically generated at startup by aggregating multiple vocabulary sources:

```text
1. Base language vocabulary
   └─ config/lang/<lang>.yaml → whisper_hint_base

2. Home Assistant entity aliases
   └─ HA/core.entity_regsitry  → Home Assistant entity registry

3. Forced phonetic vocabulary
   └─ config/phonetic.yaml → force_vocabulary
```

This mechanism improves recognition accuracy for:

* Home Assistant entity names
* Custom room and device aliases
* Proper nouns and uncommon words
* Phonetically ambiguous terms
* Multilingual household environments

Adapting to Another Language

Minimal configuration changes are required:

1. Set the target language in:
   └─ config/kira.yaml 

2. Translate the assistant prompt templates
3. Update the base vocabulary and phonetic rules:
   └─ config/lang/<lang>.yaml
   └─ config/phonetic.yaml

4. Select an appropriate TTS voice (Replace ElevenLabs voice ID with your preferred voice)

The runtime architecture remains unchanged, enabling language adaptation entirely through configuration without requiring backend code modifications.

## 📂 Project Structure

```text
homecortex/
├── server.py                     # Main FastAPI voice and automation server
├── install.sh                    # Configuration-driven installer
├── update.sh                     # Safe updater with mandatory backup
├── pyproject.toml                # Python project and optional feature groups
├── prompt_{fr,en}.txt            # Kira system prompts
├── prompt_suffix_{fr,en}.txt     # Language-specific runtime rules
│
├── backends/                     # STT, LLM, TTS, memory and speaker backends
│   ├── stt.py
│   ├── llm.py
│   ├── tts.py
│   ├── memory.py
│   └── speaker.py
│
├── services/                     # Configuration, Home Assistant and tools
│   ├── config_loader.py
│   ├── get_ha_state.py
│   ├── get_weather.py
│   ├── web_search.py
│   └── ha_entities_loader.py
│
├── config/                       # Repository configuration defaults
│   ├── kira.yaml
│   ├── room_groups.yaml
│   ├── personas.yaml
│   ├── phonetic.yaml
│   ├── tools_config_{fr,en}.json
│   ├── satellites.json
│   └── lang/
│
├── control-plane/                # Go management API
│   ├── main.go
│   ├── management.go
│   ├── backups.go
│   └── web/                      # React dashboard (FR/EN)
│       ├── src/
│       └── public/
│
├── deploy/
│   ├── macos/                    # launchd templates and installer
│   └── linux/                    # systemd templates and installer
│
├── scripts/                      # Build, validation, Ollama and maintenance
├── requirements/                 # Platform-specific dependency locks
├── init.example/                 # Safe template for the private init/ kit
├── docs/                         # Installation and Control Plane guides
├── assets/brand/                 # HomeCortex visual identity
├── models/                       # Optional local voice assets
└── HA/                           # Home Assistant entity registry cache
```



---

## 🔄 Request Pipeline

<p align="center">

  <img src="imgs/kira_request_pipeline.svg" width="900">

</p>

---

## 🛠️ Installation

### Requirements

- macOS with Apple Silicon (M1/M2/M3/M4) or Linux ARM64
- Python 3.11+ (3.14 not supported for XTTS)
- [Ollama](https://ollama.com/download) installed (strict external prerequisite)
- Home Assistant instance on local network
- ESP32-S3 satellite with ESP-SR framework

### Quick Start

1. Install and start [Ollama](https://ollama.com/download).
2. Prepare a private `init/` directory from `init.example/`.
3. Select the required model in `init/config/kira.yaml`.
4. Run the HomeCortex installer:

```bash
./install.sh --init-dir ./init
```

HomeCortex does not install Ollama. The installer stops with a clear
prerequisite error when it is absent, then downloads only the configured model
when `ollama.pull_model: true` is set in `init/install.yaml`. Existing models
are never downloaded again.

See [`docs/INSTALLATION.md`](docs/INSTALLATION.md) for the complete automated
installation and update workflow.

To update an existing installation while preserving its runtime configuration:

```bash
git pull
./update.sh --init-dir ./init
```


### Configuration

HomeCortex follows a configuration-driven architecture.

All runtime behavior, language settings, backend selection, satellites,
personas, and automation rules are centralized in: `config/kira.yaml` 

The `.env` file is intentionally limited to secrets and private tokens only.

`.env` — Secrets Only

```bash
# API tokens and private credentials — NEVER COMMIT

KIRA_API_TOKEN="your_admin_token"

HA_TOKEN="your_home_assistant_token"
HA_URL="http://IP_HA:8123/api"
HA_URL_C="http://IP_HA:8123"

ELEVENLABS_API_KEY="sk_..."
# Optional — required only for ElevenLabs TTS

HF_TOKEN="hf_..."
# Optional — required only for pyannote speaker identification
```
---


## 🗣️ Voice models

The `models/` directory holds local TTS assets — no internet connection required at inference time.

### Voxtral on Apple Silicon

The optional French voice uses Voxtral 4B TTS 2603 in four bit MLX format.
Review the [model and voice license](https://huggingface.co/mistralai/Voxtral-4B-TTS-2603)
before use. The weights are separate from application code. This profile requires
Apple Silicon, Python 3.14 and FFmpeg at `/opt/homebrew/bin/ffmpeg`.

From the runtime root, prepare an isolated worker with
`python3.14 -m venv models/voxtral/runtime` and
`models/voxtral/runtime/bin/python -m pip install -r requirements/voxtral-macos-arm64-py314.lock`.
Install the verified contents of
[the pinned MLX conversion](https://huggingface.co/mlx-community/Voxtral-4B-TTS-2603-mlx-4bit/tree/f98fc91b9cb5adc7dab56102c690458276c14c6a)
in `models/voxtral/weights`, including the tokenizer and
`voice_embedding/fr_female.safetensors`. Never install these packages into the Core
environment. Keep model files outside Git.

Back up the active settings and databases. Merge these keys into the existing
`tts` section of the private `config/kira.yaml` and restart Core.

```yaml
tts:
  voxtral_enabled: true
  elevenlabs_enabled: false
  voxtral_timezone: Europe/Zurich
```

With Voxtral enabled, Core starts one voice process per server process and
runs a short silent streaming probe before accepting traffic. Use a single
Core process to avoid duplicate model allocations. The serial speech worker
discards the samples without touching the speech cache. A check every ten
seconds restarts a lost voice process. A healthy process remains loaded
without periodic synthesis. Failed probes allow startup to proceed and retry
with increasing delays up to five minutes. There is no cloud fallback.

Check for `Voxtral worker ready` in the startup logs. The `model_tts` field
in `/health` identifies the selected provider. Verify playback with a fresh
authenticated `POST /tts` request and confirm mono PCM16 at 24000 Hz.
The voice keeps a tempo of 0.95. Local time selects brighter equalization
from 06:00, neutral from 11:00, warmer from 18:00 and softer from 22:00.
The cache distinguishes each period and synthesis mode. Kira Chat can request
progressive Voxtral audio via `Accept: application/vnd.kira.pcm16` on the same
authenticated speech route. The legacy WAV response remains available.
Registered chat clients may prepare a microphone snapshot through
`POST /chat/thread/voice/preview` with empty history. This optional step
transcribes only. Kira Chat waits for 120 ms of quiet before sending a
candidate and discards it if speech resumes. A matching final recording can consume the result once
within five seconds for the same client and thread. A changed waveform
requires normal recognition. Voxtral uses 320 ms streaming windows and
feeds the tempo filter in 20 ms frames. Streaming cache keys include
the window duration. A miss can reuse a complete 480 ms profile recording
for identical text, voice, pace and tone. New writes use the current window.
The ordinary WAV route retains its existing profile.
Hands free clients may request `application/vnd.kira.voice+ndjson` on
`POST /chat/thread/voice`. For eligible conversational questions the model
produces a direct answer without tools. Complete sentences can then reach
Voxtral while the remaining text is still being generated. If a direct
answer ends before a sentence boundary, Core sends the validated final
speech in the same response. Only the first PCM event can include an
optional startup hint. Completed text signals ready within 650 ms of the
first synthesis request and settling afterward. Concurrent text signals
flow within 500 ms or guarded up to 650 ms. Keep a conservative playback
reserve without a hint. Subsequent sentences already waiting for speech
can share one synthesis call up to 220 characters. Core never waits for
another sentence to fill a segment.

On explicit voice activation a registered chat client may send an empty
`POST /chat/thread/voice/prepare`. This optional request prepares the
system instruction alone with one discarded Ollama token, without user
data, tools, placeholder turns or history. Preparation skips busy periods
and has a 15 second cooldown per process. Direct speech that generated
text extends the cooldown to 90 seconds to protect recent context. Ollama
controls the actual amount of prefix reuse.

Core skips optional transcription previews while the scheduler is busy.
Always submit the confirmed recording even after a successful preview.
New confirmed turns keep their place in the identity queue and yield for
up to 650 ms while Voxtral starts the first audio block. This wait counts
toward the existing queue deadline and leaves the worker free for synthesis.
An existing generation continues normally. Recording and normal submission
remain independent. Keep the
`voice_direct_prefixes`, `voice_live_terms` and `voice_focus` locale resources
synchronized with the server. Eligible hands free turns select relevant
authorized facts and use verbatim excerpts from long chat histories.
Selection is temporary and can miss details. Explicit requests for exact
wording use the original supplied history. The gateway sends up to ten
exchanges. The original messages, stored notes and permissions stay intact.
General knowledge requests use compact spoken instructions while identity
questions retain the full persona. Typed chat keeps its original context.
For short factual voice questions the localized instruction favors one
precise sentence. Longer requests can open with four to six words and
continue naturally. These are style targets without a word limit. Ollama can
continue across paragraph breaks within the existing token budget. The
first complete sentence and the rest of the answer use one generation.
Short, single, impersonal voice requests can skip the additional model call
for semantic note extraction. The authorized memory lookup still runs.
When it returns no relevant notes and there is no speaker, the compact
voice prompt places fresh room, location and time data after the thread
history to preserve a reusable prefix. Reuse depends on the inference engine.
Device actions, provisional tool output and replies requiring
speaker personalization wait for confirmation or final text. Search summaries
can start after evidence is available. Run with at least two request workers
for concurrent text and audio generation. Negotiated voice requests use
the spoken summary inference profile. Set `llm.spoken_summary_ollama_think`
to false for models whose reasoning exhausts the spoken answer budget.
Never resubmit a recording to retry
playback. Each
request uses a continuous tempo and tone filter. Only complete streams are
cached. Clients should schedule decoded samples with a short initial reserve.
French search replies use the localized evidence prompt even when the search
provider supplied a direct prose answer. Sources remain in the written reply. To revert, restore the previous provider
settings and restart Core. The previous cache remains available.

### Piper

Piper models are compact neural voices (~60 MB each) that run in under 1 second on Apple Silicon or a Raspberry Pi 5. Download the model for your language and place both the `.onnx` and its companion `.onnx.json` config file in `models/piper/`.

```bash
mkdir -p models/piper

# French voice
wget -P models/piper \
  https://huggingface.co/rhasspy/piper-voices/resolve/main/fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx
wget -P models/piper \
  https://huggingface.co/rhasspy/piper-voices/resolve/main/fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx.json

# English voice (optional)
wget -P models/piper \
  https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx
wget -P models/piper \
  https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json
```

Set the active model in `config/kira.yaml`:

```yaml
tts:
  piper_model: fr_FR-siwis-medium
  piper_models_dir: models/piper
```

### XTTS v2 — voice cloning (optional)

XTTS v2 clones a voice from a short audio sample and runs entirely locally. It produces the most natural-sounding output but adds ~1.5s latency compared to Piper.

**Requirements:**

```bash
pip install TTS
```

**Create a speaker sample** — record 20–30 seconds of clean speech in a quiet environment:

```bash
# Record via terminal (requires sox)
rec -r 22050 -c 1 models/xtts/speaker_kira.wav trim 0 25

# Or convert an existing file
ffmpeg -i your_recording.mp4 \
       -ar 22050 -ac 1 -sample_fmt s16 \
       models/xtts/speaker_kira.wav
```

Tips for a good sample: natural speech at a normal pace, no background noise, mix of questions and statements.

**Configure in `.env`:**

```bash
XTTS_SPEAKER_WAV=models/xtts/speaker_kira.wav
```

The XTTS v2 model (~1.8 GB) downloads automatically from Hugging Face on first startup.

### Fallback — espeak

If neither Piper nor XTTS is configured, Kira falls back to `espeak` — a lightweight rule-based synthesizer with no additional dependencies, suitable for testing.

```bash
# macOS
brew install espeak-ng

# Linux / Raspberry Pi
sudo apt install espeak-ng
```

### Comparison

| Backend | Latency | Quality | Size | Requires internet |
|---|---|---|---|---|
| Piper | ~0.8s | ★★★★☆ | ~60 MB/voice | No |
| XTTS v2 | ~1.5s | ★★★★★ | ~1.8 GB | No (download once) |
| ElevenLabs | ~0.4s | ★★★★★ | — | Yes |
| espeak | ~0.1s | ★★☆☆☆ | ~5 MB | No |



---

## 🚀 Running the server

The v1.2 installer registers both Kira Core and the Control Plane with the
native service manager. PM2 is not required:

- macOS Apple Silicon uses per-user `launchd` agents;
- Linux ARM64 uses `systemd` services.

After installation, open the local dashboard:

```text
http://127.0.0.1:3210
```

The dashboard provides health status, start/stop/restart controls, live logs,
resource gauges, configuration and prompt editing, chat, Ollama model control,
and backup/restore.

The redesigned interface separates daily use from operations across Overview,
Conversation, Services, Resources, Logs, Configuration and Maintenance. It uses
the shared Obsidian Aurora design system with five locally served appearance
templates, semantic action icons and immediate English or French switching.
Conversation and configuration drafts survive navigation. Service interruption,
discarding edits and restoration expose their scope before confirmation.

Frontend verification is available through
`make quality-web QUALITY_BASE_REF=<comparison revision>`. This evaluates the
frontend profile in `quality-gate.json` and keeps distinct local evidence runs.
See [the frontend implementation guide](docs/development/web-interface.md) for
scope, testing, theme assets and integration limits.

Python verification is available through
`make quality-python QUALITY_BASE_REF=<committed comparison revision>`. It runs
pinned lint and type checks, the full unit suite, qualified local security rules
and independent new code coverage and duplication measurements. Installation
dependencies are locked with hashes in `requirements/python-quality.lock`.
Evidence remains local and automatic QualiBoreal publication is disabled.
See [the Python qualification guide](docs/development/python-quality.md).

<p align="center">
  <img src="imgs/dashboard.png" width="1100" alt="HomeCortex Control Plane dashboard overview">
</p>

### macOS service commands

```bash
launchctl print gui/$(id -u)/io.homecortex.core
launchctl print gui/$(id -u)/io.homecortex.control

launchctl kickstart -k gui/$(id -u)/io.homecortex.core
launchctl kickstart -k gui/$(id -u)/io.homecortex.control
```

Runtime logs are stored in:

```text
~/Library/Application Support/HomeCortex/logs/
```

### Linux service commands

```bash
sudo systemctl status homecortex-core homecortex-control
sudo systemctl restart homecortex-core homecortex-control
sudo journalctl -u homecortex-core -u homecortex-control -f
```

For normal operation, prefer the dashboard controls. The native commands are
useful for diagnostics when the Control Plane itself is unavailable.

---

## 📍 API Endpoints

HomeCortex exposes two local HTTP APIs:

- **Kira Core** on port `8000` for voice, chat and assistant operations;
- **Control Plane** on `127.0.0.1:3210` for local administration.

Kira Core routes marked **Satellite** require an `X-Token` registered in
`config/satellites.json`. Routes marked **Admin** require the private
`KIRA_API_TOKEN`. The health endpoint is intentionally unauthenticated.

### Kira Core — voice and chat

| Method | Endpoint | Access | Description |
|---|---|---|
| `POST` | `/transcribe` | Satellite | Process raw WAV audio through STT, routing, Home Assistant and response generation |
| `POST` | `/tts` | Satellite | Synthesize a UTF-8 text body and return WAV audio |
| `POST` | `/chat` | Satellite, chat or admin | Run the text-only assistant pipeline without STT |

**Example `/transcribe` response:**

```json
{
  "status":       "success",
  "heard":        "quelle est la température extérieure ?",
  "room":         "salon",
  "reply":        "La température extérieure est de 12 degrés.",
  "ha_ack":       "no_action",
  "category":     "SPEECH",
  "expect_reply": false,
  "tts_available": true
}
```

### Kira Core — administration

| Method | Endpoint | Access | Description |
|---|---|---|---|
| `GET` | `/satellites` | Admin | List registered voice satellites |
| `GET` | `/debug-auth` | Diagnostic | Check whether a supplied satellite token is recognized |
| `DELETE` | `/memory/{satellite_id}` | Admin | Clear the active conversation history for one satellite |
| `GET` | `/memory/stats` | Admin | Return learned query statistics |
| `GET` | `/memory/facts` | Admin | List persistent memory facts |
| `DELETE` | `/memory/facts/{fact_id}` | Admin | Delete one persistent fact |
| `DELETE` | `/tts/cache` | Admin | Clear the generated speech cache |
| `POST` | `/alert` | Admin | Generate and push a proactive announcement to a satellite |
| `POST` | `/enroll` | Admin | Register or update a speaker voice profile |
| `GET` | `/speakers` | Admin | List registered speaker profiles |
| `DELETE` | `/speakers/{name}` | Admin | Delete a speaker profile |
| `GET` | `/health` | Public/local | Report loaded backends, satellites and memory counters |

**Example enrollment:**

```bash
curl -X POST http://localhost:8000/enroll \
     -H "X-Token: ${KIRA_API_TOKEN}" \
     -F "name=Emmanuel" \
     -F "audio=@/tmp/sample_30s.wav"
```

**Example alert:**

```bash
curl -X POST http://localhost:8000/alert \
     -H "X-Token: ${KIRA_API_TOKEN}" \
     -H "Content-Type: application/json" \
     -d '{"room": "salon", "text": "Dinner is ready."}'
```

**Example `/health` response:**

```json
{
  "status": "ok",
  "satellites": 6,
  "model_stt": "mlx_whisper",
  "model_llm": "ollama",
  "memory_facts": 0,
  "memory_queries": 0,
  "model_tts": "elevenlabs"
}
```

### Control Plane — local administration

The Control Plane refuses non-loopback clients and does not expose `.env`
secrets through its API.

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/v1/system` | Host and Control Plane information |
| `GET` | `/api/v1/services` | Kira, Ollama and Home Assistant health |
| `POST` | `/api/v1/services/{id}/{action}` | Start, stop or restart a managed service |
| `GET` | `/api/v1/events` | Service-state SSE stream |
| `GET` | `/api/v1/logs/stream?service=...` | Masked live-log SSE stream |
| `GET/PUT` | `/api/v1/config` | Read or atomically replace `kira.yaml` |
| `GET/PUT` | `/api/v1/files/{id}` | Manage an allow-listed configuration or prompt file |
| `GET` | `/api/v1/ollama/model` | Configured model and loaded state |
| `POST` | `/api/v1/ollama/model/{action}` | Load, unload or restart the configured model |
| `GET` | `/api/v1/diagnostics` | Platform and acceleration diagnostics |
| `GET` | `/api/v1/resources` | CPU, memory, storage and network metrics |
| `GET/POST` | `/api/v1/backups` | List or create local recovery archives |
| `POST` | `/api/v1/backups/{name}/restore` | Restore a backup and restart Kira |
| `POST` | `/api/v1/chat` | Authenticated proxy to Kira Core chat |

See [`docs/CONTROL-PLANE.md`](docs/CONTROL-PLANE.md) for implementation and
safety details.

---

## 💬 Control Plane Chat

HomeCortex v1.2 integrates its text conversation interface directly into the
local Control Plane dashboard. The former standalone `chatbox/` service is no
longer required.

<p align="center">
  <img src="imgs/chat.png" width="1100" alt="HomeCortex Control Plane chat with Kira">
</p>

### Features

- Real-time conversation interface
- Direct interaction with the HomeCortex backend
- Multi-language support
- Authenticated proxy through the Control Plane
- Responsive web UI
- Session-based conversational context
- Designed for local/self-hosted deployments

### Purpose

The Chatbox interface serves multiple roles within the HomeCortex ecosystem:

* debugging and development,
* silent interaction without voice input,
* backend testing,
* multi-device access,
* fallback interaction mode,
* remote administration.

This separation between voice satellites and textual interaction layers enables a modular multimodal architecture while keeping the backend fully unified.

---

## 🚀 Next Steps & Roadmap

HomeCortex development prioritizes reliable local operation and measured
improvements. Optimization work is accepted only when reproducible benchmarks
show a real end-to-end benefit on supported hardware.

### Phase 1: v1.2 deployment lifecycle

- [x] Configuration-driven installation
- [x] Native `launchd` and `systemd` service management
- [x] Safe updates with automatic pre-update backup
- [x] Dashboard backup and restoration
- [x] Strict Ollama prerequisite and required-model provisioning
- [x] Safe uninstaller with keep-data and full-removal modes
- [x] Automated installation and rollback integration tests

---

### Phase 2: Linux ARM64 and Arduino VENTUNO Q validation

- [ ] Validate the production VENTUNO Q Linux image and accelerator APIs
- [ ] Freeze a tested ARM64 Python dependency lock
- [ ] Benchmark STT, LLM and TTS backends on the target hardware
- [ ] Finalize storage, service and hardware-monitoring integration
- [ ] Document migration between macOS and VENTUNO installations

---

### Phase 3: Evidence-based latency optimization

- [ ] Network latency diagnosis (WiFi/Powerline) — measure `/transcribe` and `/tts`
      separately from the satellite to confirm the source of the ~6s
      discrepancy between the measured pipeline (~2.9s) and the actual experience (~9s)
---

### Phase 4: Satellite local fallback

- [ ] Design intent classification engine (light, temperature, blinds)
- [ ] Implement a deterministic local fallback for essential commands
- [ ] Create entity mapping configuration
- [ ] Test offline and degraded-network behavior on ESP32-S3 satellites
- [ ] Evaluate TinyML only if it fits the latency, memory and reliability budget

---

### Phase 5: Evaluation and domain adaptation

- [ ] Build an anonymized multilingual smart-home evaluation set
- [ ] Measure command accuracy, tool selection and response quality
- [ ] Improve aliases, prompts and phonetic rules from observed failures
- [ ] Consider fine-tuning only if configuration and prompting plateau



---

## 🚀 Conclusion

HomeCortex is an ongoing exploration of privacy-first conversational AI for smart environments.

The project combines embedded systems, local LLM inference, distributed edge devices, multilingual speech processing, and adaptive memory architectures into a unified self hosted platform designed for real-world usage.

Beyond home automation, HomeCortex serves as an experimental framework for studying:

- low-latency edge AI systems,

- distributed voice interaction,

- contextual conversational memory,

- multimodal human-computer interaction,

- and fully local AI inference pipelines.

The long term goal is to build a modular, hardware-agnostic voice AI ecosystem capable of running entirely on local infrastructure from embedded ESP32-S3 satellites to dedicated edge AI accelerators.

HomeCortex remains actively developed and continuously evolving across both software and hardware layers.

---

## 📚 References

- [OpenAI Whisper](https://github.com/openai/whisper) — speech recognition
- [ml-explore/mlx-examples](https://github.com/ml-explore/mlx-examples) — Whisper MLX
- [Ollama](https://ollama.ai) — local LLM inference
- [Home Assistant](https://home-assistant.io) — smart home platform
- [ElevenLabs](https://elevenlabs.io) — neural TTS
- [Coqui TTS](https://github.com/coqui-ai/TTS) — open-source TTS + voice cloning
- [Open-Meteo](https://open-meteo.com) — free weather API
- [ESP-SR](https://github.com/espressif/esp-sr) — ESP32 speech recognition

### Independent chat threads

A registered nonzero chat client can submit a bounded history with a new
message through `POST /chat/thread/stream` or `POST /chat/thread/voice`.
Kira Chat supplies the last ten complete exchanges of the selected thread
within 64 KiB. Core derives the memory owner from the authenticated client.
Facts, saved notes and learned habits follow the existing memory policy.
Thread turns bypass the ordinary channel transcript and answer cache.
Removing a conversation in Kira Chat leaves saved memories intact.
Existing diagnostic and satellite routes keep their original behavior.
Upgrade Core before deploying a gateway that uses these routes.

### Manage saved memories from Kira Chat

The management API is disabled by default. Set `manage_memory` to the JSON
boolean `true` only on a trusted registered client with a unique nonzero ID
in `config/satellites.json`, then restart Core. This grants everyone using that
client permission to view, correct and permanently delete notes in its own
memory scope and global facts across the household. Keep credentials private.
Set the flag to false and restart to revoke access.

`GET /chat/memory?offset=0` returns up to 40 entries and a continuation flag.
Use the quoted revision in `If-Match` with `PATCH /chat/memory/{key}` and a JSON
body such as `{"content":"I prefer tea"}`, or with `DELETE /chat/memory/{key}`.
A stale revision returns 412. Reload before editing again. Updates preserve
the subject. Old automatic facts stay excluded from inference. Changes leave
previous messages, query statistics, speech caches and backups intact.
