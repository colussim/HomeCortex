// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { act, fireEvent, renderHook, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { Chat } from '../features/Chat';
import { InterfaceProvider } from '../app/InterfaceContext';
import { Companion } from '../features/companion/Companion';
import { requestSpeech, restingFrame, voiceFrame } from '../features/companion/speech';
import { useSpeech } from '../features/companion/useSpeech';
import { deferred, fixtureResponse, renderInterface, response } from './support';

function audioResponse(size = 48, status = 200, type = 'audio/wav') {
  return new Response(new Uint8Array(size), { status, headers: { 'Content-Type': type } });
}

class MockAudioContext {
  static instances: MockAudioContext[] = [];
  state = 'running';
  destination = {};
  resume = vi.fn(async () => {});
  close = vi.fn(async () => {});
  decodeAudioData = vi.fn(async () => ({ duration: 2 }));
  source = {
    buffer: null,
    onended: null as (() => void) | null,
    connect: vi.fn(),
    disconnect: vi.fn(),
    start: vi.fn(),
    stop: vi.fn(),
  };
  analyser = {
    fftSize: 0,
    smoothingTimeConstant: 0,
    connect: vi.fn(),
    disconnect: vi.fn(),
    getByteTimeDomainData: vi.fn((data: Uint8Array) => data.fill(150)),
    getByteFrequencyData: vi.fn((data: Uint8Array) => data.fill(0)),
  };
  createBufferSource = vi.fn(() => this.source);
  createAnalyser = vi.fn(() => this.analyser);
  constructor() {
    MockAudioContext.instances.push(this);
  }
}

beforeEach(() => {
  MockAudioContext.instances = [];
});

describe('audio articulation and transport', () => {
  it('closes the mouth on silence and distinguishes bounded energy and spectral shapes', () => {
    const wave = (value: number) => new Uint8Array(128).fill(value);
    const balanced = new Uint8Array(128);
    const low = new Uint8Array(128).fill(255, 0, 12);
    const high = new Uint8Array(128).fill(255, 12, 80);
    expect(voiceFrame(wave(128), balanced)).toEqual(restingFrame);
    expect(voiceFrame(new Uint8Array(), balanced)).toEqual(restingFrame);
    expect(voiceFrame(wave(132), balanced).shape).toBe('m_small');
    expect(voiceFrame(wave(138), low).shape).toBe('m_ou');
    expect(voiceFrame(wave(150), low).shape).toBe('m_round');
    expect(voiceFrame(wave(150), high).shape).toBe('m_teeth');
    expect(voiceFrame(wave(138), balanced).shape).toBe('m_mid');
    expect(voiceFrame(wave(160), balanced).shape).toBe('m_open');
    expect(voiceFrame(wave(255), balanced).energy).toBe(1);
  });
  it('requests same origin speech without storing audio or credentials', async () => {
    vi.mocked(fetch).mockResolvedValue(audioResponse());
    const controller = new AbortController();
    expect((await requestSpeech('Original reply', controller.signal)).byteLength).toBe(48);
    expect(fetch).toHaveBeenCalledWith(
      '/api/v1/chat/speech',
      expect.objectContaining({
        method: 'POST',
        credentials: 'same-origin',
        cache: 'no-store',
        body: JSON.stringify({ text: 'Original reply' }),
      }),
    );
  });
  it.each([
    [401, 'application/json'],
    [502, 'audio/wav'],
    [200, 'application/json'],
    [200, ''],
  ])('rejects status %s with content type %s', async (status, type) => {
    const unauthorized = vi.fn();
    window.addEventListener('homecortex:unauthorized', unauthorized);
    vi.mocked(fetch).mockResolvedValue(audioResponse(48, status, type));
    await expect(requestSpeech('reply', new AbortController().signal)).rejects.toThrow();
    expect(unauthorized).toHaveBeenCalledTimes(status === 401 ? 1 : 0);
    window.removeEventListener('homecortex:unauthorized', unauthorized);
  });
  it.each([1, 24 * 1024 * 1024 + 1])('rejects an audio payload of %s bytes', async (size) => {
    vi.mocked(fetch).mockResolvedValue(audioResponse(size));
    await expect(requestSpeech('reply', new AbortController().signal)).rejects.toThrow();
  });
});

describe('speech lifecycle', () => {
  beforeEach(() => {
    vi.stubGlobal('AudioContext', MockAudioContext);
    vi.mocked(fetch).mockResolvedValue(audioResponse());
  });
  it('analyses actual playback and releases the graph when speech ends', async () => {
    const { result } = renderHook(() => useSpeech(true));
    expect(result.current.readFrame()).toEqual(restingFrame);
    await act(() => result.current.play(3, 'reply'));
    const context = MockAudioContext.instances[0];
    expect(result.current.playback).toEqual({ id: 3, phase: 'speaking' });
    expect(result.current.readFrame().shape).toBe('m_open');
    context.state = 'suspended';
    expect(result.current.readFrame()).toEqual(restingFrame);
    context.state = 'running';
    await act(async () => {
      context.source.onended?.();
    });
    expect(result.current.playback).toBeNull();
    expect(context.source.stop).toHaveBeenCalledOnce();
    expect(context.analyser.disconnect).toHaveBeenCalledOnce();
    expect(context.close).toHaveBeenCalledOnce();
    expect(context.source.onended).toBeNull();
  });
  it('cancels synthesis and ignores its late result', async () => {
    const pending = deferred<Response>();
    vi.mocked(fetch).mockReturnValue(pending.promise);
    const { result } = renderHook(() => useSpeech(true));
    let playing: Promise<void>;
    await act(async () => {
      playing = result.current.play(0, 'reply');
    });
    expect(result.current.playback?.phase).toBe('loading');
    const signal = vi.mocked(fetch).mock.calls[0][1]?.signal;
    act(() => result.current.stop());
    expect(signal?.aborted).toBe(true);
    await act(async () => {
      pending.resolve(audioResponse());
      await playing;
    });
    expect(MockAudioContext.instances[0].source.start).not.toHaveBeenCalled();
    expect(result.current.failed).toBe(false);
  });
  it('stops on navigation and disposal, and permits replacing a reply', async () => {
    const { result, rerender, unmount } = renderHook(({ active }) => useSpeech(active), {
      initialProps: { active: true },
    });
    await act(() => result.current.play(0, 'first'));
    await act(() => result.current.play(1, 'second'));
    expect(MockAudioContext.instances[0].close).toHaveBeenCalledOnce();
    rerender({ active: false });
    expect(MockAudioContext.instances[1].close).toHaveBeenCalledOnce();
    expect(result.current.playback).toBeNull();
    await act(() => result.current.play(2, 'hidden'));
    expect(MockAudioContext.instances).toHaveLength(2);
    rerender({ active: true });
    await act(() => result.current.play(3, 'third'));
    unmount();
    expect(MockAudioContext.instances[2].close).toHaveBeenCalledOnce();
  });
  it('handles missing browser support and constructor failures', async () => {
    vi.stubGlobal('AudioContext', undefined);
    const unsupported = renderHook(() => useSpeech(true));
    expect(unsupported.result.current.supported).toBe(false);
    await act(() => unsupported.result.current.play(0, 'reply'));
    expect(fetch).not.toHaveBeenCalled();
    unsupported.unmount();
    vi.stubGlobal(
      'AudioContext',
      class {
        constructor() {
          throw new Error('Unavailable');
        }
      },
    );
    const { result } = renderHook(() => useSpeech(true));
    await act(() => result.current.play(0, 'reply'));
    expect(result.current.failed).toBe(true);
  });
  it('preserves a retryable failure and closes resources after transport or decoder errors', async () => {
    vi.mocked(fetch).mockRejectedValueOnce(new Error('Disconnected'));
    const { result } = renderHook(() => useSpeech(true));
    await act(() => result.current.play(0, 'reply'));
    expect(result.current.failed).toBe(true);
    expect(result.current.playback).toBeNull();
    expect(MockAudioContext.instances[0].close).toHaveBeenCalledOnce();
    await act(() => result.current.play(0, 'reply'));
    expect(result.current.failed).toBe(false);
    act(() => result.current.stop());
  });
  it('ignores a decode completed after cancellation', async () => {
    const pending = deferred<{ duration: number }>();
    const { result } = renderHook(() => useSpeech(true));
    let playing: Promise<void>;
    await act(async () => {
      playing = result.current.play(0, 'reply');
      MockAudioContext.instances[0].decodeAudioData.mockReturnValue(pending.promise);
    });
    act(() => result.current.stop());
    await act(async () => {
      pending.resolve({ duration: 2 });
      await playing;
    });
    expect(MockAudioContext.instances[0].source.start).not.toHaveBeenCalled();
  });
  it('rejects excessive decoded duration', async () => {
    const { result } = renderHook(() => useSpeech(true));
    await act(async () => {
      const playing = result.current.play(0, 'reply');
      MockAudioContext.instances[0].decodeAudioData.mockResolvedValue({ duration: 181 });
      await playing;
    });
    expect(result.current.failed).toBe(true);
    expect(MockAudioContext.instances[0].source.start).not.toHaveBeenCalled();
  });
});

describe('companion presentation', () => {
  it('animates speech, blinking and pose, then rests for reduced motion or a hidden document', () => {
    const callbacks = new Map<number, FrameRequestCallback>();
    let id = 0;
    vi.stubGlobal(
      'requestAnimationFrame',
      vi.fn((callback: FrameRequestCallback) => {
        callbacks.set(++id, callback);
        return id;
      }),
    );
    vi.stubGlobal(
      'cancelAnimationFrame',
      vi.fn((key: number) => callbacks.delete(key)),
    );
    vi.spyOn(performance, 'now').mockReturnValue(0);
    const preference = Object.assign(new EventTarget(), { matches: false });
    vi.stubGlobal(
      'matchMedia',
      vi.fn(() => preference),
    );
    const frame = vi.fn(() => ({ shape: 'm_round' as const, energy: 0.8 }));
    const { container, rerender, unmount } = renderInterface(
      <Companion active motion readFrame={frame} />,
    );
    const step = (time: number) =>
      act(() => {
        const callback = callbacks.get(id)!;
        callbacks.delete(id);
        callback(time);
      });
    step(4400);
    expect(container.querySelector<HTMLElement>('[data-shape="m_round"]')?.style.opacity).toBe('1');
    expect(
      Number(container.querySelector<HTMLElement>('.companion-eyes')?.style.opacity),
    ).toBeCloseTo(1);
    expect(container.querySelector<HTMLElement>('.companion-artwork')?.style.transform).toContain(
      'rotate',
    );
    step(4410);
    expect(frame).toHaveBeenCalledOnce();
    preference.matches = true;
    act(() => preference.dispatchEvent(new Event('change')));
    expect(container.querySelector<HTMLElement>('[data-shape="m_round"]')?.style.opacity).toBe('0');
    expect(callbacks.size).toBe(0);
    preference.matches = false;
    act(() => preference.dispatchEvent(new Event('change')));
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    act(() => document.dispatchEvent(new Event('visibilitychange')));
    expect(callbacks.size).toBe(0);
    rerender(
      <InterfaceProvider>
        <Companion active motion={false} readFrame={frame} />
      </InterfaceProvider>,
    );
    unmount();
    expect(callbacks.size).toBe(0);
  });
  it('preserves the portrait when a facial patch cannot load', () => {
    const { container } = renderInterface(
      <Companion active={false} motion readFrame={() => restingFrame} />,
    );
    fireEvent.error(container.querySelector('.companion-eyes')!);
    expect(screen.getByText('Facial animation is unavailable.')).toBeInTheDocument();
    expect(container.querySelector('.companion-base')).toHaveAttribute('src', '/kira/base.png');
    expect(container.querySelector('.companion-mouth')).toBeNull();
  });
  it('reads a reply only on request and preserves text when speech fails', async () => {
    vi.stubGlobal('AudioContext', MockAudioContext);
    vi.mocked(fetch).mockImplementation(async (path) =>
      String(path).endsWith('/speech')
        ? audioResponse(48, 502)
        : response(fixtureResponse(String(path))),
    );
    renderInterface(<Chat />);
    fireEvent.click(screen.getByLabelText('Animate the face'));
    fireEvent.change(screen.getByLabelText('Your message'), { target: { value: 'Hello' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await screen.findByText('Original assistant answer');
    expect(MockAudioContext.instances).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: 'Read aloud' }));
    await screen.findByText(
      'Voice playback failed. Your reply is preserved. Try reading it again.',
    );
    expect(screen.getByText('Original assistant answer')).toBeInTheDocument();
    vi.mocked(fetch).mockResolvedValue(audioResponse());
    fireEvent.click(screen.getByRole('button', { name: 'Read aloud' }));
    await screen.findByText('Kira is speaking');
    fireEvent.click(screen.getByRole('button', { name: 'Stop reading' }));
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Stop reading' })).not.toBeInTheDocument(),
    );
  });
});
