# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Exercise authenticated voice routing with model and household boundaries injected."""

import asyncio
import contextlib
import importlib.util
import io
import json
import os
import sqlite3
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import httpx
import yaml

from services.inference_profile import is_text_chat


def load_server():
    backends = types.ModuleType("backends")
    backends.__path__ = []
    backends.llm = Mock()
    backends.llm.backend_name.return_value = "ollama"
    backends.memory = Mock()
    backends.memory.build_memory_context.return_value = ""
    backends.memory.build_factual_memory_context.return_value = ""
    backends.memory.get_history.return_value = []
    backends.memory.maybe_extract_fact.return_value = False
    backends.stt = Mock()
    backends.tts = Mock()
    entities = types.SimpleNamespace(
        load_ha_entities=lambda **_kwargs: [],
        get_entity_id_map=dict,
        get_alias_map=dict,
        get_room_entity_map=dict,
    )
    dependencies = {
        "backends": backends,
        "requests": Mock(),
        "uvicorn": Mock(),
        "dotenv": types.SimpleNamespace(load_dotenv=lambda: None),
        "ollama": types.SimpleNamespace(ResponseError=RuntimeError),
        "services.ha_entities_loader": entities,
        **{
            "services." + name: types.SimpleNamespace(run=Mock())
            for name in ["get_weather", "get_ha_state", "web_search"]
        },
    }
    spec = importlib.util.spec_from_file_location(
        "isolated_voice_server",
        Path(os.environ.get("HOMECORTEX_TEST_SERVER", Path(__file__).parents[1] / "server.py")),
    )
    server = importlib.util.module_from_spec(spec)
    with (
        patch.dict(sys.modules, dependencies),
        patch.dict(
            os.environ,
            {
                "LANGUAGE": "fr",
                "KIRA_API_TOKEN": "synthetic_admin",
                "HA_TOKEN": "synthetic_ha",
                "HA_URL": "https://homeassistant.invalid/api",
            },
        ),
        patch("atexit.register"),
        contextlib.redirect_stdout(io.StringIO()),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        spec.loader.exec_module(server)
    server.HA_ALIAS_MAP = {}
    server.ROOM_LIGHT_GROUPS = {}
    server.SATELLITES_TABLE = {
        "synthetic_one": {"id": -1001, "room": "diagnostic", "location": "test"},
        "synthetic_two": {"id": -1002, "room": "diagnostic", "location": "test"},
    }
    def state_response(url, **_kwargs):
        entity = url.rsplit("/", 1)[-1]
        service = server.requests.post.call_args.args[0].rsplit("/", 1)[-1]
        state = "on" if service == "turn_on" else "off"
        response = MagicMock(status_code=200)
        response.__enter__.return_value = response
        response.raw.read.return_value = json.dumps({"entity_id": entity, "state": state}).encode()
        return response
    server.requests.get.side_effect = state_response
    server.requests.RequestException = RuntimeError
    server.original_ask_home_assistant = server.ask_home_assistant
    server.ask_home_assistant = Mock(
        return_value={"success": True, "speech": "Synthetic completed command"}
    )
    return server


class VoiceRoutingIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_authenticated_progressive_speech(self):
        headers = {"Accept": "application/vnd.kira.pcm16"}
        self.assertEqual((await self.client.post("/tts", headers=headers, content=b"hello")).status_code, 403)
        headers["X-Token"] = "synthetic_one"
        backend = self.server.tts_backend
        backend.backend_name.return_value = "voxtral"
        backend.stream_pcm.side_effect = lambda text, emit: emit(b"ab")
        response = await self.client.post("/tts", headers=headers, content=b"hello")
        self.assertEqual(response.headers["content-type"], headers["Accept"])
        self.assertEqual(response.content, bytes([0, 0, 0, 2, 97, 98, 0, 0, 0, 0]))
        backend.synthesize.assert_not_called()
        for body, status in [(b"x" * 32001, 413), (b"x" * 8001, 413), (b"\xff", 400)]:
            self.assertEqual((await self.client.post("/tts", headers=headers, content=body)).status_code, status)

    async def test_media_signoff_after_home_action_does_not_start_a_second_exchange(self):
        self.server.KIRA._d.setdefault('memory',{})['natural']={'enabled':True,'semantic':True,'shared_channels':[-1001]}
        command=await self.post_turn('/transcribe','Éteins lampe Globe')
        self.assertEqual(command.json()['ha_ack'],'ok')
        self.server.ask_home_assistant.assert_called_once()
        self.server.memory.reset_mock()
        self.server.stt.transcribe.return_value="Merci d'avoir regardé cette vidéo !"
        response=await self.client.post('/transcribe',content=b'synthetic audio',headers={'X-Token':'synthetic_one','X-Kira-Progress':'audio-v1'})
        self.assertEqual(response.json(),{'status':'ignored','reason':'noise'})
        self.assertNotIn('X-Kira-Progress',response.headers)
        self.assertNotIn('reply',response.json())
        self.server.ask_home_assistant.assert_called_once()
        self.server.llm.chat.assert_not_called()
        self.server.llm.extract_memory.assert_not_called()
        self.server.memory.save_exchange.assert_not_called()
        self.server.memory.track_query.assert_not_called()
        self.server.memory.save_explicit_note.assert_not_called()
        response=await self.post_turn('/transcribe','Quelle heure est-il ?')
        self.assertEqual(response.json()['status'],'success')
        response=await self.post_turn('/transcribe','Merci')
        self.assertEqual(response.json()['reply'],self.server.LANG._d['quick_replies']['thanks']['reply'])

    async def test_ignored_voice_phrases_remain_available_as_text_and_quoted_questions(self):
        from services.config_loader import LangConfig

        self.server.llm.chat.return_value={'content':'Synthetic explanation'}
        for language,phrase in [('fr',"Merci d'avoir regardé cette vidéo !"),('en','Thanks for watching this video!')]:
            resources=yaml.safe_load((Path(__file__).parents[1]/'config/lang'/(language+'.yaml')).read_text())
            self.server.LANG=LangConfig(resources)
            ignored=await self.post_turn('/transcribe',phrase)
            self.assertEqual(ignored.json(),{'status':'ignored','reason':'noise'})
            chat=await self.post_turn('/chat',phrase)
            self.assertEqual(chat.json()['status'],'success')
            quoted=await self.post_turn('/transcribe','Explain this phrase: '+phrase)
            self.assertEqual(quoted.json()['reply'],'Synthetic explanation')
        self.assertEqual(self.server.llm.chat.call_count,4)
        self.server.ask_home_assistant.assert_not_called()

    async def test_semantic_memory_understands_new_context_and_shares_quoted_evidence(self):
        from services.conversation_memory import ConversationMemory
        from services.natural_memory import MemoryPolicy
        from tests.test_memory_persistence import load_memory

        settings={"enabled":True,"semantic":True,"shared_channels":[-1001,-1002]}
        self.server.KIRA._d.setdefault('memory',{})['natural']=settings
        self.server.PERSONAS._d['family']={'known_people':[{'aliases':['Camille']}], 'names':['camille']}
        with tempfile.TemporaryDirectory() as directory:
            store=load_memory(Path(directory)/'memory.db')
            store.MEMORY_POLICY=MemoryPolicy.from_config({'memory':{'natural':settings}})
            store.init()
            self.server.memory=store
            self.server.CONVERSATION_MEMORY=ConversationMemory(store,max_turns=3)
            self.server.llm.chat.return_value={'content':'Comment se nomme le chien ?'}
            self.server.llm.extract_memory.return_value={'content':json.dumps({'owner':'speaker','evidence':[{'turn':0,'quote':'Mon frère a adopté un chien.'}]})}
            try:
                response=await self.post_turn('/chat','Mon frère a adopté un chien.')
                self.assertTrue(response.json()['expect_reply'])
                self.assertEqual(store.list_explicit_notes(-1002),[])
                await self.post_turn('/chat','Camille')
                self.assertEqual(store.list_explicit_notes(-1002),['Camille: Mon frère a adopté un chien.'])
                self.server.llm.extract_memory.return_value={'content':json.dumps({'owner':'speaker','evidence':[{'turn':0,'quote':'Mon frère a adopté un chien.'},{'turn':4,'quote':"Il s'appelle Nox."}],'question':3})}
                await self.post_turn('/chat',"Il s'appelle Nox.")
                notes=store.list_explicit_notes(-1002)
                self.assertIn('Nox',notes[0])
                self.assertNotIn('user_quotes',notes[0])
                self.assertIn('context_question',store.build_memory_context(-1002))
                self.assertIn('recorded_at',store.build_memory_context(-1002))
                self.server.stt.transcribe.return_value="Comment s'appelle le chien ?"
                self.server.llm.chat.return_value={'content':'Nox.'}
                response=await self.client.post('/transcribe',content=b'synthetic audio',headers={'X-Token':'synthetic_two'})
                self.assertEqual(response.json()['reply'],'Nox.')
                messages=self.server.llm.chat.call_args.args[0]
                self.assertIn('Nox',messages[1]['content'])
                self.assertNotIn('Mon frère a adopté',str(messages[2:-1]))
                await self.post_turn('/chat','Oublie mon dernier souvenir')
                self.assertEqual(len(store.list_explicit_notes(-1002)),1)
                self.server.llm.extract_memory.return_value={'content':'{"evidence":[]}'}
                self.server.stt.transcribe.return_value='Information nouvelle sans souvenir.'
                await self.client.post('/transcribe',content=b'synthetic audio',headers={'X-Token':'synthetic_two'})
                extracted=json.loads(self.server.llm.extract_memory.call_args.args[0][1]['content'])
                self.assertEqual(len(extracted['turns']),1)
                self.server.ask_home_assistant.assert_not_called()
            finally:store.close()

    async def test_history_clear_also_clears_pending_semantic_context(self):
        self.server.KIRA._d.setdefault('memory',{})['natural']={'enabled':True,'semantic':True,'shared_channels':[-1001]}
        self.server.SEMANTIC_MEMORY.record(-1001,'Previous input','A question ?',0)
        self.server.NATURAL_MEMORY.defer(-1001,'Pending user evidence')
        response=await self.client.delete('/memory/-1001',headers={'X-Token':'synthetic_admin'})
        self.assertEqual(response.status_code,200)
        self.server.memory.clear_history.assert_called_once_with(-1001)
        request=self.server.SEMANTIC_MEMORY.prepare(-1001,'New information','',{},self.server.LANG._d)
        self.assertEqual(len(request.turns),1)
        self.assertNotIn(-1001,self.server.NATURAL_MEMORY._pending)

    async def test_semantic_extraction_failures_and_skipped_turns_keep_conversation_available(self):
        self.server.KIRA._d.setdefault('memory',{})['natural']={'enabled':True,'semantic':True,'shared_channels':[-1001],'default_person':'Synthetic'}
        self.server.llm.chat.return_value={'content':'Synthetic conversational reply'}
        for path in ('/chat','/transcribe'):
            for error in (RuntimeError('Synthetic private data'), ValueError('invalid shape')):
                self.server.llm.extract_memory.side_effect=error
                with self.assertLogs('isolated_voice_server',level='WARNING') as logs:
                    result=await self.post_turn(path,"En rentrant, j'ai découvert une nouvelle adresse.")
                self.assertEqual(result.status_code,200)
                self.assertNotIn('private data',str(logs.output))
            self.server.llm.extract_memory.side_effect=None
            self.server.llm.extract_memory.return_value={'content':'invalid JSON'}
            with self.assertLogs('isolated_voice_server',level='WARNING'):
                self.assertEqual((await self.post_turn(path,'Une autre nouvelle information.')).status_code,200)
            self.server.llm.extract_memory.reset_mock()
            await self.post_turn(path,'Quelle heure est-il ?')
            await self.post_turn(path,'Pourquoi le ciel est bleu ?')
            await self.post_turn(path,'Allume lampe italienne')
            self.server.llm.extract_memory.assert_not_called()
        self.server.memory.save_explicit_note.assert_not_called()

    async def test_natural_learning_is_shared_across_authenticated_transports(self):
        from services.conversation_memory import ConversationMemory
        from services.natural_memory import MemoryPolicy
        from tests.test_memory_persistence import load_memory

        settings = {"enabled": True, "shared_channels": [-1001, -1002]}
        self.server.KIRA._d.setdefault("memory", {})["natural"] = settings
        self.server.PERSONAS._d["family"] = {"names": ["camille"], "known_people": [{"aliases": ["Camille Test", "Camille"]}]}
        with tempfile.TemporaryDirectory() as directory:
            store = load_memory(Path(directory) / "memory.db")
            store.MEMORY_POLICY = MemoryPolicy.from_config({"memory": {"natural": settings}})
            store.init()
            self.server.memory = store
            self.server.CONVERSATION_MEMORY = ConversationMemory(store, max_turns=3)
            self.server.llm.chat.return_value = {"content": "Synthetic conversational answer"}
            try:
                unknown = await self.post_turn("/chat", "J'aime le thé vert.")
                self.assertTrue(unknown.json()["expect_reply"])
                self.assertEqual(store.list_explicit_notes(-1002), [])
                await self.post_turn("/chat", "Camille")
                self.assertEqual(store.list_explicit_notes(-1002), ["Camille Test: J'aime le thé vert."])
                self.server.llm.chat.reset_mock()
                self.server.stt.transcribe.return_value = "Quelles sont mes préférences ?"
                response = await self.client.post("/transcribe", content=b"synthetic audio", headers={"X-Token": "synthetic_two"})
                self.assertEqual(response.status_code, 200)
                messages = self.server.llm.chat.call_args.args[0]
                self.assertIn("Camille Test: J'aime le thé vert.", messages[1]["content"])
                self.assertEqual(self.server.llm.chat.call_count, 1)
                self.assertNotIn("Synthetic conversational answer", str(messages[2:-1]))
                self.server.speaker_backend = Mock()
                self.server.speaker_backend.identify.return_value = ("Camille Test", 0.95)
                self.server.KIRA._d.setdefault("speaker", {})["enabled"] = True
                self.server.stt.transcribe.return_value = "Je préfère le café."
                await self.client.post("/transcribe", content=b"synthetic audio", headers={"X-Token": "synthetic_two"})
                self.assertEqual(store.list_explicit_notes(-1001)[0], "Camille Test: Je préfère le café.")
                await self.post_turn("/chat", "Corrige mon dernier souvenir : je préfère le chocolat")
                self.assertIn("chocolat", store.list_explicit_notes(-1002)[0])
                await self.post_turn("/chat", "Oublie mon dernier souvenir")
                self.assertEqual(store.list_explicit_notes(-1002), ["Camille Test: J'aime le thé vert."])
                self.server.SATELLITES_TABLE['synthetic_outside'] = {"id": -1003, "room": "outside"}
                await self.client.post('/chat', json={"text": "J'aime le lait."}, headers={"X-Token": "synthetic_outside"})
                self.assertEqual(store.list_explicit_notes(-1003), [])
                self.server.ask_home_assistant.assert_not_called()
            finally:
                store.close()

    async def test_admin_chat_uses_its_own_identity_when_token_is_also_registered(self):
        self.server.SATELLITES_TABLE["synthetic_admin"] = {"id": 45, "room": "other satellite"}
        self.server.memory.list_explicit_notes.return_value = ["Synthetic shared memory"]
        response = await self.client.post('/chat', json={"text": "Qu'as-tu retenu ?"}, headers={"X-Token": "synthetic_admin"})
        self.assertEqual(response.status_code, 200)
        self.server.memory.list_explicit_notes.assert_called_once_with(0)
        self.server.memory.list_explicit_notes.reset_mock()
        self.server.stt.transcribe.return_value = "Qu'as-tu retenu ?"
        response = await self.client.post('/transcribe', content=b'synthetic', headers={"X-Token": "synthetic_admin"})
        self.assertEqual(response.status_code, 200)
        self.server.memory.list_explicit_notes.assert_called_once_with(45)
        self.server.memory.list_explicit_notes.reset_mock()
        self.assertEqual((await self.client.post('/chat', json={"text": "Qu'as-tu retenu ?"}, headers={"X-Token": "invalid"})).status_code, 403)
        self.server.memory.list_explicit_notes.assert_not_called()

    async def test_natural_memory_failures_are_safe_and_never_report_a_save(self):
        from services.explicit_memory import ExplicitMemoryCapacityError

        self.server.KIRA._d.setdefault("memory", {})["natural"] = {"enabled": True, "shared_channels": [-1001], "default_person": "Synthetic"}
        for failure in (sqlite3.OperationalError("Synthetic private database detail"), ExplicitMemoryCapacityError("Synthetic full storage")):
            self.server.memory.save_explicit_note.side_effect = failure
            for path in ("/chat", "/transcribe"):
                with self.assertLogs("isolated_voice_server", level="WARNING") as logs:
                    response = await self.post_turn(path, "Je préfère le thé.")
                self.assertEqual(response.json()["reply"], self.server.LANG._d["natural_memory"]["failed"])
                self.assertNotIn("Synthetic", str(logs.output))
                self.assertNotIn("préfère", str(logs.output))
        self.server.llm.chat.assert_not_called()
        self.server.ask_home_assistant.assert_not_called()

    async def test_repeated_knowledge_answers_reuse_durable_context_without_inference(self):
        from services.conversation_memory import ConversationMemory
        from tests.test_memory_persistence import load_memory

        with tempfile.TemporaryDirectory() as directory:
            store = load_memory(Path(directory) / "memory.db")
            store.init()
            try:
                self.server.memory = store
                self.server.CONVERSATION_MEMORY = ConversationMemory(store, max_turns=3)
                self.server.llm.chat.return_value = {"content": "La lumière bleue est davantage diffusée dans l'atmosphère."}
                store.build_adaptive_context = Mock(side_effect=(f"Usage count {index}" for index in range(20)))
                for index in range(10):
                    store.save_exchange(-1001, "Synthetic previous question " + str(index), "Synthetic previous answer")
                for index in range(3):
                    result = await self.post_turn("/transcribe", "Pourquoi le ciel est bleu ?")
                    self.assertEqual(result.status_code, 200)
                    self.assertNotIn("X-Kira-Progress", result.headers)
                    self.assertIn("diffusée", result.json()["reply"])
                    self.assertEqual(self.server.llm.chat.call_count, 1)
                self.server.push_memory(-1001, "user", "Explique pour un enfant")
                self.server.push_memory(-1001, "assistant", "D'accord")
                store.save_exchange(-1001, "Explique pour un enfant", "D'accord")
                await self.post_turn("/transcribe", "Pourquoi le ciel est bleu ?")
                self.assertEqual(self.server.llm.chat.call_count, 2)
                store.save_explicit_note(-1001, "Synthetic preference")
                await self.post_turn("/transcribe", "Pourquoi le ciel est bleu ?")
                self.assertEqual(self.server.llm.chat.call_count, 3)
                self.assertEqual(store.get_facts(), [])
                self.server.ask_home_assistant.assert_not_called()
            finally:
                store.close()

    async def test_reuse_never_replays_tool_results_and_text_remains_distinct(self):
        from services.conversation_memory import ConversationMemory
        from tests.test_memory_persistence import load_memory

        with tempfile.TemporaryDirectory() as directory:
            store = load_memory(Path(directory) / "memory.db")
            store.init()
            try:
                self.server.memory = store
                self.server.CONVERSATION_MEMORY = ConversationMemory(store, max_turns=10)
                tool = Mock(return_value="Synthetic current tool result")
                self.server.SERVICES_DYNAMIQUES = {"get_weather": tool}
                self.server.llm.chat.return_value = {"tool_calls": [{"function": {"name": "get_weather", "arguments": {}}}]}
                for _ in range(2):
                    await self.post_turn("/transcribe", "Pourquoi le ciel est bleu ?")
                self.assertEqual(tool.call_count, 2)
                self.assertEqual(store._conn.execute("SELECT count(*) FROM reusable_answers").fetchone()[0], 0)
                self.server.llm.chat.return_value = {"content": "Synthetic stable explanation."}
                await self.post_turn("/transcribe", "Pourquoi le ciel est bleu ?")
                await self.post_turn("/chat", "Pourquoi le ciel est bleu ?")
                self.assertEqual(self.server.llm.chat.call_count, 4)
            finally:
                store.close()

    async def test_goodbye_closes_followup_without_model_inference(self):
        with patch.object(self.server.KIRA, "_d", {"conversation": {"followup_enabled": True}}):
            for phrase in ("C'est tout", "Au revoir"):
                result = await self.post_turn("/transcribe", phrase)
                self.assertTrue(result.json()["end_conversation"])
        self.server.llm.chat.assert_not_called()

    async def test_accepted_light_request_without_observed_change_is_not_completed(self):
        from services.ha_confirmation import confirm_states

        self.server.ask_home_assistant = self.server.original_ask_home_assistant
        self.server.HA_ALIAS_MAP = {"lampe pilote": "light.pilot"}
        self.server.stt.transcribe.return_value = "Allume lampe pilote"
        response = MagicMock(status_code=200)
        response.__enter__.return_value = response
        self.server.requests.post.return_value = response
        unchanged = MagicMock(status_code=200)
        unchanged.__enter__.return_value = unchanged
        unchanged.raw.read.return_value = b'{"entity_id":"light.pilot","state":"off"}'
        self.server.requests.get.side_effect = None
        self.server.requests.get.return_value = unchanged
        with patch.object(self.server, "confirm_states", side_effect=lambda entities, expected, read: confirm_states(entities, expected, read, timeout=0.005)):
            for path in ("/transcribe", "/chat"):
                self.server.requests.post.reset_mock()
                result = await self.post_turn(path, "Allume lampe pilote")
                self.assertEqual(result.json()["ha_ack"], "error")
                self.assertEqual(result.json()["reply"], self.server.LANG._d["ha_action_unconfirmed"])
                self.server.requests.post.assert_called_once()
        self.server.llm.chat.assert_not_called()

    async def test_state_confirmation_rejects_invalid_or_mismatched_payloads(self):
        response = MagicMock(status_code=200)
        response.__enter__.return_value = response
        self.server.requests.get.side_effect = None
        self.server.requests.get.return_value = response
        for body in (b'[]', b'{}', b'{"entity_id":"light.other","state":"on"}', b'{"entity_id":"light.pilot","state":"unavailable"}', b'{"entity_id":"light.pilot","state":[]}', b'not json', b'x' * 65537):
            response.raw.read.return_value = body
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertIsNone(self.server._ha_observed_state("light.pilot", 0.1))
        response.status_code = 503
        self.assertIsNone(self.server._ha_observed_state("light.pilot", 0.1))
        self.server.requests.get.side_effect = RuntimeError("private detail")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(self.server._ha_observed_state("light.pilot", 0.1))
        self.assertTrue(self.server.requests.get.call_args.kwargs["verify"])
        self.assertFalse(self.server.requests.get.call_args.kwargs["allow_redirects"])
        self.assertTrue(self.server.requests.get.call_args.kwargs["stream"])
        self.assertFalse(self.server._control_light_entities(["light.pilot"], "invalid")["success"])
        self.assertFalse(self.server._control_light_entities(["script.invalid"], "turn_on")["success"])

    async def test_personalized_identity_preserves_synthesis_instead_of_local_cue(self):
        response = self.server._quick_reply_response("Qui es-tu ?", {"id": -1001, "room": "diagnostic", "speaker": "Synthetic"})
        self.assertIn("Synthetic", response["reply"])
        self.assertNotIn("local_reply", response)

    async def test_speech_omits_generated_references_without_changing_the_written_answer(self):
        body = "Example E has a 54 kWh battery."
        references = "[example.org](https://example.org/specs)"
        written = body + "\n" + self.server.LANG._d["search_sources"].format(sources=references)
        self.server.tts_backend.synthesize.return_value = b"synthetic audio"
        response = await self.client.post("/tts", content=written.encode(), headers={"X-Token": "synthetic_one"})
        self.assertEqual(response.status_code, 200)
        self.server.tts_backend.synthesize.assert_called_once_with(body)
        self.assertIn(references, written)

    async def test_search_style_follows_voice_or_text_without_losing_evidence(self):
        from services.config_loader import LangConfig
        from services.inference_profile import text_chat

        root = Path(__file__).parents[1]
        source = {"title": "Synthetic", "url": "https://example.org/specs", "excerpt": "Example E has a 54 kWh battery."}
        for language in ("fr", "en"):
            self.server.LANG = LangConfig(yaml.safe_load((root / "config/lang" / (language + ".yaml")).read_text()))
            for typed in (False, True):
                with (text_chat() if typed else contextlib.nullcontext()), patch.object(self.server, "_chat_llm", return_value={"content": source["excerpt"]}) as model:
                    reply = self.server._search_tool_reply({"status": "found", "sources": [source]}, "Synthetic question")
                key = "search_reformulation" if typed else "search_spoken_reformulation"
                self.assertEqual(model.call_args.args[0][0]["content"], self.server.LANG._d[key])
                self.assertEqual(json.loads(model.call_args.args[0][1]["content"])["evidence"], [source])
                self.assertIn(source["url"], reply)
                self.assertIn("54 kWh", reply)

    async def test_quick_replies_skip_models_speaker_and_actions_in_both_languages(self):
        from services.config_loader import LangConfig

        root = Path(__file__).parents[1]
        speaker = Mock()
        cases = {
            "fr": [("Hey Kira, qui es-tu ?", "identity"), ("Qui est tu ?", "identity"),
                   ("Donne-moi l'heure", "time"), ("Merci Kira !", "thanks"),
                   ("Tu es belle", "compliment"), ("Tu es belle", "compliment")],
            "en": [("Hey Kira, who are you?", "identity"),
                   ("What time is it?", "time"), ("Thank you Kira!", "thanks"),
                   ("You're beautiful", "compliment"), ("You're beautiful", "compliment")],
        }
        with patch.object(self.server, "speaker_backend", speaker), patch.object(self.server.KIRA, "_d", {"speaker": {"enabled": True}, "conversation": {"followup_enabled": True}}):
            for language, questions in cases.items():
                self.server.LANG = LangConfig(yaml.safe_load((root / "config/lang" / (language + ".yaml")).read_text()))
                for path in ("/chat", "/transcribe"):
                    for question, kind in questions:
                        with self.subTest(language=language, path=path, question=question):
                            self.server.stt.transcribe.return_value = question
                            response = await self.client.post(path, headers={"X-Token": "synthetic_one", "X-Kira-Progress": "audio-v1"}, **({"json": {"text": question}} if path == "/chat" else {"content": b"synthetic"}))
                            body = response.json()
                            self.assertEqual(response.status_code, 200)
                            self.assertEqual(body["heard"], question)
                            self.assertEqual(body["end_conversation"], kind == "thanks")
                            self.assertFalse(body["expect_reply"])
                            self.assertEqual(body["ha_ack"], "no_action")
                            self.assertEqual(body.get("local_reply"), "identity" if language == "fr" and kind == "identity" else None)
                            self.assertNotIn("X-Kira-Progress", response.headers)
                            if kind != "time":
                                self.assertEqual(body["reply"], self.server.LANG._d["quick_replies"][kind]["reply"])
        speaker.identify.assert_not_called()
        self.server.llm.chat.assert_not_called()
        self.server.ask_home_assistant.assert_not_called()

    async def test_clock_quick_reply_uses_current_time_each_turn(self):
        with patch.object(self.server, "datetime") as clock:
            clock.now.return_value = types.SimpleNamespace(hour=9, minute=5)
            first = await self.post_turn("/transcribe", "L'heure ?")
            clock.now.return_value = types.SimpleNamespace(hour=10, minute=12)
            second = await self.post_turn("/transcribe", "L'heure ?")
        self.assertEqual(first.json()["reply"], self.server.LANG.time_reply(9, 5))
        self.assertEqual(second.json()["reply"], self.server.LANG.time_reply(10, 12))
        self.assertNotEqual(first.json()["reply"], second.json()["reply"])
        self.server.memory.save_exchange.assert_called()

    async def test_clock_transcription_variants_produce_clear_speech_without_inference(self):
        s = self.server
        s.tts_backend.synthesize.return_value = b"synthetic audio"
        with patch.object(s, "datetime") as clock:
            clock.now.return_value = types.SimpleNamespace(hour=8, minute=45)
            for text in ("Il est qu’elle heure ?", "Il est quel heure", "Kira, il est quelle heure ?"):
                response = (await self.post_turn("/transcribe", text)).json()
                self.assertEqual(response["heard"], text)
                self.assertEqual(response["reply"], "Il est 08 h 45.")
                self.assertEqual(response["ha_ack"], "no_action")
            clock.now.return_value = types.SimpleNamespace(hour=8, minute=46)
            chat = await self.post_turn("/chat", "Il est qu'elle heure ?")
            self.assertEqual(chat.json()["reply"], "Il est 08 h 46.")
            audio = await self.client.post(
                "/tts", content=response["reply"].encode(), headers={"X-Token": "synthetic_one"},
            )
            self.assertEqual(audio.status_code, 200)
            s.tts_backend.synthesize.assert_called_once_with("Il est huit heures et quarante-cinq minutes.")
        s.llm.chat.assert_not_called()
        s.ask_home_assistant.assert_not_called()

    async def test_date_shortcut_and_voice_replay_across_midnight(self):
        from datetime import datetime

        s = self.server
        s.tts_backend.synthesize.return_value = b"synthetic audio"
        with patch.object(s, "datetime") as clock:
            clock.now.return_value = datetime(2026, 12, 31, 23, 59)
            voice = (await self.post_turn("/transcribe", "On est quel jour ?")).json()
            self.assertEqual(voice["reply"], "Nous sommes le jeudi 31 décembre 2026.")
            self.assertEqual(voice["ha_ack"], "no_action")
            clock.now.return_value = datetime(2027, 1, 1)
            chat = await self.post_turn("/chat/stream", "Kira, on est quel jour aujourd’hui ?")
            result = json.loads(chat.text.splitlines()[-1])["result"]
            self.assertEqual(result["reply"], "Nous sommes le vendredi 1 janvier 2027.")
            audio = await self.client.post(
                "/tts", content=voice["reply"].encode(), headers={"X-Token": "synthetic_one"},
            )
            self.assertEqual(audio.status_code, 200)
            s.tts_backend.synthesize.assert_called_once_with(
                "Nous sommes le jeudi trente et un décembre deux mille vingt-six."
            )
        s.llm.chat.assert_not_called()
        s.llm.chat_stream.assert_not_called()
        s.ask_home_assistant.assert_not_called()
        s.memory.get_reusable_answer.assert_not_called()

    async def test_voice_continuation_requires_explicit_enablement(self):
        from services.config_loader import KiraConfig

        for enabled in (False, True):
            self.server.KIRA = KiraConfig({"conversation": {"followup_enabled": enabled}})
            for text in ("Qui es-tu ?", "Quelle heure est-il ?", "Explain a rainbow"):
                self.server.llm.chat.return_value = {"content": "Synthetic answer"}
                response = await self.post_turn("/transcribe", text)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json().get("end_conversation", False), not enabled)
        self.server.KIRA = KiraConfig({})
        response = await self.post_turn("/transcribe", "Merci")
        self.assertTrue(response.json()["end_conversation"])

    async def test_continuation_policy_preserves_ignored_noise(self):
        self.server.stt.transcribe.return_value = None
        response = await self.client.post("/transcribe", content=b"synthetic", headers={"X-Token": "synthetic_one"})
        self.assertEqual(response.json(), {"status": "ignored", "reason": "noise"})

    async def test_thanks_with_a_request_keeps_the_normal_route(self):
        self.server.llm.chat.return_value = {"content": "Synthetic recipe"}
        with patch.object(self.server.KIRA, "_d", {"conversation": {"followup_enabled": True}}):
            result = await self.post_turn("/transcribe", "Merci, donne-moi la recette pour six personnes")
        self.assertEqual(result.json()["reply"], "Synthetic recipe")
        self.assertNotIn("end_conversation", result.json())
        self.server.llm.chat.assert_called_once()

    async def test_person_aliases_use_one_prompt_answer_for_voice_and_text(self):
        from services.config_loader import PersonasConfig

        personas = PersonasConfig({'family': {'names': ['camille', 'martin'], 'personal_questions': ['qui est'], 'known_people': [{'canonical_name': 'Camille Martin', 'aliases': ['Camille Martain']}]}})
        prompt = 'Quand on te demande qui est Camille Martin :\n→ Tu réponds exactement : "Synthetic configured person answer."'
        with patch.object(self.server, 'PERSONAS', personas), patch.object(self.server, 'SYSTEM_PROMPT_FULL', prompt), patch.object(self.server, '_chat_llm') as model:
            for path in ('/chat', '/transcribe'):
                for question in ('Qui est Camille Martin ?', 'Qui est Camille Martain ?'):
                    response = await self.post_turn(path, question)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json()['reply'], 'Synthetic configured person answer.')
                    self.assertEqual(response.json()['heard'], question)
                    self.assertEqual(response.json()['ha_ack'], 'no_action')
            model.assert_not_called()
        self.server.ask_home_assistant.assert_not_called()

    async def test_model_runtime_status_requires_the_admin_identity(self):
        self.server.llm.runtime_profile.return_value = {
            'backend': 'ollama', 'model': 'synthetic-model', 'context_size': 32768,
        }
        for token in ('', 'synthetic_one', 'invalid'):
            response = await self.client.get('/admin/model/status', headers={'X-Token': token})
            self.assertEqual(response.status_code, 403)
        response = await self.client.get('/admin/model/status', headers={'X-Token': 'synthetic_admin'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['model'], 'synthetic-model')
        self.assertEqual(response.json()['context_size'], 32768)
        self.assertGreater(response.json()['pid'], 1)
        self.server.llm.chat.assert_not_called()
        with patch.object(self.server, 'API_TOKEN', ''):
            self.assertEqual((await self.client.get('/admin/model/status')).status_code, 403)

    async def test_informal_charging_specs_use_search_and_preserve_model_variant(self):
        question = 'Peux tu me donner les caractérisées de charge batteriee de la Mini Cooper Aceman SE'
        result = {'status': 'found', 'answer': 'Synthetic sourced specifications', 'sources': [], 'message': ''}
        service = Mock(return_value=result)
        self.server.SERVICES_DYNAMIQUES['web_search'] = service
        with patch.object(self.server, '_chat_llm', return_value={"content": "La recharge prend trente minutes."}) as model:
            for path in ('/chat', '/transcribe'):
                response = await self.post_turn(path, question)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['reply'], "La recharge prend trente minutes.")
                self.assertEqual(response.json()['ha_ack'], 'no_action')
        self.assertEqual(service.call_count, 2)
        service.assert_called_with(query=question)
        self.assertEqual(model.call_count, 2)
        self.server.ask_home_assistant.assert_not_called()

    async def test_text_profile_reaches_model_without_leaking_into_voice(self):
        profiles = []

        def respond(*_args, **_kwargs):
            profiles.append(is_text_chat())
            return {"content": "Synthetic answer", "raw": {}}

        self.server.llm.chat.side_effect = respond
        for path in ("/chat", "/transcribe", "/chat"):
            response = await self.post_turn(path, "Explain a rainbow")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["reply"], "Synthetic answer")
            self.assertFalse(is_text_chat())
        self.assertEqual(profiles, [True, False, True])
        self.server.ask_home_assistant.assert_not_called()

    async def test_technical_questions_require_search_before_a_model_can_guess(self):
        result = {'status': 'found', 'answer': 'Synthetic charging answer', 'sources': [{'title': 'Synthetic', 'url': 'https://example.org/charging', 'excerpt': 'Synthetic charging answer'}], 'message': ''}
        service = Mock(return_value=result)
        self.server.SERVICES_DYNAMIQUES['web_search'] = service
        question = 'Quels sont les temps de recharge de la batterie du véhicule exemple ?'
        with patch.object(self.server, '_chat_llm', return_value={"content": "La recharge prend trente minutes."}) as model:
            for path in ('/chat', '/transcribe'):
                response = await self.post_turn(path, question)
                self.assertEqual(response.status_code, 200)
                self.assertIn('https://example.org/charging', response.json()['reply'])
                self.assertIn('La recharge prend trente minutes.', response.json()['reply'])
                self.assertEqual(response.json()['ha_ack'], 'no_action')
        self.assertEqual(service.call_count, 2)
        service.assert_called_with(query=question)
        self.assertEqual(model.call_count, 2)
        for item in model.call_args_list:
            self.assertEqual(json.loads(item.args[0][1]["content"])["evidence"], result["sources"])
            self.assertIn("français", item.args[0][0]["content"])
        self.server.ask_home_assistant.assert_not_called()

    async def test_french_instant_answer_uses_localized_evidence_without_tools(self):
        answer = "Victor Hugo was a French novelist and poet."
        source = {"url": "https://en.wikipedia.org/wiki/Victor_Hugo", "excerpt": answer}
        for sources in [[], [source]]:
            result = {"status": "found", "answer": answer, "sources": sources}
            with patch.object(self.server, "_chat_llm", return_value={"content": "Victor Hugo était un écrivain français."}) as model:
                reply = self.server._search_tool_reply(result, "Qui est Victor Hugo ?")
                self.assertIn("écrivain français", reply)
                self.assertEqual("en.wikipedia.org" in reply, bool(sources))
                self.assertNotIn(answer, reply)
                self.assertIn(answer, model.call_args.args[0][1]["content"])
                self.assertFalse(model.call_args.kwargs)
            with patch.object(self.server, "_chat_llm", return_value={"content": ""}):
                self.assertEqual(self.server._search_tool_reply(result, "Qui est Victor Hugo ?"), self.server.LANG.tool_no_result)

    async def test_search_evidence_is_summarized_without_household_context_or_tool_access(self):
        source = {'title': 'Synthetic charge data', 'url': 'https://example.org/charging', 'excerpt': 'Example E charges from 10 to 80 percent in 30 minutes.'}
        result = {'status': 'found', 'answer': '', 'sources': [source], 'message': ''}
        self.server.SERVICES_DYNAMIQUES['web_search'] = Mock(return_value=result)
        call = {'function': {'name': 'web_search', 'arguments': {'query': 'Synthetic private query'}}}
        for language in ('en', 'fr'):
            from services.config_loader import LangConfig

            data = yaml.safe_load((Path(__file__).parents[1] / 'config/lang' / (language + '.yaml')).read_text())
            self.server.LANG = LangConfig(data)
            with patch.object(self.server, '_chat_llm', return_value={'content': 'Synthetic grounded response', 'tool_calls': [{'function': {'name': 'get_ha_state'}}]}) as model, contextlib.redirect_stdout(io.StringIO()) as captured:
                category, reply, _ = self.server._execute_tools({'tool_calls': [call]}, [{'role': 'system', 'content': 'Private household context'}, {'role': 'user', 'content': 'Synthetic question'}], -1001)
            self.assertEqual(category, 'SPEECH')
            self.assertIn('[example.org](https://example.org/charging)', reply)
            self.assertIn('Synthetic grounded response', reply)
            self.assertNotIn('Synthetic private query', captured.getvalue())
            self.assertNotIn('Private household context', json.dumps(model.call_args.args))
            self.assertEqual(model.call_args.kwargs, {})
            self.assertEqual(json.loads(model.call_args.args[0][1]['content'])['evidence'], [source])
            self.server.ask_home_assistant.assert_not_called()

    async def test_search_direct_answers_failures_and_empty_summary(self):
        with patch.object(self.server, '_chat_llm') as model:
            self.assertEqual(self.server._search_tool_reply({'status': 'error', 'message': 'Synthetic unavailable'}, 'Synthetic'), 'Synthetic unavailable')
            self.assertEqual(self.server._search_tool_reply({'status': 'error'}, 'Synthetic'), self.server.LANG.tool_no_result)
            self.assertEqual(self.server._search_tool_reply({'status': 'found', 'answer': '42', 'sources': []}, 'Synthetic'), '42')
            model.assert_not_called()
        with patch.object(self.server, '_chat_llm', return_value={'content': ''}):
            self.assertEqual(self.server._search_tool_reply({'status': 'found', 'answer': '', 'sources': []}, 'Synthetic'), self.server.LANG.tool_no_result)

    async def test_empty_search_summary_uses_a_bounded_attributed_excerpt(self):
        from services.config_loader import LangConfig

        self.server.LANG = LangConfig(yaml.safe_load((Path(__file__).parents[1] / "config/lang/en.yaml").read_text()))
        for excerpt in ('Example E charges in 30 minutes at 11 kW.', 'Example E charges in 30 minutes at 11 kW. ' * 20):
            sources = [{'title': 'Overview', 'url': 'https://example.org/overview', 'excerpt': 'Discover the example vehicle.'}, {'title': 'Charging', 'url': 'https://example.org/charging', 'excerpt': excerpt}]
            result = {'status': 'found', 'answer': '', 'sources': sources}
            with patch.object(self.server, '_chat_llm', return_value={'content': ''}):
                reply = self.server._search_tool_reply(result, 'Synthetic charging question')
            self.assertIn('30 minutes', reply)
            self.assertIn('https://example.org/charging', reply)
            self.assertNotIn('https://example.org/overview', reply)
            self.assertLess(len(reply), 450)
            self.assertEqual(len(result['sources']), 2)

    async def test_excerpt_prefers_a_domain_named_in_the_product_question(self):
        from services.config_loader import LangConfig

        self.server.LANG = LangConfig(yaml.safe_load((Path(__file__).parents[1] / "config/lang/en.yaml").read_text()))
        sources = [{'title': 'Other overview', 'url': 'https://unrelated.org/overview', 'excerpt': 'The listed values are 123456789 and 987654321.'}, {'title': 'Example charging', 'url': 'https://www.example.org/charging', 'excerpt': 'Example E charges in 30 minutes at 11 kW.'}]
        with patch.object(self.server, '_chat_llm', return_value={'content': ''}):
            reply = self.server._search_tool_reply({'status': 'found', 'answer': '', 'sources': sources}, 'What is the charging time for the Example E?')
        self.assertIn('https://www.example.org/charging', reply)
        self.assertNotIn('unrelated.org', reply)

    async def test_announcements_reject_empty_admin_configuration_and_invalid_input_before_work(self):
        self.server.API_TOKEN = ""
        response = await self.client.post("/alert", json={"text": "Synthetic"})
        self.assertEqual(response.status_code, 403)
        self.server.API_TOKEN = "synthetic-admin"
        for body in ([], {"text": False}, {"text": "Synthetic", "room": []},
                     {"text": "Synthetic", "satellite_ip": []}):
            response = await self.client.post("/alert", headers={"X-Token": "synthetic-admin"}, json=body)
            self.assertEqual(response.status_code, 400)
        self.server.tts_backend.synthesize.assert_not_called()
        self.server.requests.post.assert_not_called()

    async def test_announcement_synthesis_and_transport_leave_the_event_loop(self):
        self.server.API_TOKEN = "synthetic-admin"
        loop_thread = threading.get_ident()
        observed = []

        def synthesize(text):
            observed.append(("synthesis", threading.get_ident()))
            return b"synthetic audio"

        def post(*args, **kwargs):
            observed.append(("transport", threading.get_ident()))
            self.assertEqual(kwargs["data"], b"synthetic audio")
            return types.SimpleNamespace(status_code=200)

        self.server.tts_backend.synthesize.side_effect = synthesize
        self.server.requests.post.side_effect = post
        response = await self.client.post(
            "/alert", headers={"X-Token": "synthetic-admin"},
            json={"text": "Synthetic announcement", "satellite_ip": "127.0.0.1"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")
        self.assertEqual({name for name, _ in observed}, {"synthesis", "transport"})
        self.assertTrue(all(identifier != loop_thread for _, identifier in observed))

    async def test_home_assistant_commands_use_the_scoped_ca_without_redirects(self):
        self.server.ask_home_assistant = self.server.original_ask_home_assistant
        self.server.ROOM_LIGHT_GROUPS = {"diagnostic": ["light.synthetic"]}
        self.server.HA_ALIAS_MAP = {"lampe pilote": "light.pilot"}
        response = MagicMock(status_code=200)
        response.__enter__.return_value = response
        self.server.requests.post.return_value = response
        with tempfile.TemporaryDirectory() as directory:
            ca = Path(directory) / "public-ca.pem"
            ca.write_text("Synthetic public certificate fixture")
            config = dict(self.server.KIRA._d)
            config["ha"] = {**config.get("ha", {}), "ca_bundle": str(ca)}
            with patch.object(self.server.KIRA, "_d", config):
                for text in ("Allume diagnostic", "Allume la lampe pilote"):
                    self.server.requests.post.reset_mock()
                    result = await self.post_turn("/chat", text)
                    self.assertEqual(result.json()["ha_ack"], "ok")
                    kwargs = self.server.requests.post.call_args.kwargs
                    self.assertEqual(kwargs["verify"], str(ca))
                    self.assertIs(kwargs["allow_redirects"], False)

    async def test_plaintext_home_assistant_configuration_cannot_send_a_command(self):
        self.server.ask_home_assistant = self.server.original_ask_home_assistant
        self.server.HA_URL = "http://homeassistant.invalid/api"
        self.server.ROOM_LIGHT_GROUPS = {"diagnostic": ["light.synthetic"]}
        with self.assertLogs("isolated_voice_server", level="WARNING"):
            response = await self.post_turn("/chat", "Allume diagnostic")
        self.assertEqual(response.status_code, 500)
        self.server.requests.post.assert_not_called()

    async def test_tts_endpoint_does_not_log_memory_response_text(self):
        content = "Synthetic confidential memory response"
        self.server.tts_backend.synthesize.return_value = b"synthetic audio fixture"
        with self.assertLogs("isolated_voice_server", level="INFO") as captured:
            response = await self.client.post(
                "/tts", content=content.encode(), headers={"X-Token": "synthetic_one"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(content, " ".join(captured.output))
        self.server.tts_backend.synthesize.assert_called_once_with(content)

    async def test_explicit_memory_round_trip_languages_privacy_and_no_actions(self):
        from test_memory_persistence import load_memory

        from services.config_loader import LangConfig

        with tempfile.TemporaryDirectory() as directory:
            store = load_memory(Path(directory) / "memory.db")
            store.init()
            self.server.memory = store
            try:
                store.save_explicit_note(-1002, "Other identity private note")
                for language, phrases in (
                    ("fr", ["Retiens que allume salon quand je pars", "Qu'as-tu retenu ici ?",
                            "Corrige mon dernier souvenir : je préfère 19 degrés", "Oublie mon dernier souvenir"]),
                    ("en", ["Remember that turn on the salon when I leave", "What do you remember here?",
                            "Correct my last memory: I prefer 19 degrees", "Forget my last memory"]),
                ):
                    data = yaml.safe_load((Path(__file__).parents[1] / "config/lang" / (language + ".yaml")).read_text())
                    self.server.LANG = LangConfig(data)
                    messages = data["explicit_memory"]
                    for path in ("/chat", "/transcribe"):
                        with self.subTest(language=language, path=path), contextlib.redirect_stdout(io.StringIO()) as captured:
                            saved = await self.post_turn(path, phrases[0])
                            self.assertEqual(saved.json()["reply"], messages["saved"])
                            self.assertEqual(saved.json()["memory_result"], "saved")
                            notes = store.list_explicit_notes(-1001)
                            self.assertEqual(len(notes), 1)
                            recalled = await self.post_turn(path, phrases[1])
                            self.assertIn(notes[0], recalled.json()["reply"])
                            self.assertNotIn("Other identity private note", recalled.json()["reply"])
                            corrected = await self.post_turn(path, phrases[2])
                            self.assertEqual(corrected.json()["reply"], messages["replaced"])
                            revised = store.list_explicit_notes(-1001)[0]
                            self.assertNotEqual(revised, notes[0])
                            forgotten = await self.post_turn(path, phrases[3])
                            self.assertEqual(forgotten.json()["reply"], messages["forgotten"])
                            self.assertEqual(forgotten.json()["ha_ack"], "no_action")
                            self.assertEqual(store.list_explicit_notes(-1001), [])
                            self.assertNotIn(notes[0], captured.getvalue())
                            self.assertNotIn(revised, captured.getvalue())
                self.assertEqual(store.get_history(-1001), [])
                self.assertEqual(store.get_stats(), [])
                self.assertEqual(store.list_explicit_notes(-1002), ["Other identity private note"])
            finally:
                store.close()
        self.server.llm.chat.assert_not_called()
        self.server.ask_home_assistant.assert_not_called()
        self.server.requests.post.assert_not_called()

    async def test_memory_errors_and_invalid_content_never_fall_back_to_inference(self):
        from services.explicit_memory import ExplicitMemoryCapacityError

        for path in ("/chat", "/transcribe"):
            for error, key in ((sqlite3.OperationalError("Synthetic private detail"), "failed"),
                               (ExplicitMemoryCapacityError("Full"), "full")):
                self.server.memory.save_explicit_note.side_effect = error
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    response = await self.post_turn(path, "Retiens que synthetic private content")
                self.assertEqual(response.json()["reply"], self.server.LANG._d["explicit_memory"][key])
                self.assertEqual(response.json()["memory_result"], key)
                self.assertNotIn("Synthetic private detail", response.text)
            self.server.memory.save_explicit_note.reset_mock(side_effect=True)
            response = await self.post_turn(path, "Retiens que")
            self.assertEqual(response.json()["reply"], self.server.LANG._d["explicit_memory"]["invalid"])
            self.server.memory.save_explicit_note.assert_not_called()
            self.server.memory.list_explicit_notes.return_value = []
            response = await self.post_turn(path, "Qu'as-tu retenu ici ?")
            self.assertEqual(response.json()["reply"], self.server.LANG._d["explicit_memory"]["empty"])
        self.server.llm.chat.assert_not_called()
        self.server.ask_home_assistant.assert_not_called()

    async def test_model_answers_never_become_facts_and_receive_scoped_context(self):
        self.server.llm.chat.return_value = {"content": "Synthetic model answer", "raw": {}}
        self.server.memory.maybe_extract_fact.return_value = True
        await self.post_turn("/chat", "Je préfère 19 degrés, pourquoi ?")
        self.server.memory.save_fact.assert_not_called()
        self.server.memory.build_memory_context.assert_called_with(-1001)

    async def test_memory_administration_stays_protected(self):
        self.server.memory.list_facts_with_ids.return_value = []
        for path in ("/memory/facts", "/memory/facts/1"):
            self.server.memory.list_facts_with_ids.reset_mock()
            self.server.memory.delete_fact.reset_mock()
            method = self.client.get if path.endswith("facts") else self.client.delete
            response = await method(path)
            self.assertEqual(response.status_code, 403)
            self.server.memory.list_facts_with_ids.assert_not_called()
            self.server.memory.delete_fact.assert_not_called()
            response = await method(path, headers={"X-Token": "synthetic_admin"})
            self.assertEqual(response.status_code, 200)

    async def test_explicit_salon_targets_override_stale_aliases_from_entry_satellite(self):
        self.server.ask_home_assistant = self.server.original_ask_home_assistant
        self.server.SATELLITES_TABLE["synthetic_one"]["room"] = "entrée"
        self.server.ROOM_LIGHT_GROUPS = {
            "salon": ["switch.main", "light.tree"],
            "lampe salon": ["switch.main", "light.tree"],
            "lampe italienne": ["light.italian"],
            "lampe escalier": ["switch.stairs"],
            "lampe globe": ["light.globe"],
        }
        self.server.HA_ALIAS_MAP = {"lampe salon": "light.globe", "salon": "light.globe"}
        response = MagicMock(status_code=200)
        response.__enter__.return_value = response
        self.server.requests.post.return_value = response
        for path in ("/transcribe", "/chat"):
            for verb, service in (("Allume", "turn_on"), ("Éteins", "turn_off")):
                for target, entities in self.server.ROOM_LIGHT_GROUPS.items():
                    with self.subTest(path=path, verb=verb, target=target):
                        self.server.requests.post.reset_mock()
                        result = await self.post_turn(path, verb + " " + target)
                        self.assertEqual(result.status_code, 200)
                        self.assertEqual(result.json()["ha_ack"], "ok")
                        self.assertEqual(result.json()["room"], "entrée")
                        calls = self.server.requests.post.call_args_list
                        self.assertEqual([c.kwargs["json"]["entity_id"] for c in calls], entities)
                        self.assertEqual([c.args[0].rsplit("/", 2)[-2:] for c in calls],
                                         [[e.split(".")[0], service] for e in entities])
                        self.assertEqual(result.json()["reply"], self.server.HOME_COMMAND_ROUTING.action_completed_reply)
        self.server.llm.chat.assert_not_called()

    async def post_turn(self, path: str, text: str) -> httpx.Response:
        self.server.stt.transcribe.return_value = text
        arguments = (
            {"content": b"synthetic audio"}
            if path == "/transcribe" else {"json": {"text": text}}
        )
        return await self.client.post(
            path, headers={"X-Token": "synthetic_one"}, **arguments,
        )

    async def test_state_questions_read_each_turn_before_inference_or_reuse(self):
        self.server.HA_ENTITY_ID_MAP = {"lampe salon": {"switch.main"}}
        self.server.HA_ALIAS_MAP = {"lampe salon": "light.stale", "lampe": "switch.other"}
        self.server.ROOM_LIGHT_GROUPS = {"lampe salon": ["switch.main", "light.tree"]}
        self.server.KIRA._d.setdefault("conversation", {})["response_reuse_enabled"] = True
        reader = Mock(side_effect=["First reading", "Second reading", OSError(), "Final reading"])
        with patch.dict(sys.modules, {"services.get_ha_state": types.SimpleNamespace(run=reader)}):
            for path, question, expected in (
                ("/chat", "Quel est l'etat de la Lampe Salon ?", "First reading"),
                ("/chat", "Quel est l'etat de la Lampe Salon ?", "Second reading"),
                ("/transcribe", "La lumière du salon est-elle allumée ?", self.server.LANG._d["ha_state_unverified"]),
            ):
                result = (await self.post_turn(path, question)).json()
                self.assertEqual(result["reply"], expected)
                self.assertEqual(result["ha_ack"], "no_action")
            response = await self.post_turn("/chat/stream", "QUEL EST L’ÉTAT DE LA LAMPE SALON ?")
            events = [json.loads(line) for line in response.text.splitlines()]
            self.assertIn({"type": "status", "phase": "tool"}, events)
            self.assertEqual(events[-1]["result"]["reply"], "Final reading")
            result = (await self.post_turn("/chat", "Quel est l'état de la lampe inconnue ?")).json()
            self.assertTrue(result["expect_reply"])
            self.assertEqual(result["reply"], self.server.LANG._d["device_state"]["clarify"])
        self.assertEqual([c.args for c in reader.call_args_list], [("switch.main",)] * 4)
        self.server.memory.get_reusable_answer.assert_not_called()
        self.server.llm.chat.assert_not_called()
        self.server.llm.chat_stream.assert_not_called()
        self.server.ask_home_assistant.assert_not_called()

    async def test_light_overview_in_chat_and_voice_reads_fresh_states_without_action(self):
        import base64

        s = self.server
        s.SATELLITES_TABLE["synthetic_one"]["is_chat"] = True
        question = "Quelles lumières sont allumées ?"
        s.stt.transcribe.return_value = question
        light = {"entity_id": "light.test", "attributes": {"friendly_name": "Bureau"}}
        read = Mock(side_effect=[[light | {"state": "on"}], [light | {"state": "off"}], None])
        loader = types.SimpleNamespace(read_inventory=read, EXCLUDED_PREFIXES=[])
        payload = {"conversation": "legacy", "history": []}
        headers = {"X-Token": "synthetic_one"}
        with patch.dict(sys.modules, {"services.ha_entities_loader": loader}):
            stream = await self.client.post("/chat/thread/stream", headers=headers, json=payload | {"text": question})
            events = [json.loads(line) for line in stream.text.splitlines()]
            self.assertIn({"type": "status", "phase": "tool"}, events)
            result = events[-1]["result"]
            self.assertEqual(result["reply"], "Une lumière est allumée : Bureau.")
            self.assertFalse(result["expect_reply"])
            self.assertEqual(result["ha_ack"], "no_action")
            audio = base64.b64encode(b"RIFF0000WAVE" + bytes(6500)).decode()
            voice = await self.client.post("/chat/thread/voice", headers=headers, json=payload | {"audio": audio})
            self.assertIn("Aucune lumière n’est allumée.", voice.text)
            failed = await self.post_turn("/chat", question)
            self.assertEqual(failed.json()["reply"], s.LANG._d["lights_on_overview"]["unavailable"])
        self.assertEqual(read.call_count, 3)
        s.requests.post.assert_not_called()
        s.ask_home_assistant.assert_not_called()
        s.llm.chat.assert_not_called()
        s.llm.chat_stream.assert_not_called()

    async def test_light_followup_from_stream_to_voice_is_limited_to_the_same_thread_and_list(self):
        import base64

        s = self.server
        s.SATELLITES_TABLE["synthetic_one"]["is_chat"] = True
        headers = {"X-Token": "synthetic_one"}
        question = "Quelles lumières sont allumées ?"
        s.stt.transcribe.return_value = "Kira, éteins-les."
        audio = base64.b64encode(b"RIFF0000WAVE" + bytes(6500)).decode()
        original = [
            {"entity_id": "light.one", "state": "on"},
            {"entity_id": "switch.lamp", "state": "on"},
            {"entity_id": "light.screen", "state": "on"},
            {"entity_id": "light.pending", "state": "unavailable"},
        ]
        latest = original + [{"entity_id": "light.later", "state": "on"}]
        read = Mock(side_effect=[original, latest])
        loader = types.SimpleNamespace(read_inventory=read, EXCLUDED_PREFIXES=[])
        s.requests.post.return_value.__enter__ = Mock(return_value=Mock(status_code=200))
        s.requests.post.return_value.__exit__ = Mock(return_value=False)
        with patch.dict(sys.modules, {"services.ha_entities_loader": loader}):
            response = await self.client.post("/chat/thread/stream", headers=headers, json={
                "text": question, "conversation": "legacy", "history": [],
            })
            reply = json.loads(response.text.splitlines()[-1])["result"]["reply"]
            self.assertEqual(reply, "Parmi les éclairages vérifiés, 2 lumières sont allumées : lamp, one.")
            payload = {"history": [{"text": question, "reply": reply}], "audio": audio}
            for thread, ack in (("b220ae51-7e58-4d86-9114-922a85bd0176", "no_action"),
                                ("legacy", "ok"), ("legacy", "no_action")):
                voice = await self.client.post("/chat/thread/voice", headers=headers,
                                               json=payload | {"conversation": thread})
                self.assertEqual(voice.json()["ha_ack"], ack)
        self.assertEqual(read.call_count, 2)
        self.assertEqual([c.kwargs["json"]["entity_id"] for c in s.requests.post.call_args_list],
                         ["switch.lamp", "light.one"])
        self.assertTrue(all(c.args[0].endswith("/turn_off") for c in s.requests.post.call_args_list))
        self.assertEqual(s.requests.get.call_count, 2)
        s.ask_home_assistant.assert_not_called()
        s.llm.chat.assert_not_called()
        s.llm.chat_stream.assert_not_called()

    async def test_light_restore_after_voice_shutoff_never_expands_to_other_lights(self):
        import base64

        s = self.server
        s.SATELLITES_TABLE["synthetic_one"]["is_chat"] = True
        headers = {"X-Token": "synthetic_one"}
        history = []

        async def send(text, thread="legacy", voice=False):
            body = {"conversation": thread, "history": history}
            if voice:
                s.stt.transcribe.return_value = text
                body["audio"] = base64.b64encode(b"RIFF0000WAVE" + bytes(6500)).decode()
                response = await self.client.post("/chat/thread/voice", headers=headers, json=body)
                return response.json()
            body["text"] = text
            response = await self.client.post("/chat/thread/stream", headers=headers, json=body)
            return json.loads(response.text.splitlines()[-1])["result"]

        active = [{"entity_id": eid, "state": "on"} for eid in ("light.first", "switch.lamp", "light.last")]
        unrelated = [{"entity_id": "light.unrelated", "state": "off"}]
        after = [active[0], active[1] | {"state": "off"}, active[2] | {"state": "off"}]
        read = Mock(side_effect=[active + unrelated, active + unrelated, after + unrelated])
        loader = types.SimpleNamespace(read_inventory=read, EXCLUDED_PREFIXES=[])
        accepted = MagicMock(status_code=200)
        accepted.__enter__.return_value = accepted
        s.requests.post.return_value = accepted
        with patch.dict(sys.modules, {"services.ha_entities_loader": loader}):
            for text, voice in (("Quelles lumières sont allumées ?", False), ("Éteins-les", True)):
                result = await send(text, voice=voice)
                history.append({"text": text, "reply": result["reply"]})
            self.assertEqual(result["ha_ack"], "ok")
            self.assertEqual(s.requests.post.call_count, 3)
            s.requests.post.reset_mock()
            other = await send("Rallume-les", "b220ae51-7e58-4d86-9114-922a85bd0176")
            self.assertEqual(other["ha_ack"], "no_action")
            s.requests.post.assert_not_called()
            restored = await send("Rallume-les")
            self.assertEqual(restored["ha_ack"], "ok")
            self.assertEqual(restored["reply"], "J’ai rallumé lamp, last.")
            replay = await send("Rallume-les", voice=True)
            self.assertEqual(replay["ha_ack"], "no_action")
        self.assertEqual([c.kwargs["json"]["entity_id"] for c in s.requests.post.call_args_list],
                         ["switch.lamp", "light.last"])
        self.assertTrue(all(c.args[0].endswith("/turn_on") for c in s.requests.post.call_args_list))
        self.assertEqual(read.call_count, 3)
        s.ask_home_assistant.assert_not_called()
        s.llm.chat.assert_not_called()
        s.llm.chat_stream.assert_not_called()

    async def test_light_restore_uses_only_acknowledged_and_observed_shutoffs(self):
        s = self.server
        active = [{"entity_id": "light." + name, "state": "on"} for name in ("first", "second", "third")]
        off = [item | {"state": "off"} for item in active]
        loader = types.SimpleNamespace(read_inventory=Mock(side_effect=[active, active, off]), EXCLUDED_PREFIXES=[])
        ok, denied = MagicMock(status_code=200), MagicMock(status_code=503)
        ok.__enter__.return_value = ok
        denied.__enter__.return_value = denied
        s.requests.post.side_effect = [ok, denied, ok, ok]
        def observe_once(entities, expected, read):
            return all(read(eid, 1) == expected for eid in entities)
        with (
            patch.dict(sys.modules, {"services.ha_entities_loader": loader}),
            patch.object(s, "_ha_observed_state", side_effect=["off", None, "on"]),
            patch.object(s, "confirm_states", side_effect=observe_once),
        ):
            await self.post_turn("/chat", "Quelles lumières sont allumées ?")
            result = (await self.post_turn("/chat", "Éteins-les")).json()
            self.assertEqual(result["ha_ack"], "error")
            self.assertEqual(result["reply"], "J’ai confirmé l’extinction de first uniquement.")
            restored = (await self.post_turn("/transcribe", "Kira, rallume-la")).json()
            self.assertEqual(restored["ha_ack"], "ok")
            self.assertEqual(restored["reply"], "J’ai rallumé first.")
        self.assertEqual(s.requests.post.call_count, 4)
        self.assertEqual(s.requests.post.call_args.kwargs["json"], {"entity_id": "light.first"})

    async def test_light_restore_rejects_stale_or_unavailable_targets_and_reports_failure(self):
        s = self.server
        policy = s.LANG._d["lights_on_overview"]
        light = {"entity_id": "light.desk", "state": "off"}
        loader = types.SimpleNamespace(read_inventory=Mock(), EXCLUDED_PREFIXES=[])
        targets = (("light.desk", "desk"),)
        with patch.dict(sys.modules, {"services.ha_entities_loader": loader}):
            for items, message in (
                (None, "restore_changed"),
                ([light | {"state": "unavailable"}], "restore_changed"),
                ([light | {"attributes": {"friendly_name": "New"}}], "restore_changed"),
                ([light | {"state": "on"}], "already_on"),
            ):
                loader.read_inventory.return_value = items
                s.LIGHT_REFERENCES.remember(-1001, "off", "done", targets, service="turn_on")
                result = (await self.post_turn("/chat", "Rallume-les")).json()
                self.assertEqual(result["ha_ack"], "no_action")
                self.assertEqual(result["reply"], policy[message])
            s.LIGHT_REFERENCES.remember(-1001, "off", "done", targets * 2, service="turn_on")
            singular = (await self.post_turn("/chat", "Rallume-la")).json()
            self.assertEqual(singular["ha_ack"], "no_action")
            s.requests.post.assert_not_called()
            loader.read_inventory.return_value = [light]
            s.LIGHT_REFERENCES.remember(-1001, "off", "done", targets, service="turn_on")
            s.requests.post.side_effect = RuntimeError()
            failed = (await self.post_turn("/chat", "Rallume-les")).json()
            self.assertEqual(failed["ha_ack"], "error")
            self.assertEqual(failed["reply"], policy["restore_failed"])
        s.ask_home_assistant.assert_not_called()

    async def test_light_followup_rechecks_targets_and_reports_failures(self):
        s = self.server
        question = "Quelles lampes sont allumées ?"
        light = {"entity_id": "light.one", "state": "on"}
        loader = types.SimpleNamespace(read_inventory=Mock(), EXCLUDED_PREFIXES=[])
        with patch.dict(sys.modules, {"services.ha_entities_loader": loader}):
            for inventory in (None, [light | {"state": "off"}],
                              [light | {"attributes": {"friendly_name": "Changed"}}]):
                loader.read_inventory.side_effect = [[light], inventory]
                await self.post_turn("/chat", question)
                result = await self.post_turn("/chat", "Éteins-les")
                self.assertEqual(result.json()["ha_ack"], "no_action")
            loader.read_inventory.side_effect = [[light], [light], [light]]
            await self.post_turn("/chat", question)
            await self.post_turn("/chat", "Bonjour")
            result = await self.post_turn("/chat", "Éteins-les")
            self.assertEqual(result.json()["ha_ack"], "no_action")
            s.requests.post.assert_not_called()
            s.requests.post.side_effect = RuntimeError()
            await self.post_turn("/chat", question)
            result = await self.post_turn("/chat", "Éteins-la")
            self.assertEqual(result.json()["ha_ack"], "error")
            self.assertEqual(result.json()["reply"], s.LANG._d["lights_on_overview"]["failed"])
        s.ask_home_assistant.assert_not_called()

    async def test_group_state_preserves_distinct_answers(self):
        self.server.ROOM_LIGHT_GROUPS = {"lampes salon": ["switch.main", "light.tree"]}
        reader = Mock(side_effect=["Main is on.", "Tree is off."])
        with patch.dict(sys.modules, {"services.get_ha_state": types.SimpleNamespace(run=reader)}):
            response = await self.post_turn("/transcribe", "Les lampes du salon sont-elles allumées ?")
        self.assertEqual(response.json()["reply"], "Main is on. Tree is off.")
        self.assertEqual([c.args for c in reader.call_args_list], [("switch.main",), ("light.tree",)])
        self.server.ask_home_assistant.assert_not_called()

    async def test_ten_pilot_uses_in_both_languages_and_transports(self):
        from services.config_loader import LangConfig
        from services.home_command_routing import HomeCommandRouting

        root = Path(__file__).parents[1]
        cases = json.loads((root / "tests/testdata/room-pilot.json").read_text())
        self.server.ask_home_assistant = self.server.original_ask_home_assistant
        self.server.ROOM_LIGHT_GROUPS = {"diagnostic": ["light.one", "light.two"]}
        read_state = Mock(return_value="Synthetic current state")
        response = MagicMock(status_code=200)
        response.__enter__.return_value = response
        self.server.requests.post.return_value = response
        for language, lamp, temperature in (
            ("fr", "lampe diagnostic", "température diagnostic"),
            ("en", "diagnostic lamp", "diagnostic temperature"),
        ):
            resources = yaml.safe_load((root / "config/lang" / (language + ".yaml")).read_text())
            self.server.LANG = LangConfig(resources)
            self.server.HOME_COMMAND_ROUTING = HomeCommandRouting.from_resources(resources)
            self.server.HA_ALIAS_MAP = {lamp: "light.one", temperature: "sensor.temperature"}
            for path in ("/chat", "/transcribe"):
                for case in cases:
                    with self.subTest(language=language, path=path, case=case["id"]):
                        self.server.requests.post.reset_mock()
                        self.server.llm.chat.reset_mock()
                        self.server.llm.chat.return_value = {"content": "Synthetic advice", "raw": {}}
                        read_state.reset_mock()
                        text = case[language]
                        with patch.dict(sys.modules, {"services.get_ha_state": types.SimpleNamespace(run=read_state)}):
                            result = await self.post_turn(path, text)
                        self.assertEqual(result.status_code, 200)
                        body = result.json()
                        route = case["route"]
                        self.assertEqual(body["ha_ack"], "ok" if route in ("named", "group") else "no_action")
                        self.assertEqual(body["category"], "HA" if route in ("named", "group") else "SPEECH")
                        self.assertEqual(body["room"], "diagnostic")
                        self.assertEqual(self.server.requests.post.call_count, {"named": 1, "group": 2}.get(route, 0))
                        for call in self.server.requests.post.call_args_list:
                            self.assertTrue(call.args[0].endswith("/services/light/" + case["service"]))
                        if route in ("sensor", "state"):
                            read_state.assert_called_once_with("sensor.temperature" if route == "sensor" else "light.one")
                        else:
                            read_state.assert_not_called()
                        self.assertEqual(self.server.llm.chat.call_count, int(route == "reasoning"))
                        if route == "clarification":
                            self.assertEqual(body["reply"], self.server.HOME_COMMAND_ROUTING.missing_action_reply)
                        self.assertTrue(body["reply"])

    async def test_invalid_room_groups_make_no_request(self):
        for entity_ids in ([], None, "light.one", ["lock.front"], ["light.bad/route"], [None]):
            self.server.ROOM_LIGHT_GROUPS = {"diagnostic": entity_ids}
            result = self.server._control_room_lights("Allume diagnostic")
            self.assertFalse(result["success"])
        self.server.requests.post.assert_not_called()

    async def test_duplicate_room_entities_are_commanded_once(self):
        self.server.ROOM_LIGHT_GROUPS = {"diagnostic": ["light.one", "light.one"]}
        response = MagicMock(status_code=200)
        response.__enter__.return_value = response
        self.server.requests.post.return_value = response
        self.assertTrue(self.server._control_room_lights("Allume diagnostic")["success"])
        self.server.requests.post.assert_called_once()

    async def test_configured_admin_can_still_use_chat(self):
        self.server.llm.chat.return_value = {"content": "Synthetic answer", "raw": {}}
        with self.assertNoLogs("isolated_voice_server", level="WARNING"):
            response = await self.client.post(
                "/chat", json={"text": "Synthetic question"},
                headers={"X-Token": "synthetic_admin"},
            )
        self.assertEqual(response.status_code, 200)

    async def test_empty_admin_credential_never_authorizes_chat(self):
        self.server.API_TOKEN = ""
        for headers in ({}, {"X-Token": ""}):
            with self.assertLogs("isolated_voice_server", level="WARNING"):
                response = await self.client.post(
                    "/chat", json={"text": "Synthetic question"}, headers=headers,
                )
            self.assertEqual(response.status_code, 403)
        self.server.llm.chat.assert_not_called()
        self.server.memory.track_query.assert_not_called()

    async def test_named_light_in_a_room_never_controls_the_room_group(self):
        self.server.ask_home_assistant = self.server.original_ask_home_assistant
        self.server.ROOM_LIGHT_GROUPS = {"diagnostic": ["light.one", "light.two"]}
        self.server.HA_ALIAS_MAP = {"lampe diagnostic": "light.one"}
        response = MagicMock(status_code=200)
        response.__enter__.return_value = response
        self.server.requests.post.return_value = response
        for path in ("/transcribe", "/chat"):
            self.server.requests.post.reset_mock()
            text = "Allume la lampe diagnostic"
            result = await self.post_turn(path, text)
            self.assertEqual(result.json()["ha_ack"], "ok")
            self.server.requests.post.assert_called_once()
            self.assertEqual(self.server.requests.post.call_args.kwargs["json"], {"entity_id": "light.one"})
        self.server.llm.chat.assert_not_called()

    async def test_room_group_reports_partial_and_total_failure_without_replay(self):
        self.server.ask_home_assistant = self.server.original_ask_home_assistant
        self.server.ROOM_LIGHT_GROUPS = {"diagnostic": ["light.one", "switch.two"]}
        self.server.requests.RequestException = RuntimeError
        for path in ("/transcribe", "/chat"):
            for statuses in ((200, 201), (200, 503), (503, 503), (RuntimeError("Synthetic timeout"), 200)):
                with self.subTest(path=path, statuses=statuses):
                    responses = []
                    for status in statuses:
                        response = MagicMock(status_code=status)
                        response.__enter__.return_value = response
                        responses.append(status if isinstance(status, Exception) else response)
                    self.server.requests.post.reset_mock(side_effect=True)
                    self.server.requests.post.side_effect = responses
                    text = "Éteins diagnostic"
                    result = await self.post_turn(path, text)
                    success = statuses == (200, 201)
                    self.assertEqual(result.json()["ha_ack"], "ok" if success else "error")
                    self.assertEqual(self.server.requests.post.call_count, 2)
                    if not success:
                        self.assertEqual(result.json()["reply"], self.server.HOME_COMMAND_ROUTING.action_failed_reply)
        self.server.llm.chat.assert_not_called()

    async def test_named_ambiguity_never_expands_to_the_room(self):
        self.server.HA_ENTITIES = []
        response = MagicMock(status_code=200)
        response.json.return_value = {"response": {
            "response_type": "error", "speech": {"plain": {"speech": "ambiguous"}},
        }}
        self.server.requests.post.return_value = response
        with contextlib.redirect_stdout(io.StringIO()):
            result = await asyncio.to_thread(self.server.original_ask_home_assistant,
                                             "Allume la lampe absente", "diagnostic")
        self.assertFalse(result["success"])
        self.server.requests.post.assert_called_once()

    async def test_named_light_service_has_no_model_or_conversation_fallback(self):
        self.server.ask_home_assistant = self.server.original_ask_home_assistant
        self.server.HA_ALIAS_MAP = {"lampe pilote": "light.pilot"}
        self.server.stt.transcribe.return_value = "Allume la lampe pilote"
        self.server.requests.RequestException = RuntimeError
        for outcome, acknowledged in [(200, True), (503, False), (RuntimeError("synthetic timeout"), False)]:
            response = MagicMock(status_code=outcome)
            response.__enter__.return_value = response
            self.server.requests.post.reset_mock()
            self.server.requests.post.side_effect = outcome if isinstance(outcome, Exception) else None
            self.server.requests.post.return_value = response
            with contextlib.redirect_stderr(io.StringIO()):
                result = await self.client.post(
                    "/transcribe", content=b"synthetic lamp command",
                    headers={"X-Token": "synthetic_one", "X-Kira-Progress": "audio-v1"},
                )
            self.assertEqual(result.json()["ha_ack"], "ok" if acknowledged else "error")
            self.assertNotIn("X-Kira-Progress", result.headers)
            self.server.requests.post.assert_called_once()
            call = self.server.requests.post.call_args
            self.assertTrue(call.args[0].endswith("/services/light/turn_on"))
            self.assertEqual(call.kwargs["json"], {"entity_id": "light.pilot"})
        self.server.llm.chat.assert_not_called()

    async def asyncSetUp(self):
        self.server = await asyncio.to_thread(load_server)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.server.app),
            base_url="https://test.invalid",
        )
        self.release = threading.Event()

    async def asyncTearDown(self):
        self.release.set()
        await self.client.aclose()
        await self.server.REQUEST_SCHEDULER.aclose()
        for worker in (
            self.server.SPEECH_WORKER,
            self.server.TTS_WORKER,
            self.server.LOCAL_LLM_WORKER,
        ):
            worker.close()

    async def test_unauthenticated_progress_request_starts_no_work(self):
        with self.assertLogs("isolated_voice_server", level="WARNING"):
            response = await self.client.post(
                "/transcribe",
                content=b"synthetic",
                headers={"X-Kira-Progress": "audio-v1"},
            )
        self.assertEqual(response.status_code, 403)
        self.server.stt.transcribe.assert_not_called()
        self.server.llm.chat.assert_not_called()
        self.assertNotIn("X-Kira-Progress", response.headers)

    async def test_authentication_logs_contain_no_token_or_header_values(self):
        supplied = "synthetic_invalid_secret"
        with self.assertLogs("isolated_voice_server", level="WARNING") as captured:
            response = await self.client.post(
                "/transcribe",
                content=b"synthetic",
                headers={
                    "X-Token": supplied,
                    "Authorization": "Synthetic private header",
                },
            )
        self.assertEqual(response.status_code, 403)
        messages = " ".join(captured.output)
        self.assertNotIn(supplied, messages)
        self.assertNotIn("syntheti", messages)
        self.assertNotIn("private header", messages)

    async def test_legacy_fallback_requires_a_configured_nonempty_credential(self):
        self.server.SATELLITES_TABLE = {}
        request = types.SimpleNamespace(headers={})
        for credential in [None, ""]:
            self.server.API_TOKEN = credential
            with self.assertLogs("isolated_voice_server", level="WARNING"):
                self.assertIsNone(self.server.authenticate_satellite(request))
        self.server.API_TOKEN = "synthetic_admin"
        request.headers["X-Token"] = "synthetic_admin"
        self.assertEqual(self.server.authenticate_satellite(request)["id"], 0)

    async def test_explicit_home_command_bypasses_reasoning_and_announcement(self):
        self.server.stt.transcribe.return_value = "Allume la lampe pilote."
        response = await self.client.post(
            "/transcribe",
            content=b"synthetic",
            headers={"X-Token": "synthetic_one", "X-Kira-Progress": "audio-v1"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["ha_ack"], "ok")
        self.server.ask_home_assistant.assert_called_once()
        self.server.llm.chat.assert_not_called()
        self.assertNotIn("X-Kira-Progress", response.headers)

    async def test_nonverbal_audio_never_reaches_tools_or_reasoning(self):
        self.server.stt.transcribe.return_value = None
        response = await self.client.post(
            "/transcribe",
            content=b"synthetic nonverbal audio",
            headers={"X-Token": "synthetic_one", "X-Kira-Progress": "audio-v1"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ignored", "reason": "noise"})
        self.server.llm.chat.assert_not_called()
        self.server.ask_home_assistant.assert_not_called()
        self.assertNotIn("X-Kira-Progress", response.headers)

    async def test_clock_question_never_uses_weather_or_reasoning(self):
        self.server.stt.transcribe.return_value = "Quelle heure est-il ?"
        response = await self.client.post(
            "/transcribe",
            content=b"synthetic clock request",
            headers={"X-Token": "synthetic_one", "X-Kira-Progress": "audio-v1"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["heard"], "Quelle heure est-il ?")
        self.assertEqual(response.json()["category"], "SPEECH")
        self.server.llm.chat.assert_not_called()
        self.server.ask_home_assistant.assert_not_called()
        self.assertNotIn("X-Kira-Progress", response.headers)

    async def test_wake_only_audio_never_reaches_memory_tools_or_reasoning(self):
        for text in ("Hey Kira", "Kira", "Hey Kira, Hey Kira"):
            self.server.stt.transcribe.return_value = text
            response = await self.client.post(
                "/transcribe", content=b"synthetic wake audio",
                headers={"X-Token": "synthetic_one", "X-Kira-Progress": "audio-v1"},
            )
            self.assertEqual(response.json(), {"status": "ignored", "reason": "noise"})
            self.assertNotIn("X-Kira-Progress", response.headers)
        self.server.memory.track_query.assert_not_called()
        self.server.llm.chat.assert_not_called()
        self.server.ask_home_assistant.assert_not_called()

    async def test_device_only_voice_request_gets_fast_clarification(self):
        self.server.HA_ALIAS_MAP = {"lampe diagnostique": "light.synthetic"}
        for text in ["lampe diagnostique", "Lune, lampe diagnostique", "L'impe, lampe diagnostique"]:
            with self.subTest(text=text):
                self.server.stt.transcribe.return_value = text
                response = await self.client.post(
                    "/transcribe", content=b"synthetic device fragment",
                    headers={"X-Token": "synthetic_one", "X-Kira-Progress": "audio-v1"},
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["reply"], self.server.HOME_COMMAND_ROUTING.missing_action_reply)
                self.assertFalse(response.json()["expect_reply"])
                self.assertNotIn("X-Kira-Progress", response.headers)
        self.server.llm.chat.assert_not_called()
        self.server.ask_home_assistant.assert_not_called()

    async def test_named_lamp_is_never_replaced_by_the_satellites_room(self):
        self.server.HA_ENTITIES = ["Pilot lamp", "Globe lamp"]
        self.server.HA_ROOM_ENTITY_MAP = {"diagnostic": [
            {"entity_id": "light.pilot", "name": "Pilot lamp", "domain": "light"},
        ]}
        self.server.HA_ROOMS = ["diagnostic"]
        for text in ("Allume lampe globe", "Allume la lampe inconnue", "Kira, éteins la lampe globe"):
            self.assertEqual(self.server.normalize_for_ha(text, "diagnostic"), text)

    async def test_device_only_chat_request_gets_the_same_clarification(self):
        self.server.HA_ALIAS_MAP = {"lampe diagnostique": "light.synthetic"}
        response = await self.client.post(
            "/chat", json={"text": "lampe diagnostique", "room": "diagnostic"},
            headers={"X-Token": "synthetic_one"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["reply"], self.server.HOME_COMMAND_ROUTING.missing_action_reply)
        self.server.llm.chat.assert_not_called()
        self.server.ask_home_assistant.assert_not_called()

    async def test_advice_with_action_words_never_executes_home_assistant(self):
        self.server.stt.transcribe.return_value = (
            "À ton avis, j'allume la lampe ou non ?"
        )
        self.server.llm.chat.return_value = {
            "content": "Synthetic reasoned recommendation",
            "raw": {},
        }
        response = await self.client.post(
            "/transcribe",
            content=b"synthetic",
            headers={"X-Token": "synthetic_one", "X-Kira-Progress": "audio-v1"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["reply"], "Synthetic reasoned recommendation")
        self.server.llm.chat.assert_called_once()
        self.server.ask_home_assistant.assert_not_called()

    async def test_french_room_commands_keep_the_requested_light_service(self):
        self.server.ask_home_assistant = self.server.original_ask_home_assistant
        self.server.ROOM_LIGHT_GROUPS = {"diagnostic": ["light.synthetic"]}
        response = MagicMock(status_code=200)
        response.__enter__.return_value = response
        self.server.requests.post.return_value = response
        for text, service in [
            ("Allume diagnostic.", "turn_on"),
            ("Éteins diagnostic.", "turn_off"),
        ]:
            self.server.stt.transcribe.return_value = text
            response = await self.client.post(
                "/transcribe",
                content=b"synthetic",
                headers={"X-Token": "synthetic_one"},
            )
            self.assertEqual(response.json()["ha_ack"], "ok")
            url = self.server.requests.post.call_args.args[0]
            self.assertEqual(
                url, "https://homeassistant.invalid/api/services/light/" + service
            )
        self.server.llm.chat.assert_not_called()

    async def test_a_slow_question_does_not_block_another_satellites_command(self):
        entered = threading.Event()

        def slow(*_args, **_kwargs):
            entered.set()
            if not self.release.wait(3):
                raise RuntimeError("Synthetic model was not released")
            return {"content": "Synthetic analysis", "raw": {}}

        self.server.llm.chat.side_effect = slow
        self.server.stt.transcribe.side_effect = lambda data, **_kwargs: (
            "À ton avis, j'allume la lampe ou non ?"
            if data == b"analysis"
            else "Allume la lampe pilote."
        )
        analysis = asyncio.create_task(
            self.client.post(
                "/transcribe",
                content=b"analysis",
                headers={"X-Token": "synthetic_one", "X-Kira-Progress": "audio-v1"},
            )
        )
        self.assertTrue(await asyncio.to_thread(entered.wait, 1))
        command = await asyncio.wait_for(
            self.client.post(
                "/transcribe",
                content=b"command",
                headers={"X-Token": "synthetic_two", "X-Kira-Progress": "audio-v1"},
            ),
            1,
        )
        self.assertEqual(command.json()["ha_ack"], "ok")
        self.assertFalse(analysis.done())
        self.release.set()
        completed = await analysis
        self.assertNotIn("X-Kira-Progress", completed.headers)
        self.assertEqual(completed.json()["reply"], "Synthetic analysis")
        self.server.ask_home_assistant.assert_called_once()

    async def test_memory_management_permission_and_conditional_changes(self):
        s = self.server
        url = "/chat/memory"
        headers = {"X-Token": "synthetic_one"}
        client = s.SATELLITES_TABLE["synthetic_one"]
        for enabled in [False, "true", 1]:
            client.update(is_chat=True, manage_memory=enabled)
            self.assertEqual(
                (await self.client.get(url, headers=headers)).status_code, 403
            )
        client.update(manage_memory=True, id=0)
        self.assertEqual((await self.client.get(url, headers=headers)).status_code, 403)
        client.update(id=-1001)
        s.memory.list_chat_memories.return_value = {"items": [], "more": False}
        result = await self.client.get(url + "?offset=40", headers=headers)
        self.assertEqual(result.json(), {"items": [], "more": False})
        self.assertEqual(result.headers["cache-control"], "no-store")
        s.memory.list_chat_memories.assert_called_with(-1001, 40)
        self.assertEqual(
            (await self.client.get(url + "?offset=-1", headers=headers)).status_code,
            400,
        )
        s.memory.list_chat_memories.side_effect = sqlite3.OperationalError()
        self.assertEqual((await self.client.get(url, headers=headers)).status_code, 503)
        path = url + "/note-2"
        self.assertEqual(
            (await self.client.delete(path, headers=headers)).status_code, 428
        )
        revision = "a" * 64
        headers["If-Match"] = '"' + revision + '"'
        self.assertEqual(
            (await self.client.delete(url + "/other", headers=headers)).status_code, 400
        )
        for value in [
            {},
            {"content": " "},
            {"content": "bad\ntext"},
            {"content": None},
            {"content": "x" * 501},
            {"content": "example", "id": 2},
        ]:
            self.assertEqual(
                (
                    await self.client.patch(path, json=value, headers=headers)
                ).status_code,
                400,
            )
        self.assertEqual(
            (await self.client.patch(path, content=b"x", headers=headers)).status_code,
            415,
        )
        headers["Content-Type"] = "application/json"
        self.assertEqual(
            (
                await self.client.patch(path, content=bytes(9000), headers=headers)
            ).status_code,
            413,
        )
        s.memory.change_chat_memory.assert_not_called()
        version = s.SEMANTIC_MEMORY.version()
        s.memory.change_chat_memory.return_value = 204
        self.assertEqual(
            (
                await self.client.patch(
                    path, json={"content": " New "}, headers=headers
                )
            ).status_code,
            204,
        )
        s.memory.change_chat_memory.assert_called_with(-1001, "note-2", revision, "New")
        self.assertGreater(s.SEMANTIC_MEMORY.version(), version)
        self.assertEqual(
            (await self.client.delete(path, headers=headers)).status_code, 204
        )
        s.memory.change_chat_memory.assert_called_with(-1001, "note-2", revision, None)
        for result_code in [404, 412, 409]:
            s.memory.change_chat_memory.return_value = result_code
            self.assertEqual(
                (await self.client.delete(path, headers=headers)).status_code,
                result_code,
            )
        for error, status in [(ValueError(), 400), (sqlite3.OperationalError(), 503)]:
            s.memory.change_chat_memory.side_effect = error
            self.assertEqual((await self.client.delete(path, headers=headers)).status_code, status)
        s.llm.chat.assert_not_called()

    async def test_thread_turns_share_facts_without_channel_history_or_reuse(self):
        import base64

        s = self.server
        s.SATELLITES_TABLE["synthetic_one"]["is_chat"] = True
        headers = {"X-Token": "synthetic_one"}
        s.memory.build_memory_context.return_value = "Global example"
        s.memory.get_history.return_value = [{"role": "user", "content": "Other chat"}]
        s.KIRA._d.setdefault("conversation", {})["response_reuse_enabled"] = True
        s.stt.transcribe.return_value = "Explique le fonctionnement du système solaire"
        s._chat_llm = Mock(return_value={"content": "Example answer"})
        prior = {"text": "Question A", "reply": "Response A"}
        first = "b220ae51-7e58-4d86-9114-922a85bd0176"
        for name, history, mode in [(first, [prior], "stream"), ("legacy", [], "voice"), (first, [prior], "voice")]:
            payload = {"conversation": name, "history": history}
            if mode == "stream":
                payload["text"] = s.stt.transcribe.return_value
            else:
                payload["audio"] = base64.b64encode(b"RIFF0000WAVE" + bytes(6500)).decode()
            result = await self.client.post("/chat/thread/" + mode, headers=headers, json=payload)
            self.assertEqual(result.status_code, 200)
            self.assertIn("Example answer", result.text)
            messages = s._chat_llm.call_args.args[0]
            self.assertEqual("Question A" in str(messages), bool(history))
            self.assertIn("Global example", str(messages))
            self.assertNotIn("Other chat", str(messages))
            s.memory.build_memory_context.assert_called_with(-1001)
        s.memory.save_exchange.assert_not_called()
        s.memory.get_history.assert_not_called()
        s.memory.get_reusable_answer.assert_not_called()
        self.assertEqual(s._chat_llm.call_count, 3)
        await self.post_turn("/chat", s.stt.transcribe.return_value)
        s.memory.get_history.assert_called_once()

    async def test_thread_validation_precedes_inference(self):
        s = self.server
        headers = {"X-Token": "synthetic_one"}
        path = "/chat/thread/stream"
        body = {"conversation": "legacy", "history": [], "text": "example"}
        self.assertEqual((await self.client.post(path, headers=headers, json=body)).status_code, 403)
        s.SATELLITES_TABLE["synthetic_one"]["is_chat"] = True
        for change in (
            {"conversation": "../other"}, {"history": None}, {"history": [{}] * 11},
            {"history": [{"role": "system", "content": "spoof"}]}, {"text": ""},
            {"history": [{"text": "q", "reply": "a" * 65536}]}, {"identity": 0},
        ):
            result = await self.client.post(path, headers=headers, json=body | change)
            self.assertEqual(result.status_code, 400)
        for audio in ["!", "YQ=="]:
            result = await self.client.post("/chat/thread/voice", headers=headers, json={
                "history": [], "conversation": "legacy", "audio": audio,
            })
            self.assertEqual(result.status_code, 400)
        result = await self.client.post(path, headers=headers, content=bytes(530000))
        self.assertEqual(result.status_code, 413)
        s.stt.transcribe.assert_not_called()
        s.llm.chat.assert_not_called()

    async def test_learning_evidence_and_clarification_are_thread_local(self):
        s = self.server
        a, b = (-1001, "a"), (-1001, "b")
        semantic = s.SEMANTIC_MEMORY
        semantic.record(a, "first", "answer", semantic.version())
        self.assertEqual(len(semantic.prepare(a, "next", "", {}, {}).turns), 3)
        self.assertEqual(len(semantic.prepare(b, "next", "", {}, {}).turns), 1)
        self.assertTrue(s.NATURAL_MEMORY.defer(a, "example"))
        s.NATURAL_MEMORY.observe("Alex", b, "", {}, {"alex": "Alex"})
        self.assertFalse(s.NATURAL_MEMORY.subject(a))
        self.assertEqual(s.NATURAL_MEMORY.subject(b), "Alex")
        semantic.invalidate([-1001], lambda: None)
        self.assertEqual(len(semantic.prepare(a, "next", "", {}, {}).turns), 1)


if __name__ == "__main__":
    unittest.main()
