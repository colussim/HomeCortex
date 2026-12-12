// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { SessionGate } from './components/SessionGate';
import { App } from './app/App';
import { InterfaceProvider } from './app/InterfaceContext';
import './styles/reset.css';
import './styles/brand/obsidian-aurora.css';
import './styles.css';
import './styles/brand/theme-fonts.css';
import './styles/brand/lagon-electrique.css';
import './styles/brand/cerise-orbitale.css';
import './styles/brand/bleu-solaire.css';
import './styles/brand/cobalt-editorial.css';
import './styles/brand/template-primitives.css';
import './styles/brand/busy.css';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <InterfaceProvider>
      <SessionGate>
        <App />
      </SessionGate>
    </InterfaceProvider>
  </StrictMode>,
);
