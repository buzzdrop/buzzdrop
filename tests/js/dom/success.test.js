import { within } from '@testing-library/dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { COPIED_FLASH_MS, FAILED_FLASH_MS } from '../../../static/js/features/clipboard-feedback/index.js';
import { REVEAL_MS } from '../../../static/js/pages/success/success-page.js';
import { settleClipboard } from '../support/clipboard.js';
import { PAGE_PATH, SHARE_LINK, openSuccessPage, screen } from '../support/pages/success.js';

const PAGE_URL = `http://localhost${PAGE_PATH}`;
const copyLinkButton = () => screen.getByRole('button', { name: 'Copy link' });
const copyOneClickButton = () => screen.getByRole('button', { name: 'Copy one-click link' });
const copyPasswordButton = () => screen.getByRole('button', { name: 'Copy password' });
const passwordField = () => screen.getByLabelText('Password');
const passwordToggle = () => screen.getByRole('button', { name: 'Show password' });
const clipboardStatus = () => screen.getByRole('status', { name: 'Clipboard' });
const oneClickSection = () => within(screen.getByRole('region', { name: 'One-click link' }));

describe('success page', () => {
    beforeEach(() => {
        vi.useFakeTimers();
    });

    it('Copy copies the share link and flashes confirmation', async () => {
        const success = openSuccessPage();

        await success.copyShareLink();

        expect(copyLinkButton()).toHaveTextContent('Copied!');
        expect(await success.clipboardText()).toBe(SHARE_LINK);

        vi.advanceTimersByTime(COPIED_FLASH_MS - 1);
        expect(copyLinkButton()).toHaveTextContent('Copied!');
        expect(clipboardStatus()).toHaveTextContent('Link copied to clipboard.');

        vi.advanceTimersByTime(1);
        expect(copyLinkButton()).toHaveTextContent('Copy');
        expect(clipboardStatus()).toBeEmptyDOMElement();
    });

    it('a second Copy mid-flash starts its time again, then restores the original label', async () => {
        const success = openSuccessPage();

        await success.copyShareLink();
        vi.advanceTimersByTime(COPIED_FLASH_MS - 1);
        await success.copyShareLink();

        // The first flash's time is up.
        vi.advanceTimersByTime(1);
        expect(copyLinkButton()).toHaveTextContent('Copied!');
        expect(clipboardStatus()).toHaveTextContent('Link copied to clipboard.');

        // The last moment of the second's, then its end.
        vi.advanceTimersByTime(COPIED_FLASH_MS - 2);
        expect(copyLinkButton()).toHaveTextContent('Copied!');

        vi.advanceTimersByTime(1);
        expect(copyLinkButton()).toHaveTextContent('Copy');
    });

    it('Copy on the one-click link copies the link with the password', async () => {
        const success = openSuccessPage({ link: 'one-click', password: 'correct horse' });

        await success.copyOneClickLink();

        await vi.waitFor(() => expect(copyOneClickButton()).toHaveTextContent('Copied!'));
        expect(await success.clipboardText()).toBe(`${SHARE_LINK}#correct%20horse`);
        expect(clipboardStatus()).toHaveTextContent('One-click link copied to clipboard.');
    });

    it('Copy on the password copies the password and flashes confirmation', async () => {
        const success = openSuccessPage({ link: 'one-click', password: 'correct horse' });

        await success.copyPassword();

        await settleClipboard();
        expect(copyPasswordButton()).toHaveTextContent('Copied!');
        expect(await success.clipboardText()).toBe('correct horse');
        expect(clipboardStatus()).toHaveTextContent('Password copied to clipboard.');
        // Copying leaves the password masked on screen.
        expect(passwordField()).toHaveAttribute('type', 'password');

        vi.advanceTimersByTime(COPIED_FLASH_MS - 1);
        expect(copyPasswordButton()).toHaveTextContent('Copied!');

        vi.advanceTimersByTime(1);
        expect(copyPasswordButton()).toHaveTextContent('Copy');
        expect(clipboardStatus()).toBeEmptyDOMElement();
    });

    it('flashes "Failed" when the browser blocks the clipboard', async () => {
        const success = openSuccessPage({ link: 'one-click', clipboard: 'blocked' });

        await success.copyPassword();

        await settleClipboard();
        expect(copyPasswordButton()).toHaveTextContent('Failed');
        expect(clipboardStatus())
            .toHaveTextContent('Your browser blocked clipboard access, so the password was not copied.');

        vi.advanceTimersByTime(FAILED_FLASH_MS - 1);
        expect(copyPasswordButton()).toHaveTextContent('Failed');

        vi.advanceTimersByTime(1);
        expect(copyPasswordButton()).toHaveTextContent('Copy');
    });

    it('flashes "Failed" when the browser has no clipboard at all', async () => {
        const success = openSuccessPage({ link: 'one-click', clipboard: 'unavailable' });

        await success.copyOneClickLink();

        await vi.waitFor(() => expect(copyOneClickButton()).toHaveTextContent('Failed'));
        expect(clipboardStatus())
            .toHaveTextContent('Your browser blocked clipboard access, so the one-click link was not copied.');
    });

    it('Copy link still works without a Clipboard API, as over plain HTTP', async () => {
        const success = openSuccessPage({ clipboard: 'unavailable' });

        await success.copyShareLink();

        expect(copyLinkButton()).toHaveTextContent('Copied!');
        expect(clipboardStatus()).toHaveTextContent('Link copied to clipboard.');
    });

    it('Show reveals the password, then hides it again', async () => {
        const success = openSuccessPage({ link: 'one-click' });
        expect(passwordToggle()).toHaveAttribute('aria-pressed', 'false');
        expect(passwordToggle()).toHaveTextContent('Show');

        await success.revealPassword();

        expect(passwordField()).toHaveAttribute('type', 'text');
        expect(passwordToggle()).toHaveAttribute('aria-pressed', 'true');
        expect(passwordToggle()).toHaveTextContent('Hide');

        await success.hidePassword();

        expect(passwordField()).toHaveAttribute('type', 'password');
        expect(passwordToggle()).toHaveAttribute('aria-pressed', 'false');
        expect(passwordToggle()).toHaveTextContent('Show');
    });

    it('a revealed password hides itself after a while', async () => {
        const success = openSuccessPage({ link: 'one-click' });

        await success.revealPassword();
        vi.advanceTimersByTime(REVEAL_MS - 1);

        expect(passwordField()).toHaveAttribute('type', 'text');
        expect(passwordToggle()).toHaveAttribute('aria-pressed', 'true');

        vi.advanceTimersByTime(1);

        expect(passwordField()).toHaveAttribute('type', 'password');
        expect(passwordToggle()).toHaveAttribute('aria-pressed', 'false');
    });

    it('showing the password again starts its time again', async () => {
        const success = openSuccessPage({ link: 'one-click' });

        await success.revealPassword();
        vi.advanceTimersByTime(REVEAL_MS - 1);
        await success.hidePassword();
        await success.revealPassword();

        // The first reveal's time is up.
        vi.advanceTimersByTime(1);
        expect(passwordField()).toHaveAttribute('type', 'text');

        // The last moment of the second's, then its end.
        vi.advanceTimersByTime(REVEAL_MS - 2);
        expect(passwordField()).toHaveAttribute('type', 'text');
        expect(passwordToggle()).toHaveAttribute('aria-pressed', 'true');

        vi.advanceTimersByTime(1);
        expect(passwordField()).toHaveAttribute('type', 'password');
    });

    it('fills the password from a well-formed fragment', () => {
        openSuccessPage({ link: 'one-click', password: 'correct horse' });

        expect(passwordField()).toHaveValue('correct horse');
        expect(passwordToggle()).toBeEnabled();
        expect(copyPasswordButton()).toBeEnabled();
        expect(copyOneClickButton()).toBeEnabled();
    });

    it('shows the one-click link with its password masked, so it differs from the plain link', () => {
        openSuccessPage({ link: 'one-click', password: 'correct horse' });

        // The tail is what tells the two links apart; the password itself
        // stays off the screen, as it does in the password field.
        expect(oneClickSection().getByText(SHARE_LINK)).toBeVisible();
        expect(oneClickSection().getByText('#••••••')).toBeVisible();
        expect(screen.queryByText(/correct/)).toBeNull();
    });

    it('scrubs the fragment from the URL without adding a history entry', () => {
        const success = openSuccessPage({ link: 'one-click', query: 'x=1' });

        expect(success.url()).toBe(`${PAGE_URL}?x=1`);
        expect(success.historyLength()).toBe(1);
    });

    it('without a password fragment swaps the password and one-click blocks for the note (#233)', () => {
        const success = openSuccessPage();

        // A reload or a typed URL: the password was shown once and is never
        // stored, so the page says so instead of rendering empty fields.
        expect(success.url()).toBe(PAGE_URL);
        expect(screen.getByText(/never stored/)).toBeVisible();
        expect(passwordField()).not.toBeVisible();
        expect(screen.queryByRole('region', { name: 'One-click link' })).toBeNull();
        // The share link alone is still there to copy.
        expect(screen.getByLabelText('Link')).toBeVisible();
        expect(copyLinkButton()).toBeEnabled();
    });

    it('scrubs a mangled fragment and shows the same no-password note', () => {
        const success = openSuccessPage({ link: 'mangled' });

        expect(success.url()).toBe(PAGE_URL);
        expect(screen.getByText(/never stored/)).toBeVisible();
        expect(passwordField()).not.toBeVisible();
        expect(screen.queryByRole('region', { name: 'One-click link' })).toBeNull();
    });
});
