import { vi } from 'vitest';

/** Let the clipboard answer without moving the fake clock, as vi.waitFor would. */
export const settleClipboard = () => vi.advanceTimersByTimeAsync(0);

/** How long "Copied!" and "Failed" stay on a button (features/clipboard-feedback). */
export const COPIED_FLASH_MS = 2000;
export const FAILED_FLASH_MS = 4000;
