// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

import { forwardRef, type ButtonHTMLAttributes } from 'react';
import { Busy } from './Busy';
import { Icon, type IconName } from './Icon';

type Props = ButtonHTMLAttributes<HTMLButtonElement> & {
  icon: IconName;
  variant?: 'primary' | 'secondary' | 'ghost' | 'danger' | 'danger-confirm';
  busy?: boolean;
};

export const Button = forwardRef<HTMLButtonElement, Props>(function Button(
  {
    icon,
    variant = 'secondary',
    busy = false,
    disabled,
    className = '',
    type = 'button',
    children,
    ...props
  },
  ref,
) {
  return (
    <button
      {...props}
      ref={ref}
      type={type}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
      className={`oa-button button button--${variant} ${variant === 'primary' ? 'oa-button--primary' : ''} ${className}`}
    >
      <span className="button-icon">{busy ? <Busy /> : <Icon name={icon} />}</span>
      <span>{children}</span>
    </button>
  );
});
