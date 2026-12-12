// Module name: HomeCortex model activation
// Author: Emmanuel COLUSSI
// Description: Activates installed models with scoped core restart and guarded rollback.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package main

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

const modelPythonIdentity = "import json, os, subprocess, sys\nprint(json.dumps({'prefix': sys.prefix, 'executable': subprocess.check_output(['/bin/ps', '-p', str(os.getpid()), '-o', 'comm='], text=True).strip()}))"

func (s *server) restartModelCore(ctx context.Context, expectedPID int) error {
	if !s.models.activationSupported {
		return errors.New("model_activation_unavailable")
	}
	uid := strconv.Itoa(os.Getuid())
	for _, domain := range []string{"system/io.homecortex.core", "gui/" + uid + "/io.homecortex.core"} {
		state, err := s.models.inspect(ctx, "/bin/launchctl", "print", domain)
		if err != nil {
			continue
		}
		pid, correctDirectory := 0, false
		for _, line := range strings.Split(string(state), "\n") {
			line = strings.TrimSpace(line)
			if strings.HasPrefix(line, "pid = ") {
				pid, err = strconv.Atoi(strings.TrimPrefix(line, "pid = "))
				if err != nil {
					return errors.New("model_core_identity_invalid")
				}
			}
			if line == "working directory = "+s.root {
				correctDirectory = true
			}
		}
		if pid <= 1 || !correctDirectory || expectedPID > 0 && pid != expectedPID {
			return errors.New("model_core_identity_invalid")
		}
		owner, err := s.models.inspect(ctx, "/bin/ps", "-p", strconv.Itoa(pid), "-o", "uid=")
		if err != nil || strings.TrimSpace(string(owner)) != uid {
			return errors.New("model_core_identity_invalid")
		}
		command, err := s.models.inspect(ctx, "/bin/ps", "-p", strconv.Itoa(pid), "-o", "command=")
		if err != nil {
			return errors.New("model_core_identity_invalid")
		}
		// Framework Python exposes its application executable instead of the venv path.
		identity, err := s.models.inspect(ctx, filepath.Join(s.root, "venv/bin/python"), "-c", modelPythonIdentity)
		var python struct {
			Prefix     string `json:"prefix"`
			Executable string `json:"executable"`
		}
		if err != nil || len(identity) > 4096 || json.Unmarshal(identity, &python) != nil || python.Prefix != filepath.Join(s.root, "venv") || !filepath.IsAbs(python.Executable) || strings.ContainsAny(python.Executable, "\r\n") {
			return errors.New("model_core_identity_invalid")
		}
		expectedCommand := python.Executable + " -m uvicorn server:app"
		actualCommand := strings.TrimSpace(string(command))
		if actualCommand != expectedCommand && !strings.HasPrefix(actualCommand, expectedCommand+" ") {
			return errors.New("model_core_identity_invalid")
		}
		if err := s.models.terminate(pid); err != nil {
			return errors.New("model_core_restart_failed")
		}
		return nil
	}
	return errors.New("model_core_identity_invalid")
}

func (s *server) unloadLibraryModel(ctx context.Context, model string) error {
	var response struct {
		Done  bool   `json:"done"`
		Error string `json:"error"`
	}
	if err := s.modelJSON(ctx, http.MethodPost, "/api/generate", map[string]any{"model": model, "keep_alive": 0, "stream": false}, &response); err != nil {
		return err
	}
	if !response.Done || response.Error != "" {
		return errors.New("model_unload_failed")
	}
	return nil
}

func (m *modelOperations) waitActive(ctx context.Context, model string, contextSize, previousPID int) error {
	for {
		profile, err := m.server.modelRuntime(ctx)
		if err == nil && profile.PID != previousPID && profile.Backend == "ollama" && canonicalModel(profile.Model) == canonicalModel(model) && profile.Context == contextSize {
			models, err := m.server.modelInventory(ctx)
			if err == nil {
				for _, item := range models {
					if canonicalModel(item.Name) == canonicalModel(model) && item.Loaded && item.Context == contextSize {
						return nil
					}
				}
			}
		}
		select {
		case <-ctx.Done():
			return errors.New("model_activation_failed")
		case <-time.After(300 * time.Millisecond):
		}
	}
}

func (m *modelOperations) activate(ctx context.Context, model, revision string) (failure error) {
	s := m.server
	if !m.activationSupported {
		return errors.New("model_activation_unavailable")
	}
	previous, err := s.modelRuntime(ctx)
	if err != nil {
		return err
	}
	if previous.Backend != "ollama" {
		return errors.New("model_backend_unsupported")
	}
	models, err := s.modelInventory(ctx)
	if err != nil {
		return err
	}
	found := false
	for _, item := range models {
		if canonicalModel(item.Name) == canonicalModel(model) {
			model, found = item.Name, true
			break
		}
	}
	if !found {
		return errors.New("model_not_installed")
	}
	var detail struct {
		RemoteHost  string `json:"remote_host"`
		RemoteModel string `json:"remote_model"`
		Details     struct {
			Format string `json:"format"`
		} `json:"details"`
	}
	if err := s.modelJSON(ctx, http.MethodPost, "/api/show", map[string]string{"model": model}, &detail); err != nil {
		return err
	}
	if detail.RemoteHost != "" || detail.RemoteModel != "" || detail.Details.Format != "gguf" && detail.Details.Format != "safetensors" {
		return errors.New("model_not_local")
	}
	s.configMu.Lock()
	config, err := s.modelConfiguration()
	if err != nil {
		s.configMu.Unlock()
		return err
	}
	if config.Backend != "ollama" || configETag(config.content) != revision {
		s.configMu.Unlock()
		return errors.New("model_configuration_changed")
	}
	selected, err := replaceModelConfiguration(config.content, model, config.Context)
	if err != nil {
		s.configMu.Unlock()
		return errors.New("model_configuration_invalid")
	}
	rollback, err := replaceModelConfiguration(config.content, previous.Model, previous.Context)
	if err != nil {
		s.configMu.Unlock()
		return errors.New("model_configuration_invalid")
	}
	path := filepath.Join(s.root, "config/kira.yaml")
	if err := atomicWriteWithBackup(path, selected, 0o600); err != nil {
		s.configMu.Unlock()
		return errors.New("model_configuration_write_failed")
	}
	s.configMu.Unlock()
	defer func() {
		if failure == nil {
			return
		}
		m.update(func(job *modelJob) { job.Phase = "rolling_back" })
		recovery, cancel := context.WithTimeout(context.WithoutCancel(ctx), 3*time.Minute)
		defer cancel()
		s.configMu.Lock()
		current, readErr := s.modelConfiguration()
		if readErr != nil || configETag(current.content) != configETag(selected) {
			s.configMu.Unlock()
			m.update(func(job *modelJob) { job.Rollback = "failed" })
			failure = errors.New("model_rollback_conflict")
			return
		}
		writeErr := atomicWriteWithBackup(path, rollback, 0o600)
		s.configMu.Unlock()
		if writeErr != nil {
			m.update(func(job *modelJob) { job.Rollback = "failed" })
			failure = errors.New("model_rollback_failed")
			return
		}
		unloadErr := s.unloadLibraryModel(recovery, model)
		restartErr := m.restart(recovery, 0)
		if unloadErr != nil || restartErr != nil || m.waitActive(recovery, previous.Model, previous.Context, previous.PID) != nil {
			m.update(func(job *modelJob) { job.Rollback = "failed" })
			failure = errors.New("model_rollback_failed")
			return
		}
		m.update(func(job *modelJob) { job.Rollback = "succeeded" })
	}()
	m.update(func(job *modelJob) { job.Phase = "loading" })
	if err := s.unloadLibraryModel(ctx, previous.Model); err != nil {
		return err
	}
	if canonicalModel(previous.Model) != canonicalModel(model) {
		if err := s.unloadLibraryModel(ctx, model); err != nil {
			return err
		}
	}
	m.update(func(job *modelJob) { job.Phase = "restarting" })
	if err := m.restart(ctx, previous.PID); err != nil {
		return err
	}
	m.update(func(job *modelJob) { job.Phase = "verifying" })
	if err := m.waitActive(ctx, model, config.Context, previous.PID); err != nil {
		return err
	}
	s.configMu.Lock()
	current, err := s.modelConfiguration()
	s.configMu.Unlock()
	if err != nil || configETag(current.content) != configETag(selected) {
		return errors.New("model_configuration_changed")
	}
	return nil
}
