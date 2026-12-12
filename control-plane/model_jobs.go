// Module name: HomeCortex model operations
// Author: Emmanuel COLUSSI
// Description: Tracks bounded model operations and verified Ollama downloads.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package main

import (
	"bufio"
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"os"
	"os/exec"
	"runtime"
	"sync"
	"syscall"
	"time"
)

type modelJob struct {
	ID        string `json:"id"`
	Kind      string `json:"kind"`
	Model     string `json:"model"`
	State     string `json:"state"`
	Phase     string `json:"phase"`
	Completed int64  `json:"completed_bytes"`
	Total     int64  `json:"total_bytes"`
	ErrorCode string `json:"error_code,omitempty"`
	Rollback  string `json:"rollback,omitempty"`
}

type modelOperations struct {
	server              *server
	mu                  sync.Mutex
	current             *modelJob
	ctx                 context.Context
	cancel              context.CancelFunc
	wg                  sync.WaitGroup
	activationSupported bool
	restart             func(context.Context, int) error
	jobCancel           context.CancelFunc
	legacyBusy          bool
	inspect             func(context.Context, string, ...string) ([]byte, error)
	terminate           func(int) error
}

func newModelOperations(s *server) *modelOperations {
	ctx, cancel := context.WithCancel(context.Background())
	return &modelOperations{server: s, ctx: ctx, cancel: cancel,
		activationSupported: runtime.GOOS == "darwin" && os.Getenv("HOME_CORTEX_MODEL_ACTIVATION_ENABLED") == "true",
		restart:             s.restartModelCore,
		inspect: func(ctx context.Context, name string, args ...string) ([]byte, error) {
			return exec.CommandContext(ctx, name, args...).Output()
		},
		terminate: func(pid int) error { return syscall.Kill(pid, syscall.SIGTERM) },
	}
}

func (m *modelOperations) snapshot() *modelJob {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.current == nil {
		return nil
	}
	copy := *m.current
	return &copy
}

func (m *modelOperations) update(change func(*modelJob)) {
	m.mu.Lock()
	defer m.mu.Unlock()
	change(m.current)
}

func (m *modelOperations) busy() bool {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.legacyBusy || m.current != nil && m.current.State == "running"
}

func (m *modelOperations) close() {
	m.mu.Lock()
	m.cancel()
	m.mu.Unlock()
	m.wg.Wait()
}

func (m *modelOperations) beginLegacy() bool {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.legacyBusy || m.current != nil && m.current.State == "running" {
		return false
	}
	m.legacyBusy = true
	return true
}

func (m *modelOperations) endLegacy() {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.legacyBusy = false
}

func (s *server) handleCancelModelDownload(w http.ResponseWriter, _ *http.Request) {
	m := s.models
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.current == nil || m.current.Kind != "pull" || m.current.State != "running" {
		writeError(w, http.StatusConflict, "model_operation_invalid")
		return
	}
	m.current.Phase = "cancelling"
	m.jobCancel()
	writeJSON(w, http.StatusAccepted, m.current)
}

func (m *modelOperations) start(kind, model, revision string) (*modelJob, error) {
	m.mu.Lock()
	if m.ctx.Err() != nil || m.legacyBusy || m.current != nil && m.current.State == "running" {
		m.mu.Unlock()
		return nil, errors.New("model_operation_busy")
	}
	m.current = &modelJob{ID: rand.Text(), Kind: kind, Model: model, State: "running", Phase: "queued"}
	copy := *m.current
	limit := 3 * time.Minute
	if kind == "pull" {
		limit = 45 * time.Minute
	}
	ctx, cancel := context.WithTimeout(m.ctx, limit)
	m.jobCancel = cancel
	m.wg.Add(1)
	m.mu.Unlock()
	go func() {
		defer m.wg.Done()
		defer cancel()
		var err error
		switch kind {
		case "pull":
			err = m.pull(ctx, model)
		case "delete":
			err = m.remove(ctx, model, revision)
		case "activate":
			err = m.activate(ctx, model, revision)
		default:
			err = errors.New("model_operation_invalid")
		}
		m.update(func(job *modelJob) {
			if kind == "pull" && errors.Is(ctx.Err(), context.Canceled) {
				job.State, job.ErrorCode = "cancelled", ""
			} else if err != nil {
				job.State, job.ErrorCode = "failed", err.Error()
			} else {
				job.State, job.Phase = "succeeded", "complete"
			}
		})
	}()
	return &copy, nil
}

func (m *modelOperations) pull(ctx context.Context, model string) error {
	models, err := m.server.modelInventory(ctx)
	if err != nil {
		return err
	}
	for _, item := range models {
		if canonicalModel(item.Name) == canonicalModel(model) {
			return errors.New("model_already_installed")
		}
	}
	m.update(func(job *modelJob) { job.Phase = "downloading" })
	response, err := m.server.modelRequest(ctx, http.MethodPost, "/api/pull", map[string]any{"model": model, "stream": true, "insecure": false})
	if err != nil {
		return errors.New("model_download_failed")
	}
	defer closeResource(response.Body)
	if response.StatusCode != http.StatusOK {
		return errors.New("model_download_failed")
	}
	limited := &io.LimitedReader{R: response.Body, N: (16 << 20) + 1}
	scanner := bufio.NewScanner(limited)
	scanner.Buffer(make([]byte, 4096), 64<<10)
	success := false
	for scanner.Scan() {
		var event struct {
			Status    string `json:"status"`
			Error     string `json:"error"`
			Total     int64  `json:"total"`
			Completed int64  `json:"completed"`
		}
		if json.Unmarshal(scanner.Bytes(), &event) != nil || event.Error != "" || event.Total < 0 || event.Completed < 0 || event.Total > 1<<50 || event.Completed > event.Total {
			return errors.New("model_download_invalid")
		}
		if event.Status == "success" {
			success = true
		}
		if event.Total > 0 {
			m.update(func(job *modelJob) { job.Completed, job.Total = event.Completed, event.Total })
		}
	}
	if scanner.Err() != nil || limited.N == 0 || !success {
		return errors.New("model_download_failed")
	}
	models, err = m.server.modelInventory(ctx)
	if err != nil {
		return err
	}
	for _, item := range models {
		if canonicalModel(item.Name) == canonicalModel(model) {
			return nil
		}
	}
	return errors.New("model_download_invalid")
}

func (m *modelOperations) remove(ctx context.Context, model, revision string) error {
	s := m.server
	s.configMu.Lock()
	defer s.configMu.Unlock()
	config, err := s.modelConfiguration()
	if err != nil {
		return err
	}
	if configETag(config.content) != revision {
		return errors.New("model_configuration_changed")
	}
	active, err := s.modelRuntime(ctx)
	if err != nil {
		return err
	}
	models, err := s.modelInventory(ctx)
	if err != nil {
		return err
	}
	for _, item := range models {
		if canonicalModel(item.Name) != canonicalModel(model) {
			continue
		}
		if item.Loaded || canonicalModel(config.Model) == canonicalModel(model) || active.Backend == "ollama" && canonicalModel(active.Model) == canonicalModel(model) {
			return errors.New("model_protected")
		}
		m.update(func(job *modelJob) { job.Phase = "deleting" })
		if err := s.modelJSON(ctx, http.MethodDelete, "/api/delete", map[string]string{"model": item.Name}, nil); err != nil {
			return err
		}
		remaining, err := s.modelInventory(ctx)
		if err != nil {
			return err
		}
		for _, candidate := range remaining {
			if canonicalModel(candidate.Name) == canonicalModel(item.Name) {
				return errors.New("model_delete_failed")
			}
		}
		return nil
	}
	return errors.New("model_not_installed")
}
