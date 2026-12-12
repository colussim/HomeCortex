// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { useEffect, useRef, useState } from 'react';
import { useInterface } from '../../app/InterfaceContext';
import { mouthShapes, type MouthShape, type VoiceFrame } from './speech';

type Props = { active: boolean; motion: boolean; readFrame: () => VoiceFrame };

export function Companion({ active, motion, readFrame }: Props) {
  const { t } = useInterface();
  const portrait = useRef<HTMLDivElement>(null);
  const mouth = useRef<HTMLDivElement>(null);
  const eyes = useRef<HTMLImageElement>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const preference = window.matchMedia?.('(prefers-reduced-motion: reduce)');
    let request = 0;
    let last = 0;
    let shape: MouthShape = 'rest';
    let changedAt = 0;
    const origin = performance.now();
    function rest() {
      shape = 'rest';
      changedAt = 0;
      if (portrait.current) portrait.current.style.transform = '';
      if (eyes.current) eyes.current.style.opacity = '0';
      for (const image of mouth.current?.children ?? []) (image as HTMLElement).style.opacity = '0';
    }
    function animate(now: number) {
      if (now - last >= 40) {
        last = now;
        const frame = readFrame();
        // Hold each articulation briefly to avoid flicker between adjacent audio windows.
        if (frame.shape !== shape && (frame.shape === 'rest' || now - changedAt >= 100)) {
          shape = frame.shape;
          changedAt = now;
        }
        const seconds = (now - origin) / 1000;
        if (portrait.current)
          portrait.current.style.transform = `translateY(${Math.sin(seconds * 1.1) * 1.2}px) rotate(${Math.sin(seconds * 0.53) * (0.12 + frame.energy * 0.15)}deg) scale(1.015)`;
        const blink = seconds % 6.1;
        if (eyes.current)
          eyes.current.style.opacity = String(
            blink > 4.3 && blink < 4.5 ? Math.sin(((blink - 4.3) * Math.PI) / 0.2) ** 2 : 0,
          );
        for (const image of mouth.current?.children ?? []) {
          const element = image as HTMLElement;
          element.style.opacity = element.dataset.shape === shape ? '1' : '0';
        }
      }
      request = requestAnimationFrame(animate);
    }
    function update() {
      cancelAnimationFrame(request);
      rest();
      if (active && motion && !preference?.matches && !document.hidden)
        request = requestAnimationFrame(animate);
    }
    update();
    preference?.addEventListener('change', update);
    document.addEventListener('visibilitychange', update);
    return () => {
      cancelAnimationFrame(request);
      preference?.removeEventListener('change', update);
      document.removeEventListener('visibilitychange', update);
      rest();
    };
  }, [active, motion, readFrame]);

  return (
    <div className="companion-portrait" role="img" aria-label={t.companion.portrait}>
      <div ref={portrait} className="companion-artwork">
        <img
          className="companion-base"
          src="/kira/base.png"
          alt=""
          onError={() => setFailed(true)}
        />
        {!failed && (
          <>
            <div ref={mouth} className="companion-mouth" aria-hidden="true">
              {mouthShapes
                .filter((shape) => shape !== 'rest')
                .map((shape) => (
                  <img
                    key={shape}
                    src={`/kira/mouth/${shape}.png`}
                    data-shape={shape}
                    alt=""
                    onError={() => setFailed(true)}
                  />
                ))}
            </div>
            <img
              ref={eyes}
              className="companion-eyes"
              src="/kira/eyes/e_closed.png"
              alt=""
              aria-hidden="true"
              onError={() => setFailed(true)}
            />
          </>
        )}
      </div>
      {failed && <p className="companion-artwork-warning">{t.companion.artworkFailed}</p>}
    </div>
  );
}
