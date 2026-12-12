// Module name: HomeCortex Control Plane
// Author: Emmanuel COLUSSI
// Description: Provides logs behavior.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"fmt"
	"io"
	"log/slog"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"
)

const (
	// Preserve open service descriptors when limiting log storage.
	maxLogBytes  int64 = 20 << 20
	keepLogBytes int64 = 2 << 20
	// The log stream starts with the last tailLogBytes instead of the whole file.
	tailLogBytes int64 = 64 << 10
)

// rotateLogs keeps the launchd/systemd log files bounded. The services hold the
// files open in append mode, so the file is truncated in place (a rename would
// leave them writing to the renamed file).
func rotateLogs(root string) {
	for _, name := range []string{"core.log", "core.error.log", "control.log", "control.error.log"} {
		path := filepath.Join(root, "logs", name)
		info, err := os.Stat(path)
		if err != nil || info.Size() <= maxLogBytes {
			continue
		}
		if err := truncateLogTail(path, keepLogBytes); err != nil {
			slog.Warn("log rotation failed", "file", name, "error", err)
		}
	}
}

func truncateLogTail(path string, keep int64) error {
	file, err := os.Open(path)
	if err != nil {
		return err
	}
	info, err := file.Stat()
	if err != nil {
		closeResource(file)
		return err
	}
	start := info.Size() - keep
	if start < 0 {
		start = 0
	}
	tail := make([]byte, info.Size()-start)
	if _, err := file.ReadAt(tail, start); err != nil && err != io.EOF {
		closeResource(file)
		return err
	}
	_ = file.Close()
	if err := os.Truncate(path, 0); err != nil {
		return err
	}
	out, err := os.OpenFile(path, os.O_WRONLY|os.O_APPEND, 0o600)
	if err != nil {
		return err
	}
	defer closeResource(out)
	_, err = out.Write(tail)
	return err
}

// launchAgentLoaded reports whether launchd currently has the job loaded.
func launchAgentLoaded(ctx context.Context, domain string) bool {
	return exec.CommandContext(ctx, "launchctl", "print", domain).Run() == nil
}

// bootstrapLaunchAgent loads the user LaunchAgent (RunAtLoad starts it). A job
// that was just booted out can need a moment before it can be loaded again.
func bootstrapLaunchAgent(ctx context.Context, uid, managerID string) error {
	home, err := os.UserHomeDir()
	if err != nil {
		return err
	}
	plist := filepath.Join(home, "Library", "LaunchAgents", managerID+".plist")
	var lastErr error
	for attempt := 0; attempt < 5; attempt++ {
		output, err := exec.CommandContext(ctx, "launchctl", "bootstrap", "gui/"+uid, plist).CombinedOutput()
		if err == nil {
			return nil
		}
		lastErr = fmt.Errorf("%s: %s", err, strings.TrimSpace(string(output)))
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(500 * time.Millisecond):
		}
	}
	return lastErr
}
