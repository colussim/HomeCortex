// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useState } from 'react';
import { useInterface } from '../app/InterfaceContext';
import { themes, type Locale, type Theme } from '../app/preferences';
import { Button } from './Button';
import { Dialog } from './Dialog';

function Appearance({ onClose }: { onClose: () => void }) {
  const { t, theme, setTheme } = useInterface();
  return (
    <Dialog title={t.appearance} onClose={onClose}>
      <p className="secondary">{t.appearanceIntro}</p>
      <fieldset className="theme-options">
        <legend className="sr-only">{t.appearance}</legend>
        {themes.map((item) => (
          <label className="theme-option" key={item.id}>
            <input
              type="radio"
              name="appearance"
              value={item.id}
              checked={theme === item.id}
              onChange={() => setTheme(item.id as Theme)}
            />
            <span>
              <strong>{item.id === 'dark' ? 'Obsidian Aurora' : item.name}</strong>
              <span className="theme-fonts">{item.fonts}</span>
              <span className="theme-swatches" aria-hidden="true">
                {item.swatches.map((color) => (
                  <span key={color} style={{ background: color }} />
                ))}
              </span>
            </span>
          </label>
        ))}
      </fieldset>
    </Dialog>
  );
}

export function InterfaceControls() {
  const { t, locale, setLocale } = useInterface();
  const [open, setOpen] = useState(false);
  return (
    <div className="topbar-controls">
      <label className="locale-field">
        {t.language}
        <select
          className="oa-field"
          value={locale}
          onChange={(event) => setLocale(event.target.value as Locale)}
        >
          <option value="fr">FR</option>
          <option value="en">EN</option>
        </select>
      </label>
      <Button icon="settings" onClick={() => setOpen(true)}>
        {t.appearance}
      </Button>
      {open && <Appearance onClose={() => setOpen(false)} />}
    </div>
  );
}
