// Module name: HomeCortex model library
// Author: Emmanuel COLUSSI
// Description: Reads local Ollama inventory and the authenticated runtime profile.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"

	"go.yaml.in/yaml/v3"
)

var localModelName = regexp.MustCompile(`^(?:[A-Za-z0-9][A-Za-z0-9_-]*/)?[A-Za-z0-9][A-Za-z0-9._-]*(?::[A-Za-z0-9][A-Za-z0-9._-]*)?$`)

func validLocalModel(name string) bool {
	return len(name) <= 160 && localModelName.MatchString(name) && !strings.Contains(strings.ToLower(name), "cloud")
}

func canonicalModel(name string) string {
	name = strings.TrimPrefix(name, "library/")
	if !strings.Contains(name, ":") {
		name += ":latest"
	}
	return name
}

type modelRuntimeProfile struct {
	Backend string `json:"backend"`
	Model   string `json:"model"`
	Context int    `json:"context_size"`
	PID     int    `json:"pid"`
}

type libraryModel struct {
	Name       string `json:"name"`
	Digest     string `json:"digest"`
	Size       int64  `json:"size"`
	Loaded     bool   `json:"loaded"`
	Active     bool   `json:"active"`
	Configured bool   `json:"configured"`
	Context    int    `json:"context_length,omitempty"`
	Memory     int64  `json:"memory_bytes,omitempty"`
	Details    struct {
		Format       string `json:"format"`
		Parameters   string `json:"parameter_size"`
		Quantization string `json:"quantization_level"`
	} `json:"details"`
}

type modelConfiguration struct {
	content []byte
	Backend string
	Model   string
	Context int
}

func (s *server) modelConfiguration() (modelConfiguration, error) {
	var result modelConfiguration
	content, err := os.ReadFile(filepath.Join(s.root, "config/kira.yaml"))
	if err != nil {
		return result, errors.New("model_configuration_unavailable")
	}
	doc, err := parseConfig(content)
	if err != nil {
		return result, errors.New("model_configuration_invalid")
	}
	var config struct {
		LLM struct {
			Backend string `yaml:"backend"`
			Model   string `yaml:"model"`
			Context int    `yaml:"context_size"`
		} `yaml:"llm"`
	}
	if err := doc.Decode(&config); err != nil || config.LLM.Model == "" || config.LLM.Context < 256 || config.LLM.Context > 131072 {
		return result, errors.New("model_configuration_invalid")
	}
	return modelConfiguration{content, config.LLM.Backend, config.LLM.Model, config.LLM.Context}, nil
}

func (s *server) modelRequest(ctx context.Context, method, path string, body any) (*http.Response, error) {
	var data io.Reader
	if body != nil {
		content, err := json.Marshal(body)
		if err != nil {
			return nil, err
		}
		data = bytes.NewReader(content)
	}
	request, err := http.NewRequestWithContext(ctx, method, "http://127.0.0.1:11434"+path, data)
	if err != nil {
		return nil, err
	}
	request.Header.Set("Content-Type", "application/json")
	client := *s.chatClient
	client.Timeout = 0
	client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	return client.Do(request)
}

func (s *server) modelJSON(ctx context.Context, method, path string, body, target any) error {
	response, err := s.modelRequest(ctx, method, path, body)
	if err != nil {
		return errors.New("ollama_unavailable")
	}
	defer closeResource(response.Body)
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		return errors.New("ollama_request_failed")
	}
	if target == nil {
		return nil
	}
	decoder := json.NewDecoder(io.LimitReader(response.Body, 8<<20))
	if err := decoder.Decode(target); err != nil {
		return errors.New("ollama_invalid_response")
	}
	if decoder.Decode(&struct{}{}) != io.EOF {
		return errors.New("ollama_invalid_response")
	}
	return nil
}

func (s *server) modelRuntime(ctx context.Context) (modelRuntimeProfile, error) {
	var result modelRuntimeProfile
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, s.coreURL+"/admin/model/status", nil)
	if err != nil {
		return result, errors.New("model_runtime_unavailable")
	}
	request.Header.Set("X-Token", s.coreToken())
	client := *s.httpClient
	client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	response, err := client.Do(request)
	if err != nil {
		return result, errors.New("model_runtime_unavailable")
	}
	defer closeResource(response.Body)
	if response.StatusCode != http.StatusOK || json.NewDecoder(io.LimitReader(response.Body, 4096)).Decode(&result) != nil || result.PID <= 1 || result.Model == "" || result.Context < 256 {
		return result, errors.New("model_runtime_unavailable")
	}
	return result, nil
}

func (s *server) modelInventory(ctx context.Context) ([]libraryModel, error) {
	var tags struct {
		Models []libraryModel `json:"models"`
	}
	if err := s.modelJSON(ctx, http.MethodGet, "/api/tags", nil, &tags); err != nil {
		return nil, err
	}
	if tags.Models == nil {
		return nil, errors.New("ollama_invalid_response")
	}
	var loaded struct {
		Models []struct {
			Name    string `json:"name"`
			Context int    `json:"context_length"`
			Memory  int64  `json:"size_vram"`
		} `json:"models"`
	}
	if err := s.modelJSON(ctx, http.MethodGet, "/api/ps", nil, &loaded); err != nil {
		return nil, err
	}
	if loaded.Models == nil {
		return nil, errors.New("ollama_invalid_response")
	}
	for i := range tags.Models {
		for _, model := range loaded.Models {
			if canonicalModel(tags.Models[i].Name) == canonicalModel(model.Name) {
				tags.Models[i].Loaded, tags.Models[i].Context, tags.Models[i].Memory = true, model.Context, model.Memory
			}
		}
	}
	return tags.Models, nil
}

func (s *server) handleModelLibrary(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), 8*time.Second)
	defer cancel()
	s.configMu.Lock()
	config, err := s.modelConfiguration()
	s.configMu.Unlock()
	if err != nil {
		writeError(w, http.StatusServiceUnavailable, err.Error())
		return
	}
	models, err := s.modelInventory(ctx)
	if err != nil {
		writeError(w, http.StatusBadGateway, err.Error())
		return
	}
	profile, runtimeErr := s.modelRuntime(ctx)
	for i := range models {
		models[i].Configured = canonicalModel(models[i].Name) == canonicalModel(config.Model)
		models[i].Active = runtimeErr == nil && profile.Backend == "ollama" && canonicalModel(models[i].Name) == canonicalModel(profile.Model)
	}
	var active *modelRuntimeProfile
	if runtimeErr == nil {
		active = &profile
	}
	w.Header().Set("ETag", configETag(config.content))
	writeJSON(w, http.StatusOK, map[string]any{
		"models": models, "configured_model": config.Model, "context_size": config.Context,
		"backend": config.Backend, "active": active, "activation_supported": s.models.activationSupported,
		"operation": s.models.snapshot(), "busy": s.models.busy(),
	})
}

func replaceModelConfiguration(content []byte, model string, contextSize int) ([]byte, error) {
	doc, err := parseConfig(content)
	if err != nil {
		return nil, err
	}
	for key, value := range map[string]any{"llm.model": model, "llm.context_size": contextSize} {
		node, err := configNode(doc, key, false)
		if err != nil || node == nil {
			return nil, errors.New("model_configuration_invalid")
		}
		if err := node.Encode(value); err != nil {
			return nil, err
		}
	}
	var buffer bytes.Buffer
	encoder := yaml.NewEncoder(&buffer)
	encoder.SetIndent(2)
	if err := encoder.Encode(doc); err != nil {
		return nil, err
	}
	if err := encoder.Close(); err != nil {
		return nil, err
	}
	return buffer.Bytes(), nil
}
