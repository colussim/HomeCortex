// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

export function Busy() {
  return (
    <span className="busy" aria-hidden="true">
      <svg viewBox="0 0 64 16" aria-hidden="true" focusable="false">
        <line className="busy-l" x1="9.5" y1="8" x2="28.5" y2="8" />
        <line className="busy-l" x1="35.5" y1="8" x2="54.5" y2="8" />
        <circle className="busy-n busy-n1" cx="6" cy="8" r="3.5" />
        <circle className="busy-n busy-n2" cx="32" cy="8" r="3.5" />
        <circle className="busy-n busy-n3" cx="58" cy="8" r="3.5" />
        <circle className="busy-m" cx="6" cy="8" r="2.6" />
      </svg>
    </span>
  );
}
