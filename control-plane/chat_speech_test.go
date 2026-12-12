// Module name: HomeCortex chat speech verification
// Author: Emmanuel COLUSSI
// Description: Verifies speech admission, authentication and bounded runtime responses.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func speechWave() []byte {
	wave := make([]byte, 48)
	copy(wave, "RIFF")
	copy(wave[8:], "WAVE")
	return wave
}

func speechCall(s *server, body string) *httptest.ResponseRecorder {
	w := httptest.NewRecorder()
	s.handleChatSpeech(w, httptest.NewRequest(http.MethodPost, "/api/v1/chat/speech", strings.NewReader(body)))
	return w
}

func TestChatSpeechUsesConfiguredCoreAndPreservesAudio(t *testing.T) {
	s, _ := settingsServer(t)
	t.Setenv("KIRA_API_TOKEN", "synthetic-core-credential")
	s.coreURL = "https://core.invalid"
	wave := speechWave()
	s.chatClient = &http.Client{Transport: observerTransport(func(r *http.Request) (*http.Response, error) {
		body, err := io.ReadAll(r.Body)
		if err != nil {
			t.Fatal(err)
		}
		deadline, ok := r.Context().Deadline()
		if !ok || time.Until(deadline) > 90*time.Second || r.URL.String() != "https://core.invalid/tts" || r.Method != http.MethodPost || string(body) != "Hello Kira" || r.Header.Get("X-Token") != "synthetic-core-credential" || r.Header.Get("Content-Type") != "text/plain; charset=utf-8" {
			t.Fatal("speech runtime contract changed")
		}
		return &http.Response{StatusCode: 200, Body: io.NopCloser(bytes.NewReader(wave))}, nil
	})}
	w := speechCall(s, `{"text":"  Hello Kira  "}`)
	if w.Code != 200 || !bytes.Equal(w.Body.Bytes(), wave) || w.Header().Get("Content-Type") != "audio/wav" || w.Header().Get("Cache-Control") != "no-store" || w.Header().Get("X-Content-Type-Options") != "nosniff" {
		t.Fatal("audio response invalid", w.Code)
	}
	if !s.speechMu.TryLock() {
		t.Fatal("synthesis admission was not released")
	}
	s.speechMu.Unlock()
}

func TestChatSpeechRejectsInvalidInputBeforeSynthesis(t *testing.T) {
	s, _ := settingsServer(t)
	for _, body := range []string{"invalid", `{}`, `{"text":" "}`, `{"text":"hello","extra":1}`, `{"text":1}`, `{"text":"hello"} {}`, `{"text":"` + strings.Repeat("a", 8001) + `"}`, strings.Repeat(" ", 65<<10)} {
		if got := speechCall(s, body); got.Code != 400 {
			t.Fatal("invalid speech request accepted", got.Code)
		}
	}
	s.speechMu.Lock()
	defer s.speechMu.Unlock()
	if got := speechCall(s, `{"text":"hello"}`); got.Code != 429 {
		t.Fatal("overlapping synthesis admitted", got.Code)
	}
}

func TestChatSpeechRequiresAdministratorAuthentication(t *testing.T) {
	s, _ := settingsServer(t)
	s.auth = newAdminAuth(testAdminToken)
	r := secureRequest(http.MethodPost, "/api/v1/chat/speech")
	r.Body = io.NopCloser(strings.NewReader(`{"text":"hello"}`))
	w := httptest.NewRecorder()
	s.routes().ServeHTTP(w, r)
	if w.Code != 401 {
		t.Fatal("speech route is not protected", w.Code)
	}
}

func TestChatSpeechSanitizesRuntimeFailures(t *testing.T) {
	for _, tc := range []struct {
		name    string
		status  int
		body    []byte
		failure bool
	}{
		{"provider", 403, []byte("private provider diagnostic"), false},
		{"transport", 200, nil, true},
		{"short", 200, []byte("RIFF"), false},
		{"signature", 200, make([]byte, 44), false},
		{"oversized", 200, make([]byte, maxSpeechBytes+1), false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			s, _ := settingsServer(t)
			s.coreURL = "https://core.invalid"
			s.chatClient = &http.Client{Transport: observerTransport(func(*http.Request) (*http.Response, error) {
				if tc.failure {
					return nil, errors.New("private provider diagnostic")
				}
				return &http.Response{StatusCode: tc.status, Body: io.NopCloser(bytes.NewReader(tc.body))}, nil
			})}
			w := speechCall(s, `{"text":"hello"}`)
			if w.Code != 502 || strings.Contains(w.Body.String(), "private") {
				t.Fatal("unsafe runtime failure", w.Code)
			}
		})
	}
	s, _ := settingsServer(t)
	s.coreURL = "\x00"
	if w := speechCall(s, `{"text":"hello"}`); w.Code != 502 {
		t.Fatal("invalid runtime URL accepted", w.Code)
	}
}
