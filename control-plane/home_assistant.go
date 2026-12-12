// Module name: HomeCortex Home Assistant observation
// Author: Emmanuel COLUSSI
// Description: Verifies Home Assistant health with its configured certificate authority.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

package main

import (
	"crypto/tls"
	"crypto/x509"
	"errors"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"time"

	"go.yaml.in/yaml/v3"
)

func (s *server) homeAssistantClient(target *url.URL) (*http.Client, error) {
	if target.Scheme != "https" || target.Hostname() == "" || target.User != nil || target.RawQuery != "" || target.ForceQuery || target.Fragment != "" {
		return nil, errors.New("invalid Home Assistant endpoint: HTTPS is required without URL credentials, query or fragment")
	}
	content, err := os.ReadFile(filepath.Join(s.root, "config", "kira.yaml"))
	if err != nil {
		return nil, errors.New("cannot read Home Assistant TLS configuration")
	}
	doc, err := parseConfig(content)
	if err != nil {
		return nil, errors.New("invalid Home Assistant TLS configuration")
	}
	node, err := configNode(doc, "ha.ca_bundle", false)
	if err != nil || node != nil && (node.Kind != yaml.ScalarNode || node.Tag != "!!str") {
		return nil, errors.New("invalid Home Assistant CA bundle: expected a string")
	}
	var pool *x509.CertPool
	if node != nil && node.Value != "" {
		path := node.Value
		if strings.HasPrefix(path, "~/") {
			home, err := os.UserHomeDir()
			if err != nil {
				return nil, errors.New("cannot resolve Home Assistant CA bundle home directory")
			}
			path = filepath.Join(home, path[2:])
		}
		if !filepath.IsAbs(path) {
			path = filepath.Join(s.root, path)
		}
		certificates, err := os.ReadFile(path)
		if err != nil {
			return nil, errors.New("cannot read Home Assistant CA bundle")
		}
		pool = x509.NewCertPool()
		if !pool.AppendCertsFromPEM(certificates) {
			return nil, errors.New("invalid Home Assistant CA bundle")
		}
	}
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = nil
	transport.DisableKeepAlives = true
	transport.TLSClientConfig = &tls.Config{MinVersion: tls.VersionTLS12, RootCAs: pool}
	return &http.Client{
		Transport: transport,
		Timeout:   4 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error {
			return http.ErrUseLastResponse
		},
	}, nil
}
