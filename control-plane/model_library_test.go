// Module name: HomeCortex model library verification
// Author: Emmanuel COLUSSI
// Description: Exercises local model operations, concurrency, protection and rollback.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"
)

type modelFixture struct {
	s               *server
	mu              sync.Mutex
	names           []string
	loaded          map[string]int
	profile         modelRuntimeProfile
	pullBody        string
	badPath         string
	badBody         string
	badStatus       int
	restartFailures int
	remote          bool
	pullBlocked     chan struct{}
	deletes         int
}

func libraryFixture(t *testing.T) *modelFixture {
	t.Helper()
	root := t.TempDir()
	if err := os.Mkdir(filepath.Join(root, "config"), 0o700); err != nil {
		t.Fatal(err)
	}
	for name, content := range map[string]string{
		"config/kira.yaml": "# Preserve operator comment\nllm:\n  backend: ollama\n  model: active:latest\n  context_size: 32768\nprivate: retained\n",
		".env":             "KIRA_API_TOKEN=synthetic_core_credential\n",
		"prompt_fr.txt":    "private prompt sentinel",
	} {
		if err := os.WriteFile(filepath.Join(root, name), []byte(content), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	f := &modelFixture{s: newServer(root, "127.0.0.1:0", "http://127.0.0.1:8000"), names: []string{"active:latest", "other:latest"}, loaded: map[string]int{"active:latest": 32768}, profile: modelRuntimeProfile{"ollama", "active:latest", 32768, 100}, pullBody: "{\"status\":\"pulling\",\"total\":100,\"completed\":50}\n{\"status\":\"success\"}\n"}
	f.s.auth = newAdminAuth(testAdminToken)
	f.s.chatClient = &http.Client{Transport: observerTransport(f.roundTrip)}
	f.s.httpClient = f.s.chatClient
	f.s.models.activationSupported = true
	f.s.models.restart = func(ctx context.Context, expected int) error {
		if ctx.Err() != nil {
			return errors.New("model_core_restart_failed")
		}
		config, err := f.s.modelConfiguration()
		if err != nil {
			return err
		}
		f.mu.Lock()
		defer f.mu.Unlock()
		if f.restartFailures > 0 {
			f.restartFailures--
			return errors.New("model_core_restart_failed")
		}
		f.profile = modelRuntimeProfile{"ollama", config.Model, config.Context, f.profile.PID + 1}
		f.loaded = map[string]int{config.Model: config.Context}
		return nil
	}
	t.Cleanup(f.s.models.close)
	return f
}

func (f *modelFixture) roundTrip(r *http.Request) (*http.Response, error) {
	if r.Context().Err() != nil {
		return nil, r.Context().Err()
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	status, body := 200, any(map[string]any{})
	if r.URL.Path == f.badPath {
		return &http.Response{StatusCode: f.badStatus, Body: io.NopCloser(strings.NewReader(f.badBody))}, nil
	}
	var request map[string]any
	if r.Body != nil {
		if err := json.NewDecoder(r.Body).Decode(&request); err != nil {
			return nil, err
		}
	}
	switch r.URL.Path {
	case "/admin/model/status":
		if r.Header.Get("X-Token") != "synthetic_core_credential" {
			return nil, errors.New("missing core authorization")
		}
		body = f.profile
	case "/api/tags":
		models := []map[string]any{}
		for _, name := range f.names {
			models = append(models, map[string]any{"name": name, "digest": "synthetic_digest", "size": 4096, "details": map[string]string{"format": "gguf", "quantization_level": "Q4_K_M"}})
		}
		body = map[string]any{"models": models}
	case "/api/ps":
		models := []map[string]any{}
		for name, size := range f.loaded {
			models = append(models, map[string]any{"name": name, "context_length": size, "size_vram": 8192})
		}
		body = map[string]any{"models": models}
	case "/api/show":
		body = map[string]any{"details": map[string]string{"format": "gguf"}, "remote_host": ""}
		if f.remote {
			body = map[string]any{"details": map[string]string{"format": "gguf"}, "remote_host": "https://remote.invalid"}
		}
	case "/api/generate":
		if request["keep_alive"] == float64(0) {
			delete(f.loaded, request["model"].(string))
		} else {
			options, ok := request["options"].(map[string]any)
			if !ok || options["num_ctx"] != float64(32768) {
				return nil, errors.New("configured context missing from model load")
			}
			f.loaded[request["model"].(string)] = 32768
		}
		body = map[string]any{"done": true}
	case "/api/pull":
		if request["insecure"] != false || request["stream"] != true {
			return nil, errors.New("incorrect download trust settings")
		}
		if f.pullBlocked != nil {
			reader, writer := io.Pipe()
			close(f.pullBlocked)
			go func() {
				<-r.Context().Done()
				if err := writer.CloseWithError(r.Context().Err()); err != nil {
					return
				}
			}()
			return &http.Response{StatusCode: 200, Body: reader}, nil
		}
		if strings.Contains(f.pullBody, `"success"`) {
			f.names = append(f.names, request["model"].(string))
		}
		return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(f.pullBody))}, nil
	case "/api/delete":
		f.deletes++
		remaining := []string{}
		for _, name := range f.names {
			if name != request["model"] {
				remaining = append(remaining, name)
			}
		}
		f.names = remaining
	default:
		return nil, errors.New("unexpected network boundary")
	}
	content, err := json.Marshal(body)
	if err != nil {
		return nil, err
	}
	return &http.Response{StatusCode: status, Body: io.NopCloser(strings.NewReader(string(content)))}, nil
}

func waitModelJob(t *testing.T, s *server) *modelJob {
	t.Helper()
	deadline := time.Now().Add(3 * time.Second)
	for time.Now().Before(deadline) {
		job := s.models.snapshot()
		if job != nil && job.State != "running" {
			return job
		}
		time.Sleep(time.Millisecond)
	}
	t.Fatal("model operation did not finish")
	return nil
}

func modelCall(s *server, method, path, body, revision string) *httptest.ResponseRecorder {
	r := httptest.NewRequest(method, "https://localhost:0"+path, strings.NewReader(body))
	r.RemoteAddr = "127.0.0.1:1234"
	r.Header.Set("Authorization", "Bearer "+testAdminToken)
	if revision != "" {
		r.Header.Set("If-Match", revision)
	}
	w := httptest.NewRecorder()
	s.routes().ServeHTTP(w, r)
	return w
}

func TestModelLibraryReportsActualRuntimeAndProtectsAuthentication(t *testing.T) {
	f := libraryFixture(t)
	w := modelCall(f.s, "GET", "/api/v1/ollama/models", "", "")
	if w.Code != 200 || w.Header().Get("ETag") == "" {
		t.Fatal(w.Code, w.Body.String())
	}
	var response struct {
		Models    []libraryModel      `json:"models"`
		Active    modelRuntimeProfile `json:"active"`
		Operation *modelJob           `json:"operation"`
	}
	if err := json.Unmarshal(w.Body.Bytes(), &response); err != nil {
		t.Fatal(err)
	}
	if len(response.Models) != 2 || !response.Models[0].Active || !response.Models[0].Configured || !response.Models[0].Loaded || response.Models[1].Active || response.Active.PID != 100 || response.Operation != nil {
		t.Fatal("incorrect runtime and configured state")
	}
	r := httptest.NewRequest("GET", "https://localhost:0/api/v1/ollama/models", nil)
	r.RemoteAddr = "127.0.0.1:1"
	w = httptest.NewRecorder()
	f.s.routes().ServeHTTP(w, r)
	if w.Code != 401 {
		t.Fatal("anonymous model access accepted")
	}
	f.badPath, f.badStatus, f.badBody = "/admin/model/status", 503, `{}`
	w = modelCall(f.s, "GET", "/api/v1/ollama/models", "", "")
	if w.Code != 200 || !strings.Contains(w.Body.String(), `"active":null`) {
		t.Fatal("missing runtime presented as active")
	}
	f.badPath, f.badStatus, f.badBody = "/api/tags", 500, `{"error":"private upstream detail"}`
	w = modelCall(f.s, "GET", "/api/v1/ollama/models", "", "")
	if w.Code != 502 || strings.Contains(w.Body.String(), "private upstream") {
		t.Fatal("upstream error leaked or accepted")
	}
}

func TestModelNamesAndMutationBoundaries(t *testing.T) {
	for _, name := range []string{"qwen3.5:35b-a3b", "namespace/model:tag", "library/model", "model"} {
		if !validLocalModel(name) {
			t.Fatal("valid local model rejected", name)
		}
	}
	for _, name := range []string{"", "../model", "https://registry.invalid/model", "registry.invalid/model", "model:cloud", "model;touch-file", "model\n", strings.Repeat("a", 161)} {
		if validLocalModel(name) {
			t.Fatal("unsafe model accepted", name)
		}
	}
	if canonicalModel("library/model") != "model:latest" {
		t.Fatal("incorrect model alias normalization")
	}
	f := libraryFixture(t)
	for _, body := range []string{`{}`, `{"model":""}`, `{"model":"other","extra":true}`, `{"model":"other"}{}`, strings.Repeat("a", 3000)} {
		if w := modelCall(f.s, "POST", "/api/v1/ollama/models/pull", body, ""); w.Code != 400 {
			t.Fatal("invalid mutation accepted", w.Code)
		}
	}
	if w := modelCall(f.s, "POST", "/api/v1/ollama/models/invalid", `{"model":"other"}`, ""); w.Code != 404 {
		t.Fatal("unknown operation accepted")
	}
	if w := modelCall(f.s, "POST", "/api/v1/ollama/models/activate", `{"model":"other"}`, ""); w.Code != 428 {
		t.Fatal("missing revision accepted", w.Code)
	}
	f.s.models.activationSupported = false
	if w := modelCall(f.s, "POST", "/api/v1/ollama/models/activate", `{"model":"other"}`, ""); w.Code != 409 {
		t.Fatal("unsupported activation accepted")
	}
}

func TestModelPullVerifiesCompletionAndSupportsCancellation(t *testing.T) {
	f := libraryFixture(t)
	if w := modelCall(f.s, "POST", "/api/v1/ollama/models/pull", `{"model":"new:latest"}`, ""); w.Code != 202 {
		t.Fatal(w.Body.String())
	}
	job := waitModelJob(t, f.s)
	if job.State != "succeeded" || job.Completed != 50 || job.Total != 100 {
		t.Fatalf("incorrect download result: %+v", job)
	}
	if _, err := f.s.models.start("pull", "new:latest", ""); err != nil {
		t.Fatal(err)
	}
	if job = waitModelJob(t, f.s); job.ErrorCode != "model_already_installed" {
		t.Fatal("installed model update was allowed")
	}
	f.pullBlocked = make(chan struct{})
	if _, err := f.s.models.start("pull", "blocked:latest", ""); err != nil {
		t.Fatal(err)
	}
	<-f.pullBlocked
	if _, err := f.s.models.start("pull", "duplicate", ""); err == nil {
		t.Fatal("concurrent model operation admitted")
	}
	if f.s.models.beginLegacy() {
		t.Fatal("legacy operation raced with a download")
	}
	if w := modelCall(f.s, "POST", "/api/v1/ollama/models/cancel", "", ""); w.Code != 202 {
		t.Fatal(w.Body.String())
	}
	if job = waitModelJob(t, f.s); job.State != "cancelled" {
		t.Fatal("download cancellation not observed")
	}
	if w := modelCall(f.s, "POST", "/api/v1/ollama/models/cancel", "", ""); w.Code != 409 {
		t.Fatal("completed operation was cancelled")
	}
}

func TestInvalidModelStreamsNeverPass(t *testing.T) {
	for _, body := range []string{"", `{"status":"pulling"}`, "invalid\n", "{\"error\":\"private upstream detail\"}\n", "{\"status\":\"success\"}\ninvalid\n", "{\"total\":-1}\n", strings.Repeat("x", 70000)} {
		t.Run(strconv.Itoa(len(body)), func(t *testing.T) {
			f := libraryFixture(t)
			f.pullBody = body
			if _, err := f.s.models.start("pull", "new", ""); err != nil {
				t.Fatal(err)
			}
			job := waitModelJob(t, f.s)
			if job.State != "failed" || strings.Contains(job.ErrorCode, "private upstream") {
				t.Fatalf("invalid stream qualified: %+v", job)
			}
		})
	}
}

func TestModelDeletionProtectsConfiguredRuntimeAndLoadedModels(t *testing.T) {
	for _, mode := range []string{"configured", "runtime", "loaded", "unavailable", "removable"} {
		t.Run(mode, func(t *testing.T) {
			f := libraryFixture(t)
			model := "other:latest"
			switch mode {
			case "configured":
				model = "active:latest"
			case "runtime":
				f.profile.Model = model
			case "loaded":
				f.loaded[model] = 4096
			case "unavailable":
				f.badPath, f.badStatus, f.badBody = "/admin/model/status", 503, `{}`
			}
			config, err := f.s.modelConfiguration()
			if err != nil {
				t.Fatal(err)
			}
			if _, err = f.s.models.start("delete", model, configETag(config.content)); err != nil {
				t.Fatal(err)
			}
			job := waitModelJob(t, f.s)
			if mode == "removable" {
				if job.State != "succeeded" || f.deletes != 1 {
					t.Fatal("unused model not removed", job)
				}
			} else if job.State != "failed" || f.deletes != 0 {
				t.Fatal("protected model deletion attempted", job)
			}
		})
	}
}

func TestModelActivationAndGuardedRollback(t *testing.T) {
	for _, rollback := range []bool{false, true} {
		t.Run(strconv.FormatBool(rollback), func(t *testing.T) {
			f := libraryFixture(t)
			if rollback {
				f.restartFailures = 1
			}
			config, err := f.s.modelConfiguration()
			if err != nil {
				t.Fatal(err)
			}
			w := modelCall(f.s, "POST", "/api/v1/ollama/models/activate", `{"model":"other:latest"}`, configETag(config.content))
			if w.Code != 202 {
				t.Fatal(w.Code, w.Body.String())
			}
			job := waitModelJob(t, f.s)
			current, err := f.s.modelConfiguration()
			if err != nil {
				t.Fatal(err)
			}
			if rollback {
				if job.State != "failed" || job.Rollback != "succeeded" || current.Model != "active:latest" {
					t.Fatalf("rollback did not restore model: %+v", job)
				}
			} else if job.State != "succeeded" || current.Model != "other:latest" || f.profile.Model != "other:latest" {
				t.Fatalf("activation not verified: %+v", job)
			}
			if current.Context != 32768 || !strings.Contains(string(current.content), "private: retained") || !strings.Contains(string(current.content), "Preserve operator comment") {
				t.Fatal("unrelated configuration changed")
			}
			prompt, err := os.ReadFile(filepath.Join(f.s.root, "prompt_fr.txt"))
			if err != nil || string(prompt) != "private prompt sentinel" {
				t.Fatal("prompt changed")
			}
		})
	}
}

func TestModelActivationRejectsMissingRemoteAndStaleSelections(t *testing.T) {
	for _, mode := range []string{"missing", "remote", "stale", "backend", "invalidRuntime"} {
		t.Run(mode, func(t *testing.T) {
			f := libraryFixture(t)
			config, err := f.s.modelConfiguration()
			if err != nil {
				t.Fatal(err)
			}
			model, revision := "other:latest", configETag(config.content)
			switch mode {
			case "missing":
				model = "absent"
			case "remote":
				f.remote = true
			case "stale":
				revision = "outdated"
			case "backend":
				f.profile.Backend = "openai"
			case "invalidRuntime":
				f.profile.PID = 0
			}
			if _, err := f.s.models.start("activate", model, revision); err != nil {
				t.Fatal(err)
			}
			if job := waitModelJob(t, f.s); job.State != "failed" {
				t.Fatalf("unsafe selection passed: %+v", job)
			}
			current, err := f.s.modelConfiguration()
			if err != nil || configETag(current.content) != configETag(config.content) {
				t.Fatal("rejected activation changed configuration")
			}
		})
	}
}

func TestScopedModelRestartVerifiesOwnershipAndProcess(t *testing.T) {
	for _, mode := range []string{"valid", "framework", "fallback", "missing", "badPID", "otherPID", "wrongDirectory", "wrongOwner", "wrongCommand", "wrongPrefix", "invalidIdentity", "probeFailure", "wrongModule", "signalFailure"} {
		t.Run(mode, func(t *testing.T) {
			f := libraryFixture(t)
			signals := 0
			f.s.models.inspect = func(_ context.Context, name string, args ...string) ([]byte, error) {
				executable := filepath.Join(f.s.root, "venv/bin/python")
				if mode == "framework" {
					executable = "/opt/homebrew/Frameworks/Python.app/Contents/MacOS/Python"
				}
				if name == filepath.Join(f.s.root, "venv/bin/python") {
					if len(args) != 2 || args[0] != "-c" || args[1] != modelPythonIdentity {
						t.Fatal("unexpected Python identity command")
					}
					if mode == "probeFailure" {
						return nil, errors.New("unavailable")
					}
					if mode == "invalidIdentity" {
						return []byte("invalid"), nil
					}
					prefix := filepath.Join(f.s.root, "venv")
					if mode == "wrongPrefix" {
						prefix = "/other/venv"
					}
					return json.Marshal(map[string]string{"prefix": prefix, "executable": executable})
				}
				if name == "/bin/launchctl" {
					if mode == "missing" || mode == "fallback" && strings.HasPrefix(args[1], "system/") {
						return nil, errors.New("unavailable")
					}
					pid, dir := "100", f.s.root
					if mode == "badPID" {
						pid = "invalid"
					}
					if mode == "otherPID" {
						pid = "101"
					}
					if mode == "wrongDirectory" {
						dir = "/other"
					}
					return []byte("pid = " + pid + "\nworking directory = " + dir + "\n"), nil
				}
				if args[len(args)-1] == "uid=" {
					if mode == "wrongOwner" {
						return []byte("999999"), nil
					}
					return []byte(strconv.Itoa(os.Getuid())), nil
				}
				if mode == "wrongCommand" {
					return []byte("unrelated-process"), nil
				}
				if mode == "wrongModule" {
					return []byte(executable + " -m uvicorn server:application"), nil
				}
				return []byte(executable + " -m uvicorn server:app --port 8000"), nil
			}
			f.s.models.terminate = func(pid int) error {
				signals++
				if mode == "signalFailure" {
					return errors.New("blocked")
				}
				if pid != 100 {
					t.Error("incorrect signal target")
				}
				return nil
			}
			err := f.s.restartModelCore(context.Background(), 100)
			valid := mode == "valid" || mode == "fallback" || mode == "framework"
			if valid && (err != nil || signals != 1) || !valid && err == nil {
				t.Fatal("incorrect guarded restart result", err, signals)
			}
			if !valid && mode != "signalFailure" && signals != 0 {
				t.Fatal("unsafe process was signalled")
			}
		})
	}
	f := libraryFixture(t)
	f.s.models.activationSupported = false
	if f.s.restartModelCore(context.Background(), 100) == nil {
		t.Fatal("disabled activation restarted core")
	}
}

func TestModelConfigurationAndProtocolFailuresRemainIncomplete(t *testing.T) {
	for _, body := range []string{"invalid: [", "llm: {}", "llm:\n  model: example\n  context_size: 255", "llm:\n  model: example\n  context_size: 131073"} {
		f := libraryFixture(t)
		if err := os.WriteFile(filepath.Join(f.s.root, "config/kira.yaml"), []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
		if _, err := f.s.modelConfiguration(); err == nil {
			t.Fatal("invalid model configuration accepted")
		}
		if w := modelCall(f.s, "GET", "/api/v1/ollama/models", "", ""); w.Code != 503 {
			t.Fatal("invalid configuration presented as healthy")
		}
	}
	f := libraryFixture(t)
	if err := os.Remove(filepath.Join(f.s.root, "config/kira.yaml")); err != nil {
		t.Fatal(err)
	}
	if _, err := f.s.modelConfiguration(); err == nil {
		t.Fatal("missing model configuration accepted")
	}
	for _, body := range []string{"invalid: [", "llm: {}", "llm: scalar"} {
		if _, err := replaceModelConfiguration([]byte(body), "other", 4096); err == nil {
			t.Fatal("invalid replacement configuration accepted")
		}
	}
	for _, item := range []struct{ path, body string }{
		{"/api/tags", `{}`}, {"/api/tags", `{"models":[]} {}`}, {"/api/tags", `invalid`},
		{"/api/ps", `{}`}, {"/admin/model/status", `{"backend":"ollama","model":"active","context_size":4096,"pid":0}`},
	} {
		f := libraryFixture(t)
		f.badPath, f.badStatus, f.badBody = item.path, 200, item.body
		if item.path == "/admin/model/status" {
			if _, err := f.s.modelRuntime(context.Background()); err == nil {
				t.Fatal("invalid runtime identity accepted")
			}
		} else if _, err := f.s.modelInventory(context.Background()); err == nil {
			t.Fatal("invalid inventory accepted")
		}
	}
	f = libraryFixture(t)
	if _, err := f.s.modelRequest(context.Background(), "POST", "/api/show", make(chan int)); err == nil {
		t.Fatal("invalid JSON request accepted")
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if _, err := f.s.modelInventory(ctx); err == nil {
		t.Fatal("cancelled inventory qualified")
	}
	f.s.coreURL = "://invalid"
	if _, err := f.s.modelRuntime(context.Background()); err == nil {
		t.Fatal("invalid runtime URL accepted")
	}
}

func TestModelDeletionRejectsStaleAndUnverifiedCompletion(t *testing.T) {
	for _, mode := range []string{"stale", "missing", "rejected", "stillPresent"} {
		f := libraryFixture(t)
		config, err := f.s.modelConfiguration()
		if err != nil {
			t.Fatal(err)
		}
		name, revision := "other:latest", configETag(config.content)
		switch mode {
		case "stale":
			revision = "outdated"
		case "missing":
			name = "absent"
		case "rejected":
			f.badPath, f.badStatus, f.badBody = "/api/delete", 500, `{}`
		case "stillPresent":
			f.badPath, f.badStatus, f.badBody = "/api/delete", 200, `{}`
		}
		if _, err := f.s.models.start("delete", name, revision); err != nil {
			t.Fatal(err)
		}
		if result := waitModelJob(t, f.s); result.State != "failed" {
			t.Fatal("deletion reported success without evidence")
		}
	}
}

func TestActivationPreservesConcurrentWritesAndRecoversTimeouts(t *testing.T) {
	for _, mode := range []string{"concurrent", "timeout", "unloadFailure", "invalidUnload", "showFailure"} {
		f := libraryFixture(t)
		config, err := f.s.modelConfiguration()
		if err != nil {
			t.Fatal(err)
		}
		switch mode {
		case "concurrent":
			f.s.models.restart = func(context.Context, int) error {
				current, err := os.ReadFile(filepath.Join(f.s.root, "config/kira.yaml"))
				if err != nil {
					return err
				}
				if err := os.WriteFile(filepath.Join(f.s.root, "config/kira.yaml"), append(current, []byte("concurrent: preserved\n")...), 0o600); err != nil {
					return err
				}
				return errors.New("model_core_restart_failed")
			}
		case "timeout":
			original := f.s.models.restart
			count := 0
			f.s.models.restart = func(ctx context.Context, pid int) error {
				count++
				if count == 1 {
					return nil
				}
				return original(ctx, pid)
			}
			ctx, cancel := context.WithTimeout(f.s.models.ctx, 30*time.Millisecond)
			t.Cleanup(cancel)
			f.s.models.ctx = ctx
		case "unloadFailure":
			f.badPath, f.badStatus, f.badBody = "/api/generate", 500, `{}`
		case "invalidUnload":
			f.badPath, f.badStatus, f.badBody = "/api/generate", 200, `{"done":false}`
		case "showFailure":
			f.badPath, f.badStatus, f.badBody = "/api/show", 500, `{}`
		}
		if _, err := f.s.models.start("activate", "other:latest", configETag(config.content)); err != nil {
			t.Fatal(err)
		}
		job := waitModelJob(t, f.s)
		if job.State != "failed" {
			t.Fatal("failed activation qualified", job)
		}
		if mode == "concurrent" {
			current, err := os.ReadFile(filepath.Join(f.s.root, "config/kira.yaml"))
			if err != nil || !strings.Contains(string(current), "concurrent: preserved") || job.ErrorCode != "model_rollback_conflict" {
				t.Fatal("concurrent change lost")
			}
		}
		if mode == "timeout" && job.Rollback != "succeeded" {
			t.Fatal("timeout did not restore previous runtime", job)
		}
		if (mode == "unloadFailure" || mode == "invalidUnload") && job.Rollback != "failed" {
			t.Fatal("rollback failure was hidden")
		}
	}
}

func TestLegacyModelControlsShareAdmissionAndPreserveContext(t *testing.T) {
	f := libraryFixture(t)
	if !f.s.models.beginLegacy() || !f.s.models.busy() {
		t.Fatal("legacy admission missing")
	}
	if _, err := f.s.models.start("pull", "new", ""); err == nil {
		t.Fatal("new operation raced with a legacy operation")
	}
	if w := modelCall(f.s, "POST", "/api/v1/ollama/model/load", "", ""); w.Code != 409 {
		t.Fatal("legacy duplicate admitted")
	}
	f.s.models.endLegacy()
	if w := modelCall(f.s, "POST", "/api/v1/ollama/model/invalid", "", ""); w.Code != 400 || f.s.models.busy() {
		t.Fatal("failed legacy operation retained admission")
	}
	if w := modelCall(f.s, "POST", "/api/v1/ollama/model/load", "", ""); w.Code != 200 {
		t.Fatal("legacy context preserving load failed", w.Body.String())
	}
	f.s.models.close()
	if _, err := f.s.models.start("pull", "new", ""); err == nil {
		t.Fatal("closed model manager admitted work")
	}
}
