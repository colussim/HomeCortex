// Module name: HomeCortex model API
// Author: Emmanuel COLUSSI
// Description: Validates authenticated model library operations and revisions.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package main

import (
	"encoding/json"
	"io"
	"net/http"
)

func (s *server) handleModelOperation(w http.ResponseWriter, r *http.Request) {
	kind := r.PathValue("action")
	if kind != "pull" && kind != "activate" && kind != "delete" {
		writeError(w, http.StatusNotFound, "model_operation_invalid")
		return
	}
	var body struct {
		Model string `json:"model"`
	}
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 2048))
	decoder.DisallowUnknownFields()
	if decoder.Decode(&body) != nil || decoder.Decode(&struct{}{}) != io.EOF || !validLocalModel(body.Model) {
		writeError(w, http.StatusBadRequest, "model_name_invalid")
		return
	}
	if kind == "activate" && !s.models.activationSupported {
		writeError(w, http.StatusConflict, "model_activation_unavailable")
		return
	}
	if kind != "pull" {
		s.configMu.Lock()
		config, err := s.modelConfiguration()
		s.configMu.Unlock()
		if err != nil {
			writeError(w, http.StatusServiceUnavailable, err.Error())
			return
		}
		if !requireRevision(w, r, config.content) {
			return
		}
	}
	job, err := s.models.start(kind, body.Model, r.Header.Get("If-Match"))
	if err != nil {
		writeError(w, http.StatusConflict, err.Error())
		return
	}
	writeJSON(w, http.StatusAccepted, job)
}
