# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import ast
import ssl

import httpx
import requests
from requests import get
from ssl import _create_unverified_context


def unsafe_tls(context):
    # ruleid: python.no-disabled-tls
    requests.get("https://example.invalid", verify=False, timeout=5)
    # ruleid: python.no-disabled-tls
    get("https://example.invalid", verify=False, timeout=5)
    # ruleid: python.no-disabled-tls
    httpx.Client(verify=False)
    # ruleid: python.no-disabled-tls
    context.check_hostname = False
    # ruleid: python.no-disabled-tls
    context.verify_mode = ssl.CERT_NONE
    # ruleid: python.no-disabled-tls
    ssl._create_unverified_context()
    # ruleid: python.no-disabled-tls
    _create_unverified_context()


def unsafe_execution(text):
    # ruleid: python.no-dynamic-code
    eval(text)
    # ruleid: python.no-dynamic-code
    exec(text)


def safe_tls_and_parsing(context, text, ca_file):
    # ok: python.no-disabled-tls
    requests.get("https://example.invalid", verify=True, timeout=5)
    # ok: python.no-disabled-tls
    httpx.Client(verify=ca_file)
    # ok: python.no-disabled-tls
    context.check_hostname = True
    # ok: python.no-disabled-tls
    context.verify_mode = ssl.CERT_REQUIRED
    # ok: python.no-disabled-tls
    ssl.create_default_context()
    # ok: python.no-dynamic-code
    return ast.literal_eval(text)
