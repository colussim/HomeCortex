// Module name: HomeCortex progressive chat
// Author: Emmanuel COLUSSI
// Description: Relays bounded conversation events through administrator authentication.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package main

import (
	"bufio"
	"encoding/json"
	"io"
	"log/slog"
	"mime"
	"net/http"
)

func (s *server) handleChatStream(w http.ResponseWriter, r *http.Request) {
	s.proxyChat(w, r, true)
}

func relayChat(w http.ResponseWriter, response *http.Response) {
	mediaType, _, err := mime.ParseMediaType(response.Header.Get("Content-Type"))
	if response.StatusCode != http.StatusOK || err != nil || mediaType != "application/x-ndjson" {
		writeError(w, http.StatusBadGateway, "chat runtime returned an invalid stream")
		return
	}
	w.Header().Set("Content-Type", "application/x-ndjson")
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Accel-Buffering", "no")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	controller := http.NewResponseController(w)
	scanner := bufio.NewScanner(io.LimitReader(response.Body, (2<<20)+1))
	scanner.Buffer(make([]byte, 4096), 512<<10)
	total := 0
	for scanner.Scan() {
		line := scanner.Bytes()
		total += len(line) + 1
		if total > 2<<20 {
			break
		}
		terminal := false
		if len(line) > 0 {
			var event struct {
				Type string `json:"type"`
			}
			if json.Unmarshal(line, &event) != nil || !validChatEvent(event.Type) {
				break
			}
			terminal = event.Type == "done" || event.Type == "error"
		}
		if _, err := w.Write(append(line, '\n')); err != nil {
			return
		}
		if err := controller.Flush(); err != nil {
			return
		}
		if terminal {
			return
		}
	}
	if err := scanner.Err(); err != nil {
		slog.Warn("Chat stream read failed")
	}
	if _, err := w.Write([]byte("{\"type\":\"error\",\"code\":\"stream_incomplete\"}\n")); err != nil {
		return
	}
	if err := controller.Flush(); err != nil {
		return
	}
}

func validChatEvent(kind string) bool {
	switch kind {
	case "status", "delta", "reset", "done", "error":
		return true
	default:
		return false
	}
}
