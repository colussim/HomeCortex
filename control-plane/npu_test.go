// Module name: HomeCortex Control Plane
// Author: Emmanuel COLUSSI
// Description: Verifies npu behavior.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT
package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func writeSysFixture(t *testing.T, root, name, content string) {
	t.Helper()
	path := filepath.Join(root, name)
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
}

func TestNPUObservesCDSPAndMaximumNSPTemperature(t *testing.T) {
	root := t.TempDir()
	for name, content := range map[string]string{
		"class/remoteproc/remoteproc0/name":                      "20c00000.remoteproc\n",
		"class/remoteproc/remoteproc0/device/of_node/compatible": "qcom,qcs8300-gpdsp-pas\x00",
		"class/remoteproc/remoteproc0/state":                     "offline\n",
		"class/remoteproc/remoteproc1/name":                      "26300000.remoteproc\n",
		"class/remoteproc/remoteproc1/device/of_node/compatible": "qcom,qcs8300-cdsp-pas\x00",
		"class/remoteproc/remoteproc1/state":                     "running\n",
		"class/thermal/thermal_zone0/type":                       "cpu-0-thermal\n",
		"class/thermal/thermal_zone0/temp":                       "95000\n",
		"class/thermal/thermal_zone1/type":                       "nsp-0-0-0-thermal\n",
		"class/thermal/thermal_zone1/temp":                       "35700\n",
		"class/thermal/thermal_zone2/type":                       "nsp-0-1-0-thermal\n",
		"class/thermal/thermal_zone2/temp":                       "36400\n",
		"class/thermal/thermal_zone3/type":                       "nsp-0-2-0-thermal\n",
		"class/thermal/thermal_zone3/temp":                       "invalid\n",
		"class/thermal/thermal_zone4/type":                       "nsp-0-0-1-thermal\n",
		"class/thermal/thermal_zone4/temp":                       "200000\n",
	} {
		writeSysFixture(t, root, name, content)
	}
	result := readNPU(root, "linux")
	if result.Status != "running" || result.FirmwareState == nil || *result.FirmwareState != "running" {
		t.Fatalf("wrong CDSP identification: %+v", result)
	}
	if result.TemperatureCelsius == nil || *result.TemperatureCelsius != 36.4 || result.TemperatureSensors != 2 {
		t.Fatalf("wrong NSP temperatures: %+v", result)
	}
	encoded, err := json.Marshal(result)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(encoded), `"utilization_percent":null`) || result.WorkloadStatus != "unobserved" {
		t.Fatalf("must not invent NPU utilization or inference: %s", encoded)
	}
}

func TestNPUUnavailableAndFirmwareStates(t *testing.T) {
	for _, state := range []string{"running", "offline", "crashed", "suspended", "starting", ""} {
		t.Run(state, func(t *testing.T) {
			root := t.TempDir()
			writeSysFixture(t, root, "class/remoteproc/remoteproc0/name", "cdsp\n")
			if state != "" {
				writeSysFixture(t, root, "class/remoteproc/remoteproc0/state", state)
			}
			result := readNPU(root, "linux")
			want := "offline"
			if state == "running" {
				want = "running"
			}
			if state == "starting" || state == "" {
				want = "unknown"
			}
			if result.Status != want || result.TemperatureCelsius != nil || result.UtilizationPercent != nil {
				t.Fatalf("unexpected unavailable readings: %+v", result)
			}
		})
	}
	root := t.TempDir()
	if result := readNPU(root, "darwin"); result.Status != "unsupported" {
		t.Fatal(result)
	}
	if result := readNPU(root, "linux"); result.Status != "not_detected" {
		t.Fatal(result)
	}
	writeSysFixture(t, root, "class/remoteproc", "not a directory")
	if result := readNPU(root, "linux"); result.Status != "unknown" {
		t.Fatal(result)
	}
}
