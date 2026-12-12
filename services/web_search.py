# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Return bounded search evidence without visiting result URLs."""

import ipaddress
import json
import logging
import re
import time
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Literal, TypedDict
from urllib.parse import parse_qs, quote, urlsplit

import requests

if TYPE_CHECKING:
    from services.config_loader import LangConfig

_LANG: LangConfig | None
try:
    from services.config_loader import LANG as _LANG
except ImportError:
    _LANG = None

DDGO_URL = "https://api.duckduckgo.com/"
SEARCH_URL = "https://html.duckduckgo.com/html/"
MAX_BODY = 1024 * 1024
MAX_QUERY = 500
SEARCH_SECONDS = 12


class SearchSource(TypedDict):
    title: str
    url: str
    excerpt: str


class SearchResult(TypedDict):
    status: Literal["found", "not_found", "timeout", "error"]
    answer: str
    sources: list[SearchSource]
    message: str


def _message(key: str, **values: str) -> str:
    resources = _LANG._d if _LANG is not None else {}
    return resources.get(key, key).format(**values)


def _clean(text: str, limit: int = 600) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text)).strip()[:limit]


def _source_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
        if parsed.hostname in {"duckduckgo.com", "html.duckduckgo.com"} and parsed.path == "/l/":
            value = parse_qs(parsed.query).get("uddg", [""])[0]
            parsed = urlsplit(value)
        host = parsed.hostname or ""
        if (parsed.scheme != "https" or parsed.username is not None or parsed.password is not None
                or parsed.port not in (None, 443) or "." not in host
                or host.endswith((".local", ".localhost", ".internal", ".lan"))
                or any(char.isspace() or char in "<>\\" for char in value)):
            return ""
        try:
            if not ipaddress.ip_address(host).is_global:
                return ""
        except ValueError:
            pass
        return quote(value, safe=":/?&=#%+,-._~")[:2048]
    except ValueError:
        return ""


class _ResultsParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[SearchSource] = []
        self.field = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        attributes = dict(attrs)
        classes = (attributes.get("class") or "").split()
        self.field = ""
        if "result__a" in classes:
            url = _source_url(attributes.get("href") or "")
            if url and len(self.results) < 10:
                self.results.append({"title": "", "url": url, "excerpt": ""})
                self.field = "title"
        elif "result__snippet" in classes and self.results:
            url = _source_url(attributes.get("href") or "")
            if url == self.results[-1]["url"]:
                self.field = "excerpt"

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self.field = ""

    def handle_data(self, data: str) -> None:
        if self.field == "title":
            self.results[-1]["title"] += data
        elif self.field == "excerpt":
            self.results[-1]["excerpt"] += data


def _download(url: str, params: dict[str, str], deadline: float) -> bytes:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise requests.Timeout("Search deadline exceeded")
    with requests.get(
        url, params=params, timeout=(min(3.05, remaining), min(6, remaining)),
        headers={"User-Agent": "Kira-VoiceAssistant/1.0"}, verify=True,
        allow_redirects=False, stream=True,
    ) as response:
        if response.status_code != 200:
            raise ValueError("Search provider unavailable")
        chunks = bytearray()
        for chunk in response.iter_content(chunk_size=16384):
            if time.monotonic() >= deadline:
                raise requests.Timeout("Search deadline exceeded")
            chunks.extend(chunk)
            if len(chunks) > MAX_BODY:
                raise ValueError("Search response exceeds the allowed size")
        return bytes(chunks)


def _instant(data: object) -> tuple[str, list[SearchSource]]:
    if not isinstance(data, dict):
        raise TypeError("Invalid instant answer schema")
    for field in ("Answer", "AbstractText", "Definition"):
        value = data.get(field)
        if isinstance(value, str) and value.strip():
            answer = _clean(value)
            url = _source_url(data.get("AbstractURL", "")) if isinstance(data.get("AbstractURL", ""), str) else ""
            sources: list[SearchSource] = []
            if url:
                sources.append({"title": str(data.get("Heading") or urlsplit(url).hostname), "url": url, "excerpt": answer})
            return answer, sources
    return "", []


def _html_sources(body: bytes) -> list[SearchSource]:
    sources: list[SearchSource] = []
    text = body.decode("utf-8")
    if "challenge-form" in text or "anomaly.js" in text:
        raise ValueError("Search provider requires interactive verification")
    parser = _ResultsParser()
    parser.feed(text)
    seen = set()
    for source in parser.results:
        source = {"title": _clean(source["title"], 160), "url": source["url"], "excerpt": _clean(source["excerpt"])}
        if source["excerpt"] and source["url"] not in seen:
            seen.add(source["url"])
            sources.append(source)
    return sources


def _detail_query(query: str, sources: list[SearchSource]) -> str:
    resources = _LANG._d if _LANG is not None else {}
    phrases = resources.get("search_detail_phrases", [])
    terms = resources.get("search_detail_terms", "")
    noise = resources.get("search_detail_noise", [])
    if not any(phrase in query.casefold() for phrase in phrases) or not terms:
        return ""
    words = re.findall(r"\w+", query)
    query_words = {word.casefold() for word in words}
    hosts = [(urlsplit(source["url"]).hostname or "").removeprefix("www.") for source in sources]
    hosts = [host for host in hosts if host.split(".")[-2] in query_words]
    if not hosts:
        return ""
    country = resources.get("ddg_locale", "en-us").rsplit("-", 1)[-1]
    host = max(hosts, key=lambda value: (value.endswith("." + country), -value.count(".")))
    product = " ".join(word for word in words if word.casefold() not in noise)
    return ("site:" + host + " " + product + " " + terms)[:MAX_QUERY]


def run(query: str) -> SearchResult:
    if (not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY
            or any(ord(char) < 32 for char in query)):
        raise ValueError("Search query must contain between 1 and 500 printable characters")
    deadline = time.monotonic() + SEARCH_SECONDS
    result: SearchResult = {"status": "not_found", "answer": "", "sources": [], "message": ""}
    try:
        body = _download(DDGO_URL, {"q": query, "format": "json", "no_html": "1", "skip_disambig": "1", "no_redirect": "1"}, deadline)
        try:
            answer, sources = _instant(json.loads(body))
        except (json.JSONDecodeError, TypeError) as error:
            logging.getLogger(__name__).warning("Instant search response invalid", extra={"error_type": type(error).__name__})
            answer, sources = "", []
        if answer:
            return {"status": "found", "answer": answer, "sources": sources, "message": ""}
        locale = _LANG._d.get("ddg_locale", "en-us") if _LANG is not None else "en-us"
        body = _download(SEARCH_URL, {"q": query, "kl": locale}, deadline)
        candidates = _html_sources(body)
        result["sources"] = candidates[:3]
        refined = _detail_query(query, candidates)
        if refined:
            try:
                extra = _html_sources(_download(SEARCH_URL, {"q": refined, "kl": locale}, deadline))
                host = refined.split()[0].removeprefix("site:")
                extra = [source for source in extra if (urlsplit(source["url"]).hostname or "").removeprefix("www.") == host]
                if extra:
                    result["sources"] = extra[:3]
            except (requests.RequestException, OSError, ValueError, TypeError, KeyError) as error:
                logging.getLogger(__name__).warning("Search refinement unavailable", extra={"error_type": type(error).__name__})
        if result["sources"]:
            result["status"] = "found"
            return result
        result["message"] = _message("search_not_found", query=query)
    except requests.Timeout:
        result.update({"status": "timeout", "message": _message("search_timeout")})
    except (requests.RequestException, OSError, ValueError, TypeError, KeyError):
        result.update({"status": "error", "message": _message("search_unavailable")})
    return result
