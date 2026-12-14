// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useEffect, useRef, useState } from 'react';
import { streamChat, type ChatPhase } from '../api/chat';

type Message = {
  id: number;
  kind: 'welcome' | 'user' | 'answer' | 'draft' | 'interrupted' | 'failure';
  text?: string;
  room?: string;
};

export function useChat() {
  const [messages, setMessages] = useState<Message[]>([{ id: 0, kind: 'welcome' }]);
  const [pending, setPending] = useState(false);
  const [phase, setPhase] = useState<ChatPhase>('thinking');
  const [error, setError] = useState<unknown>(null);
  const sequence = useRef(0);
  const controller = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      controller.current?.abort();
    };
  }, []);

  async function send(text: string, room: string): Promise<void> {
    const prompt = text.trim();
    if (!prompt || controller.current) return;
    const request = new AbortController();
    controller.current = request;
    const user = ++sequence.current;
    const answer = ++sequence.current;
    setMessages((current) => [
      ...current,
      { id: user, kind: 'user', text: prompt, room },
      { id: answer, kind: 'draft', text: '' },
    ]);
    setPending(true);
    setPhase('thinking');
    setError(null);
    function update(kind: Message['kind'], text?: string) {
      if (mounted.current)
        setMessages((current) =>
          current.map((message) =>
            message.id === answer ? { ...message, kind, text: text ?? message.text } : message,
          ),
        );
    }
    try {
      const reply = await streamChat({ text: prompt, room }, request.signal, (event) => {
        if (!mounted.current || request.signal.aborted) return;
        if (event.type === 'status') setPhase(event.phase);
        if (event.type === 'reset') update('draft', '');
        if (event.type === 'delta') {
          setPhase('responding');
          setMessages((current) =>
            current.map((message) =>
              message.id === answer ? { ...message, text: message.text + event.text } : message,
            ),
          );
        }
      });
      update('answer', reply);
    } catch (reason) {
      update(request.signal.aborted ? 'interrupted' : 'failure');
      if (mounted.current && !request.signal.aborted) setError(reason);
    } finally {
      controller.current = null;
      if (mounted.current) setPending(false);
    }
  }

  return { messages, pending, phase, error, send, stop: () => controller.current?.abort() };
}
