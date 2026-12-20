# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Exercise Ollama startup and residency without loading models or credentials."""

import contextlib
import copy
import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, mock_open, patch

from services.inference_profile import spoken_summary, text_chat

CONFIG = {
    "llm": {
        "backend": "ollama",
        "model": "configured-model",
        "temperature": 0.7,
        "top_p": 0.9,
        "repeat_penalty": 1.1,
        "context_size": 4096,
        "num_predict": 50,
        "ollama_keep_alive": -1,
    }
}


def load_backend(config=None):
    config = copy.deepcopy(CONFIG if config is None else config)
    sdk = Mock()
    dependencies = {
        "dotenv": types.SimpleNamespace(load_dotenv=lambda: None),
        "yaml": types.SimpleNamespace(safe_load=lambda _: config),
        "ollama": sdk,
    }
    spec = importlib.util.spec_from_file_location(
        "isolated_llm", Path(__file__).parents[1] / "backends/llm.py"
    )
    module = importlib.util.module_from_spec(spec)
    with (
        patch.dict(sys.modules, dependencies),
        patch("builtins.open", mock_open(read_data="synthetic config")),
        patch("os.path.exists", return_value=True),
    ):
        spec.loader.exec_module(module)
        if config["llm"]["backend"] == "ollama":
            module._backend_instance = module._OllamaBackend()
    return module, sdk


class ResidencyTests(unittest.TestCase):
    def test_prepare_voice_reuses_residency_and_closes_the_client(self):
        module, sdk = load_backend()
        messages = [{"role": "user", "content": "."}]
        module.prepare_voice(messages)
        sdk.Client.assert_called_once_with(timeout=2)
        client = sdk.Client.return_value
        request = client.chat.call_args.kwargs
        self.assertEqual(request["options"]["num_ctx"], 4096)
        self.assertEqual(request["options"]["num_predict"], 1)
        self.assertEqual(request["keep_alive"], -1)
        self.assertNotIn("tools", request)
        client._client.close.assert_called_once()
        client.chat.side_effect = OSError()
        with self.assertRaises(OSError):
            module.prepare_voice(messages)
        self.assertEqual(client._client.close.call_count, 2)
        module._backend_instance = Mock()
        with self.assertRaises(TypeError):
            module.prepare_voice(messages)

    def test_memory_extraction_uses_bounded_local_json_inference_without_tools(self):
        module, sdk = load_backend()
        sdk.Client.return_value.chat.return_value = types.SimpleNamespace(message=types.SimpleNamespace(content='{"evidence":[]}',tool_calls=None))
        with patch.dict(os.environ, {"OLLAMA_HOST":"127.0.0.1:11434"}):
            result=module.extract_memory([{"role":"user","content":"Synthetic current input"}])
        self.assertEqual(result["content"],'{"evidence":[]}')
        sdk.Client.assert_called_once_with(host="http://127.0.0.1:11434",timeout=12,trust_env=False)
        sdk.Client.return_value._client.close.assert_called_once()
        with self.assertRaises(ValueError):module.extract_memory([{"content":"x"*20001}])
        options=sdk.Client.return_value.chat.call_args.kwargs
        self.assertEqual(options["format"],"json")
        self.assertFalse(options["think"])
        self.assertIsNone(options["tools"])
        self.assertEqual(options["options"]["num_predict"],384)
        self.assertEqual(options["keep_alive"],-1)
        sdk.Client.return_value.chat.return_value.message.tool_calls=[{"function":"forbidden"}]
        with patch.dict(os.environ,{"OLLAMA_HOST":"http://localhost:11434"}),self.assertRaises(ValueError):module.extract_memory([])
        for host in ("https://remote.invalid", "http://127.0.0.1:11434/path", "http://user:pass@localhost", "file://localhost", "http://localhost?token=not-a-secret", "http://localhost#fragment"):
            with patch.dict(os.environ,{"OLLAMA_HOST":host}),self.assertRaises(ValueError):module.extract_memory([])
        sdk.Client.return_value.chat.side_effect=OSError("Synthetic provider failure")
        sdk.Client.return_value._client.close.reset_mock()
        with patch.dict(os.environ,{"OLLAMA_HOST":"localhost:11434"}),self.assertRaises(OSError):module.extract_memory([])
        sdk.Client.return_value._client.close.assert_called_once()
        module._backend_instance=Mock()
        with self.assertRaises(TypeError):module.extract_memory([])
        module.LLM_BACKEND="openai"
        with self.assertRaises(ValueError):module.extract_memory([])

    def test_spoken_summary_override_preserves_general_voice_text_and_warmup(self):
        for summary in (None, False, True):
            config = copy.deepcopy(CONFIG)
            config["llm"].update(ollama_think=True, chat_ollama_think=True, spoken_summary_ollama_think=summary)
            module, sdk = load_backend(config)
            sdk.chat.return_value = {"message": {"content": "Synthetic"}}
            with spoken_summary():
                module.chat([])
                self.assertIs(sdk.chat.call_args.kwargs["think"], summary if summary is not None else True)
                with text_chat():
                    module.chat([])
                    self.assertTrue(sdk.chat.call_args.kwargs["think"])
                module.warmup()
                self.assertTrue(sdk.Client.return_value.generate.call_args.kwargs["think"])
            module.chat([])
            self.assertTrue(sdk.chat.call_args.kwargs["think"])

    def test_invalid_summary_thinking_fails_before_provider_access(self):
        for value in (0, 1, "false", [], {}):
            config = copy.deepcopy(CONFIG)
            config["llm"]["spoken_summary_ollama_think"] = value
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "spoken_summary_ollama_think"):
                load_backend(config)

    def test_runtime_profile_reports_loaded_configuration_without_inference(self):
        module, sdk = load_backend()
        self.assertEqual(module.runtime_profile(), {
            "backend": "ollama", "model": "configured-model", "context_size": 4096,
        })
        sdk.chat.assert_not_called()

    def test_preload_matches_chat_model_context_and_residency(self):
        with patch.dict(os.environ, {"LLM_MODEL": "obsolete-environment-model"}):
            module, sdk = load_backend()
            self.assertTrue(module.warmup())
        sdk.Client.assert_called_once_with(timeout=60)
        sdk.Client.return_value.generate.assert_called_once_with(
            model="configured-model",
            prompt="",
            stream=False,
            keep_alive=-1,
            options={"num_ctx": 4096},
        )

    def test_preload_propagates_provider_failure(self):
        module, sdk = load_backend()
        sdk.Client.return_value.generate.side_effect = RuntimeError("unavailable")
        with self.assertRaises(RuntimeError):
            module.warmup()

    def test_prompt_preload_evaluates_real_prefix_and_tools_without_executing_results(
        self,
    ):
        module, sdk = load_backend()
        messages = [{"role": "system", "content": "synthetic stable prefix"}]
        tools = [{"type": "function", "function": {"name": "forbidden_tool"}}]
        self.assertTrue(module.warmup(messages=messages, tools=tools))
        sdk.Client.return_value.chat.assert_called_once_with(
            model="configured-model",
            messages=messages,
            tools=tools,
            stream=False,
            keep_alive=-1,
            options={"num_ctx": 4096, "num_predict": 1, "temperature": 0},
        )
        sdk.Client.return_value.generate.assert_not_called()

    def test_other_backends_are_not_preloaded_via_ollama(self):
        for backend in ["openai", "llama_cpp"]:
            with self.subTest(backend=backend):
                config = copy.deepcopy(CONFIG)
                config["llm"]["backend"] = backend
                module, sdk = load_backend(config)
                with patch.object(module, "_load_backend") as loader:
                    self.assertFalse(module.warmup())
                    loader.assert_not_called()
                sdk.Client.assert_not_called()

    def test_chat_preserves_tools_and_pins_residency(self):
        module, sdk = load_backend()
        call = {"function": {"name": "synthetic_tool", "arguments": {}}}
        response = type("ToolResponse", (dict,), {})(message={"content": ""})
        response.message = types.SimpleNamespace(tool_calls=[call])
        sdk.chat.return_value = response
        messages = [{"role": "user", "content": "synthetic request"}]
        tools = [{"type": "function", "function": {"name": "synthetic_tool"}}]
        result = module.chat(messages, tools)
        self.assertEqual(result["tool_calls"], [call])
        self.assertIs(result["raw"], response)
        self.assertEqual(result["content"], "")
        kwargs = sdk.chat.call_args.kwargs
        self.assertIs(kwargs["messages"], messages)
        self.assertIs(kwargs["tools"], tools)
        self.assertEqual(kwargs["model"], "configured-model")
        self.assertEqual(kwargs["keep_alive"], -1)
        self.assertEqual(kwargs["options"]["num_ctx"], 4096)
        self.assertEqual(kwargs["options"]["num_predict"], 50)

    def test_tool_reformulation_uses_same_residency(self):
        module, sdk = load_backend()
        sdk.chat.return_value = {"message": {"content": "  synthetic reply  "}}
        messages = [{"role": "tool", "content": "synthetic result"}]
        reply = module._backend_instance.chat_with_tool_result(
            messages, "synthetic_tool", "synthetic result"
        )
        self.assertEqual(reply, "synthetic reply")
        self.assertEqual(sdk.chat.call_args.kwargs["keep_alive"], -1)
        self.assertEqual(sdk.chat.call_args.kwargs["options"]["num_ctx"], 4096)

    def test_zero_and_positive_residency_are_honored_on_every_call(self):
        for seconds in [0, 120]:
            with self.subTest(seconds=seconds):
                config = copy.deepcopy(CONFIG)
                config["llm"]["ollama_keep_alive"] = seconds
                module, sdk = load_backend(config)
                sdk.chat.return_value = {"message": {"content": "5"}}
                module.warmup()
                module.chat([])
                module._backend_instance.chat_with_tool_result([], "", "")
                self.assertEqual(
                    sdk.Client.return_value.generate.call_args.kwargs["keep_alive"],
                    seconds,
                )
                self.assertEqual(
                    [call.kwargs["keep_alive"] for call in sdk.chat.call_args_list],
                    [seconds, seconds],
                )

    def test_missing_residency_retains_permanent_preload_default(self):
        config = copy.deepcopy(CONFIG)
        del config["llm"]["ollama_keep_alive"]
        module, _ = load_backend(config)
        self.assertEqual(module.LLM_KEEP_ALIVE, -1)

    def test_invalid_residency_fails_before_any_provider_request(self):
        for value in [True, False, -2, 1.5, "-1", "5m", None]:
            with self.subTest(value=value):
                config = copy.deepcopy(CONFIG)
                config["llm"]["ollama_keep_alive"] = value
                with self.assertRaisesRegex(ValueError, "ollama_keep_alive"):
                    load_backend(config)

    def test_thinking_selection_matches_all_inference_paths(self):
        for thinking in [False, True]:
            with self.subTest(thinking=thinking):
                config = copy.deepcopy(CONFIG)
                config["llm"]["ollama_think"] = thinking
                module, sdk = load_backend(config)
                sdk.chat.return_value = {"message": {"content": "Synthetic answer"}}
                module.warmup()
                module.warmup(messages=[{"role": "user", "content": "."}])
                module.chat([])
                module._backend_instance.chat_with_tool_result([], "", "")
                requests = [
                    sdk.Client.return_value.generate.call_args,
                    sdk.Client.return_value.chat.call_args,
                    *sdk.chat.call_args_list,
                ]
                self.assertEqual(len(requests), 4)
                for request in requests:
                    self.assertIs(request.kwargs["think"], thinking)
                    self.assertEqual(request.kwargs["keep_alive"], -1)
                    self.assertEqual(request.kwargs["options"]["num_ctx"], 4096)

    def test_absent_or_null_thinking_preserves_provider_default(self):
        for explicit_null in [False, True]:
            with self.subTest(explicit_null=explicit_null):
                config = copy.deepcopy(CONFIG)
                if explicit_null:
                    config["llm"]["ollama_think"] = None
                module, sdk = load_backend(config)
                sdk.chat.return_value = {"message": {"content": "Synthetic answer"}}
                module.chat([])
                module.warmup()
                self.assertNotIn("think", sdk.chat.call_args.kwargs)
                self.assertNotIn(
                    "think", sdk.Client.return_value.generate.call_args.kwargs
                )

    def test_invalid_thinking_fails_before_provider_access(self):
        for value in [0, 1, "false", "true", "low", [], {}]:
            with self.subTest(value=value):
                config = copy.deepcopy(CONFIG)
                config["llm"]["ollama_think"] = value
                with self.assertRaisesRegex(ValueError, "ollama_think"):
                    load_backend(config)

    def test_chat_thinking_override_and_inheritance_preserve_voice_and_warmup(self):
        for voice in [None, False, True]:
            for chat in [None, False, True]:
                with self.subTest(voice=voice, chat=chat):
                    config = copy.deepcopy(CONFIG)
                    config["llm"].update(ollama_think=voice, chat_ollama_think=chat)
                    module, sdk = load_backend(config)
                    sdk.chat.return_value = {"message": {"content": "Synthetic"}}
                    for scope, expected in [
                        (text_chat, chat if chat is not None else voice),
                        (contextlib.nullcontext, voice),
                    ]:
                        with scope():
                            module.chat([])
                            module._backend_instance.chat_with_tool_result([], "", "")
                            module.warmup()
                        for call in sdk.chat.call_args_list[-2:]:
                            self.assertEqual(call.kwargs.get("think"), expected)
                            self.assertEqual("think" in call.kwargs, expected is not None)
                        warm = sdk.Client.return_value.generate.call_args.kwargs
                        self.assertEqual(warm.get("think"), voice)
                        self.assertEqual("think" in warm, voice is not None)

    def test_invalid_chat_thinking_fails_before_provider_access(self):
        for value in [0, 1, "false", "true", "low", [], {}]:
            with self.subTest(value=value):
                config = copy.deepcopy(CONFIG)
                config["llm"]["chat_ollama_think"] = value
                with self.assertRaisesRegex(ValueError, "chat_ollama_think"):
                    load_backend(config)


if __name__ == "__main__":
    unittest.main()
