import { vi } from 'vitest';

/** Let the clipboard answer without moving the fake clock, as vi.waitFor would. */
export const settleClipboard = () => vi.advanceTimersByTimeAsync(0);
