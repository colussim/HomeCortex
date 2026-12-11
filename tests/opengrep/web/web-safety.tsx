// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

function unsafeMarkup(element, supplied) {
  // ruleid: web.no-dom-html
  element.innerHTML = supplied;
  // ruleid: web.no-dom-html
  element.outerHTML = supplied;
  // ruleid: web.no-dom-html
  element.insertAdjacentHTML('beforeend', supplied);
  // ruleid: web.no-dom-html
  document.write(supplied);
}

function unsafeReact(supplied) {
  // ruleid: web.no-react-raw-html
  return <section dangerouslySetInnerHTML={{ __html: supplied }} />;
}

function unsafeCode(supplied) {
  // ruleid: web.no-dynamic-code
  eval(supplied);
  // ruleid: web.no-dynamic-code
  return new Function(supplied);
}

function unsafeCredentials(value) {
  // ruleid: web.no-browser-secret-storage
  localStorage.setItem('access-token', value);
  // ruleid: web.no-browser-secret-storage
  window.sessionStorage.setItem('password', value);
}

function safeContent(element, supplied) {
  // ok: web.no-dom-html
  element.textContent = supplied;
  // ok: web.no-react-raw-html
  const content = <section>{supplied}</section>;
  // ok: web.no-browser-secret-storage
  localStorage.setItem('homecortex-theme', 'dark');
  // ok: web.no-dynamic-code
  return JSON.parse(supplied);
}
