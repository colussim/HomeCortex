// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail = '',
  ) {
    super('The Control Plane request failed.');
  }
}

export async function requestWithMetadata<T>(
  path: string,
  options: RequestInit = {},
): Promise<{ body: T; revision: string }> {
  const deadline = AbortSignal.timeout(120_000);
  const signal = options.signal ? AbortSignal.any([options.signal, deadline]) : deadline;
  let response: Response;
  try {
    response = await fetch(path, { ...options, signal, credentials: 'same-origin' });
  } catch (error) {
    if (options.signal?.aborted) throw error;
    throw new ApiError(0);
  }
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    if (response.status === 401) window.dispatchEvent(new Event('homecortex:unauthorized'));
    const detail =
      body && typeof body === 'object' && 'error' in body && typeof body.error === 'string'
        ? body.error
        : '';
    throw new ApiError(response.status, detail);
  }
  if (body === null) throw new ApiError(response.status);
  return { body: body as T, revision: response.headers.get('ETag') ?? '' };
}

export async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  return (await requestWithMetadata<T>(path, options)).body;
}

export function mutate<T>(
  path: string,
  body?: unknown,
  method = 'POST',
  revision?: string,
): Promise<T> {
  return request<T>(path, {
    method,
    ...(body === undefined
      ? {}
      : {
          headers: {
            'Content-Type': 'application/json',
            ...(revision ? { 'If-Match': revision } : {}),
          },
          body: JSON.stringify(body),
        }),
  });
}

export function parseStreamData(data: string): Record<string, unknown> | null {
  try {
    const value: unknown = JSON.parse(data);
    return value !== null && typeof value === 'object' && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}
