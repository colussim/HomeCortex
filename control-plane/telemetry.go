// Module name: HomeCortex Control Plane telemetry
// Author: Emmanuel COLUSSI
// Description: Exports bounded technical observations through verified OTLP HTTPS.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"os"
	"strings"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/exporters/otlp/otlpmetric/otlpmetrichttp"
	"go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracehttp"
	"go.opentelemetry.io/otel/metric"
	sdkmetric "go.opentelemetry.io/otel/sdk/metric"
	"go.opentelemetry.io/otel/sdk/resource"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/trace"
)

type telemetry struct {
	traces   *sdktrace.TracerProvider
	metrics  *sdkmetric.MeterProvider
	tracer   trace.Tracer
	duration metric.Float64Histogram
}

func startTelemetry(ctx context.Context, getenv func(string) string) (*telemetry, error) {
	switch getenv("HOME_CORTEX_TELEMETRY_ENABLED") {
	case "", "0", "false":
		return nil, nil
	case "1", "true":
	default:
		return nil, errors.New("telemetry enabled must be true or false")
	}
	endpoint, err := url.Parse(getenv("HOME_CORTEX_TELEMETRY_ENDPOINT"))
	if err != nil || endpoint.Scheme != "https" || endpoint.Hostname() == "" || endpoint.User != nil || endpoint.RawQuery != "" || endpoint.Fragment != "" || endpoint.RawPath != "" {
		return nil, errors.New("telemetry requires an HTTPS endpoint without credentials, query or fragment")
	}
	parts := strings.Split(strings.Trim(endpoint.Path, "/"), "/")
	if len(parts) != 2 || parts[0] != "api" || !validOrganization(parts[1]) {
		return nil, errors.New("telemetry endpoint must end with /api/organization")
	}
	authorization, err := readTelemetryAuthorization(getenv("HOME_CORTEX_TELEMETRY_AUTH_FILE"))
	if err != nil {
		return nil, err
	}
	pool, err := x509.SystemCertPool()
	if err != nil {
		return nil, errors.New("cannot load system trust for telemetry")
	}
	if path := getenv("HOME_CORTEX_TELEMETRY_CA_FILE"); path != "" {
		content, err := os.ReadFile(path)
		if err != nil || !pool.AppendCertsFromPEM(content) {
			return nil, errors.New("cannot load telemetry certificate authority")
		}
	}
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = nil
	transport.TLSClientConfig = &tls.Config{MinVersion: tls.VersionTLS12, RootCAs: pool}
	client := &http.Client{Transport: transport, Timeout: 5 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	headers := map[string]string{"Authorization": authorization, "stream-name": "homecortex_control"}
	base := strings.TrimRight(endpoint.String(), "/")
	traces, err := otlptracehttp.New(ctx, otlptracehttp.WithEndpointURL(base+"/v1/traces"), otlptracehttp.WithHTTPClient(client), otlptracehttp.WithHeaders(headers), otlptracehttp.WithTimeout(5*time.Second), otlptracehttp.WithRetry(otlptracehttp.RetryConfig{Enabled: false}))
	if err != nil {
		return nil, errors.New("cannot initialize telemetry trace exporter")
	}
	metrics, err := otlpmetrichttp.New(ctx, otlpmetrichttp.WithEndpointURL(base+"/v1/metrics"), otlpmetrichttp.WithHTTPClient(client), otlpmetrichttp.WithHeaders(headers), otlpmetrichttp.WithTimeout(5*time.Second), otlpmetrichttp.WithRetry(otlpmetrichttp.RetryConfig{Enabled: false}))
	if err != nil {
		return nil, errors.Join(errors.New("cannot initialize telemetry metric exporter"), traces.Shutdown(ctx))
	}
	// Explicit resources prevent host names and environment secrets from becoming attributes.
	res := resource.NewWithAttributes("", attribute.String("service.name", "homecortex-control"))
	tp := sdktrace.NewTracerProvider(sdktrace.WithResource(res), sdktrace.WithSampler(sdktrace.AlwaysSample()), sdktrace.WithBatcher(traces, sdktrace.WithMaxQueueSize(256), sdktrace.WithMaxExportBatchSize(64), sdktrace.WithBatchTimeout(5*time.Second), sdktrace.WithExportTimeout(5*time.Second)))
	mp := sdkmetric.NewMeterProvider(sdkmetric.WithResource(res), sdkmetric.WithReader(sdkmetric.NewPeriodicReader(metrics, sdkmetric.WithInterval(30*time.Second), sdkmetric.WithTimeout(5*time.Second))))
	return newTelemetry(tp, mp), nil
}

func validOrganization(value string) bool {
	if value == "" {
		return false
	}
	for _, char := range value {
		if (char < 'a' || char > 'z') && (char < 'A' || char > 'Z') && (char < '0' || char > '9') && char != '_' {
			return false
		}
	}
	return true
}

func readTelemetryAuthorization(path string) (string, error) {
	info, err := os.Lstat(path)
	if err != nil || !info.Mode().IsRegular() || info.Mode().Perm()&0o077 != 0 || info.Size() > 4096 {
		return "", errors.New("telemetry authorization requires a private regular file of at most 4096 bytes")
	}
	content, err := os.ReadFile(path)
	if err != nil {
		return "", errors.New("cannot read telemetry authorization")
	}
	value := strings.TrimSpace(string(content))
	_, basic := strings.CutPrefix(value, "Basic ")
	_, bearer := strings.CutPrefix(value, "Bearer ")
	if (!basic && !bearer) || strings.ContainsAny(value, "\r\n") || len(value) < 16 {
		return "", errors.New("telemetry authorization must contain one Basic or Bearer header")
	}
	return value, nil
}

func newTelemetry(tp *sdktrace.TracerProvider, mp *sdkmetric.MeterProvider) *telemetry {
	// This static instrument definition has no external input and is valid by construction.
	duration, err := mp.Meter("homecortex/control").Float64Histogram("http.server.request.duration", metric.WithUnit("s"), metric.WithExplicitBucketBoundaries(.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10, 30, 120))
	if err != nil {
		panic(fmt.Sprintf("invalid HTTP duration instrument: %v", err))
	}
	return &telemetry{traces: tp, metrics: mp, tracer: tp.Tracer("homecortex/control"), duration: duration}
}

func (t *telemetry) shutdown(ctx context.Context) error {
	if t == nil {
		return nil
	}
	return errors.Join(t.traces.Shutdown(ctx), t.metrics.Shutdown(ctx))
}

type observedResponse struct {
	http.ResponseWriter
	status int
}

func (w *observedResponse) Unwrap() http.ResponseWriter { return w.ResponseWriter }

func (w *observedResponse) WriteHeader(status int) {
	if w.status == 0 && status >= 200 {
		w.status = status
	}
	w.ResponseWriter.WriteHeader(status)
}

func (w *observedResponse) Write(body []byte) (int, error) {
	if w.status == 0 {
		w.WriteHeader(http.StatusOK)
	}
	return w.ResponseWriter.Write(body)
}

func (w *observedResponse) Flush() {
	if w.status == 0 {
		w.WriteHeader(http.StatusOK)
	}
	if err := http.NewResponseController(w.ResponseWriter).Flush(); err != nil {
		return
	}
}

func (t *telemetry) middleware(next http.Handler) http.Handler {
	if t == nil {
		return next
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		started := time.Now()
		ctx, span := t.tracer.Start(r.Context(), "HTTP request", trace.WithSpanKind(trace.SpanKindServer))
		defer span.End()
		observed := &observedResponse{ResponseWriter: w}
		next.ServeHTTP(observed, r.WithContext(ctx))
		status := observed.status
		if status == 0 {
			status = http.StatusOK
		}
		// Never export paths, parameters, headers, bodies, identities or error text.
		route := telemetryRoute(r.URL.Path)
		method := r.Method
		if method != "GET" && method != "POST" && method != "PUT" && method != "PATCH" && method != "DELETE" && method != "HEAD" && method != "OPTIONS" {
			method = "OTHER"
		}
		attrs := []attribute.KeyValue{attribute.String("http.route", route), attribute.String("http.request.method", method), attribute.Int("http.response.status_code", status)}
		span.SetName(method + " " + route)
		span.SetAttributes(attrs...)
		if status >= 500 {
			span.SetStatus(codes.Error, "")
		}
		t.duration.Record(ctx, time.Since(started).Seconds(), metric.WithAttributes(attrs...))
	})
}

func telemetryRoute(path string) string {
	switch path {
	case "/auth/session", "/api/v1/system", "/api/v1/settings", "/api/v1/openapi", "/api/v1/services", "/api/v1/events", "/api/v1/logs/stream", "/api/v1/config", "/api/v1/ollama/model", "/api/v1/ollama/models", "/api/v1/diagnostics", "/api/v1/resources", "/api/v1/backups", "/api/v1/chat", "/api/v1/chat/speech", "/api/v1/chat/stream":
		return path
	}
	parts := strings.Split(path, "/")
	if len(parts) == 5 && strings.HasPrefix(path, "/api/v1/files/") {
		return "/api/v1/files/{id}"
	}
	if len(parts) == 6 && strings.HasPrefix(path, "/api/v1/services/") {
		return "/api/v1/services/{id}/{action}"
	}
	if len(parts) == 6 && strings.HasPrefix(path, "/api/v1/backups/") && parts[5] == "restore" {
		return "/api/v1/backups/{name}/restore"
	}
	if len(parts) == 6 && strings.HasPrefix(path, "/api/v1/ollama/model/") {
		return "/api/v1/ollama/model/{action}"
	}
	if len(parts) == 6 && strings.HasPrefix(path, "/api/v1/ollama/models/") {
		return "/api/v1/ollama/models/{action}"
	}
	return "other"
}
