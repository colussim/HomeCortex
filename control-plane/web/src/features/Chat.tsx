// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useState, type FormEvent } from 'react';
import { mutate } from '../api/client';
import { useInterface } from '../app/InterfaceContext';
import { Button } from '../components/Button';
import { Feedback } from '../components/Feedback';
import { useOperation } from '../hooks/useOperation';

type Message = { kind: 'welcome' | 'user' | 'answer' | 'failure'; text?: string; room?: string };

export function Chat() {
  const { t } = useInterface();
  const [messages, setMessages] = useState<Message[]>([{ kind: 'welcome' }]);
  const [text, setText] = useState('');
  const [room, setRoom] = useState('chat');
  const operation = useOperation();
  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const prompt = text.trim();
    if (!prompt || operation.pending) return;
    const succeeded = await operation.run('chat', async () => {
      setMessages((current) => [...current, { kind: 'user', text: prompt, room }]);
      setText('');
      const body = await mutate<{ reply?: string; error?: string }>('/api/v1/chat', {
        text: prompt,
        room,
      });
      if (typeof body.reply !== 'string' || !body.reply.trim())
        throw new Error('The assistant response did not contain a reply.');
      setMessages((current) => [...current, { kind: 'answer', text: body.reply }]);
    });
    if (!succeeded) setMessages((current) => [...current, { kind: 'failure' }]);
  }
  return (
    <section className="chat-panel" data-oa-context="app">
      <div className="chat-identity">
        <img src="/kira-avatar.png" alt="" />
        <div>
          <h2>{t.conversation}</h2>
          <p className="meta">{t.chatReady}</p>
        </div>
      </div>
      <div className="messages">
        {messages.map((message, index) => (
          <article
            key={index}
            className={`message ${message.kind === 'user' ? 'message--user' : ''} ${message.kind === 'failure' ? 'message--failure' : ''}`}
          >
            <p className="message-author">
              {message.kind === 'user'
                ? t.you
                : message.kind === 'failure'
                  ? t.actionFailed
                  : 'Kira'}
              {message.room && <span className="meta"> · {message.room}</span>}
            </p>
            <p>
              {message.kind === 'welcome'
                ? t.welcome
                : message.kind === 'failure'
                  ? t.chatFailure
                  : message.text}
            </p>
          </article>
        ))}
      </div>
      <Feedback error={operation.error} />
      <form className="composer" onSubmit={(event) => void send(event)}>
        <label className="field-label">
          {t.yourMessage}
          <textarea
            className="oa-field"
            value={text}
            maxLength={8000}
            onChange={(event) => setText(event.target.value)}
            placeholder={t.chatPlaceholder}
            readOnly={operation.pending !== null}
            required
          />
        </label>
        <div className="composer-controls">
          <label className="room-field">
            {t.room}
            <input
              className="oa-field"
              value={room}
              maxLength={128}
              onChange={(event) => setRoom(event.target.value)}
              disabled={operation.pending !== null}
            />
          </label>
          <Button
            type="submit"
            icon="send"
            variant="primary"
            busy={operation.pending !== null}
            disabled={!text.trim()}
          >
            {operation.pending ? t.actionInProgress : t.send}
          </Button>
        </div>
      </form>
    </section>
  );
}
