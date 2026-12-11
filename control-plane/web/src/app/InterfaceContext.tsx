// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import en from '../locales/en.json';
import fr from '../locales/fr.json';
import {
  initialLocale,
  readPreference,
  resolveTheme,
  writePreference,
  type Locale,
  type Theme,
} from './preferences';

export type Translation = typeof en;
type Interface = {
  locale: Locale;
  t: Translation;
  theme: Theme;
  setLocale: (locale: Locale) => void;
  setTheme: (theme: Theme) => void;
};
const InterfaceContext = createContext<Interface | null>(null);

export function InterfaceProvider({ children }: { children: ReactNode }) {
  const [locale, setLocale] = useState(initialLocale);
  const [theme, setTheme] = useState(() => resolveTheme(readPreference('homecortex-theme')));
  useEffect(() => {
    document.documentElement.lang = locale;
    writePreference('homecortex-locale', locale);
  }, [locale]);
  useEffect(() => {
    document.documentElement.dataset.oaTheme = theme;
    writePreference('homecortex-theme', theme);
  }, [theme]);
  const value = useMemo(
    () => ({ locale, t: locale === 'fr' ? fr : en, theme, setLocale, setTheme }),
    [locale, theme],
  );
  return <InterfaceContext.Provider value={value}>{children}</InterfaceContext.Provider>;
}

export function useInterface(): Interface {
  const context = useContext(InterfaceContext);
  if (!context) throw new Error('InterfaceProvider is required.');
  return context;
}
