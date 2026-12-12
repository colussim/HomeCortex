// Module name: HomeCortex security rule fixtures
// Author: Emmanuel COLUSSI
// Description: Qualifies TLS and process execution security alerts.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package fixtures

import (
	"crypto/tls"
	"os/exec"
)

func unsafeTransport() {
	// ruleid: go.no-disabled-tls
	_ = &tls.Config{InsecureSkipVerify: true}
	// ruleid: go.no-shell-fragments
	_ = exec.Command("sh", "-c", "external fragment")
}

func safeTransport() {
	// ok: go.no-disabled-tls
	_ = &tls.Config{MinVersion: tls.VersionTLS12}
	// ok: go.no-shell-fragments
	_ = exec.Command("systemctl", "status", "homecortex-core")
}
