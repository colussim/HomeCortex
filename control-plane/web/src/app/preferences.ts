// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import themes from '../brand/themes.json';

export type Locale = 'en' | 'fr';
export const themeIds = [
  'dark',
  'lagon-electrique',
  'cerise-orbitale',
  'bleu-solaire',
  'cobalt-editorial',
] as const;
export type Theme = (typeof themeIds)[number];
export { themes };

export function readPreference(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function writePreference(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // A blocked storage write must not prevent an appearance or language change.
  }
}

export function resolveTheme(value: string | null): Theme {
  if (value === 'light') return 'lagon-electrique';
  return themeIds.includes(value as Theme) ? (value as Theme) : 'dark';
}

export function initialLocale(): Locale {
  const saved = readPreference('homecortex-locale');
  return saved === 'en' || saved === 'fr'
    ? saved
    : navigator.language.toLowerCase().startsWith('fr')
      ? 'fr'
      : 'en';
}
