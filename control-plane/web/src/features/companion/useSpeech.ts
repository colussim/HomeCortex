// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useCallback, useEffect, useRef, useState } from 'react';
import { requestSpeech, restingFrame, voiceFrame } from './speech';

type Session = {
  controller: AbortController;
  context: AudioContext;
  source?: AudioBufferSourceNode;
  analyser?: AnalyserNode;
  wave: Uint8Array<ArrayBuffer>;
  spectrum: Uint8Array<ArrayBuffer>;
};
type Playback = { id: number; phase: 'loading' | 'speaking' };

export function useSpeech(active: boolean) {
  const session = useRef<Session | null>(null);
  const [playback, setPlayback] = useState<Playback | null>(null);
  const [failed, setFailed] = useState(false);
  const supported = typeof AudioContext !== 'undefined';
  const stop = useCallback(() => {
    const current = session.current;
    session.current = null;
    setPlayback(null);
    if (!current) return;
    current.controller.abort();
    if (current.source) {
      current.source.onended = null;
      current.source.stop();
      current.source.disconnect();
    }
    current.analyser?.disconnect();
    void current.context.close().catch(() => setFailed(true));
  }, []);

  useEffect(() => stop, [active, stop]);

  const play = useCallback(
    async (id: number, text: string) => {
      stop();
      setFailed(false);
      if (!active || !supported) return;
      let current: Session | null = null;
      try {
        const context = new AudioContext();
        current = {
          controller: new AbortController(),
          context,
          wave: new Uint8Array(512),
          spectrum: new Uint8Array(256),
        };
        session.current = current;
        setPlayback({ id, phase: 'loading' });
        // Unlock playback during the explicit user gesture before waiting for synthesis.
        await context.resume();
        if (session.current !== current) return;
        const bytes = await requestSpeech(text, current.controller.signal);
        if (session.current !== current) return;
        const buffer = await context.decodeAudioData(bytes);
        if (session.current !== current) return;
        if (!Number.isFinite(buffer.duration) || buffer.duration <= 0 || buffer.duration > 180)
          throw new Error('Speech duration exceeds supported bounds.');
        const analyser = context.createAnalyser();
        analyser.fftSize = 512;
        analyser.smoothingTimeConstant = 0.65;
        const source = context.createBufferSource();
        source.buffer = buffer;
        source.connect(analyser);
        analyser.connect(context.destination);
        current.analyser = analyser;
        source.onended = () => {
          if (session.current === current) stop();
        };
        source.start();
        current.source = source;
        setPlayback({ id, phase: 'speaking' });
      } catch {
        if (current === null || session.current === current) {
          stop();
          setFailed(true);
        }
      }
    },
    [active, supported, stop],
  );

  const readFrame = useCallback(() => {
    const current = session.current;
    if (!current?.analyser || current.context.state !== 'running') return restingFrame;
    current.analyser.getByteTimeDomainData(current.wave);
    current.analyser.getByteFrequencyData(current.spectrum);
    return voiceFrame(current.wave, current.spectrum);
  }, []);

  return { playback, failed, supported, play, stop, readFrame };
}
