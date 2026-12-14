// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../dist/', import.meta.url));
const fixtures = JSON.parse(
  await readFile(new URL('../src/test/browser-fixtures.json', import.meta.url), 'utf8'),
);
const files = new Map(
  ['config', 'prompt_fr', 'prompt_suffix_fr', 'prompt_en', 'prompt_suffix_en'].map((id) => [
    id,
    id === 'config' ? 'llm:\n  model: qwen2.5:3b\n' : 'Original prompt fixture\n',
  ]),
);
const types = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.ttf': 'font/ttf',
  '.png': 'image/png',
  '.json': 'application/json',
};
let authenticated = process.env.HOME_CORTEX_PREVIEW_AUTH !== 'required';
const server = createServer(async (req, res) => {
  res.setHeader(
    'Content-Security-Policy',
    "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'",
  );
  const path = new URL(req.url, 'http://127.0.0.1').pathname;
  const json = (body, status = 200) => {
    res.writeHead(status, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify(body));
  };
  try {
    if (path === '/auth/session') {
      if (req.method === 'DELETE') {
        authenticated = false;
        res.writeHead(204);
        res.end();
      } else {
        if (req.method === 'POST') authenticated = true;
        json({ authenticated });
      }
      return;
    }
    res.setHeader('ETag', '"fixture-revision"');
    if (path === '/api/v1/events' || path === '/api/v1/logs/stream') {
      res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' });
      const message = path.endsWith('/events')
        ? `event: services\ndata: ${JSON.stringify({ services: fixtures.services })}\n\n`
        : `data: ${JSON.stringify({ line: 'Fixture: application startup complete' })}\n\n`;
      res.write(message);
      const timer = setInterval(() => res.write(': heartbeat\n\n'), 10000);
      req.on('close', () => clearInterval(timer));
      return;
    }
    if (path.startsWith('/api/')) {
      const chunks = [];
      let size = 0;
      for await (const chunk of req) {
        size += chunk.length;
        if (size > 1_048_576) {
          json({ error: 'Fixture request limit exceeded' }, 413);
          return;
        }
        chunks.push(chunk);
      }
      const body = chunks.length ? JSON.parse(Buffer.concat(chunks).toString('utf8')) : {};
      const file = path.split('/').at(-1);
      if (path.startsWith('/api/v1/files/') && files.has(file)) {
        if (req.method === 'PUT') files.set(file, body.content);
        json({ content: files.get(file) });
        return;
      }
      if (req.method === 'POST') {
        if (path === '/api/v1/chat/stream') {
          res.writeHead(200, {
            'Content-Type': 'application/x-ndjson',
            'Cache-Control': 'no-store',
          });
          const parts = [
            'Fixture response. ',
            'The conversation is progressive. ',
            'No household command was executed.',
          ];
          res.write(JSON.stringify({ type: 'status', phase: 'thinking' }) + '\n');
          let index = 0;
          const timer = setInterval(() => {
            res.write(JSON.stringify({ type: 'delta', text: parts[index++] }) + '\n');
            if (index === parts.length) {
              clearInterval(timer);
              res.end(JSON.stringify({ type: 'done', result: { reply: parts.join('') } }) + '\n');
            }
          }, 600);
          res.on('close', () => clearInterval(timer));
          return;
        }
        if (path === '/api/v1/chat')
          json({ reply: 'Fixture response. No household command was executed.' });
        else if (
          /^\/api\/v1\/(services\/homecortex-core\/(start|stop|restart)|ollama\/model\/(load|unload|restart)|backups(\/[^/]+\/restore)?)$/.test(
            path,
          )
        )
          json({ status: 'accepted' });
        else json({ error: 'Unknown fixture operation' }, 404);
        return;
      }
      const key = path === '/api/v1/ollama/model' ? 'model' : path.split('/').at(-1);
      if (!(key in fixtures)) {
        json({ error: 'Unknown fixture resource' }, 404);
        return;
      }
      const value = fixtures[key];
      json(
        key === 'services' || key === 'backups'
          ? { [key]: value }
          : key === 'resources'
            ? { ...value, time: new Date().toISOString() }
            : value,
      );
      return;
    }
    const file = resolve(root, `.${decodeURIComponent(path === '/' ? '/index.html' : path)}`);
    if (!file.startsWith(root.endsWith(sep) ? root : root + sep)) {
      json({ error: 'Invalid fixture path' }, 400);
      return;
    }
    const content = await readFile(file);
    res.writeHead(200, { 'Content-Type': types[extname(file)] ?? 'application/octet-stream' });
    res.end(content);
  } catch {
    json({ error: 'Fixture resource unavailable' }, 404);
  }
});
server.listen(48323, '127.0.0.1', () => console.log('Synthetic preview: http://127.0.0.1:48323'));
