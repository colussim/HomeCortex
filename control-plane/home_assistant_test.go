// Module name: HomeCortex Home Assistant observation verification
// Author: Emmanuel COLUSSI
// Description: Verifies scoped trust, certificate failures and protected health requests.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package main

import (
	"context"
	"crypto/tls"
	"encoding/pem"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"go.yaml.in/yaml/v3"
)

func homeAssistantFixture(t *testing.T, base, ca string) *server {
	t.Helper()
	root := t.TempDir()
	if err := os.Mkdir(filepath.Join(root, "config"), 0o700); err != nil {
		t.Fatal(err)
	}
	config, err := yaml.Marshal(map[string]any{"ha": map[string]string{"ca_bundle": ca}})
	if err != nil {
		t.Fatal(err)
	}
	for name, content := range map[string][]byte{
		"config/kira.yaml": config,
		".env":             []byte("HA_URL_C=" + base + "\nHA_TOKEN=synthetic_ha_token\n"),
	} {
		if err := os.WriteFile(filepath.Join(root, name), content, 0o600); err != nil {
			t.Fatal(err)
		}
	}
	return newServer(root, "127.0.0.1:0", "http://127.0.0.1:9")
}

func writeHomeAssistantCA(t *testing.T, path string, service *httptest.Server) {
	t.Helper()
	content := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: service.Certificate().Raw})
	if err := os.WriteFile(path, content, 0o600); err != nil {
		t.Fatal(err)
	}
}

func observeHomeAssistant(s *server) serviceStatus {
	return s.checkService(context.Background(), serviceDefinition{ID: "home-assistant"})
}

func TestHomeAssistantPrivateTrustIsScopedAndRelativeToRuntime(t *testing.T) {
	service := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/api/" || r.Header.Get("Authorization") != "Bearer synthetic_ha_token" {
			t.Error("incorrect authenticated Home Assistant health request")
		}
		w.WriteHeader(http.StatusOK)
	}))
	t.Cleanup(service.Close)
	s := homeAssistantFixture(t, service.URL+"/", "config/ha-ca.pem")
	writeHomeAssistantCA(t, filepath.Join(s.root, "config/ha-ca.pem"), service)
	globalTransport := http.DefaultTransport
	status := observeHomeAssistant(s)
	if !status.Healthy || status.State != "healthy" || status.Error != "" || status.Managed {
		t.Fatalf("trusted Home Assistant not healthy: %+v", status)
	}
	other := s.checkService(context.Background(), serviceDefinition{ID: "other", HealthURL: service.URL})
	if other.Healthy || other.State != "offline" || http.DefaultTransport != globalTransport || s.httpClient.Transport != nil {
		t.Fatal("Home Assistant private trust affected another service or default transport")
	}
	if err := os.Remove(filepath.Join(s.root, "config/ha-ca.pem")); err != nil {
		t.Fatal(err)
	}
	if observeHomeAssistant(s).Healthy {
		t.Fatal("removed configured trust was silently reused")
	}
}

func TestHomeAssistantAbsoluteTrustAndRedirectRejection(t *testing.T) {
	targetCalls := 0
	target := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { targetCalls++ }))
	t.Cleanup(target.Close)
	service := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, target.URL, http.StatusFound)
	}))
	t.Cleanup(service.Close)
	ca := filepath.Join(t.TempDir(), "ca.pem")
	writeHomeAssistantCA(t, ca, service)
	s := homeAssistantFixture(t, service.URL, ca)
	status := observeHomeAssistant(s)
	if status.Healthy || status.State != "degraded" || !strings.Contains(status.Error, "302") || targetCalls != 0 {
		t.Fatalf("Home Assistant redirect was followed or hidden: %+v", status)
	}
	client, err := s.homeAssistantClient(&url.URL{Scheme: "https", Host: "example.invalid"})
	if err != nil {
		t.Fatal(err)
	}
	transport := client.Transport.(*http.Transport)
	if transport.Proxy != nil || !transport.DisableKeepAlives || transport.TLSClientConfig.MinVersion != tls.VersionTLS12 || client.Timeout.Seconds() != 4 {
		t.Fatal("Home Assistant client lost bounded and isolated transport settings")
	}
}

func TestHomeAssistantRejectsUntrustedAndWrongHostCertificates(t *testing.T) {
	service := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusOK) }))
	t.Cleanup(service.Close)
	for _, mode := range []string{"system", "wrong host", "wrong CA", "absent bundle"} {
		t.Run(mode, func(t *testing.T) {
			base, ca := service.URL, "config/ca.pem"
			if mode == "system" {
				ca = ""
			}
			if mode == "wrong host" {
				base = strings.Replace(base, "127.0.0.1", "localhost", 1)
			}
			s := homeAssistantFixture(t, base, ca)
			if mode == "wrong CA" {
				root := t.TempDir()
				if _, _, err := ensureLocalTLS(root); err != nil {
					t.Fatal(err)
				}
				content, err := os.ReadFile(filepath.Join(securityDirectory(root), "ca.crt"))
				if err != nil {
					t.Fatal(err)
				}
				if err := os.WriteFile(filepath.Join(s.root, ca), content, 0o600); err != nil {
					t.Fatal(err)
				}
			} else if ca != "" {
				writeHomeAssistantCA(t, filepath.Join(s.root, ca), service)
			}
			if mode == "absent bundle" {
				if err := os.WriteFile(filepath.Join(s.root, "config/kira.yaml"), []byte("ha: {}\n"), 0o600); err != nil {
					t.Fatal(err)
				}
			}
			status := observeHomeAssistant(s)
			if status.Healthy || status.State != "offline" || status.Error == "" {
				t.Fatalf("invalid certificate accepted: %+v", status)
			}
		})
	}
}

func TestHomeAssistantRejectsInvalidConfigurationBeforeSendingCredentials(t *testing.T) {
	calls := 0
	service := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { calls++ }))
	t.Cleanup(service.Close)
	for _, base := range []string{service.URL, "https://user:secret@example.invalid", "https://example.invalid?query=secret", "https://example.invalid#fragment", "://invalid"} {
		s := homeAssistantFixture(t, base, "")
		status := observeHomeAssistant(s)
		if status.Healthy || status.State != "offline" || strings.Contains(status.Error, "secret") {
			t.Fatalf("invalid URL accepted or disclosed: %+v", status)
		}
	}
	if calls != 0 {
		t.Fatal("credentials were sent over plaintext")
	}
	for _, config := range []string{"ha: [", "ha: 1", "ha:\n  ca_bundle: 5", "ha:\n  ca_bundle: null", "ha:\n  ca_bundle: missing.pem", "ha:\n  ca_bundle: config/invalid.pem"} {
		s := homeAssistantFixture(t, "https://example.invalid", "")
		if err := os.WriteFile(filepath.Join(s.root, "config/kira.yaml"), []byte(config), 0o600); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(s.root, "config/invalid.pem"), []byte("invalid certificate"), 0o600); err != nil {
			t.Fatal(err)
		}
		if status := observeHomeAssistant(s); status.Healthy || status.State != "offline" {
			t.Fatalf("invalid trust configuration accepted: %+v", status)
		}
	}
	s := homeAssistantFixture(t, "https://example.invalid", "")
	if err := os.Remove(filepath.Join(s.root, "config/kira.yaml")); err != nil {
		t.Fatal(err)
	}
	if observeHomeAssistant(s).Healthy {
		t.Fatal("missing TLS configuration accepted")
	}
	unconfigured := newServer(t.TempDir(), "127.0.0.1:0", "http://127.0.0.1:9")
	if observeHomeAssistant(unconfigured).State != "unconfigured" {
		t.Fatal("missing Home Assistant URL was not distinguished")
	}
}

func TestHomeAssistantContextCancellationAndAuthenticationFailure(t *testing.T) {
	service := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusUnauthorized)
		if _, err := io.WriteString(w, "Unauthorized"); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(service.Close)
	s := homeAssistantFixture(t, service.URL, "config/ca.pem")
	writeHomeAssistantCA(t, filepath.Join(s.root, "config/ca.pem"), service)
	if status := observeHomeAssistant(s); status.Healthy || status.State != "degraded" || !strings.Contains(status.Error, "401") {
		t.Fatalf("authentication failure hidden: %+v", status)
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if status := s.checkService(ctx, serviceDefinition{ID: "home-assistant"}); status.Healthy || status.State != "offline" {
		t.Fatalf("cancelled observation succeeded: %+v", status)
	}
}
