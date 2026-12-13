# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

.PHONY: lint-web lint-styles check-locales test-web test-sast sast quality-web test-sast-python sast-python quality-python install-opengrep

PYTHON ?= .venv/bin/python

lint-web:
	npm --prefix control-plane/web run lint

lint-styles:
	npm --prefix control-plane/web run lint:styles

check-locales:
	npm --prefix control-plane/web run check:locales

test-web:
	npm --prefix control-plane/web run test:coverage

test-sast:
	node --test tests/web-sast.test.mjs
	node scripts/check-web-sast.mjs --test

sast:
	node scripts/check-web-sast.mjs

quality-web:
	node scripts/check-web-quality.mjs "$(QUALITY_BASE_REF)"

test-sast-python:
	$(PYTHON) -m unittest discover -s tests -p 'test_python_sast.py'
	$(PYTHON) scripts/check-python-sast.py --test

sast-python:
	$(PYTHON) scripts/check-python-sast.py

quality-python:
	$(PYTHON) scripts/python_quality.py "$(QUALITY_BASE_REF)"

install-opengrep:
	$(PYTHON) scripts/install_opengrep.py

.PHONY: lint-go test-go test-sast-go sast-go

lint-go:
	cd control-plane && golangci-lint run .

test-go:
	mkdir -p .local/reports/go-quality
	cd control-plane && go test -race -coverprofile=../.local/reports/go-quality/coverage.out .

test-sast-go:
	node scripts/check-go-sast.mjs --test

sast-go:
	node scripts/check-go-sast.mjs

.PHONY: quality-tab5

quality-tab5:
	$(PYTHON) scripts/tab5_quality.py --source "$(TAB5_SOURCE)" --reference "$(QUALITY_BASE_REF)"
