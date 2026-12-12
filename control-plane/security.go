// Module name: HomeCortex Control Plane
// Author: Emmanuel COLUSSI
// Description: Provides security behavior.
// Version: Git revision
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT
package main

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/base64"
	"encoding/pem"
	"fmt"
	"math/big"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

const sessionCookie = "__Host-homecortex-session"
const sessionDuration = 8 * time.Hour

type adminAuth struct {
	tokenHash [32]byte
	ready     bool
	mu        sync.Mutex
	sessions  map[[32]byte]time.Time
	attempts  int
	window    time.Time
}

func newAdminAuth(token string) *adminAuth {
	return &adminAuth{tokenHash: sha256.Sum256([]byte(token)), ready: len(token) >= 32, sessions: map[[32]byte]time.Time{}}
}

func (a *adminAuth) bearer(r *http.Request) bool {
	value, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
	if !ok || !a.ready {
		return false
	}
	hash := sha256.Sum256([]byte(value))
	return subtle.ConstantTimeCompare(hash[:], a.tokenHash[:]) == 1
}

func (a *adminAuth) authenticated(r *http.Request) bool {
	if a == nil || !a.ready {
		return false
	}
	if r.Header.Get("Authorization") != "" {
		return a.bearer(r)
	}
	cookie, err := r.Cookie(sessionCookie)
	if err != nil {
		return false
	}
	key := sha256.Sum256([]byte(cookie.Value))
	a.mu.Lock()
	defer a.mu.Unlock()
	expires, ok := a.sessions[key]
	if !ok || time.Now().After(expires) {
		delete(a.sessions, key)
		return false
	}
	return true
}

func (s *server) requireAdmin(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		if s.auth == nil || !s.auth.ready {
			writeError(w, http.StatusServiceUnavailable, "administration authentication is not configured")
			return
		}
		if !s.auth.authenticated(r) {
			w.Header().Set("WWW-Authenticate", `Bearer realm="HomeCortex"`)
			writeError(w, http.StatusUnauthorized, "authentication required")
			return
		}
		// This installation has a single administrator role. No anonymous API access.
		next.ServeHTTP(w, r)
	})
}

func (s *server) handleSession(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	if s.auth == nil || !s.auth.ready {
		writeError(w, http.StatusServiceUnavailable, "authentication is not configured")
		return
	}
	switch r.Method {
	case http.MethodGet:
		writeJSON(w, http.StatusOK, map[string]any{"authenticated": s.auth.authenticated(r), "role": "administrator", "transport": "https", "local_only": !s.allowLAN})
	case http.MethodPost:
		s.auth.mu.Lock()
		if time.Since(s.auth.window) > time.Minute {
			s.auth.window = time.Now()
			s.auth.attempts = 0
		}
		s.auth.attempts++
		limited := s.auth.attempts > 10
		s.auth.mu.Unlock()
		if limited {
			w.Header().Set("Retry-After", "60")
			writeError(w, http.StatusTooManyRequests, "too many authentication attempts. Retry in a minute")
			return
		}
		if !s.auth.bearer(r) {
			writeError(w, http.StatusUnauthorized, "invalid administrator token")
			return
		}
		value := make([]byte, 32)
		if _, err := rand.Read(value); err != nil {
			writeError(w, http.StatusInternalServerError, "cannot establish session")
			return
		}
		token := base64.RawURLEncoding.EncodeToString(value)
		expires := time.Now().Add(sessionDuration)
		s.auth.mu.Lock()
		for key, deadline := range s.auth.sessions {
			if time.Now().After(deadline) {
				delete(s.auth.sessions, key)
			}
		}
		if len(s.auth.sessions) >= 64 {
			s.auth.mu.Unlock()
			writeError(w, http.StatusTooManyRequests, "session capacity reached. Sign out an existing session")
			return
		}
		s.auth.sessions[sha256.Sum256([]byte(token))] = expires
		s.auth.mu.Unlock()
		http.SetCookie(w, &http.Cookie{Name: sessionCookie, Value: token, Path: "/", Secure: true, HttpOnly: true, SameSite: http.SameSiteStrictMode, MaxAge: int(sessionDuration.Seconds()), Expires: expires})
		writeJSON(w, http.StatusOK, map[string]bool{"authenticated": true})
	case http.MethodDelete:
		if cookie, err := r.Cookie(sessionCookie); err == nil {
			s.auth.mu.Lock()
			delete(s.auth.sessions, sha256.Sum256([]byte(cookie.Value)))
			s.auth.mu.Unlock()
		}
		http.SetCookie(w, &http.Cookie{Name: sessionCookie, Path: "/", Secure: true, HttpOnly: true, SameSite: http.SameSiteStrictMode, MaxAge: -1})
		w.WriteHeader(http.StatusNoContent)
	}
}

func (s *server) secureTransport(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.TLS == nil {
			writeError(w, http.StatusUpgradeRequired, "HTTPS is required")
			return
		}
		host, port, err := net.SplitHostPort(r.Host)
		configuredHost, configuredPort, addrErr := net.SplitHostPort(s.addr)
		ip := net.ParseIP(host)
		validHost := host == "localhost" || (ip != nil && ip.IsLoopback()) || (s.allowLAN && host == configuredHost)
		if err != nil || addrErr != nil || port != configuredPort || !validHost {
			writeError(w, http.StatusForbidden, "invalid Control Plane host")
			return
		}
		if origin := r.Header.Get("Origin"); origin != "" {
			parsed, err := url.Parse(origin)
			if err != nil || parsed.Scheme != "https" || parsed.Host != r.Host || parsed.User != nil {
				writeError(w, http.StatusForbidden, "cross-origin requests are forbidden")
				return
			}
		}
		if r.Header.Get("Sec-Fetch-Site") == "cross-site" {
			writeError(w, http.StatusForbidden, "cross-site requests are forbidden")
			return
		}
		next.ServeHTTP(w, r)
	})
}

func securityDirectory(root string) string { return filepath.Join(root, ".control-plane") }

func privateFile(path string, content []byte) error {
	file, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
	if err != nil {
		return err
	}
	if _, err := file.Write(content); err != nil {
		closeResource(file)
		return err
	}
	return file.Close()
}

func loadAdminToken(root string) (string, error) {
	if token := os.Getenv("HOME_CORTEX_CONTROL_TOKEN"); token != "" {
		if len(token) < 32 {
			return "", fmt.Errorf("HOME_CORTEX_CONTROL_TOKEN must contain at least 32 characters")
		}
		return token, nil
	}
	directory := securityDirectory(root)
	if err := os.MkdirAll(directory, 0o700); err != nil {
		return "", err
	}
	if err := os.Chmod(directory, 0o700); err != nil {
		return "", err
	}
	path := filepath.Join(directory, "admin.token")
	content, err := os.ReadFile(path)
	if os.IsNotExist(err) {
		value := make([]byte, 32)
		if _, err := rand.Read(value); err != nil {
			return "", err
		}
		content = []byte(base64.RawURLEncoding.EncodeToString(value) + "\n")
		if err := privateFile(path, content); err != nil {
			return "", err
		}
	} else if err != nil {
		return "", err
	}
	if err := os.Chmod(path, 0o600); err != nil {
		return "", err
	}
	token := strings.TrimSpace(string(content))
	if len(token) < 32 {
		return "", fmt.Errorf("administrator token is too short")
	}
	return token, nil
}

func ensureLocalTLS(root string) (string, string, error) {
	directory := securityDirectory(root)
	if err := os.MkdirAll(directory, 0o700); err != nil {
		return "", "", err
	}
	if err := os.Chmod(directory, 0o700); err != nil {
		return "", "", err
	}
	certPath, keyPath := filepath.Join(directory, "server.crt"), filepath.Join(directory, "server.key")
	if _, err := os.Stat(certPath); err == nil {
		pair, err := tls.LoadX509KeyPair(certPath, keyPath)
		if err != nil {
			return "", "", err
		}
		cert, err := x509.ParseCertificate(pair.Certificate[0])
		if err != nil {
			return "", "", err
		}
		if time.Now().After(cert.NotAfter) {
			return "", "", fmt.Errorf("local TLS certificate expired. Renew the Control Plane certificate")
		}
		return certPath, keyPath, nil
	} else if !os.IsNotExist(err) {
		return "", "", err
	}
	newSerial := func() (*big.Int, error) { return rand.Int(rand.Reader, new(big.Int).Lsh(big.NewInt(1), 128)) }
	caKey, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		return "", "", err
	}
	serial, err := newSerial()
	if err != nil {
		return "", "", err
	}
	now := time.Now()
	ca := &x509.Certificate{SerialNumber: serial, Subject: pkix.Name{CommonName: "HomeCortex Local Control Plane CA"}, NotBefore: now.Add(-time.Hour), NotAfter: now.AddDate(5, 0, 0), IsCA: true, BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign | x509.KeyUsageCRLSign}
	caDER, err := x509.CreateCertificate(rand.Reader, ca, ca, &caKey.PublicKey, caKey)
	if err != nil {
		return "", "", err
	}
	issuer, err := x509.ParseCertificate(caDER)
	if err != nil {
		return "", "", err
	}
	serverKey, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		return "", "", err
	}
	serial, err = newSerial()
	if err != nil {
		return "", "", err
	}
	cert := &x509.Certificate{SerialNumber: serial, Subject: pkix.Name{CommonName: "localhost"}, NotBefore: now.Add(-time.Hour), NotAfter: now.AddDate(1, 0, 0), DNSNames: []string{"localhost"}, IPAddresses: []net.IP{net.ParseIP("127.0.0.1"), net.ParseIP("::1")}, KeyUsage: x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}}
	serverDER, err := x509.CreateCertificate(rand.Reader, cert, issuer, &serverKey.PublicKey, caKey)
	if err != nil {
		return "", "", err
	}
	keyDER, err := x509.MarshalPKCS8PrivateKey(serverKey)
	if err != nil {
		return "", "", err
	}
	// The CA signing key is not persisted. Use supplied certificates for managed rotation.
	if err := privateFile(filepath.Join(directory, "ca.crt"), pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: caDER})); err != nil {
		return "", "", err
	}
	if err := privateFile(keyPath, pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: keyDER})); err != nil {
		return "", "", err
	}
	chain := append(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: serverDER}), pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: caDER})...)
	if err := privateFile(certPath, chain); err != nil {
		return "", "", err
	}
	return certPath, keyPath, nil
}
