// Module name: HomeCortex Control Plane
// Author: Emmanuel COLUSSI
// Description: Provides main behavior.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT
package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/tls"
	"embed"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"go.opentelemetry.io/otel"
	"io"
	"io/fs"
	"log/slog"
	"mime"
	"net"
	"net/http"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
)

//go:embed web/dist/*
var webFiles embed.FS

type serviceDefinition struct {
	ID          string `json:"id"`
	Name        string `json:"name"`
	HealthURL   string `json:"health_url,omitempty"`
	Managed     bool   `json:"managed"`
	ManagerID   string `json:"-"`
	LogFile     string `json:"-"`
	Description string `json:"description"`
}

type serviceStatus struct {
	serviceDefinition
	State       string         `json:"state"`
	Healthy     bool           `json:"healthy"`
	LatencyMS   int64          `json:"latency_ms,omitempty"`
	LastChecked time.Time      `json:"last_checked"`
	Details     map[string]any `json:"details,omitempty"`
	Error       string         `json:"error,omitempty"`
}

type server struct {
	root       string
	addr       string
	coreURL    string
	httpClient *http.Client
	chatClient *http.Client
	services   []serviceDefinition
	mu         sync.RWMutex
	cache      map[string]serviceStatus
	resourceMu sync.Mutex
	lastNetAt  time.Time
	lastNetIn  uint64
	lastNetOut uint64
	lastDiskAt time.Time
	lastDisk   uint64
	configMu   sync.Mutex
	speechMu   sync.Mutex
	auth       *adminAuth
	webDir     string
	allowLAN   bool
	models     *modelOperations
}

func main() {
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	if err := runControlPlane(ctx, newServer); err != nil {
		slog.Error("Control Plane stopped", "error", err)
		os.Exit(1)
	}
}

func runControlPlane(parent context.Context, factory func(string, string, string) *server) error {
	defaultRoot := os.Getenv("HOME_CORTEX_ROOT")
	if defaultRoot == "" {
		home, _ := os.UserHomeDir()
		defaultRoot = filepath.Join(home, "Library", "Application Support", "HomeCortex")
	}

	root := flag.String("root", defaultRoot, "HomeCortex runtime root")
	addr := flag.String("addr", "127.0.0.1:3210", "Control Plane listen address")
	coreURL := flag.String("core-url", "http://127.0.0.1:8000", "Kira Core URL")
	tlsCert := flag.String("tls-cert", "", "TLS certificate chain (default: generated local certificate)")
	tlsKey := flag.String("tls-key", "", "TLS private key")
	webDir := flag.String("web-dir", "", "Read built dashboard assets from this directory during development")
	allowLAN := flag.Bool("allow-lan", false, "Allow private LAN clients with a specific private listen IP and supplied TLS certificates")
	flag.Parse()
	host, _, err := net.SplitHostPort(*addr)
	listenIP := net.ParseIP(host)
	if err != nil || listenIP == nil || !listenIP.IsLoopback() && (!*allowLAN || !listenIP.IsPrivate() || listenIP.IsUnspecified()) {
		return errors.New("control plane requires loopback or an explicitly enabled private LAN address")
	}
	if *allowLAN && (*tlsCert == "" || *tlsKey == "") {
		return errors.New("LAN access requires supplied TLS certificate and key")
	}
	token, err := loadAdminToken(*root)
	if err != nil {
		return err
	}
	if (*tlsCert == "") != (*tlsKey == "") {
		return errors.New("provide both TLS certificate and key")
	}
	if *tlsCert == "" {
		*tlsCert, *tlsKey, err = ensureLocalTLS(*root)
		if err != nil {
			return err
		}
	}

	s := factory(*root, *addr, strings.TrimRight(*coreURL, "/"))
	defer s.models.close()
	s.auth = newAdminAuth(token)
	s.webDir = *webDir
	s.allowLAN = *allowLAN
	ctx, cancel := context.WithCancel(parent)
	defer cancel()
	var lastTelemetryError atomic.Int64
	otel.SetErrorHandler(otel.ErrorHandlerFunc(func(error) {
		now := time.Now().Unix()
		previous := lastTelemetryError.Load()
		if now-previous >= 60 && lastTelemetryError.CompareAndSwap(previous, now) {
			slog.Warn("Telemetry export failed. Check collector reachability and credentials")
		}
	}))
	observations, err := startTelemetry(ctx, os.Getenv)
	if err != nil {
		return err
	}
	defer func() {
		deadline, done := context.WithTimeout(context.Background(), 10*time.Second)
		defer done()
		if err := observations.shutdown(deadline); err != nil {
			slog.Warn("Telemetry shutdown incomplete")
		}
	}()
	go s.healthLoop(ctx)

	slog.Info("HomeCortex Control Plane listening", "url", "https://"+*addr, "security_directory", securityDirectory(*root))
	httpServer := &http.Server{Addr: *addr, Handler: observations.middleware(s.routes()), ReadHeaderTimeout: 5 * time.Second, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 16 << 10, TLSConfig: &tls.Config{MinVersion: tls.VersionTLS12}}
	go func() {
		<-ctx.Done()
		deadline, done := context.WithTimeout(context.Background(), 5*time.Second)
		defer done()
		if err := httpServer.Shutdown(deadline); err != nil {
			slog.Warn("Control Plane shutdown exceeded its deadline")
			if err := httpServer.Close(); err != nil {
				slog.Warn("Control Plane connections could not close")
			}
		}
	}()
	err = httpServer.ListenAndServeTLS(*tlsCert, *tlsKey)
	cancel()
	if errors.Is(err, http.ErrServerClosed) {
		return nil
	}
	return err
}

func newServer(root, addr, coreURL string) *server {
	manageCore := os.Getenv("HOME_CORTEX_DISABLE_SERVICE_MANAGEMENT") != "1"
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = nil
	s := &server{
		root:       root,
		addr:       addr,
		coreURL:    coreURL,
		httpClient: &http.Client{Timeout: 4 * time.Second},
		chatClient: &http.Client{Timeout: 2 * time.Minute, Transport: transport, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }},
		cache:      make(map[string]serviceStatus),
		services: []serviceDefinition{
			{
				ID: "homecortex-core", Name: "Kira Core", HealthURL: coreURL + "/health",
				Managed: manageCore, ManagerID: "io.homecortex.core",
				LogFile: "logs/core.log", Description: "Voice pipeline, Home Assistant and memory",
			},
			{
				ID: "ollama", Name: "Ollama", HealthURL: "http://127.0.0.1:11434/api/tags",
				Managed: false, Description: "Local LLM inference engine",
			},
			{
				ID: "home-assistant", Name: "Home Assistant",
				Managed: false, Description: "Observed home automation platform",
			},
		},
	}
	s.models = newModelOperations(s)
	return s
}

func (s *server) routes() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /api/v1/system", s.handleSystem)
	mux.HandleFunc("GET /api/v1/settings", s.handleSettings)
	mux.HandleFunc("PATCH /api/v1/settings", s.handleSettings)
	mux.HandleFunc("GET /api/v1/openapi", s.handleOpenAPI)
	mux.HandleFunc("GET /api/v1/services", s.handleServices)
	mux.HandleFunc("POST /api/v1/services/{id}/{action}", s.handleServiceAction)
	mux.HandleFunc("GET /api/v1/events", s.handleEvents)
	mux.HandleFunc("GET /api/v1/logs/stream", s.handleLogs)
	mux.HandleFunc("GET /api/v1/config", s.handleGetConfig)
	mux.HandleFunc("PUT /api/v1/config", s.handlePutConfig)
	mux.HandleFunc("GET /api/v1/files/{id}", s.handleGetEditableFile)
	mux.HandleFunc("PUT /api/v1/files/{id}", s.handlePutEditableFile)
	mux.HandleFunc("GET /api/v1/ollama/model", s.handleOllamaModel)
	mux.HandleFunc("POST /api/v1/ollama/model/{action}", s.handleOllamaModelAction)
	mux.HandleFunc("GET /api/v1/ollama/models", s.handleModelLibrary)
	mux.HandleFunc("POST /api/v1/ollama/models/{action}", s.handleModelOperation)
	mux.HandleFunc("POST /api/v1/ollama/models/cancel", s.handleCancelModelDownload)
	mux.HandleFunc("GET /api/v1/diagnostics", s.handleDiagnostics)
	mux.HandleFunc("GET /api/v1/resources", s.handleResources)
	mux.HandleFunc("GET /api/v1/backups", s.handleListBackups)
	mux.HandleFunc("POST /api/v1/backups", s.handleCreateBackup)
	mux.HandleFunc("POST /api/v1/backups/{name}/restore", s.handleRestoreBackup)
	mux.HandleFunc("POST /api/v1/chat", s.handleChat)
	mux.HandleFunc("POST /api/v1/chat/stream", s.handleChatStream)
	mux.HandleFunc("POST /api/v1/chat/speech", s.handleChatSpeech)
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		writeError(w, http.StatusNotFound, "unknown API endpoint")
	})
	root := http.NewServeMux()
	root.Handle("/api/", s.requireAdmin(mux))
	root.HandleFunc("GET /auth/session", s.handleSession)
	root.HandleFunc("POST /auth/session", s.handleSession)
	root.HandleFunc("DELETE /auth/session", s.handleSession)
	root.HandleFunc("/", s.handleWeb)
	return s.securityHeaders(s.localOnly(s.secureTransport(root)))
}

func (s *server) handleSystem(w http.ResponseWriter, _ *http.Request) {
	host, _ := os.Hostname()
	writeJSON(w, http.StatusOK, map[string]any{
		"hostname":   host,
		"os":         runtime.GOOS,
		"arch":       runtime.GOARCH,
		"root":       s.root,
		"local_only": !s.allowLAN,
		"version":    "1.2.1",
		"time":       time.Now(),
	})
}

func (s *server) handleServices(w http.ResponseWriter, r *http.Request) {
	statuses := s.refreshHealth(r.Context())
	writeJSON(w, http.StatusOK, map[string]any{"services": statuses})
}

func (s *server) handleServiceAction(w http.ResponseWriter, r *http.Request) {
	id, action := r.PathValue("id"), r.PathValue("action")
	if action != "start" && action != "stop" && action != "restart" {
		writeError(w, http.StatusBadRequest, "unsupported action")
		return
	}
	definition, ok := s.findService(id)
	if !ok {
		writeError(w, http.StatusNotFound, "unknown service")
		return
	}
	if !definition.Managed {
		writeError(w, http.StatusConflict, "service is observed but not managed")
		return
	}
	if err := manageService(r.Context(), definition, action); err != nil {
		writeError(w, http.StatusBadGateway, err.Error())
		return
	}
	writeJSON(w, http.StatusAccepted, map[string]string{"status": "accepted", "action": action})
}

func manageService(ctx context.Context, service serviceDefinition, action string) error {
	var command *exec.Cmd
	switch runtime.GOOS {
	case "darwin":
		uid := strconv.Itoa(os.Getuid())
		domain := "gui/" + uid + "/" + service.ManagerID
		switch action {
		case "start", "restart":
			// A stopped service is booted out of launchd, so it must be loaded again.
			if !launchAgentLoaded(ctx, domain) {
				return bootstrapLaunchAgent(ctx, uid, service.ManagerID)
			}
			if action == "start" {
				command = exec.CommandContext(ctx, "launchctl", "kickstart", domain)
			} else {
				command = exec.CommandContext(ctx, "launchctl", "kickstart", "-k", domain)
			}
		case "stop":
			// The agent has KeepAlive: a SIGTERM would be followed by an immediate
			// respawn, so the job is unloaded instead.
			command = exec.CommandContext(ctx, "launchctl", "bootout", domain)
		}
	case "linux":
		command = exec.CommandContext(ctx, "systemctl", action, service.ID+".service")
	default:
		return fmt.Errorf("service management is unsupported on %s", runtime.GOOS)
	}
	output, err := command.CombinedOutput()
	if err != nil {
		return fmt.Errorf("%s: %s", err, strings.TrimSpace(string(output)))
	}
	return nil
}

func (s *server) handleEvents(w http.ResponseWriter, r *http.Request) {
	flusher, ok := w.(http.Flusher)
	if !ok {
		writeError(w, http.StatusInternalServerError, "streaming unsupported")
		return
	}
	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-cache")
	w.Header().Set("Connection", "keep-alive")

	ticker := time.NewTicker(5 * time.Second)
	defer ticker.Stop()
	for {
		if s.auth != nil && !s.auth.authenticated(r) {
			return
		}
		statuses := s.refreshHealth(r.Context())
		payload, _ := json.Marshal(map[string]any{"services": statuses, "time": time.Now()})
		if _, err := fmt.Fprintf(w, "event: services\ndata: %s\n\n", payload); err != nil {
			return
		}
		flusher.Flush()
		select {
		case <-r.Context().Done():
			return
		case <-ticker.C:
		}
	}
}

func (s *server) handleLogs(w http.ResponseWriter, r *http.Request) {
	id := r.URL.Query().Get("service")
	if id == "" {
		id = "homecortex-core"
	}
	definition, ok := s.findService(id)
	if !ok || definition.LogFile == "" {
		writeError(w, http.StatusNotFound, "no file log is configured for this service")
		return
	}
	logFile := definition.LogFile
	if r.URL.Query().Get("stream") == "error" {
		logFile = strings.TrimSuffix(logFile, ".log") + ".error.log"
	}
	path := filepath.Join(s.root, logFile)
	if !pathWithinRoot(s.root, path) {
		writeError(w, http.StatusBadRequest, "invalid log path")
		return
	}

	flusher, ok := w.(http.Flusher)
	if !ok {
		writeError(w, http.StatusInternalServerError, "streaming unsupported")
		return
	}
	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-cache")

	// Start with the last tailLogBytes only: the first (possibly partial) line is dropped.
	var offset int64
	skipPartial := false
	if info, err := os.Stat(path); err == nil && info.Size() > tailLogBytes {
		offset = info.Size() - tailLogBytes
		skipPartial = true
	}
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()
	for {
		if s.auth != nil && !s.auth.authenticated(r) {
			return
		}
		file, err := os.Open(path)
		if err == nil {
			info, statErr := file.Stat()
			if statErr == nil {
				if info.Size() < offset {
					offset = 0
				}
				_, _ = file.Seek(offset, io.SeekStart)
				scanner := bufio.NewScanner(file)
				scanner.Buffer(make([]byte, 0, 64*1024), 1<<20)
				for scanner.Scan() {
					if skipPartial {
						skipPartial = false
						continue
					}
					data, _ := json.Marshal(map[string]string{"line": maskSecrets(scanner.Text())})
					if _, err := fmt.Fprintf(w, "data: %s\n\n", data); err != nil {
						return
					}
				}
				offset, _ = file.Seek(0, io.SeekCurrent)
			}
			_ = file.Close()
			flusher.Flush()
		}
		select {
		case <-r.Context().Done():
			return
		case <-ticker.C:
		}
	}
}

func (s *server) handleGetConfig(w http.ResponseWriter, r *http.Request) {
	r.SetPathValue("id", "config")
	s.handleGetEditableFile(w, r)
}

func (s *server) handlePutConfig(w http.ResponseWriter, r *http.Request) {
	r.SetPathValue("id", "config")
	s.handlePutEditableFile(w, r)
}

func (s *server) validateYAML(_ context.Context, content string) error {
	doc, err := parseConfig([]byte(content))
	if err != nil {
		return err
	}
	for _, field := range settingFields {
		node, err := configNode(doc, field.Key, false)
		if err != nil {
			return err
		}
		if node == nil {
			continue
		}
		var value any
		if err := node.Decode(&value); err != nil {
			return fmt.Errorf("cannot read %s", field.Key)
		}
		if message := validateSetting(field, value); message != "" {
			return fmt.Errorf("%s %s", field.Key, message)
		}
	}
	return nil
}

func atomicWriteWithBackup(path string, content []byte, mode fs.FileMode) error {
	if existing, err := os.ReadFile(path); err == nil {
		backup := fmt.Sprintf("%s.backup-%s", path, time.Now().Format("20060102-150405.000000000"))
		if err := os.WriteFile(backup, existing, mode); err != nil {
			return err
		}
	}
	temp, err := os.CreateTemp(filepath.Dir(path), ".homecortex-config-*")
	if err != nil {
		return err
	}
	tempPath := temp.Name()
	defer removeTemporary(tempPath)
	if err := temp.Chmod(mode); err != nil {
		_ = temp.Close()
		return err
	}
	if _, err := temp.Write(content); err != nil {
		_ = temp.Close()
		return err
	}
	if err := temp.Sync(); err != nil {
		_ = temp.Close()
		return err
	}
	if err := temp.Close(); err != nil {
		return err
	}
	return os.Rename(tempPath, path)
}

func (s *server) handleChat(w http.ResponseWriter, r *http.Request) {
	s.proxyChat(w, r, false)
}

func (s *server) proxyChat(w http.ResponseWriter, r *http.Request, progressive bool) {
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 1<<20))
	if err != nil {
		writeError(w, http.StatusBadRequest, "invalid request")
		return
	}
	var input struct {
		Text string `json:"text"`
		Room string `json:"room"`
	}
	if err := json.Unmarshal(body, &input); err != nil || strings.TrimSpace(input.Text) == "" || len(input.Text) > 65536 || len(input.Room) > 128 {
		writeError(w, http.StatusBadRequest, "provide a nonempty text of at most 65536 bytes and a room of at most 128 bytes")
		return
	}
	path := "/chat"
	if progressive {
		path += "/stream"
	}
	request, err := http.NewRequestWithContext(r.Context(), http.MethodPost, s.coreURL+path, bytes.NewReader(body))
	if err != nil {
		writeError(w, http.StatusInternalServerError, err.Error())
		return
	}
	request.Header.Set("Content-Type", "application/json")
	if token := s.coreToken(); token != "" {
		request.Header.Set("X-Token", token)
	}
	response, err := s.chatClient.Do(request)
	if err != nil {
		writeError(w, http.StatusBadGateway, "chat runtime is unavailable")
		return
	}
	defer closeResource(response.Body)
	if progressive {
		relayChat(w, response)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(response.StatusCode)
	_, _ = io.Copy(w, response.Body)
}

func (s *server) handleWeb(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		writeError(w, http.StatusMethodNotAllowed, "method not allowed")
		return
	}
	path := strings.TrimPrefix(filepath.Clean(r.URL.Path), "/")
	if path == "." || path == "" {
		path = "index.html"
	}
	content, err := s.readDashboardAsset(path)
	if err != nil {
		content, err = s.readDashboardAsset("index.html")
		if err != nil {
			http.NotFound(w, r)
			return
		}
		path = "index.html"
	}
	if mediaType := mime.TypeByExtension(filepath.Ext(path)); mediaType != "" {
		w.Header().Set("Content-Type", mediaType)
	}
	_, _ = w.Write(content)
}

func (s *server) readDashboardAsset(path string) ([]byte, error) {
	if s.webDir != "" {
		return fs.ReadFile(os.DirFS(s.webDir), path)
	}
	return webFiles.ReadFile("web/dist/" + path)
}

func (s *server) healthLoop(ctx context.Context) {
	ticker := time.NewTicker(10 * time.Second)
	defer ticker.Stop()
	for {
		s.refreshHealth(ctx)
		rotateLogs(s.root)
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}

func (s *server) refreshHealth(ctx context.Context) []serviceStatus {
	definitions := append([]serviceDefinition(nil), s.services...)
	if backend, _, err := configuredLLM(filepath.Join(s.root, "config/kira.yaml")); err == nil && backend == "geniex" {
		definitions = append(definitions, serviceDefinition{
			ID: "geniex", Name: "GenieX · NPU", HealthURL: "http://127.0.0.1:18181/v1/models",
			Managed: false, Description: "Local NPU inference server. Model listing is not an inference test",
		})
	}
	statuses := make([]serviceStatus, 0, len(definitions))
	for _, definition := range definitions {
		status := s.checkService(ctx, definition)
		s.mu.Lock()
		s.cache[definition.ID] = status
		s.mu.Unlock()
		statuses = append(statuses, status)
	}
	return statuses
}

func (s *server) checkService(ctx context.Context, definition serviceDefinition) serviceStatus {
	status := serviceStatus{
		serviceDefinition: definition,
		State:             "unknown", LastChecked: time.Now(),
	}
	healthURL := definition.HealthURL
	if definition.ID == "home-assistant" {
		base := readEnvValue(filepath.Join(s.root, ".env"), "HA_URL_C")
		if base == "" {
			status.State = "unconfigured"
			return status
		}
		healthURL = strings.TrimRight(base, "/") + "/api/"
	}
	if healthURL == "" {
		return status
	}
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, healthURL, nil)
	if err != nil {
		status.State, status.Error = "offline", "invalid service health URL"
		return status
	}
	client := s.httpClient
	if definition.ID == "homecortex-core" {
		if token := s.coreToken(); token != "" {
			request.Header.Set("X-Token", token)
		}
	}
	if definition.ID == "home-assistant" {
		client, err = s.homeAssistantClient(request.URL)
		if err != nil {
			status.State, status.Error = "offline", err.Error()
			return status
		}
		if token := readEnvValue(filepath.Join(s.root, ".env"), "HA_TOKEN"); token != "" {
			request.Header.Set("Authorization", "Bearer "+token)
		}
	}
	start := time.Now()
	response, err := client.Do(request)
	status.LatencyMS = time.Since(start).Milliseconds()
	if err != nil {
		status.State = "offline"
		status.Error = err.Error()
		return status
	}
	defer closeResource(response.Body)
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		status.State = "degraded"
		status.Error = response.Status
		return status
	}
	status.State, status.Healthy = "healthy", true
	if definition.ID == "homecortex-core" {
		var details map[string]any
		if json.NewDecoder(response.Body).Decode(&details) == nil {
			status.Details = details
		}
	}
	return status
}

func (s *server) findService(id string) (serviceDefinition, bool) {
	for _, definition := range s.services {
		if definition.ID == id {
			return definition, true
		}
	}
	return serviceDefinition{}, false
}

func readEnvValue(path, key string) string {
	file, err := os.Open(path)
	if err != nil {
		return ""
	}
	defer closeResource(file)
	scanner := bufio.NewScanner(file)
	for scanner.Scan() {
		line := strings.TrimSpace(scanner.Text())
		if strings.HasPrefix(line, key+"=") {
			return strings.Trim(strings.TrimSpace(strings.TrimPrefix(line, key+"=")), `"'`)
		}
	}
	return ""
}

func (s *server) coreToken() string {
	if token := os.Getenv("KIRA_API_TOKEN"); token != "" {
		return token
	}
	return readEnvValue(filepath.Join(s.root, ".env"), "KIRA_API_TOKEN")
}

func maskSecrets(line string) string {
	for _, marker := range []string{"sk_", "ghp_", "Bearer "} {
		if index := strings.Index(line, marker); index >= 0 {
			end := index + len(marker)
			for end < len(line) && !strings.ContainsRune(" \t\r\n\"'", rune(line[end])) {
				end++
			}
			line = line[:index] + marker + "***" + line[end:]
		}
	}
	return line
}

func pathWithinRoot(root, candidate string) bool {
	relative, err := filepath.Rel(root, candidate)
	return err == nil && relative != ".." && !strings.HasPrefix(relative, ".."+string(filepath.Separator))
}

func (s *server) localOnly(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		host, _, err := net.SplitHostPort(r.RemoteAddr)
		ip := net.ParseIP(host)
		if err != nil || ip == nil || !ip.IsLoopback() && (!s.allowLAN || !ip.IsPrivate()) {
			writeError(w, http.StatusForbidden, "client network is not allowed")
			return
		}
		next.ServeHTTP(w, r)
	})
}

func (s *server) securityHeaders(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("X-Frame-Options", "DENY")
		w.Header().Set("Referrer-Policy", "no-referrer")
		w.Header().Set("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
		w.Header().Set("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'")
		next.ServeHTTP(w, r)
	})
}

func writeJSON(w http.ResponseWriter, status int, value any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(value)
}

func writeError(w http.ResponseWriter, status int, message string) {
	if message == "" {
		message = http.StatusText(status)
	}
	writeJSON(w, status, map[string]string{"error": message})
}
