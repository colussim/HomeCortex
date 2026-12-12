// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { ApiError } from '../../api/client';

export const mouthShapes = [
  'rest',
  'm_small',
  'm_mid',
  'm_open',
  'm_round',
  'm_ou',
  'm_teeth',
] as const;
export type MouthShape = (typeof mouthShapes)[number];
export type VoiceFrame = { shape: MouthShape; energy: number };
export const restingFrame: VoiceFrame = { shape: 'rest', energy: 0 };

// Energy and spectral balance describe articulation without claiming phoneme alignment.
export function voiceFrame(wave: Uint8Array, spectrum: Uint8Array): VoiceFrame {
  const power = wave.reduce((sum, value) => sum + ((value - 128) / 128) ** 2, 0);
  const energy = Math.min(1, Math.sqrt(power / Math.max(1, wave.length)) * 4);
  if (energy < 0.06) return restingFrame;
  const low = spectrum.slice(0, 12).reduce((sum, value) => sum + value, 0);
  const high = spectrum.slice(12, 80).reduce((sum, value) => sum + value, 0);
  const shape =
    energy < 0.2
      ? 'm_small'
      : high > low * 1.8
        ? 'm_teeth'
        : low > high * 2
          ? energy > 0.5
            ? 'm_round'
            : 'm_ou'
          : energy > 0.65
            ? 'm_open'
            : 'm_mid';
  return { shape, energy };
}

export async function requestSpeech(text: string, signal: AbortSignal): Promise<ArrayBuffer> {
  const response = await fetch('/api/v1/chat/speech', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text }),
    credentials: 'same-origin',
    cache: 'no-store',
    signal: AbortSignal.any([signal, AbortSignal.timeout(95_000)]),
  });
  if (response.status === 401) window.dispatchEvent(new Event('homecortex:unauthorized'));
  if (!response.ok || !response.headers.get('Content-Type')?.startsWith('audio/wav'))
    throw new ApiError(response.status);
  const audio = await response.arrayBuffer();
  if (audio.byteLength < 44 || audio.byteLength > 24 * 1024 * 1024)
    throw new Error('Speech audio exceeds supported bounds.');
  return audio;
}
