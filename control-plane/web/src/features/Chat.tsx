// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useState, type FormEvent } from 'react';
import { mutate } from '../api/client';
import { useInterface } from '../app/InterfaceContext';
import { Button } from '../components/Button';
import { Feedback } from '../components/Feedback';
import { useOperation } from '../hooks/useOperation';
import { Companion } from './companion/Companion';
import { useSpeech } from './companion/useSpeech';

type Message = { kind: 'welcome' | 'user' | 'answer' | 'failure'; text?: string; room?: string };

export function Chat({ active = true }: { active?: boolean }) {
  const { t } = useInterface();
  const [messages, setMessages] = useState<Message[]>([{ kind: 'welcome' }]);
  const [text, setText] = useState('');
  const [room, setRoom] = useState('chat');
  const operation = useOperation();
  const speech = useSpeech(active);
  const [motion, setMotion] = useState(true);
  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const prompt = text.trim();
    if (!prompt || operation.pending) return;
    speech.stop();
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
      <aside className="companion-panel" aria-label={t.companion.title}>
        <Companion active={active} motion={motion} readFrame={speech.readFrame} />
        <div className="companion-details">
          <p className="oa-kicker">{t.companion.title}</p>
          <h2>Kira</h2>
          <p className="meta" role="status">
            {speech.playback?.phase === 'loading'
              ? t.companion.preparing
              : speech.playback?.phase === 'speaking'
                ? t.companion.speaking
                : operation.pending
                  ? t.companion.thinking
                  : t.companion.ready}
          </p>
          <label className="companion-motion">
            <input
              type="checkbox"
              checked={motion}
              onChange={(event) => setMotion(event.target.checked)}
            />
            {t.companion.motion}
          </label>
          <p className="meta">{speech.supported ? t.companion.hint : t.companion.unsupported}</p>
          {speech.playback && (
            <Button icon="stop" onClick={speech.stop}>
              {t.companion.stop}
            </Button>
          )}
          {speech.failed && (
            <p className="feedback error" role="alert">
              {t.companion.failed}
            </p>
          )}
        </div>
      </aside>
      <div className="chat-conversation">
        <div className="chat-identity">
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
              {message.kind === 'answer' && (
                <Button
                  icon="play"
                  variant="ghost"
                  disabled={
                    !speech.supported ||
                    message.text!.length > 8000 ||
                    speech.playback?.id === index
                  }
                  busy={speech.playback?.id === index && speech.playback.phase === 'loading'}
                  onClick={() => void speech.play(index, message.text!)}
                >
                  {t.companion.read}
                </Button>
              )}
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
      </div>
    </section>
  );
}
