// Module name: HomeCortex Control Plane
// Author: Emmanuel COLUSSI
// Description: Verifies geniex behavior.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"io"
	"net/http"
	"strings"
	"testing"
)

type observerTransport func(*http.Request) (*http.Response, error)

func (f observerTransport) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func TestGenieXObservationFollowsSelectedBackend(t *testing.T) {
	s, _ := settingsServer(t)
	s.services = nil
	get := settingsCall(s, http.MethodGet, "", "")
	update := settingsCall(s, http.MethodPatch, `{"changes":{"llm.backend":"geniex"}}`, get.Header().Get("ETag"))
	if update.Code != http.StatusOK {
		t.Fatal(update.Body.String())
	}
	requests := 0
	s.httpClient = &http.Client{Transport: observerTransport(func(r *http.Request) (*http.Response, error) {
		requests++
		if r.Method != "GET" || r.URL.String() != "http://127.0.0.1:18181/v1/models" {
			t.Fatalf("unexpected NPU observation: %s %s", r.Method, r.URL)
		}
		return &http.Response{StatusCode: http.StatusOK, Body: io.NopCloser(strings.NewReader(`{"data":[]}`))}, nil
	})}
	statuses := s.refreshHealth(context.Background())
	if requests != 1 || len(statuses) != 1 || statuses[0].ID != "geniex" || statuses[0].Managed || !statuses[0].Healthy {
		t.Fatalf("incorrect observed service: %+v", statuses)
	}
	update = settingsCall(s, http.MethodPatch, `{"changes":{"llm.backend":"ollama"}}`, update.Header().Get("ETag"))
	if update.Code != http.StatusOK || len(s.refreshHealth(context.Background())) != 0 || requests != 1 {
		t.Fatal("inactive NPU backend should not be polled")
	}
}
