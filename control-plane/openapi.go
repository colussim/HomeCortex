// Module name: HomeCortex Control Plane
// Author: Emmanuel COLUSSI
// Description: Provides openapi behavior.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT
package main

import "net/http"

func (s *server) handleOpenAPI(w http.ResponseWriter, r *http.Request) {
	content, err := s.readDashboardAsset("openapi.yaml")
	if err != nil {
		writeError(w, http.StatusServiceUnavailable, "rebuild the dashboard to include the API contract")
		return
	}
	w.Header().Set("Content-Type", "application/yaml")
	w.Header().Set("Content-Disposition", `attachment; filename="homecortex-openapi.yaml"`)
	if _, err := w.Write(content); err != nil {
		return
	}
}
