// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

const paths = {
  models: 'M3 5h18v5H3z M3 14h18v5H3z M7 7.5h.01 M7 16.5h.01 M12 7.5h5 M12 16.5h5',
  check: 'm5 12 4 4L19 6',
  trash: 'M3 6h18 M9 6V3h6v3 M5 6l1 15h12l1-15 M10 10v7 M14 10v7',
  download: 'M12 3v12 m-5-5 5 5 5-5 M4 17v4h16v-4',
  key: 'M14 14a6 6 0 1 0-4-4l-7 7v4h4v-3h3v-3l4-1 M17 7h.01',
  signOut: 'M9 3H4v18h5 M13 8l5 4-5 4 M8 12h13',
  overview: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  chat: 'M21 11a8 8 0 0 1-8 8H6l-4 3V11a8 8 0 0 1 8-8h3a8 8 0 0 1 8 8Z M7 9h10 M7 13h6',
  services: 'M4 3h16v7H4z M4 14h16v7H4z M8 6.5h.01 M8 17.5h.01 M15 6.5h2 M15 17.5h2',
  resources: 'M2 12h4l3-8 5 16 3-8h5',
  logs: 'M5 3h14v18H5z M8 7h8 M8 11h8 M8 15h5',
  settings: 'M4 6h16 M4 12h16 M4 18h16 M8 3v6 M16 9v6 M10 15v6',
  maintenance: 'M3 4h18v5H3z M5 9v12h14V9 M9 13h6',
  refresh: 'M20 7V3l-4 1 M20 7a9 9 0 1 0 1 8',
  play: 'm8 4 12 8-12 8Z',
  stop: 'M5 5h14v14H5z',
  pause: 'M7 4v16 M17 4v16',
  eye: 'M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
  send: 'm3 3 19 9-19 9 4-9-4-9Z M7 12h15',
  save: 'M4 3h13l4 4v14H3V3h1 M7 3v6h9V3 M7 21v-8h10v8',
  close: 'm6 6 12 12 M6 18 18 6',
  menu: 'M3 6h18 M3 12h18 M3 18h18',
  clear: 'm5 15 9-11 7 6-9 11H7l-5-4 3-2 M10 21h12',
  restore: 'M3 11V5l4 1 M3 11a9 9 0 1 1 1 7 M12 7v5l3 2',
  unload: 'M12 3v12 m-5-5 5 5 5-5 M4 16v5h16v-5',
  shield: 'm12 2 9 4v6c0 5-9 10-9 10S3 17 3 12V6l9-4Z m-4 10 3 3 5-6',
} as const;
export type IconName = keyof typeof paths;

export function Icon({ name }: { name: IconName }) {
  return (
    <svg
      className="icon"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d={paths[name]} />
    </svg>
  );
}
