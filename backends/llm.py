# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""
backends/llm.py — Large Language Model Abstraction Layer

Available backends (configured via LLM_BACKEND in .env):
  - ollama     : Mac M-series / local server        (current)
  - llama_cpp  : Linux / ARM / Arduino Uno Q       (migration)
  - openai     : Remote API (fallback / dev/test)

To migrate to the Arduino Uno Q platform :
  1. Change LLM_BACKEND=llama_cpp in config/kira.yaml
  2. Install : pip install llama-cpp-python
  3. Download a quantized GGUF model (e.g., Qwen2.5-3B-Q4_K_M.gguf)
  4. Update LLM_MODEL=path/to/model.gguf
  5. No other changes are needed in server.py

Recommended models by platform:
  Mac M1 Pro 32 GB   → qwen2.5:3b (tools + correct French)  via Ollama
  Mac M1 Pro 32 GB   → gemma3:4b  (fast but without tools)    via Ollama
  Arduino Uno Q 16 GB→ Qwen2.5-3B-Q4_K_M  via llama_cpp

Generation parameters in config/kira.yaml (defaults below) :
  LLM_TEMPERATURE=0.7      # 0.0=strict  0.7=natural  1.0=creative
  LLM_TOP_P=0.9            # token diversity
  LLM_REPEAT_PENALTY=1.1   # avoids repetitions
  LLM_NUM_PREDICT=80       # limits verbosity — key for speed!
  LLM_CTX=4096             # context window
"""

import json
import os
from typing import NotRequired, TypedDict
from urllib.parse import urlsplit

from dotenv import load_dotenv

from services.chat_stream import ChatStream
from services.inference_profile import is_spoken_summary, is_text_chat
from services.voice_sentences import VoiceSentences

load_dotenv()


# ──------------------------- Load config from kira.yaml if available ──-------------------------
# Fallback to default values if kira.yaml is absent
def _load_kira_config() -> dict:
    import yaml

    path = "config/kira.yaml"

    if not os.path.exists(path):
        raise FileNotFoundError(f"Missing required config file: {path}")

    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}

    if "llm" not in cfg:
        raise KeyError("Missing required section: llm")

    llm = cfg["llm"]

    keep_alive = llm.get("ollama_keep_alive", -1)
    if type(keep_alive) is not int or keep_alive < -1:
        raise ValueError(
            "llm.ollama_keep_alive must be -1 or a non-negative integer in seconds"
        )

    thinking = llm.get("ollama_think")
    if thinking is not None and type(thinking) is not bool:
        raise ValueError("llm.ollama_think must be a boolean or null")

    chat_thinking = llm.get("chat_ollama_think")
    if chat_thinking is not None and type(chat_thinking) is not bool:
        raise ValueError("llm.chat_ollama_think must be a boolean or null")

    summary_thinking = llm.get("spoken_summary_ollama_think")
    if summary_thinking is not None and type(summary_thinking) is not bool:
        raise ValueError("llm.spoken_summary_ollama_think must be a boolean or null")

    return {
        "backend": llm["backend"],
        "model": llm["model"],
        "temperature": float(llm["temperature"]),
        "top_p": float(llm["top_p"]),
        "repeat_penalty": float(llm["repeat_penalty"]),
        "context_size": int(llm["context_size"]),
        "num_predict": int(llm["num_predict"]),
        "ollama_keep_alive": keep_alive,
        "ollama_think": thinking,
        "chat_ollama_think": chat_thinking,
        "spoken_summary_ollama_think": summary_thinking,
    }


_cfg = _load_kira_config()

LLM_BACKEND = _cfg["backend"]
LLM_MODEL = _cfg["model"]
LLM_TEMPERATURE = _cfg["temperature"]
LLM_TOP_P = _cfg["top_p"]
LLM_REPEAT_PENALTY = _cfg["repeat_penalty"]
LLM_CTX = _cfg["context_size"]
LLM_NUM_PREDICT = _cfg["num_predict"]
LLM_KEEP_ALIVE = _cfg["ollama_keep_alive"]
LLM_THINK: bool | None = _cfg["ollama_think"]
CHAT_LLM_THINK: bool | None = _cfg["chat_ollama_think"]
SPOKEN_SUMMARY_LLM_THINK: bool | None = _cfg["spoken_summary_ollama_think"]

class ThinkingOptions(TypedDict):
    think: NotRequired[bool]


_backend_instance: _OllamaBackend | _LlamaCppBackend | _OpenAIBackend | None = None


def _load_backend():
    global _backend_instance
    if _backend_instance is not None:
        return _backend_instance

    if LLM_BACKEND == "ollama":
        _backend_instance = _OllamaBackend()
    elif LLM_BACKEND == "llama_cpp":
        _backend_instance = _LlamaCppBackend()
    elif LLM_BACKEND == "openai":
        _backend_instance = _OpenAIBackend()
    else:
        raise ValueError(
            f"Unknown LLM_BACKEND: '{LLM_BACKEND}'. "
            f"Valid values: ollama, llama_cpp, openai"
        )

    print(f"✅ LLM backend loaded: {LLM_BACKEND} ({LLM_MODEL})")
    return _backend_instance


# ──------------------------- Public interface (server.py only calls these two functions) ──-------------------------


def chat(messages: list[dict], tools: list[dict] | None = None) -> dict:
    """
    Sends a conversation to the LLM and returns a normalized dict:
    {
      "content"    : str,           # response text (can be empty if tool_calls)
      "tool_calls" : list | None,   # list of tool_calls or None
      "raw"        : ...            # raw response from the backend (for _execute_tools)
    }
    """
    return _load_backend().chat(messages, tools)


def chat_stream(messages: list[dict], tools: list[dict] | None, stream: ChatStream) -> dict:
    backend = _load_backend()
    stream.check()
    if isinstance(backend, _OllamaBackend):
        return backend.chat_stream(messages, tools, stream)
    result = backend.chat(messages, tools)
    stream.check()
    return result


def extract_memory(messages: list[dict]) -> dict:
    if len(json.dumps(messages)) > 20000:
        raise ValueError("Memory extraction input exceeds its bound")
    if LLM_BACKEND != "ollama":
        raise ValueError("Semantic memory requires the qualified local Ollama backend")
    backend = _load_backend()
    if not isinstance(backend, _OllamaBackend):
        raise TypeError("Semantic memory backend ownership is invalid")
    return backend.extract_memory(messages)


def backend_name() -> str:
    return LLM_BACKEND


def runtime_profile() -> dict[str, str | int]:
    return {"backend": LLM_BACKEND, "model": LLM_MODEL, "context_size": LLM_CTX}


def prepare_voice(messages: list[dict[str, str]]) -> None:
    backend = _load_backend()
    if not isinstance(backend, _OllamaBackend):
        raise TypeError("Voice preparation requires Ollama")
    backend.prepare_voice(messages)


def warmup(messages: list[dict] | None = None, tools: list[dict] | None = None) -> bool:
    """Preload Ollama with the same model, context and residency as chat calls."""
    if LLM_BACKEND != "ollama":
        return False
    _load_backend().warmup(messages, tools)
    return True


# ──------------------------- Backend : Ollama (current — Mac M-series) ──-------------------------


class _OllamaBackend:
    def __init__(self) -> None:
        import ollama

        self._ollama = ollama
        self._thinking_options: ThinkingOptions = (
            {} if LLM_THINK is None else {"think": LLM_THINK}
        )

    def _chat_thinking_options(self) -> ThinkingOptions:
        if is_text_chat() and CHAT_LLM_THINK is not None:
            return {"think": CHAT_LLM_THINK}
        if not is_text_chat() and is_spoken_summary() and SPOKEN_SUMMARY_LLM_THINK is not None:
            return {"think": SPOKEN_SUMMARY_LLM_THINK}
        return self._thinking_options

    def prepare_voice(self, messages: list[dict[str, str]]) -> None:
        client = self._ollama.Client(timeout=2)
        try:
            request = self._chat_options(messages, None)
            request["options"].pop("stop")
            request["options"]["num_predict"] = 1
            client.chat(**request, stream=False)
        finally:
            client._client.close()

    def warmup(self, messages=None, tools=None) -> None:
        # Bound startup waiting and let SDK errors propagate to the startup handler.
        client = self._ollama.Client(timeout=60)
        if messages:
            # Evaluate the actual stable prefix and tool schemas before accepting requests.
            # Discard the single generated token and any tool calls without executing them.
            client.chat(
                model=LLM_MODEL,
                messages=messages,
                tools=tools,
                stream=False,
                keep_alive=LLM_KEEP_ALIVE,
                options={"num_ctx": LLM_CTX, "num_predict": 1, "temperature": 0},
                **self._thinking_options,
            )
            return
        client.generate(
            model=LLM_MODEL,
            prompt="",
            stream=False,
            keep_alive=LLM_KEEP_ALIVE,
            options={"num_ctx": LLM_CTX},
            **self._thinking_options,
        )

    def _chat_options(self, messages: list[dict], tools: list[dict] | None) -> dict:
        kwargs = {
            "model": LLM_MODEL,
            "messages": messages,
            "keep_alive": LLM_KEEP_ALIVE,
            **self._chat_thinking_options(),
            "options": {
                "temperature": LLM_TEMPERATURE,
                "top_p": LLM_TOP_P,
                "repeat_penalty": LLM_REPEAT_PENALTY,
                "num_ctx": LLM_CTX,
                "num_predict": LLM_NUM_PREDICT,
                "stop": [".\n", "\n\n"],
            },
        }
        if tools:
            kwargs["tools"] = tools
        return kwargs

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        resp = self._ollama.chat(**self._chat_options(messages, tools))

        # Normalisation
        tool_calls = None
        if hasattr(resp, "message") and resp.message.tool_calls:
            tool_calls = resp.message.tool_calls

        return {
            "content": resp["message"]["content"] if not tool_calls else "",
            "tool_calls": tool_calls,
            "raw": resp,
        }

    def chat_stream(self, messages: list[dict], tools: list[dict] | None, stream: ChatStream) -> dict:
        import httpx

        client = self._ollama.Client(timeout=httpx.Timeout(30, connect=5, write=5, pool=5))
        content = ""
        calls: list = []
        last = None
        try:
            request = self._chat_options(messages, tools)
            if isinstance(stream, VoiceSentences) and stream.direct and not tools:
                # A paragraph break after the opener must not discard the requested explanation.
                request["options"].pop("stop")
            chunks = client.chat(**request, stream=True)
            try:
                for chunk in chunks:
                    stream.check()
                    if chunk.message.tool_calls:
                        if not calls:
                            stream.emit({"type": "reset"})
                        calls.extend(chunk.message.tool_calls)
                        if len(calls) > 16:
                            raise ValueError("Model tool response exceeds its bound")
                    if chunk.message.content and not calls:
                        content += chunk.message.content
                        if len(content) > 65536:
                            raise ValueError("Model response exceeds its bound")
                        stream.emit({"type": "delta", "text": chunk.message.content})
                    last = chunk
            finally:
                if hasattr(chunks, "close"):
                    chunks.close()
        finally:
            client._client.close()
        stream.check()
        if last is None or not last.done or last.done_reason == "length":
            raise ValueError("Model stream did not complete")
        if not calls and not content.strip():
            raise ValueError("Model stream returned no answer")
        return {"content": content if not calls else "", "tool_calls": calls or None, "raw": last}

    def extract_memory(self, messages: list[dict]) -> dict:
        host = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
        endpoint = urlsplit(host if "://" in host else "http://" + host)
        if endpoint.scheme not in {"http", "https"} or endpoint.hostname not in {"localhost", "127.0.0.1", "::1"} or endpoint.username is not None or endpoint.password is not None or endpoint.query or endpoint.fragment or endpoint.path not in {"", "/"}:
            raise ValueError("Semantic memory requires a local Ollama endpoint")
        client = self._ollama.Client(host=endpoint.geturl(), timeout=12, trust_env=False)
        try:
            response = client.chat(
                model=LLM_MODEL, messages=messages, tools=None, format="json",
                stream=False, keep_alive=LLM_KEEP_ALIVE, think=False,
                options={"num_ctx": LLM_CTX, "num_predict": 384, "temperature": 0},
            )
        finally:
            # The pinned SDK exposes its owned transport through this attribute.
            client._client.close()
        if response.message.tool_calls:
            raise ValueError("Memory extraction cannot return tool calls")
        return {"content": response.message.content, "raw": response}

    def chat_with_tool_result(
        self, messages: list[dict], tool_name: str, tool_result: str
    ) -> str:
        """Second call after tool execution — natural reformulation."""
        resp = self._ollama.chat(
            model=LLM_MODEL,
            messages=messages,
            keep_alive=LLM_KEEP_ALIVE,
            **self._chat_thinking_options(),
            options={
                "temperature": LLM_TEMPERATURE,
                "top_p": LLM_TOP_P,
                "repeat_penalty": LLM_REPEAT_PENALTY,
                "num_ctx": LLM_CTX,
                "num_predict": LLM_NUM_PREDICT,
                "stop": [".\n", "\n\n"],
            },
        )
        return resp["message"]["content"].strip()


# ──------------------------- Backend : llama-cpp-python (migration Arduino Uno Q) ──-------------------------
#
# Installation  : pip install llama-cpp-python
#
# Pour activer l'accélération NPU sur Arduino Uno Q (OpenCL / Vulkan) :
#   CMAKE_ARGS="-DLLAMA_CLBLAST=on" pip install llama-cpp-python --force-reinstall
#   ou : CMAKE_ARGS="-DLLAMA_VULKAN=on" pip install llama-cpp-python --force-reinstall
#
# Modèles GGUF recommandés (16 Go RAM) :
#   Qwen2.5-3B-Instruct-Q4_K_M.gguf  (~2 Go)  — excellent rapport qualité/vitesse
#   Phi-3-mini-4k-instruct-q4.gguf   (~2.3 Go) — très bon en français
#   mistral-7b-instruct-v0.3.Q4_K_M  (~4.1 Go) — si tu veux rester sur Mistral


class _LlamaCppBackend:
    def __init__(self):
        from llama_cpp import Llama

        n_ctx = int(os.getenv("LLM_CTX", "4096"))  # context size
        n_gpu_layers = int(
            os.getenv("LLM_GPU_LAYERS", "0")
        )  # layers on NPU/GPU (0=CPU only)
        self._llm = Llama(
            model_path=LLM_MODEL,
            n_ctx=n_ctx,
            n_gpu_layers=n_gpu_layers,
            verbose=False,
        )

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        # llama-cpp-python supports ChatML / tool_calls format since v0.2.57
        kwargs = {"messages": messages, "max_tokens": 512, "temperature": 0.3}
        if tools:
            kwargs["tools"] = tools

        resp = self._llm.create_chat_completion(**kwargs)
        choice = resp["choices"][0]["message"]

        tool_calls = choice.get("tool_calls") or None
        content = choice.get("content") or ""

        return {
            "content": content.strip(),
            "tool_calls": tool_calls,
            "raw": resp,
        }

    def chat_with_tool_result(
        self, messages: list[dict], tool_name: str, tool_result: str
    ) -> str:
        resp = self._llm.create_chat_completion(messages=messages, max_tokens=512)
        return resp["choices"][0]["message"].get("content", "").strip()


# ──------------------------- Backend : OpenAI (dev / test / fallback distant) ──-------------------------
#
# Variables nécessaires dans .env :
#   LLM_BACKEND=openai
#   LLM_MODEL=gpt-4o-mini
#   OPENAI_API_KEY=sk-...


class _OpenAIBackend:
    def __init__(self):
        from openai import OpenAI

        self._client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        kwargs = {"model": LLM_MODEL, "messages": messages, "max_tokens": 512}
        if tools:
            # OpenAI expects a slightly different format
            kwargs["tools"] = [
                {"type": "function", "function": t["function"]} for t in tools
            ]

        resp = self._client.chat.completions.create(**kwargs)
        choice = resp.choices[0].message

        tool_calls = choice.tool_calls or None
        content = choice.content or ""

        return {
            "content": content.strip(),
            "tool_calls": tool_calls,
            "raw": resp,
        }

    def chat_with_tool_result(
        self, messages: list[dict], tool_name: str, tool_result: str
    ) -> str:
        resp = self._client.chat.completions.create(
            model=LLM_MODEL, messages=messages, max_tokens=512
        )
        return resp.choices[0].message.content.strip()
