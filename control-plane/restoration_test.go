// Module name: HomeCortex API regression verification
// Author: Emmanuel COLUSSI
// Description: Verifies restored management behavior against isolated runtime fixtures.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package main

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestBackupRestoreRetainsContentAndCreatesRecoveryArchive(t *testing.T) {
	s, _ := settingsServer(t)
	s.services = nil
	path := filepath.Join(s.root, "prompt_en.txt")
	if err := os.WriteFile(path, []byte("original synthetic prompt"), 0o600); err != nil {
		t.Fatal(err)
	}
	r := httptest.NewRequest("POST", "/api/v1/backups", strings.NewReader(`{"include_tts_cache":false}`))
	w := httptest.NewRecorder()
	s.handleCreateBackup(w, r)
	if w.Code >= 300 {
		t.Fatal(w.Body.String())
	}
	items, err := s.listBackups()
	if err != nil || len(items) != 1 {
		t.Fatal("archive not listed", err)
	}
	metadata, err := readBackupInfo(filepath.Join(s.backupDirectory(), items[0].Name))
	if err != nil || !metadata.IncludesSecrets {
		t.Fatal("manifest unavailable", err)
	}
	if err := os.WriteFile(path, []byte("changed synthetic prompt"), 0o600); err != nil {
		t.Fatal(err)
	}
	r = httptest.NewRequest("POST", "/", nil)
	r.SetPathValue("name", items[0].Name)
	w = httptest.NewRecorder()
	s.handleRestoreBackup(w, r)
	if w.Code >= 300 {
		t.Fatal(w.Body.String())
	}
	content, err := os.ReadFile(path)
	if err != nil || string(content) != "original synthetic prompt" {
		t.Fatal("original content not restored", err)
	}
	items, err = s.listBackups()
	if err != nil || len(items) != 2 {
		t.Fatal("recovery archive missing", err)
	}
	for _, name := range []string{"../outside.zip", "homecortex-../outside.zip", "other.zip"} {
		if err := s.restoreBackup(context.Background(), name); err == nil {
			t.Fatal("invalid archive name accepted")
		}
	}
	w = httptest.NewRecorder()
	s.handleListBackups(w, httptest.NewRequest("GET", "/", nil))
	var result map[string]json.RawMessage
	if err := json.Unmarshal(w.Body.Bytes(), &result); err != nil || result["backups"] == nil {
		t.Fatal("backup list response invalid", err)
	}
}

func TestRestoredAdministrationRetainsProtectedReadAndChatRoutes(t *testing.T) {
	s, _ := settingsServer(t)
	s.auth = newAdminAuth(testAdminToken)
	s.webDir = t.TempDir()
	for name, content := range map[string]string{"index.html": "<html>synthetic dashboard</html>", "openapi.yaml": "openapi: 3.1.0\n"} {
		if err := os.WriteFile(filepath.Join(s.webDir, name), []byte(content), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	s.services = []serviceDefinition{{ID: "homecortex-core", HealthURL: "https://core.invalid/health"}}
	s.coreURL = "https://core.invalid"
	s.httpClient = &http.Client{Transport: observerTransport(func(r *http.Request) (*http.Response, error) {
		return &http.Response{StatusCode: 200, Header: make(http.Header), Body: io.NopCloser(strings.NewReader(`{"status":"ok","reply":"synthetic answer","models":[]}`))}, nil
	})}
	s.chatClient = s.httpClient
	for _, route := range []string{"/api/v1/system", "/api/v1/settings", "/api/v1/openapi", "/api/v1/services", "/api/v1/config", "/api/v1/files/config", "/api/v1/backups"} {
		t.Run(route, func(t *testing.T) {
			r := secureRequest("GET", route)
			r.Header.Set("Authorization", "Bearer "+testAdminToken)
			w := httptest.NewRecorder()
			s.routes().ServeHTTP(w, r)
			if w.Code != 200 {
				t.Fatalf("read route returned %d: %s", w.Code, w.Body.String())
			}
		})
	}
	for _, tc := range []struct {
		method, path, body string
		status             int
	}{
		{"GET", "/", "", 200}, {"HEAD", "/", "", 200}, {"GET", "/missing", "", 200}, {"POST", "/", "", 405},
		{"GET", "/api/v1/missing", "", 404}, {"GET", "/api/v1/files/missing", "", 404},
		{"POST", "/api/v1/chat", `{"text":"synthetic question","room":"test"}`, 200},
		{"POST", "/api/v1/chat", `{"text":""}`, 400}, {"POST", "/api/v1/chat", "invalid", 400},
		{"POST", "/api/v1/services/missing/start", "", 404}, {"POST", "/api/v1/services/homecortex-core/start", "", 409}, {"POST", "/api/v1/services/homecortex-core/invalid", "", 400},
	} {
		r := secureRequest(tc.method, tc.path)
		r.Body = io.NopCloser(strings.NewReader(tc.body))
		r.Header.Set("Authorization", "Bearer "+testAdminToken)
		w := httptest.NewRecorder()
		s.routes().ServeHTTP(w, r)
		if w.Code != tc.status {
			t.Errorf("%s %s returned %d: %s", tc.method, tc.path, w.Code, w.Body.String())
		}
	}
}

func TestRestoredSettingsRejectsInvalidDocumentsAndRequests(t *testing.T) {
	for _, input := range []string{"[list]", "llm: [", "llm: {}\n---\nlanguage: en", "language: fr\nlanguage: en"} {
		if _, err := parseConfig([]byte(input)); err == nil {
			t.Fatal("invalid YAML document accepted")
		}
	}
	for _, body := range []string{"{}", `{"changes":{}}`, `{"changes":{"language":"en"},"unknown":true}`, `{"changes":{"language":"en"}} {}`, `{"changes":{"language":"xx"}}`, `{"changes":{"unknown.field":1}}`} {
		s, _ := settingsServer(t)
		current := settingsCall(s, "GET", "", "")
		w := settingsCall(s, "PATCH", body, current.Header().Get("ETag"))
		if w.Code < 400 {
			t.Fatalf("invalid settings accepted: %s", body)
		}
	}
	s, path := settingsServer(t)
	if err := os.Remove(path); err != nil {
		t.Fatal(err)
	}
	if w := settingsCall(s, "GET", "", ""); w.Code != 404 {
		t.Fatal("missing configuration accepted")
	}
	if err := os.WriteFile(path, []byte("[invalid]"), 0o600); err != nil {
		t.Fatal(err)
	}
	if w := settingsCall(s, "GET", "", ""); w.Code != 422 {
		t.Fatal("invalid configuration accepted")
	}
}
