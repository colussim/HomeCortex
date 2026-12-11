// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import type { Locale } from './preferences';

export function formatNumber(value: number | undefined, locale: Locale, unit = ''): string {
  if (value === undefined || !Number.isFinite(value)) return '…';
  return `${new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(value)}${unit ? ` ${unit}` : ''}`;
}

export function formatBytes(value: number | undefined, locale: Locale): string {
  if (value === undefined || !Number.isFinite(value) || value < 0) return '…';
  const units = locale === 'fr' ? ['o', 'Ko', 'Mo', 'Go', 'To'] : ['B', 'KB', 'MB', 'GB', 'TB'];
  const exponent = Math.min(
    value === 0 ? 0 : Math.floor(Math.log(value) / Math.log(1024)),
    units.length - 1,
  );
  return formatNumber(value / 1024 ** Math.max(0, exponent), locale, units[Math.max(0, exponent)]);
}

export function formatDate(value: string, locale: Locale): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeStyle: 'short' }).format(date);
}
