// Module name: HomeCortex telemetry verification
// Author: Emmanuel COLUSSI
// Description: Verifies private OTLP transport, sanitized attributes and streaming behavior.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package main

import (
	"context"
	"encoding/pem"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"go.opentelemetry.io/otel/attribute"
	sdkmetric "go.opentelemetry.io/otel/sdk/metric"
	"go.opentelemetry.io/otel/sdk/metric/metricdata"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/sdk/trace/tracetest"
)

func telemetryEnvironment(t *testing.T) map[string]string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "authorization")
	if err := os.WriteFile(path, []byte("Basic c3ludGhldGljOnRlc3Q="), 0o600); err != nil {
		t.Fatal(err)
	}
	return map[string]string{"HOME_CORTEX_TELEMETRY_ENABLED": "true", "HOME_CORTEX_TELEMETRY_ENDPOINT": "https://127.0.0.1/api/default", "HOME_CORTEX_TELEMETRY_AUTH_FILE": path}
}

func TestTelemetryConfigurationFailsClosed(t *testing.T) {
	for _, value := range []string{"", "false", "0"} {
		observed, err := startTelemetry(context.Background(), func(string) string { return value })
		if err != nil || observed != nil {
			t.Fatal("disabled telemetry initialized an exporter")
		}
	}
	for _, endpoint := range []string{"http://localhost/api/default", "://bad", "https://user:secret@localhost/api/default", "https://localhost/api/default?secret=value", "https://localhost/api/default#secret", "https://localhost/api/%2f", "https://localhost/", "https://localhost/api/a-b", "https://localhost/api/"} {
		env := telemetryEnvironment(t)
		env["HOME_CORTEX_TELEMETRY_ENDPOINT"] = endpoint
		if _, err := startTelemetry(context.Background(), func(k string) string { return env[k] }); err == nil || strings.Contains(err.Error(), "secret") {
			t.Fatalf("unsafe endpoint accepted or disclosed: %s", endpoint)
		}
	}
	for _, item := range []struct{ key, value string }{{"HOME_CORTEX_TELEMETRY_ENABLED", "maybe"}, {"HOME_CORTEX_TELEMETRY_AUTH_FILE", "missing"}, {"HOME_CORTEX_TELEMETRY_CA_FILE", "missing"}} {
		env := telemetryEnvironment(t)
		env[item.key] = item.value
		if _, err := startTelemetry(context.Background(), func(k string) string { return env[k] }); err == nil {
			t.Fatal("invalid configuration accepted")
		}
	}
}

func TestTelemetryCredentialPermissionsAndFormat(t *testing.T) {
	env := telemetryEnvironment(t)
	path := env["HOME_CORTEX_TELEMETRY_AUTH_FILE"]
	for _, content := range []string{"secret", "Basic abc\nInjected: value", strings.Repeat("a", 4097)} {
		if err := os.WriteFile(path, []byte(content), 0o600); err != nil {
			t.Fatal(err)
		}
		if _, err := readTelemetryAuthorization(path); err == nil || strings.Contains(err.Error(), content) {
			t.Fatal("unsafe credential accepted or disclosed")
		}
	}
	if err := os.Chmod(path, 0o644); err != nil {
		t.Fatal(err)
	}
	if _, err := readTelemetryAuthorization(path); err == nil {
		t.Fatal("public credential file accepted")
	}
	link := path + ".link"
	if err := os.Symlink(path, link); err != nil {
		t.Fatal(err)
	}
	if _, err := readTelemetryAuthorization(link); err == nil {
		t.Fatal("symbolic link accepted")
	}
}

func TestTelemetryPreservesStreamingAndRedactsPrivateData(t *testing.T) {
	exporter := tracetest.NewInMemoryExporter()
	tp := sdktrace.NewTracerProvider(sdktrace.WithSyncer(exporter))
	reader := sdkmetric.NewManualReader()
	mp := sdkmetric.NewMeterProvider(sdkmetric.WithReader(reader))
	observations := newTelemetry(tp, mp)
	paths := []string{"/api/v1/files/private", "/api/v1/backups/private/restore", "/api/v1/services/private/restart", "/api/v1/ollama/model/load", "/api/v1/ollama/models/private", "/api/v1/ollama/models", "/api/v1/chat", "/unknown/private"}
	for _, path := range paths {
		handler := observations.middleware(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if _, ok := w.(http.Flusher); !ok {
				t.Fatal("streaming capability lost")
			}
			if err := http.NewResponseController(w).Flush(); err != nil {
				t.Fatal(err)
			}
			if _, err := w.Write([]byte("private reply")); err != nil {
				t.Fatal(err)
			}
		}))
		request := httptest.NewRequest("GET", "https://localhost"+path+"?token=private", strings.NewReader("private transcript"))
		request.Header.Set("Authorization", "Bearer private")
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, request)
		if !w.Flushed || w.Body.String() != "private reply" {
			t.Fatal("response changed")
		}
	}
	observations.middleware(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(503) })).ServeHTTP(httptest.NewRecorder(), httptest.NewRequest("CUSTOM_PRIVATE", "/api/v1/system", nil))
	observations.middleware(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {})).ServeHTTP(httptest.NewRecorder(), httptest.NewRequest("GET", "/", nil))
	spans := exporter.GetSpans()
	if len(spans) != len(paths)+2 {
		t.Fatal("missing request spans")
	}
	for _, span := range spans {
		if strings.Contains(span.Name, "private") {
			t.Fatal("private span name")
		}
		for _, attr := range span.Attributes {
			if strings.Contains(attr.Value.String(), "private") {
				t.Fatal("private attribute")
			}
		}
	}
	var data metricdata.ResourceMetrics
	if err := reader.Collect(context.Background(), &data); err != nil {
		t.Fatal(err)
	}
	points := data.ScopeMetrics[0].Metrics[0].Data.(metricdata.Histogram[float64]).DataPoints
	if len(points) == 0 {
		t.Fatal("no request metrics")
	}
	for _, point := range points {
		for _, attr := range point.Attributes.ToSlice() {
			if attr.Key == attribute.Key("url.full") || strings.Contains(attr.Value.String(), "private") {
				t.Fatal("private metric")
			}
		}
	}
	if err := observations.shutdown(context.Background()); err != nil {
		t.Fatal(err)
	}
	var disabled *telemetry
	if err := disabled.shutdown(context.Background()); err != nil {
		t.Fatal(err)
	}
	called := false
	disabled.middleware(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { called = true })).ServeHTTP(httptest.NewRecorder(), httptest.NewRequest("GET", "/", nil))
	if !called {
		t.Fatal("disabled telemetry changed routing")
	}
}

func TestTelemetryExportsVerifiedHTTPSWithoutRedirects(t *testing.T) {
	var mu sync.Mutex
	received := map[string]int{}
	var payloads [][]byte
	redirect := false
	collector := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Basic c3ludGhldGljOnRlc3Q=" || r.Header.Get("stream-name") != "homecortex_control" {
			t.Error("incorrect export headers")
		}
		data, err := io.ReadAll(r.Body)
		if err != nil {
			t.Error(err)
		}
		mu.Lock()
		received[r.URL.Path]++
		payloads = append(payloads, data)
		shouldRedirect := redirect
		mu.Unlock()
		if shouldRedirect {
			w.Header().Set("Location", "/credential-target")
			w.WriteHeader(http.StatusTemporaryRedirect)
			return
		}
		w.Header().Set("Content-Type", "application/x-protobuf")
	}))
	defer collector.Close()
	env := telemetryEnvironment(t)
	env["HOME_CORTEX_TELEMETRY_ENDPOINT"] = collector.URL + "/api/default"
	ca := filepath.Join(t.TempDir(), "ca.crt")
	if err := os.WriteFile(ca, pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: collector.Certificate().Raw}), 0o600); err != nil {
		t.Fatal(err)
	}
	env["HOME_CORTEX_TELEMETRY_CA_FILE"] = ca
	observed, err := startTelemetry(context.Background(), func(k string) string { return env[k] })
	if err != nil {
		t.Fatal(err)
	}
	observed.middleware(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_, err := w.Write([]byte("private"))
		if err != nil {
			t.Error(err)
		}
	})).ServeHTTP(httptest.NewRecorder(), httptest.NewRequest("GET", "/api/v1/system?private=yes", nil))
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if err := observed.shutdown(ctx); err != nil {
		t.Fatal(err)
	}
	mu.Lock()
	if received["/api/default/v1/metrics"] != 1 {
		t.Error("metrics were not exported")
	}
	for _, data := range payloads {
		if strings.Contains(string(data), "private") {
			t.Error("private payload")
		}
	}
	mu.Unlock()
	withoutCA := telemetryEnvironment(t)
	withoutCA["HOME_CORTEX_TELEMETRY_ENDPOINT"] = collector.URL + "/api/default"
	untrusted, err := startTelemetry(context.Background(), func(k string) string { return withoutCA[k] })
	if err != nil {
		t.Fatal(err)
	}
	untrusted.middleware(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {})).ServeHTTP(httptest.NewRecorder(), httptest.NewRequest("GET", "/", nil))
	if err := untrusted.shutdown(ctx); err == nil {
		t.Fatal("untrusted collector certificate accepted")
	}
	mu.Lock()
	redirect = true
	mu.Unlock()
	redirected, err := startTelemetry(context.Background(), func(k string) string { return env[k] })
	if err != nil {
		t.Fatal(err)
	}
	redirected.middleware(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {})).ServeHTTP(httptest.NewRecorder(), httptest.NewRequest("GET", "/", nil))
	if err := redirected.shutdown(ctx); err == nil {
		t.Fatal("collector redirect accepted")
	}
	mu.Lock()
	defer mu.Unlock()
	if received["/credential-target"] != 0 {
		t.Fatal("credentials forwarded through redirect")
	}
}
