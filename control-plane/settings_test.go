// Module name: HomeCortex Control Plane
// Author: Emmanuel COLUSSI
// Description: Verifies settings behavior.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
)

func settingsServer(t *testing.T) (*server, string) {
	t.Helper()
	root := t.TempDir()
	if err := os.MkdirAll(filepath.Join(root, "config"), 0o700); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(root, "config", "kira.yaml")
	content := []byte("# Preserve this comment\nlanguage: fr\nllm:\n  model: qwen2.5:3b # Model comment\n  context_size: 4096\ncustom:\n  untouched: [one, two]\n")
	if err := os.WriteFile(path, content, 0o600); err != nil {
		t.Fatal(err)
	}
	return newServer(root, "127.0.0.1:3210", "http://127.0.0.1:9"), path
}

func settingsCall(s *server, method, body, etag string) *httptest.ResponseRecorder {
	r := httptest.NewRequest(method, "https://127.0.0.1:3210/api/v1/settings", strings.NewReader(body))
	r.Header.Set("If-Match", etag)
	w := httptest.NewRecorder()
	s.handleSettings(w, r)
	return w
}

func TestSettingsPreserveUnknownKeysAndComments(t *testing.T) {
	s, path := settingsServer(t)
	get := settingsCall(s, http.MethodGet, "", "")
	if get.Code != 200 {
		t.Fatal(get.Body.String())
	}
	update := settingsCall(s, http.MethodPatch, `{"changes":{"llm.model":"qwen2.5:7b","llm.num_predict":80}}`, get.Header().Get("ETag"))
	if update.Code != 200 {
		t.Fatal(update.Body.String())
	}
	content, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	for _, expected := range []string{"Preserve this comment", "Model comment", "untouched: [one, two]", "model: qwen2.5:7b", "num_predict: 80", "context_size: 4096"} {
		if !strings.Contains(string(content), expected) {
			t.Errorf("lost %q: %s", expected, content)
		}
	}
	if update.Header().Get("ETag") == get.Header().Get("ETag") {
		t.Fatal("revision did not change")
	}
	backups, err := filepath.Glob(path + ".backup-*")
	if err != nil || len(backups) != 1 {
		t.Fatalf("missing backup: %v %v", backups, err)
	}
}

func TestGenieXSelectionPreservesConfigurationAndRejectsOllamaActions(t *testing.T) {
	s, path := settingsServer(t)
	get := settingsCall(s, http.MethodGet, "", "")
	update := settingsCall(s, http.MethodPatch,
		`{"changes":{"llm.backend":"geniex","llm.model":"qualcomm/Qwen3-4B-Instruct-2507:W4A16"}}`, get.Header().Get("ETag"))
	if update.Code != http.StatusOK {
		t.Fatal(update.Body.String())
	}
	backend, model, err := configuredLLM(path)
	if err != nil || backend != "geniex" || model != "qualcomm/Qwen3-4B-Instruct-2507:W4A16" {
		t.Fatalf("incorrect NPU selection: %s %s %v", backend, model, err)
	}
	if _, err := configuredOllamaModel(path); err == nil {
		t.Fatal("GenieX configuration must not enable Ollama model mutations")
	}
	content, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(content), "untouched: [one, two]") {
		t.Fatal("NPU selection lost unrelated configuration")
	}
}

func TestSettingsRejectInvalidChangesWithoutWriting(t *testing.T) {
	cases := []struct {
		name, body string
		status     int
	}{
		{"unknown", `{"changes":{"server.host":"0.0.0.0"}}`, 422},
		{"secret", `{"changes":{"api_token":"secret"}}`, 422},
		{"enum", `{"changes":{"llm.backend":"shell"}}`, 422},
		{"range", `{"changes":{"llm.temperature":4}}`, 422},
		{"fraction", `{"changes":{"llm.context_size":1.5}}`, 422},
		{"type", `{"changes":{"speaker.enabled":"true"}}`, 422},
		{"empty", `{"changes":{}}`, 400},
		{"trailing", `{"changes":{"language":"en"}} {}`, 400},
		{"partial invalid", `{"changes":{"language":"en","llm.temperature":9}}`, 422},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			s, path := settingsServer(t)
			before, err := os.ReadFile(path)
			if err != nil {
				t.Fatal(err)
			}
			result := settingsCall(s, http.MethodPatch, tc.body, configETag(before))
			if result.Code != tc.status {
				t.Fatalf("status %d: %s", result.Code, result.Body.String())
			}
			after, err := os.ReadFile(path)
			if err != nil {
				t.Fatal(err)
			}
			if !bytes.Equal(before, after) {
				t.Fatal("invalid request modified configuration")
			}
		})
	}
}

func TestSettingsPreconditionsAndConcurrentEdits(t *testing.T) {
	s, _ := settingsServer(t)
	body := `{"changes":{"language":"en"}}`
	if got := settingsCall(s, http.MethodPatch, body, ""); got.Code != 428 {
		t.Fatal(got.Code)
	}
	if got := settingsCall(s, http.MethodPatch, body, `"stale"`); got.Code != 412 {
		t.Fatal(got.Code)
	}
	etag := settingsCall(s, http.MethodGet, "", "").Header().Get("ETag")
	var wg sync.WaitGroup
	statuses := make(chan int, 2)
	for i := 0; i < 2; i++ {
		wg.Add(1)
		go func() { defer wg.Done(); statuses <- settingsCall(s, http.MethodPatch, body, etag).Code }()
	}
	wg.Wait()
	close(statuses)
	counts := map[int]int{}
	for status := range statuses {
		counts[status]++
	}
	if counts[200] != 1 || counts[412] != 1 {
		t.Fatalf("concurrent results: %v", counts)
	}
}

func TestConfigParsingAndRawValidation(t *testing.T) {
	s, _ := settingsServer(t)
	for _, content := range []string{"[]", "null", "language: fr\nlanguage: en\n", "language: fr\n---\nlanguage: en", "llm:\n  temperature: 5\n", "llm:\n  model: [one,two]\n"} {
		if err := s.validateYAML(t.Context(), content); err == nil {
			t.Errorf("accepted invalid configuration %q", content)
		}
	}
}

func TestRawFileRevisionInteroperatesWithSettings(t *testing.T) {
	s, _ := settingsServer(t)
	r := httptest.NewRequest("GET", "https://127.0.0.1:3210/api/v1/config", nil)
	w := httptest.NewRecorder()
	s.handleGetConfig(w, r)
	var payload struct {
		Content string `json:"content"`
	}
	if err := json.Unmarshal(w.Body.Bytes(), &payload); err != nil {
		t.Fatal(err)
	}
	update := settingsCall(s, "PATCH", `{"changes":{"language":"en"}}`, w.Header().Get("ETag"))
	if update.Code != 200 {
		t.Fatal(update.Body.String())
	}
	data, err := json.Marshal(map[string]string{"content": payload.Content})
	if err != nil {
		t.Fatal(err)
	}
	r = httptest.NewRequest("PUT", "https://127.0.0.1:3210/api/v1/config", bytes.NewReader(data))
	r.Header.Set("If-Match", w.Header().Get("ETag"))
	w = httptest.NewRecorder()
	s.handlePutConfig(w, r)
	if w.Code != 412 {
		t.Fatalf("raw editor overwrote newer settings: %d", w.Code)
	}
}
