// Module name: HomeCortex runtime verification
// Author: Emmanuel COLUSSI
// Description: Verifies authenticated HTTPS startup, validation and graceful shutdown.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"flag"
	"io"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func runtimeFlags(t *testing.T, args ...string) {
	t.Helper()
	original, originalArgs := flag.CommandLine, os.Args
	flag.CommandLine = flag.NewFlagSet("control-test", flag.ContinueOnError)
	os.Args = append([]string{"control-test"}, args...)
	t.Cleanup(func() { flag.CommandLine, os.Args = original, originalArgs })
}

func isolatedServer(root, addr, core string) *server {
	s := newServer(root, addr, core)
	s.services = nil
	return s
}

func TestRuntimeRejectsUnsafeStartup(t *testing.T) {
	for _, args := range [][]string{{"--addr", "0.0.0.0:3210"}, {"--addr", "192.168.1.10:3210"}, {"--addr", "invalid"}, {"--allow-lan"}, {"--tls-cert", "missing"}, {"--tls-key", "missing"}, {"--tls-cert", "missing", "--tls-key", "missing"}} {
		t.Run(strings.Join(args, " "), func(t *testing.T) {
			t.Setenv("HOME_CORTEX_TELEMETRY_ENABLED", "false")
			t.Setenv("HOME_CORTEX_CONTROL_TOKEN", testAdminToken)
			runtimeFlags(t, append([]string{"--root", t.TempDir()}, args...)...)
			if err := runControlPlane(context.Background(), isolatedServer); err == nil {
				t.Fatal("unsafe startup accepted")
			}
		})
	}
	t.Run("invalid administrator credential", func(t *testing.T) {
		t.Setenv("HOME_CORTEX_CONTROL_TOKEN", "invalid")
		runtimeFlags(t, "--root", t.TempDir())
		if err := runControlPlane(context.Background(), isolatedServer); err == nil {
			t.Fatal("invalid token accepted")
		}
	})
	t.Run("invalid telemetry configuration", func(t *testing.T) {
		t.Setenv("HOME_CORTEX_CONTROL_TOKEN", testAdminToken)
		t.Setenv("HOME_CORTEX_TELEMETRY_ENABLED", "invalid")
		runtimeFlags(t, "--root", t.TempDir())
		if err := runControlPlane(context.Background(), isolatedServer); err == nil {
			t.Fatal("invalid exporter accepted")
		}
	})
}

func TestRuntimeServesHTTPSAndStopsWithinDeadline(t *testing.T) {
	t.Setenv("HOME_CORTEX_TELEMETRY_ENABLED", "false")
	t.Setenv("HOME_CORTEX_CONTROL_TOKEN", testAdminToken)
	root := t.TempDir()
	if _, _, err := ensureLocalTLS(root); err != nil {
		t.Fatal(err)
	}
	ca, err := os.ReadFile(filepath.Join(securityDirectory(root), "ca.crt"))
	if err != nil {
		t.Fatal(err)
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(ca) {
		t.Fatal("invalid fixture certificate")
	}
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	address := listener.Addr().String()
	if err := listener.Close(); err != nil {
		t.Fatal(err)
	}
	runtimeFlags(t, "--root", root, "--addr", address)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	done := make(chan error, 1)
	go func() { done <- runControlPlane(ctx, isolatedServer) }()
	transport := &http.Transport{TLSClientConfig: &tls.Config{RootCAs: pool, MinVersion: tls.VersionTLS12}}
	defer transport.CloseIdleConnections()
	client := &http.Client{Transport: transport, Timeout: time.Second}
	ready := false
	for deadline := time.Now().Add(5 * time.Second); time.Now().Before(deadline); {
		response, err := client.Get("https://" + address + "/api/v1/system")
		if err == nil {
			closeResource(response.Body)
			if response.StatusCode != http.StatusUnauthorized {
				t.Fatal("anonymous administration accepted")
			}
			ready = true
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	if !ready {
		t.Fatal("HTTPS runtime did not become ready")
	}
	request, err := http.NewRequestWithContext(ctx, "GET", "https://"+address+"/api/v1/system", nil)
	if err != nil {
		t.Fatal(err)
	}
	request.Header.Set("Authorization", "Bearer "+testAdminToken)
	response, err := client.Do(request)
	if err != nil {
		t.Fatal(err)
	}
	content, err := io.ReadAll(response.Body)
	closeResource(response.Body)
	if err != nil || response.StatusCode != 200 || !strings.Contains(string(content), "local_only") {
		t.Fatal("authenticated runtime unavailable")
	}
	cancel()
	select {
	case err := <-done:
		if err != nil {
			t.Fatal(err)
		}
	case <-time.After(7 * time.Second):
		t.Fatal("runtime shutdown exceeded its deadline")
	}
}
