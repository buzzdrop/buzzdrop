import { describe, expect, it, vi } from 'vitest';
import { COPIED_FLASH_MS } from '../../../static/js/features/clipboard-feedback/index.js';
import { settleClipboard } from '../support/clipboard.js';
import { DEFAULT_MESSAGE, DEFAULT_PASSWORD, openShare, screen } from '../support/pages/view.js';

const WRONG_PASSWORD = 'wrong horse';
const HEX64 = /^[0-9a-f]{64}$/;
const decryptButton = () => screen.getByRole('button', { name: /^Decrypt and / });
const passwordField = () => screen.getByLabelText('Password');
const decryptedText = () => screen.getByRole('region', { name: 'Decrypted text' });
const progressBar = () => screen.getByRole('progressbar', { name: 'Decryption progress' });
const queryProgressBar = () => screen.queryByRole('progressbar', { name: 'Decryption progress' });

describe('view page', () => {
    it('a message is shown in the page once decrypted', async () => {
        const share = await openShare();

        await share.decryptWithPassword(DEFAULT_PASSWORD);

        expect(decryptedText()).toHaveTextContent(DEFAULT_MESSAGE);
        expect(screen.getByRole('status')).toHaveTextContent('Text decrypted successfully.');
        expect(passwordField()).not.toBeVisible();
        expect(screen.queryByRole('button', { name: 'Decrypt and view' })).toBeNull();
        expect(await share.decryptionRecorded()).toBe(true);
    });

    it('Enter in the password field decrypts without leaving the page', async () => {
        const share = await openShare();

        await share.decryptWithEnter(DEFAULT_PASSWORD);

        expect(decryptedText()).toHaveTextContent(DEFAULT_MESSAGE);
        expect(share.formsSubmitted()).toEqual([]);
    });

    // The blob is dead without H, so it isn't fetched up front: /download
    // only answers the ticket a winning /release minted. Decrypt is ready
    // immediately.
    it('the blob downloads only after the password is proven', async () => {
        const share = await openShare({ download: 'in-progress' });
        expect(decryptButton()).toBeEnabled();
        // No upfront fetch — the ciphertext waits for a winning /release.
        expect(share.requestsSent()).toEqual([]);

        const attempt = share.decryptWithPassword(DEFAULT_PASSWORD);
        // The held download: the attempt can't finish before it lands.
        await share.finishDownload();
        await attempt;

        expect(decryptedText()).toHaveTextContent(DEFAULT_MESSAGE);
        expect(share.requestsSent().map((request) => new URL(request.url).pathname)).toEqual([
            `/release/${share.fileId}`,
            `/download/${share.fileId}`,
            `/report_decryption/${share.fileId}`,
        ]);
    });

    // A step with no percentage is shown busy: no aria-valuenow, just the
    // step's name (progressShown flags a percentage left on a busy step).
    it('the progress bar names each step, with the download as a percentage', async () => {
        const share = await openShare({ type: 'file', content: 'report body', download: 'in-progress' });
        expect(queryProgressBar()).toBeNull();

        const attempt = share.decryptWithPassword(DEFAULT_PASSWORD);
        await vi.waitFor(() => expect(progressBar()).toHaveAttribute('aria-valuetext', 'Downloading… 0%'));
        await share.finishDownload();
        await attempt;

        expect(share.progressShown()).toEqual([
            'Checking password…', 'Getting key…', 'Downloading… 0%', 'Downloading… 100%', 'Decrypting…',
        ]);
        expect(queryProgressBar()).toBeNull();
        expect(screen.getByRole('status')).toHaveTextContent('Download complete.');
    });

    it('the status line is a live region, so outcomes are announced', async () => {
        await openShare();

        expect(screen.getByRole('status')).toHaveTextContent('Enter the password to reveal this note.');
    });

    it('Copy copies the message and shows "Copied!"', async () => {
        const share = await openShare();
        await share.decryptWithPassword(DEFAULT_PASSWORD);
        vi.useFakeTimers();

        await share.copyMessage();

        const copy = screen.getByRole('button', { name: 'Copy text' });
        await settleClipboard();
        expect(copy).toHaveTextContent('Copied!');
        expect(screen.getByRole('status')).toHaveTextContent('Text copied to clipboard.');
        expect(await share.clipboardText()).toBe(DEFAULT_MESSAGE);

        vi.advanceTimersByTime(COPIED_FLASH_MS - 1);
        expect(copy).toHaveTextContent('Copied!');

        vi.advanceTimersByTime(1);
        expect(copy).toHaveTextContent('Copy');
        // The status line isn't only for copies, so its message stays.
        expect(screen.getByRole('status')).toHaveTextContent('Text copied to clipboard.');
    });

    it('a second Copy mid-flash still returns the button to "Copy"', async () => {
        const share = await openShare();
        await share.decryptWithPassword(DEFAULT_PASSWORD);
        vi.useFakeTimers();
        const copy = screen.getByRole('button', { name: 'Copy text' });

        await share.copyMessage();
        await vi.advanceTimersByTimeAsync(COPIED_FLASH_MS - 1);
        await share.copyMessage();
        await vi.advanceTimersByTimeAsync(COPIED_FLASH_MS - 1);
        expect(copy).toHaveTextContent('Copied!');

        vi.advanceTimersByTime(1);
        expect(copy).toHaveTextContent('Copy');
    });

    it.each([
        ['blocks the clipboard', /** @type {const} */ ('blocked')],
        ['has no Clipboard API', /** @type {const} */ ('unavailable')],
    ])('Copy says so when the browser %s', async (_, clipboard) => {
        const share = await openShare({ clipboard });
        await share.decryptWithPassword(DEFAULT_PASSWORD);

        await share.copyMessage();

        const copy = screen.getByRole('button', { name: 'Copy text' });
        await vi.waitFor(() => expect(copy).toHaveTextContent('Failed'));
        expect(screen.getByRole('status'))
            .toHaveTextContent('Your browser blocked clipboard access, so the text was not copied.');
    });

    it.each([
        ['a wrong password, with the attempts left', { maxAttempts: 3 }, WRONG_PASSWORD,
            'Incorrect password. 2 attempts remaining.'],
        ['a wrong password, with one attempt left', { maxAttempts: 2 }, WRONG_PASSWORD,
            'Incorrect password. 1 attempt remaining.'],
        ['a share already claimed', { server: /** @type {const} */ ('claimed') }, DEFAULT_PASSWORD,
            'This drop has already been opened.'],
        ['a wrong password on the last attempt', { maxAttempts: 1 }, WRONG_PASSWORD,
            'Too many incorrect passwords — this drop is locked.'],
        ['a burned share', { server: /** @type {const} */ ('burned') }, DEFAULT_PASSWORD,
            "There's no drop at this link. Ask the sender for a new one."],
        ['an expired share', { server: /** @type {const} */ ('expired') }, DEFAULT_PASSWORD,
            "There's no drop at this link. Ask the sender for a new one."],
        ['a rate-limited release', { server: /** @type {const} */ ('rate-limited') }, DEFAULT_PASSWORD,
            'Too many tries in a short time — wait a minute and try again.'],
        ['a refused release', { server: /** @type {const} */ ('error') }, DEFAULT_PASSWORD,
            'The server refused to open this drop.'],
        ['an unreachable server', { server: /** @type {const} */ ('unreachable') }, DEFAULT_PASSWORD,
            'Could not reach the server — check the connection and try again.'],
        ['a decryption failure without a message', { share: /** @type {const} */ ('corrupted') }, DEFAULT_PASSWORD,
            'Incorrect password or corrupted drop. Ask the sender to send it again.'],
        ['a download that broke off', { download: /** @type {const} */ ('breaks-off') }, DEFAULT_PASSWORD,
            'The download broke off, so this drop can no longer be opened. Ask the sender to send it again.'],
        ['a download the server failed', { download: /** @type {const} */ ('fails') }, DEFAULT_PASSWORD,
            'The download broke off, so this drop can no longer be opened. Ask the sender to send it again.'],
    ])('%s shows its message', async (_, options, password, message) => {
        const share = await openShare(options);

        await share.decryptWithPassword(password);

        expect(screen.getByRole('status')).toHaveTextContent(message);
        expect(queryProgressBar()).toBeNull();
    });

    it('a rate-limited release leaves the form open and reports nothing', async () => {
        const share = await openShare({ server: 'rate-limited' });

        await share.decryptWithPassword(DEFAULT_PASSWORD);
        expect(passwordField()).toBeEnabled();
        expect(share.reportsSent()).toEqual([]);

        await share.decryptWithPassword(DEFAULT_PASSWORD);
        expect(decryptedText()).toHaveTextContent(DEFAULT_MESSAGE);
    });

    it('a wrong password leaves the form open for another try', async () => {
        const share = await openShare({ maxAttempts: 3 });

        await share.decryptWithPassword(WRONG_PASSWORD);

        expect(passwordField()).toBeEnabled();
        expect(decryptButton()).toBeEnabled();
        expect(share.reportsSent()).toEqual([]);
        // The bar went no further than the release that turned the password down.
        expect(share.progressShown()).toEqual(['Checking password…', 'Getting key…']);
    });

    // The warning counts the attempts before the first one; afterwards the
    // status line reports what is left, or that the share is gone.
    it('a wrong password\'s message goes once the right one opens a file the browser can\'t save', async () => {
        const share = await openShare({ type: 'file', maxAttempts: 3 });
        await share.decryptWithPassword(WRONG_PASSWORD);
        vi.spyOn(URL, 'createObjectURL').mockImplementation(() => { throw new Error('no object URLs'); });

        await share.decryptWithPassword(DEFAULT_PASSWORD);

        expect(screen.getByRole('status')).toBeEmptyDOMElement();
        expect(passwordField()).toBeDisabled();
        expect(decryptButton()).toBeDisabled();
    });

    it('the attempts warning goes once a password has been tried', async () => {
        const share = await openShare({ maxAttempts: 3 });
        expect(screen.getByText(/^You have 3 attempts/)).toBeVisible();
        expect(passwordField()).toHaveAccessibleDescription(/^You have 3 attempts/);

        await share.decryptWithPassword(WRONG_PASSWORD);

        expect(screen.getByText(/^You have 3 attempts/)).not.toBeVisible();
        expect(passwordField()).not.toHaveAccessibleDescription();
    });

    it('a drop someone else opened is not reported as failed', async () => {
        const share = await openShare({ server: 'claimed' });

        await share.decryptWithPassword(DEFAULT_PASSWORD);

        expect(share.reportsSent()).toEqual([]);
    });

    it('a failed decryption is reported to the server', async () => {
        const share = await openShare({ share: 'corrupted' });

        await share.decryptWithPassword(DEFAULT_PASSWORD);

        expect(passwordField()).toBeDisabled();
        expect(decryptButton()).toBeDisabled();
        expect(share.reportsSent()).toEqual([{ success: false, ticket: expect.stringMatching(HEX64) }]);
        expect(await share.decryptionRecorded()).toBe(false);
    });

    it('an unsupported share format disables the form', async () => {
        await openShare({ share: 'unsupported-format' });

        expect(screen.getByText(/^You have one attempt/)).not.toBeVisible();
        expect(screen.getByRole('status')).toHaveTextContent(
            'This drop uses an unsupported format. Ask the sender to send it again.');
        expect(passwordField()).toBeDisabled();
        expect(decryptButton()).toBeDisabled();
    });

    it('an unsupported share still scrubs a one-click password from the URL', async () => {
        const share = await openShare({ share: 'unsupported-format', link: 'one-click' });

        expect(share.url()).toBe(`http://localhost/view/${share.fileId}/confirm`);
        expect(passwordField()).toHaveValue('');
    });

    it('a one-click link fills the password and says so', async () => {
        await openShare({ type: 'file', link: 'one-click' });

        expect(passwordField()).toHaveValue(DEFAULT_PASSWORD);
        expect(screen.getByText(/Your link included the password/)).toBeVisible();
        expect(screen.getByRole('button', { name: 'Decrypt and download' })).toHaveFocus();
    });

    it('a one-click link to a message fills the password without a press-Decrypt hint', async () => {
        await openShare({ link: 'one-click' });

        expect(passwordField()).toHaveValue(DEFAULT_PASSWORD);
        expect(screen.queryByText(/Your link included the password/)).toBeNull();
        expect(screen.getByRole('button', { name: 'Decrypt and view' })).toHaveFocus();
    });

    it('scrubs the fragment from the URL without adding a history entry', async () => {
        const share = await openShare({ link: 'one-click', query: 'x=1' });

        expect(share.url()).toBe(`http://localhost/view/${share.fileId}/confirm?x=1`);
        expect(share.historyLength()).toBe(1);
    });

    it('scrubs a mangled fragment and leaves the field empty', async () => {
        const share = await openShare({ type: 'file', link: 'mangled' });

        expect(share.url()).toBe(`http://localhost/view/${share.fileId}/confirm`);
        expect(passwordField()).toHaveValue('');
        expect(screen.getByText(/Your link included the password/)).not.toBeVisible();
    });
});
