// Module name: HomeCortex progressive chat verification
// Author: Emmanuel COLUSSI
// Description: Verifies streaming delivery, authentication and cancellation boundaries.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package main

import (
	"bufio"
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestChatStreamDeliversBeforeCompletionAndCancelsUpstream(t *testing.T) {
	cancelled := make(chan struct{})
	core := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/chat/stream" || r.Header.Get("X-Token") != "synthetic-core" {
			t.Error("stream destination or credential differs")
		}
		w.Header().Set("Content-Type", "application/x-ndjson")
		if _, err := io.WriteString(w, "{\"type\":\"delta\",\"text\":\"first\"}\n"); err != nil {
			t.Error(err)
			return
		}
		w.(http.Flusher).Flush()
		<-r.Context().Done()
		close(cancelled)
	}))
	defer core.Close()
	s, _ := settingsServer(t)
	s.coreURL, s.chatClient = core.URL, core.Client()
	t.Setenv("KIRA_API_TOKEN", "synthetic-core")
	proxy := httptest.NewTLSServer(http.HandlerFunc(s.handleChatStream))
	defer proxy.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, proxy.URL, strings.NewReader(`{"text":"synthetic question"}`))
	if err != nil {
		t.Fatal(err)
	}
	response, err := proxy.Client().Do(request)
	if err != nil {
		t.Fatal(err)
	}
	line, err := bufio.NewReader(response.Body).ReadString('\n')
	if err != nil || !strings.Contains(line, "first") {
		t.Fatal("first fragment was buffered", err)
	}
	if response.Header.Get("Cache-Control") != "no-store" {
		t.Fatal("private conversation can be cached")
	}
	cancel()
	if err := response.Body.Close(); err != nil {
		t.Fatal(err)
	}
	select {
	case <-cancelled:
	case <-time.After(3 * time.Second):
		t.Fatal("client cancellation did not reach the core")
	}
}

func TestChatStreamRelayRejectsInvalidAndIncompleteStreams(t *testing.T) {
	for _, tc := range []struct {
		name, media, body string
		status            int
		want              string
	}{
		{"complete", "application/x-ndjson", "\n{\"type\":\"status\",\"phase\":\"thinking\"}\n{\"type\":\"reset\"}\n{\"type\":\"done\",\"result\":{\"reply\":\"final\"}}\n", 200, "final"},
		{"error", "application/x-ndjson", "{\"type\":\"error\",\"code\":\"processing_failed\"}\n", 200, "processing_failed"},
		{"truncated", "application/x-ndjson", "{\"type\":\"delta\",\"text\":\"partial\"}\n", 200, "stream_incomplete"},
		{"invalid", "application/x-ndjson", "private non JSON text\n", 200, "stream_incomplete"},
		{"unknown", "application/x-ndjson", "{\"type\":\"thinking_trace\"}\n", 200, "stream_incomplete"},
		{"too large", "application/x-ndjson", strings.Repeat("x", 512<<10), 200, "stream_incomplete"},
		{"total limit", "application/x-ndjson", strings.Repeat("\n", (2<<20)+2), 200, "stream_incomplete"},
		{"wrong media", "application/json", "private upstream error", 200, "invalid stream"},
		{"bad upstream", "application/x-ndjson", "private upstream error", 503, "invalid stream"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			w := httptest.NewRecorder()
			relayChat(w, &http.Response{StatusCode: tc.status, Header: http.Header{"Content-Type": {tc.media}}, Body: io.NopCloser(strings.NewReader(tc.body))})
			if !strings.Contains(w.Body.String(), tc.want) || strings.Contains(w.Body.String(), "private") {
				t.Fatalf("unexpected relay response: %s", w.Body.String())
			}
		})
	}
}

func TestChatStreamRouteRequiresAdminAndRejectsInvalidInput(t *testing.T) {
	s, _ := settingsServer(t)
	s.auth = newAdminAuth(testAdminToken)
	for _, tc := range []struct {
		token, body string
		status      int
	}{
		{"", `{"text":"test"}`, http.StatusUnauthorized},
		{testAdminToken, `{"text":""}`, http.StatusBadRequest},
		{testAdminToken, `not JSON`, http.StatusBadRequest},
	} {
		r := secureRequest(http.MethodPost, "/api/v1/chat/stream")
		r.Body = io.NopCloser(strings.NewReader(tc.body))
		if tc.token != "" {
			r.Header.Set("Authorization", "Bearer "+tc.token)
		}
		w := httptest.NewRecorder()
		s.routes().ServeHTTP(w, r)
		if w.Code != tc.status {
			t.Fatalf("unexpected authentication or input status %d", w.Code)
		}
	}
}
