// Module name: HomeCortex chat speech
// Author: Emmanuel COLUSSI
// Description: Provides bounded authenticated speech through the configured voice runtime.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"time"
	"unicode/utf8"
)

const maxSpeechBytes = 24 << 20

func (s *server) handleChatSpeech(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	var input struct {
		Text string `json:"text"`
	}
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 64<<10))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&input); err != nil {
		writeError(w, http.StatusBadRequest, "invalid speech request")
		return
	}
	input.Text = strings.TrimSpace(input.Text)
	if decoder.Decode(&struct{}{}) != io.EOF || input.Text == "" || utf8.RuneCountInString(input.Text) > 8000 {
		writeError(w, http.StatusBadRequest, "provide speech text of at most 8000 characters")
		return
	}
	if !s.speechMu.TryLock() {
		writeError(w, http.StatusTooManyRequests, "speech synthesis is already in progress")
		return
	}
	defer s.speechMu.Unlock()
	ctx, cancel := context.WithTimeout(r.Context(), 90*time.Second)
	defer cancel()
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, s.coreURL+"/tts", strings.NewReader(input.Text))
	if err != nil {
		writeError(w, http.StatusBadGateway, "speech runtime is unavailable")
		return
	}
	request.Header.Set("Content-Type", "text/plain; charset=utf-8")
	request.Header.Set("X-Token", s.coreToken())
	response, err := s.chatClient.Do(request)
	if err != nil {
		writeError(w, http.StatusBadGateway, "speech runtime is unavailable")
		return
	}
	defer closeResource(response.Body)
	if response.StatusCode != http.StatusOK {
		writeError(w, http.StatusBadGateway, "speech synthesis failed")
		return
	}
	audio, err := io.ReadAll(io.LimitReader(response.Body, maxSpeechBytes+1))
	if err != nil || len(audio) < 44 || len(audio) > maxSpeechBytes || !bytes.Equal(audio[:4], []byte("RIFF")) || !bytes.Equal(audio[8:12], []byte("WAVE")) {
		writeError(w, http.StatusBadGateway, "speech runtime returned invalid audio")
		return
	}
	w.Header().Set("Content-Type", "audio/wav")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	if _, err := w.Write(audio); err != nil {
		return
	}
}
