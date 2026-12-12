// Module name: HomeCortex Control Plane
// Author: Emmanuel COLUSSI
// Description: Provides npu behavior.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT
package main

import (
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

type npuSnapshot struct {
	Status             string   `json:"status"`
	Name               string   `json:"name"`
	FirmwareState      *string  `json:"firmware_state"`
	TemperatureCelsius *float64 `json:"temperature_celsius"`
	TemperatureSensors int      `json:"temperature_sensors"`
	UtilizationPercent *float64 `json:"utilization_percent"`
	WorkloadStatus     string   `json:"workload_status"`
}

// readNPU observes kernel metadata only. Booted CDSP firmware does not prove
// that an inference runtime is using the NPU, and no load is inferred from it.
func readNPU(sysRoot, platform string) npuSnapshot {
	result := npuSnapshot{Status: "unsupported", WorkloadStatus: "unobserved"}
	if platform != "linux" {
		return result
	}
	result.Status = "not_detected"
	devices, err := os.ReadDir(filepath.Join(sysRoot, "class/remoteproc"))
	if err != nil {
		if !os.IsNotExist(err) {
			result.Status = "unknown"
		}
		return result
	}
	for _, device := range devices {
		base := filepath.Join(sysRoot, "class/remoteproc", device.Name())
		compatible, compatibleErr := os.ReadFile(filepath.Join(base, "device/of_node/compatible"))
		name, nameErr := os.ReadFile(filepath.Join(base, "name"))
		isCDSP := strings.Contains(strings.ToLower(string(name)), "cdsp")
		for _, value := range strings.Split(string(compatible), "\x00") {
			if strings.HasPrefix(value, "qcom,") && strings.Contains(value, "-cdsp-") {
				isCDSP = true
			}
		}
		if !isCDSP {
			if compatibleErr != nil || nameErr != nil {
				result.Status = "unknown"
			}
			continue
		}
		result.Name = "Qualcomm Hexagon (CDSP)"
		result.Status = "unknown"
		if content, err := os.ReadFile(filepath.Join(base, "state")); err == nil {
			state := strings.TrimSpace(string(content))
			if state != "" {
				result.FirmwareState = &state
			}
			switch state {
			case "running":
				result.Status = "running"
			case "offline", "crashed", "suspended":
				result.Status = "offline"
			}
		}
		readNPUTemperature(sysRoot, &result)
		return result
	}
	return result
}

func readNPUTemperature(sysRoot string, result *npuSnapshot) {
	zones, err := os.ReadDir(filepath.Join(sysRoot, "class/thermal"))
	if err != nil {
		return
	}
	for _, zone := range zones {
		base := filepath.Join(sysRoot, "class/thermal", zone.Name())
		content, err := os.ReadFile(filepath.Join(base, "type"))
		if err != nil {
			continue
		}
		kind := strings.TrimSpace(string(content))
		if !strings.HasPrefix(kind, "nsp-") || !strings.HasSuffix(kind, "-thermal") {
			continue
		}
		content, err = os.ReadFile(filepath.Join(base, "temp"))
		if err != nil {
			continue
		}
		millidegrees, err := strconv.ParseInt(strings.TrimSpace(string(content)), 10, 64)
		if err != nil || millidegrees < -40000 || millidegrees > 150000 {
			continue
		}
		temperature := float64(millidegrees) / 1000
		result.TemperatureSensors++
		if result.TemperatureCelsius == nil || temperature > *result.TemperatureCelsius {
			result.TemperatureCelsius = &temperature
		}
	}
}
