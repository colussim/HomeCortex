// Module name: HomeCortex resource lifecycle
// Author: Emmanuel COLUSSI
// Description: Reports cleanup failures without disclosing operational content.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package main

import (
	"io"
	"log/slog"
	"os"
)

func closeResource(resource io.Closer) {
	if err := resource.Close(); err != nil {
		slog.Warn("Resource cleanup failed")
	}
}

func removeTemporary(path string) {
	if err := os.Remove(path); err != nil && !os.IsNotExist(err) {
		slog.Warn("Temporary file cleanup failed")
	}
}
