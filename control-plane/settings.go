// Module name: HomeCortex Control Plane
// Author: Emmanuel COLUSSI
// Description: Provides settings behavior.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"net/http"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"go.yaml.in/yaml/v3"
)

type settingField struct {
	Key     string   `json:"key"`
	Group   string   `json:"group"`
	Type    string   `json:"type"`
	Default any      `json:"default"`
	Min     *float64 `json:"min,omitempty"`
	Max     *float64 `json:"max,omitempty"`
	Options []string `json:"options,omitempty"`
}

func numberField(key, group string, value, min, max float64, integer bool) settingField {
	kind := "number"
	if integer {
		kind = "integer"
	}
	return settingField{Key: key, Group: group, Type: kind, Default: value, Min: &min, Max: &max}
}

var settingFields = []settingField{
	{Key: "language", Group: "intelligence", Type: "select", Default: "fr", Options: []string{"fr", "en"}},
	{Key: "llm.backend", Group: "intelligence", Type: "select", Default: "ollama", Options: []string{"ollama", "llama_cpp", "openai", "geniex"}},
	{Key: "llm.model", Group: "intelligence", Type: "string", Default: "qwen2.5:3b"},
	numberField("llm.temperature", "intelligence", 0.7, 0, 2, false),
	numberField("llm.context_size", "intelligence", 4096, 256, 131072, true),
	numberField("llm.num_predict", "intelligence", 50, 1, 8192, true),
	numberField("llm.ollama_keep_alive", "intelligence", -1, -1, 86400, true),
	{Key: "llm.enabled", Group: "intelligence", Type: "boolean", Default: true},
	{Key: "stt.backend", Group: "voice", Type: "select", Default: "faster_whisper", Options: []string{"mlx_whisper", "faster_whisper", "whisper_cpp"}},
	{Key: "stt.model", Group: "voice", Type: "string", Default: "small"},
	{Key: "stt.device", Group: "voice", Type: "select", Default: "cpu", Options: []string{"cpu", "cuda", "auto"}},
	{Key: "stt.compute_type", Group: "voice", Type: "select", Default: "int8", Options: []string{"int8", "float16", "float32"}},
	{Key: "tts.elevenlabs_enabled", Group: "voice", Type: "boolean", Default: false},
	{Key: "tts.piper_model", Group: "voice", Type: "string", Default: "fr_FR-siwis-medium"},
	numberField("tts.piper_speed", "voice", 1, 0.5, 2, false),
	{Key: "tts.cache_enabled", Group: "voice", Type: "boolean", Default: true},
	numberField("memory.max_history", "memory", 20, 0, 200, true),
	numberField("memory.adaptive_threshold", "memory", 5, 1, 100, true),
	{Key: "speaker.enabled", Group: "memory", Type: "boolean", Default: false},
	numberField("speaker.threshold", "memory", 0.45, 0, 1, false),
	numberField("bypass.ha_timeout", "home", 5, 1, 60, true),
	{Key: "bypass.room_groups_enabled", Group: "home", Type: "boolean", Default: true},
	{Key: "whisper.phonetic_correction", Group: "home", Type: "boolean", Default: true},
	{Key: "weather.default_city", Group: "home", Type: "string", Default: "Genève"},
}

func configETag(content []byte) string { return fmt.Sprintf(`"%x"`, sha256.Sum256(content)) }

func parseConfig(content []byte) (*yaml.Node, error) {
	decoder := yaml.NewDecoder(bytes.NewReader(content))
	var doc yaml.Node
	if err := decoder.Decode(&doc); err != nil {
		return nil, fmt.Errorf("configuration must be valid YAML")
	}
	var extra yaml.Node
	if err := decoder.Decode(&extra); err != io.EOF {
		return nil, fmt.Errorf("configuration must contain one YAML document")
	}
	if len(doc.Content) != 1 || doc.Content[0].Kind != yaml.MappingNode {
		return nil, fmt.Errorf("configuration must be a YAML mapping")
	}
	// Decode once to reject duplicate keys and invalid aliases, before editing nodes.
	var decoded map[string]any
	if err := doc.Decode(&decoded); err != nil {
		return nil, fmt.Errorf("configuration contains invalid or duplicate keys")
	}
	return &doc, nil
}

func configNode(doc *yaml.Node, key string, create bool) (*yaml.Node, error) {
	node := doc.Content[0]
	parts := strings.Split(key, ".")
	for depth, part := range parts {
		if node.Kind != yaml.MappingNode {
			return nil, fmt.Errorf("%s must be a mapping", strings.Join(parts[:depth], "."))
		}
		var child *yaml.Node
		for i := 0; i < len(node.Content); i += 2 {
			if node.Content[i].Value == part {
				child = node.Content[i+1]
				break
			}
		}
		if child == nil {
			if !create {
				return nil, nil
			}
			child = &yaml.Node{Kind: yaml.MappingNode, Tag: "!!map"}
			node.Content = append(node.Content, &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!str", Value: part}, child)
		}
		if child.Kind == yaml.AliasNode || child.Anchor != "" {
			return nil, fmt.Errorf("%s uses an anchor. Edit this value in advanced mode", key)
		}
		node = child
	}
	return node, nil
}

func settingsValues(doc *yaml.Node) (map[string]any, error) {
	values := make(map[string]any, len(settingFields))
	for _, field := range settingFields {
		node, err := configNode(doc, field.Key, false)
		if err != nil {
			return nil, err
		}
		value := field.Default
		if node != nil {
			if err := node.Decode(&value); err != nil {
				return nil, fmt.Errorf("cannot read %s", field.Key)
			}
		}
		values[field.Key] = value
	}
	return values, nil
}

func validateSetting(field settingField, value any) string {
	switch field.Type {
	case "boolean":
		if _, ok := value.(bool); !ok {
			return "must be a boolean"
		}
	case "string", "select":
		text, ok := value.(string)
		if !ok || strings.TrimSpace(text) == "" || len(text) > 512 || strings.ContainsAny(text, "\x00\r\n") {
			return "must be a non-empty single-line string (maximum 512 bytes)"
		}
		if field.Type == "select" {
			for _, option := range field.Options {
				if text == option {
					return ""
				}
			}
			return "unsupported option"
		}
	case "number", "integer":
		var number float64
		switch value := value.(type) {
		case float64:
			number = value
		case int:
			number = float64(value)
		case int64:
			number = float64(value)
		default:
			return "must be a number"
		}
		if math.IsNaN(number) || math.IsInf(number, 0) || number < *field.Min || number > *field.Max {
			return fmt.Sprintf("must be between %g and %g", *field.Min, *field.Max)
		}
		if field.Type == "integer" && math.Trunc(number) != number {
			return "must be an integer"
		}
	}
	return ""
}

func mergeSettings(doc *yaml.Node, changes map[string]any) (map[string]string, error) {
	fields := map[string]settingField{}
	for _, field := range settingFields {
		fields[field.Key] = field
	}
	errors := map[string]string{}
	for key, value := range changes {
		field, ok := fields[key]
		if !ok {
			errors[key] = "unknown or protected setting"
			continue
		}
		if message := validateSetting(field, value); message != "" {
			errors[key] = message
		}
	}
	if len(errors) > 0 {
		return errors, nil
	}
	keys := make([]string, 0, len(changes))
	for key := range changes {
		keys = append(keys, key)
	}
	sort.Strings(keys)
	for _, key := range keys {
		node, err := configNode(doc, key, true)
		if err != nil {
			return nil, err
		}
		var replacement yaml.Node
		if err := replacement.Encode(changes[key]); err != nil {
			return nil, err
		}
		if fields[key].Type == "integer" {
			replacement.Tag = "!!int"
			switch value := changes[key].(type) {
			case float64:
				replacement.Value = fmt.Sprintf("%.0f", value)
			case int:
				replacement.Value = fmt.Sprint(value)
			case int64:
				replacement.Value = fmt.Sprint(value)
			}
		}
		replacement.HeadComment, replacement.LineComment, replacement.FootComment = node.HeadComment, node.LineComment, node.FootComment
		*node = replacement
	}
	return errors, nil
}

func (s *server) handleSettings(w http.ResponseWriter, r *http.Request) {
	s.configMu.Lock()
	defer s.configMu.Unlock()
	path := filepath.Join(s.root, "config", "kira.yaml")
	content, err := os.ReadFile(path)
	if err != nil {
		writeError(w, http.StatusNotFound, "configuration is unavailable")
		return
	}
	doc, err := parseConfig(content)
	if err != nil {
		writeError(w, http.StatusUnprocessableEntity, err.Error())
		return
	}
	w.Header().Set("ETag", configETag(content))
	if r.Method == http.MethodPatch {
		if !requireRevision(w, r, content) {
			return
		}
		var request struct {
			Changes map[string]any `json:"changes"`
		}
		decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 64<<10))
		decoder.DisallowUnknownFields()
		if err := decoder.Decode(&request); err != nil || len(request.Changes) == 0 {
			writeError(w, http.StatusBadRequest, "provide changes that are not empty")
			return
		}
		if decoder.Decode(&struct{}{}) != io.EOF {
			writeError(w, http.StatusBadRequest, "invalid trailing data")
			return
		}
		fields, err := mergeSettings(doc, request.Changes)
		if err != nil {
			writeError(w, http.StatusUnprocessableEntity, err.Error())
			return
		}
		if len(fields) > 0 {
			writeJSON(w, http.StatusUnprocessableEntity, map[string]any{"error": "invalid settings", "fields": fields})
			return
		}
		var buffer bytes.Buffer
		encoder := yaml.NewEncoder(&buffer)
		encoder.SetIndent(2)
		if err := encoder.Encode(doc); err != nil {
			writeError(w, http.StatusInternalServerError, "cannot encode configuration")
			return
		}
		if err := encoder.Close(); err != nil {
			writeError(w, http.StatusInternalServerError, "cannot finish configuration")
			return
		}
		content = buffer.Bytes()
		if _, err := settingsValues(doc); err != nil {
			writeError(w, http.StatusUnprocessableEntity, err.Error())
			return
		}
		if err := s.validateYAML(r.Context(), string(content)); err != nil {
			writeError(w, http.StatusUnprocessableEntity, err.Error())
			return
		}
		if err := atomicWriteWithBackup(path, content, 0o640); err != nil {
			writeError(w, http.StatusInternalServerError, "cannot save configuration")
			return
		}
		w.Header().Set("ETag", configETag(content))
	}
	values, err := settingsValues(doc)
	if err != nil {
		writeError(w, http.StatusUnprocessableEntity, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"values": values, "fields": settingFields, "restart_required": r.Method == http.MethodPatch})
}

func requireRevision(w http.ResponseWriter, r *http.Request, content []byte) bool {
	if r.Header.Get("If-Match") == "" {
		writeError(w, http.StatusPreconditionRequired, "reload the file and provide If-Match")
		return false
	}
	if r.Header.Get("If-Match") != configETag(content) {
		writeError(w, http.StatusPreconditionFailed, "file changed. Reload before saving")
		return false
	}
	return true
}
