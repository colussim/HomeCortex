// Module name: HomeCortex Control Plane
// Author: Emmanuel COLUSSI
// Description: Verifies security behavior.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/pem"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

const testAdminToken = "unit-test-token-with-at-least-thirty-two-characters"

func TestSessionInspectionExpirationAndCapacity(t *testing.T) {
	s, _ := settingsServer(t)
	request := secureRequest("GET", "/auth/session")
	w := httptest.NewRecorder()
	s.routes().ServeHTTP(w, request)
	if w.Code != 503 {
		t.Fatal("unconfigured session accepted")
	}
	s.auth = newAdminAuth(testAdminToken)
	w = httptest.NewRecorder()
	s.routes().ServeHTTP(w, request)
	if w.Code != 200 || !strings.Contains(w.Body.String(), `"authenticated":false`) {
		t.Fatal("anonymous inspection is incorrect")
	}
	request.Header.Set("Authorization", "Bearer "+testAdminToken)
	w = httptest.NewRecorder()
	s.routes().ServeHTTP(w, request)
	if w.Code != 200 || !strings.Contains(w.Body.String(), `"authenticated":true`) {
		t.Fatal("authenticated inspection is incorrect")
	}
	request.Header.Del("Authorization")
	key := sha256.Sum256([]byte("expired synthetic session"))
	s.auth.sessions[key] = time.Now().Add(-time.Minute)
	request.AddCookie(&http.Cookie{Name: sessionCookie, Value: "expired synthetic session"})
	if s.auth.authenticated(request) {
		t.Fatal("expired session accepted")
	}
	if _, exists := s.auth.sessions[key]; exists {
		t.Fatal("expired session retained")
	}
	for i := range 64 {
		key := [32]byte{byte(i)}
		s.auth.sessions[key] = time.Now().Add(time.Hour)
	}
	s.auth.sessions[sha256.Sum256([]byte("stale capacity entry"))] = time.Now().Add(-time.Minute)
	request = secureRequest("POST", "/auth/session")
	request.Header.Set("Authorization", "Bearer "+testAdminToken)
	w = httptest.NewRecorder()
	s.routes().ServeHTTP(w, request)
	if w.Code != 429 || len(s.auth.sessions) != 64 {
		t.Fatal("session capacity was not enforced")
	}
}

func TestInvalidPersistedTrustIsRejectedWithoutReplacement(t *testing.T) {
	t.Setenv("HOME_CORTEX_CONTROL_TOKEN", "")
	root := t.TempDir()
	directory := securityDirectory(root)
	if err := os.MkdirAll(directory, 0o700); err != nil {
		t.Fatal(err)
	}
	tokenPath := filepath.Join(directory, "admin.token")
	if err := os.WriteFile(tokenPath, []byte("invalid"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := loadAdminToken(root); err == nil {
		t.Fatal("invalid persisted administrator token accepted")
	}
	certPath := filepath.Join(directory, "server.crt")
	if err := os.WriteFile(certPath, []byte("invalid existing certificate"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, _, err := ensureLocalTLS(root); err == nil {
		t.Fatal("invalid persisted TLS certificate accepted")
	}
	content, err := os.ReadFile(certPath)
	if err != nil || string(content) != "invalid existing certificate" {
		t.Fatal("existing trust was silently replaced")
	}
	if err := privateFile(certPath, []byte("replacement")); err == nil {
		t.Fatal("private file overwritten")
	}
	blocked := filepath.Join(t.TempDir(), "blocked")
	if err := os.WriteFile(blocked, []byte("not a directory"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := loadAdminToken(blocked); err == nil {
		t.Fatal("non directory runtime accepted")
	}
	if _, _, err := ensureLocalTLS(blocked); err == nil {
		t.Fatal("non directory TLS root accepted")
	}
}

func secureRequest(method, path string) *http.Request {
	r := httptest.NewRequest(method, "https://127.0.0.1:3210"+path, nil)
	r.RemoteAddr = "127.0.0.1:51000"
	return r
}

func TestAPIRequiresTLSAndAdministrator(t *testing.T) {
	s, _ := settingsServer(t)
	s.auth = newAdminAuth(testAdminToken)
	tests := []struct {
		name   string
		modify func(*http.Request)
		status int
	}{
		{"anonymous", func(r *http.Request) {}, 401},
		{"wrong token", func(r *http.Request) { r.Header.Set("Authorization", "Bearer incorrect") }, 401},
		{"valid token", func(r *http.Request) { r.Header.Set("Authorization", "Bearer "+testAdminToken) }, 200},
		{"no TLS", func(r *http.Request) { r.TLS = nil }, 426},
		{"remote client", func(r *http.Request) { r.RemoteAddr = "192.0.2.1:51000" }, 403},
		{"malformed client", func(r *http.Request) { r.RemoteAddr = "invalid" }, 403},
		{"DNS rebind", func(r *http.Request) { r.Host = "attacker.example:3210" }, 403},
		{"cross origin", func(r *http.Request) { r.Header.Set("Origin", "https://attacker.example") }, 403},
		{"fetch metadata", func(r *http.Request) { r.Header.Set("Sec-Fetch-Site", "cross-site") }, 403},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			r := secureRequest("GET", "/api/v1/settings")
			tc.modify(r)
			w := httptest.NewRecorder()
			s.routes().ServeHTTP(w, r)
			if w.Code != tc.status {
				t.Fatalf("status %d: %s", w.Code, w.Body.String())
			}
		})
	}
}

func TestBrowserSessionLoginAndRevocation(t *testing.T) {
	s, _ := settingsServer(t)
	s.auth = newAdminAuth(testAdminToken)
	r := secureRequest("POST", "/auth/session")
	r.Header.Set("Authorization", "Bearer "+testAdminToken)
	w := httptest.NewRecorder()
	s.routes().ServeHTTP(w, r)
	if w.Code != 200 {
		t.Fatal(w.Body.String())
	}
	cookies := w.Result().Cookies()
	if len(cookies) != 1 {
		t.Fatal("missing cookie")
	}
	cookie := cookies[0]
	if !cookie.Secure || !cookie.HttpOnly || cookie.SameSite != http.SameSiteStrictMode || cookie.Path != "/" || cookie.Domain != "" {
		t.Fatalf("unsafe cookie: %v", cookie)
	}
	if strings.Contains(w.Body.String(), testAdminToken) {
		t.Fatal("token leaked")
	}
	r = secureRequest("GET", "/api/v1/settings")
	r.AddCookie(cookie)
	w = httptest.NewRecorder()
	s.routes().ServeHTTP(w, r)
	if w.Code != 200 {
		t.Fatal(w.Code)
	}
	r = secureRequest("DELETE", "/auth/session")
	r.AddCookie(cookie)
	w = httptest.NewRecorder()
	s.routes().ServeHTTP(w, r)
	if w.Code != 204 {
		t.Fatal(w.Code)
	}
	r = secureRequest("GET", "/api/v1/settings")
	r.AddCookie(cookie)
	w = httptest.NewRecorder()
	s.routes().ServeHTTP(w, r)
	if w.Code != 401 {
		t.Fatal("revoked cookie accepted")
	}
}

func TestLoginRateLimitAndFailClosed(t *testing.T) {
	s, _ := settingsServer(t)
	s.auth = newAdminAuth(testAdminToken)
	for i := 0; i < 11; i++ {
		r := secureRequest("POST", "/auth/session")
		w := httptest.NewRecorder()
		s.routes().ServeHTTP(w, r)
		expected := 401
		if i == 10 {
			expected = 429
		}
		if w.Code != expected {
			t.Fatal(w.Code)
		}
	}
	s.auth = newAdminAuth("")
	r := secureRequest("GET", "/api/v1/settings")
	w := httptest.NewRecorder()
	s.routes().ServeHTTP(w, r)
	if w.Code != 503 {
		t.Fatal(w.Code)
	}
}

func TestBootstrapTokenAndCertificate(t *testing.T) {
	t.Setenv("HOME_CORTEX_CONTROL_TOKEN", "")
	root := t.TempDir()
	token, err := loadAdminToken(root)
	if err != nil {
		t.Fatal(err)
	}
	again, err := loadAdminToken(root)
	if err != nil || again != token || len(token) < 32 {
		t.Fatal("token was not persisted safely")
	}
	info, err := os.Stat(filepath.Join(securityDirectory(root), "admin.token"))
	if err != nil || info.Mode().Perm() != 0o600 {
		t.Fatal("unsafe token permissions")
	}
	certPath, keyPath, err := ensureLocalTLS(root)
	if err != nil {
		t.Fatal(err)
	}
	pair, err := tls.LoadX509KeyPair(certPath, keyPath)
	if err != nil {
		t.Fatal(err)
	}
	cert, err := x509.ParseCertificate(pair.Certificate[0])
	if err != nil {
		t.Fatal(err)
	}
	caPEM, err := os.ReadFile(filepath.Join(securityDirectory(root), "ca.crt"))
	if err != nil {
		t.Fatal(err)
	}
	block, _ := pem.Decode(caPEM)
	ca, err := x509.ParseCertificate(block.Bytes)
	if err != nil {
		t.Fatal(err)
	}
	pool := x509.NewCertPool()
	pool.AddCert(ca)
	if len(cert.AuthorityKeyId) == 0 || !bytes.Equal(cert.AuthorityKeyId, ca.SubjectKeyId) {
		t.Fatal("leaf must identify its issuing CA for strict TLS verification")
	}
	for _, host := range []string{"localhost", "127.0.0.1", "::1"} {
		if _, err := cert.Verify(x509.VerifyOptions{Roots: pool, DNSName: host}); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := cert.Verify(x509.VerifyOptions{Roots: pool, DNSName: "192.0.2.1"}); err == nil {
		t.Fatal("certificate accepted a remote address")
	}
	if _, _, err := ensureLocalTLS(root); err != nil {
		t.Fatal("certificate cannot be reused", err)
	}
}

func TestPrivateLANRequiresExplicitOptIn(t *testing.T) {
	s, _ := settingsServer(t)
	s.auth = newAdminAuth(testAdminToken)
	s.addr = "192.168.0.49:3210"
	for _, tc := range []struct {
		name, remote, host, origin string
		allow                      bool
		status                     int
	}{
		{"disabled", "192.168.0.10:4000", "192.168.0.49:3210", "", false, 403},
		{"private authenticated", "192.168.0.10:4000", "192.168.0.49:3210", "https://192.168.0.49:3210", true, 200},
		{"public denied", "8.8.8.8:4000", "192.168.0.49:3210", "", true, 403},
		{"different private host", "192.168.0.10:4000", "192.168.0.50:3210", "", true, 403},
		{"cross origin denied", "192.168.0.10:4000", "192.168.0.49:3210", "https://192.168.0.50:3210", true, 403},
	} {
		t.Run(tc.name, func(t *testing.T) {
			s.allowLAN = tc.allow
			r := secureRequest("GET", "/api/v1/settings")
			r.RemoteAddr, r.Host = tc.remote, tc.host
			r.Header.Set("Authorization", "Bearer "+testAdminToken)
			r.Header.Set("Origin", tc.origin)
			w := httptest.NewRecorder()
			s.routes().ServeHTTP(w, r)
			if w.Code != tc.status {
				t.Fatalf("status %d: %s", w.Code, w.Body.String())
			}
		})
	}
}

func TestCoreHealthUsesRuntimeCredential(t *testing.T) {
	t.Setenv("KIRA_API_TOKEN", "isolated-core-token")
	core := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Token") != "isolated-core-token" {
			w.WriteHeader(401)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		if _, err := w.Write([]byte(`{"status":"ok"}`)); err != nil {
			t.Error(err)
		}
	}))
	defer core.Close()
	s, _ := settingsServer(t)
	status := s.checkService(t.Context(), serviceDefinition{ID: "homecortex-core", HealthURL: core.URL})
	if !status.Healthy {
		t.Fatalf("authenticated health failed: %v", status)
	}
}
