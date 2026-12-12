// Module name: HomeCortex Control Plane
// Author: Emmanuel COLUSSI
// Description: Verifies logs behavior.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT
package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestTruncateLogTailKeepsTheEnd(t *testing.T) {
	path := filepath.Join(t.TempDir(), "core.log")
	content := strings.Repeat("a", 100) + strings.Repeat("b", 50)
	if err := os.WriteFile(path, []byte(content), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := truncateLogTail(path, 50); err != nil {
		t.Fatal(err)
	}
	got, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if string(got) != strings.Repeat("b", 50) {
		t.Fatalf("unexpected tail: %q", got)
	}
}

func TestRotateLogsLeavesSmallFilesAlone(t *testing.T) {
	root := t.TempDir()
	if err := os.MkdirAll(filepath.Join(root, "logs"), 0o700); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(root, "logs", "core.log")
	if err := os.WriteFile(path, []byte("hello\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	rotateLogs(root)
	got, _ := os.ReadFile(path)
	if string(got) != "hello\n" {
		t.Fatalf("small log must not be rotated, got %q", got)
	}
}

func TestRotateLogsBoundsStorageAndRetainsRecentContent(t *testing.T) {
	root := t.TempDir()
	if err := os.MkdirAll(filepath.Join(root, "logs"), 0o700); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(root, "logs", "core.log")
	file, err := os.Create(path)
	if err != nil {
		t.Fatal(err)
	}
	if err := file.Truncate(maxLogBytes + 1); err != nil {
		t.Fatal(err)
	}
	if _, err := file.WriteAt([]byte("recent synthetic entry"), maxLogBytes-21); err != nil {
		t.Fatal(err)
	}
	if err := file.Close(); err != nil {
		t.Fatal(err)
	}
	rotateLogs(root)
	content, err := os.ReadFile(path)
	if err != nil || int64(len(content)) != keepLogBytes || !strings.Contains(string(content), "recent synthetic entry") {
		t.Fatal("rotation lost recent content or exceeded its bound", err)
	}
	if err := truncateLogTail(filepath.Join(root, "missing"), 10); err == nil {
		t.Fatal("missing log accepted")
	}
	if err := truncateLogTail(root, 10); err == nil {
		t.Fatal("directory accepted as a log")
	}
	if err := truncateLogTail(path, keepLogBytes+1); err != nil {
		t.Fatal(err)
	}
}
