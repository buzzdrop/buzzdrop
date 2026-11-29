// Shared steps for the E2E journeys. Each test uploads under a unique name,
// because every test in the run shares one container and its database.
import { randomBytes, randomUUID } from 'node:crypto';
import { expect } from '@playwright/test';
import { open } from '../../static/js/lib/crypto.js';
import { bytesToHex } from '../../static/js/lib/hex.js';

/** @typedef {import('@playwright/test').Page} Page */
/** @typedef {import('../../static/js/lib/crypto.js').Bytes} Bytes */
/**
 * The in-memory file shape setInputFiles accepts (Playwright exports no name for it).
 * @typedef {{ name: string, mimeType: string, buffer: Buffer }} FilePayload
 */

/** @typedef {{ username: string, password: string }} Account */

// Matches FLASK_USER_1 in tests/e2e/e2e.env.
/** @type {Account} */
export const USER = { username: 'e2e', password: 'e2e-login-password' };

// Matches FLASK_USER_2 in tests/e2e/e2e.env: the one admin (#299).
/** @type {Account} */
export const ADMIN = { username: 'e2e-admin', password: 'e2e-admin-login-password' };

// FLASK_USER_3 to _5 in tests/e2e/e2e.env, keyed by the project names in
// playwright.config.js.
/** @type {Record<string, string>} */
const TOKEN_HOLDERS = {
    chromium: 'e2e-token-chromium',
    firefox: 'e2e-token-firefox',
    webkit: 'e2e-token-webkit',
};

/**
 * The regular user a browser's API-token journey gives its token to, one per
 * browser project, as the three browsers run that journey at once against
 * one database (#299). Nobody logs in as them.
 * @param {string} project - the Playwright project name
 * @returns {string}
 */
export function tokenHolder(project) {
    if (!Object.hasOwn(TOKEN_HOLDERS, project)) {
        throw new Error(`no token holder for project "${project}": add one to tests/e2e/e2e.env and TOKEN_HOLDERS`);
    }
    return TOKEN_HOLDERS[project];
}

/**
 * The UI text the shared steps find elements by. Journeys run in English
 * (§4), so every step defaults to EN; the Polish journey (#294) passes PL.
 * @typedef {{
 *   username: string, password: string, login: string, sendFile: string,
 *   noteTab: string, noteBody: string, sendNote: string,
 *   proceed: RegExp, decrypt: RegExp, noteDecrypted: string, decryptedText: string,
 * }} UiText
 */

/** @type {UiText} */
export const EN = {
    username: 'Username',
    password: 'Password',
    login: 'Login',
    sendFile: 'Send file',
    noteTab: 'Note',
    noteBody: 'Your note',
    sendNote: 'Send note',
    proceed: /^Proceed to /,
    decrypt: /^Decrypt and /,
    noteDecrypted: 'Text decrypted successfully.',
    decryptedText: 'Decrypted text',
};

/** @type {UiText} */
export const PL = {
    username: 'Nazwa użytkownika',
    password: 'Hasło',
    login: 'Zaloguj',
    sendFile: 'Wyślij plik',
    noteTab: 'Notatka',
    noteBody: 'Treść notatki',
    sendNote: 'Wyślij notatkę',
    proceed: /^Przejdź do /,
    decrypt: /^Odszyfruj i /,
    noteDecrypted: 'Odszyfrowano notatkę.',
    decryptedText: 'Odszyfrowany tekst',
};

/**
 * The header's language menu button, named in the language the page is in.
 * @param {Page} page
 */
export function languageButton(page) {
    return page.getByRole('navigation').getByRole('button', { name: /^(Language|Język): / });
}

/**
 * The page is served in a language: the document's own, not only its text.
 * @param {Page} page
 * @param {string} lang - e.g. 'en', 'pl'
 */
export async function expectLanguage(page, lang) {
    // <html> has no role to find it by; its lang is what a screen reader reads.
    await expect(page.locator('html')).toHaveAttribute('lang', lang);
}

/**
 * A file with every byte value, under a unique name, so a decrypt that is
 * off by one byte, a text decoding or a truncation shows up.
 * @returns {FilePayload}
 */
export function uniqueFile() {
    return {
        name: `e2e-${randomUUID()}.txt`,
        mimeType: 'text/plain',
        buffer: Buffer.concat([Buffer.from(Array.from({ length: 256 }, (_, i) => i)), randomBytes(4096)]),
    };
}

/**
 * Waits for the page to load `pathname`, up to DOMContentLoaded. Module
 * scripts run before it: from then on the page's listeners are wired, and a
 * click is not lost on a half-booted page (WebKit).
 * @param {Page} page
 * @param {string} pathname
 */
export async function waitForPage(page, pathname) {
    await page.waitForURL((url) => url.pathname === pathname, { waitUntil: 'domcontentloaded' });
}

/**
 * Logs in as `account`, the regular user unless given.
 * @param {Page} page
 * @param {Account} [account]
 * @param {UiText} [text]
 */
export async function logIn(page, account = USER, text = EN) {
    await page.goto('/login');
    // The username field's autofocus can land late (WebKit): typing before it
    // does sends the password into the username field (#451).
    await expect(page.getByLabel(text.username)).toBeFocused();
    await page.getByLabel(text.username).fill(account.username);
    await page.getByLabel(text.password).fill(account.password);
    await page.getByRole('button', { name: text.login }).click();
    // Signing in lands on the new-drop view (#491).
    await waitForPage(page, '/drops/new');
    await expect(page.getByRole('button', { name: text.sendFile })).toBeVisible();
}

/**
 * Uploads a file from the index page and returns the share link from the
 * success page.
 * @param {Page} page
 * @param {FilePayload} file
 * @param {string} password
 * @param {{ memo?: string }} [options] - `memo` titles the row in the
 *   uploader's list; the filename no longer does (#246)
 * @returns {Promise<string>}
 */
export async function shareFile(page, file, password, { memo } = {}) {
    await page.getByLabel('Drop a file here, or browse').setInputFiles(file);
    await page.getByLabel('Password', { exact: true }).fill(password);
    if (memo !== undefined) await page.getByRole('tabpanel').getByLabel(/^Memo/).fill(memo);
    await page.getByRole('button', { name: 'Send file' }).click();
    return shareLink(page);
}

/**
 * Shares a text note from the index page and returns the share link.
 * @param {Page} page
 * @param {string} text
 * @param {string} password
 * @param {UiText} [ui]
 * @returns {Promise<string>}
 */
export async function shareNote(page, text, password, ui = EN) {
    await page.getByRole('tab', { name: ui.noteTab }).click();
    await page.getByLabel(ui.noteBody).fill(text);
    await page.getByLabel(ui.password, { exact: true }).fill(password);
    await page.getByRole('button', { name: ui.sendNote }).click();
    return shareLink(page);
}

/**
 * @param {Page} page - the success page, or on its way there
 * @returns {Promise<string>}
 */
async function shareLink(page) {
    const link = page.getByLabel('Link', { exact: true });
    await expect(link).toHaveValue(/\/view\//);
    return link.inputValue();
}

/**
 * The one-click link the success page builds, password in the fragment.
 * @param {Page} page - the success page
 * @returns {Promise<string>}
 */
export async function oneClickLink(page) {
    // The page shows the link with its password masked, so the link is taken
    // the way the sender takes it: from the Copy button. Reading the system
    // clipboard back needs permissions not every browser grants, so the write
    // is observed on its way there; the real writeText still runs, and the
    // button only says "Copied!" if the browser accepted it.
    await page.evaluate(() => {
        const { clipboard } = window.navigator;
        const writeText = clipboard.writeText.bind(clipboard);
        /** @type {string | undefined} */
        let copied;
        clipboard.writeText = (text) => { copied = text; return writeText(text); };
        Object.defineProperty(window, 'lastCopied', { get: () => copied });
    });
    // success.js enables Copy once it has built the link from the fragment.
    const copy = page.getByRole('button', { name: 'Copy one-click link' });
    await copy.click();
    await expect(copy).toHaveText('Copied!');
    return page.evaluate(() => /** @type {string} */ (/** @type {any} */ (window).lastCopied));
}

/**
 * Presses Proceed on the confirm page and waits for the password step.
 * The ciphertext isn't fetched here — only a proven password releases it,
 * so the helper returns nothing.
 * @param {Page} page - the confirm page
 * @param {UiText} [text]
 */
export async function proceedToView(page, text = EN) {
    await page.getByRole('button', { name: text.proceed }).click();
    await expect(decryptButton(page, text)).toBeEnabled();
}

/**
 * The ciphertext the view page fetched for a decrypt in flight — the
 * /download response that follows a winning /release.
 * @param {Page} page - the view page
 * @param {Promise<unknown>} decrypt - the action that submits the password
 * @returns {Promise<Bytes>}
 */
export async function captureCiphertext(page, decrypt) {
    const [response] = await Promise.all([
        page.waitForResponse((r) => new URL(r.url()).pathname.startsWith('/download/')),
        decrypt,
    ]);
    return new Uint8Array(await response.body());
}

/**
 * Opens a share link and proceeds to the password step.
 * @param {Page} page
 * @param {string} link
 */
export async function openShare(page, link) {
    await page.goto(link);
    await proceedToView(page);
}

/**
 * The view page's password field.
 * @param {Page} page
 * @param {UiText} [text]
 */
export function passwordField(page, text = EN) {
    return page.getByLabel(text.password);
}

/**
 * The view page's Decrypt button, for files and notes alike.
 * @param {Page} page
 * @param {UiText} [text]
 */
export function decryptButton(page, text = EN) {
    return page.getByRole('button', { name: text.decrypt });
}

/**
 * The view page's status line, which reports each outcome.
 * @param {Page} page
 */
export function shareStatus(page) {
    return page.getByRole('status');
}

/**
 * Types the password and presses Decrypt.
 * @param {Page} page - the view page
 * @param {string} password
 */
export async function decryptWithPassword(page, password) {
    await passwordField(page).fill(password);
    await decryptButton(page).click();
}

/**
 * Types the password and presses Enter in the field.
 * @param {Page} page - the view page
 * @param {string} password
 * @param {UiText} [text]
 */
export async function decryptWithEnter(page, password, text = EN) {
    const field = passwordField(page, text);
    await field.fill(password);
    await field.press('Enter');
}

/**
 * Decrypts a file and returns the download it triggers. Without a password,
 * presses Decrypt with the field as it is (a one-click link filled it in).
 * @param {Page} page - the view page
 * @param {string} [password]
 * @returns {Promise<import('@playwright/test').Download>}
 */
export async function decryptFile(page, password) {
    const [download] = await Promise.all([
        page.waitForEvent('download'),
        password === undefined ? decryptButton(page).click() : decryptWithPassword(page, password),
    ]);
    return download;
}

/**
 * Decrypts a note, submitting the password with Enter, and returns the text
 * the page shows. Exact, not whitespace-normalised, so a decoding or
 * trimming slip shows.
 * @param {Page} page - the view page
 * @param {string} password
 * @param {UiText} [text]
 * @returns {Promise<string | null>}
 */
export async function decryptMessage(page, password, text = EN) {
    await decryptWithEnter(page, password, text);
    await expect(shareStatus(page)).toHaveText(text.noteDecrypted);
    return page.getByRole('region', { name: text.decryptedText }).textContent();
}

/**
 * Opens a share link, proceeds, and decrypts with the password. Returns the
 * download the decrypt triggers.
 * @param {Page} page
 * @param {string} link
 * @param {string} password
 * @returns {Promise<import('@playwright/test').Download>}
 */
export async function decryptShare(page, link, password) {
    await openShare(page, link);
    return decryptFile(page, password);
}

/**
 * Proves a password to /release the way the view page does, from outside the
 * page: for asking again once the page has given up on the share. Derives V
 * with the app's own lib/crypto.js, under Node's Web Crypto.
 * @param {Page} page - its request context carries the call
 * @param {string} link
 * @param {Bytes} blob - the ciphertext from captureCiphertext
 * @param {string} password
 * @returns {Promise<number>} the response status
 */
export async function releaseStatus(page, link, blob, password) {
    const { verifier } = await open(blob).unlock(password);
    return verifierStatus(page, link, bytesToHex(verifier));
}

/**
 * Posts a verifier to the share's /release as it is, without deriving it.
 * @param {Page} page - its request context carries the call
 * @param {string} link
 * @param {string} v - the verifier as hex
 * @returns {Promise<number>} the response status
 */
export async function verifierStatus(page, link, v) {
    const response = await page.request.post(shareUrl(link, 'release'), { data: { v } });
    return response.status();
}

/**
 * Another route of the share a link points at.
 * @param {string} link - the /view/<id> share link
 * @param {'download' | 'release'} route
 * @returns {string}
 */
export function shareUrl(link, route) {
    return link.replace('/view/', `/${route}/`);
}

/**
 * The flash message the next page shows after a redirect, e.g. when a
 * spent /download link bounces to the index.
 * @param {Page} page
 * @returns {import('@playwright/test').Locator}
 */
export function flash(page) {
    // A success flash is a status, an error flash an alert; the page's own
    // live regions are the same roles, and empty until something happens.
    return page.getByRole('status').or(page.getByRole('alert')).filter({ hasText: /\S/ });
}

/**
 * The share link leads nowhere: it answers 404 with the dead-link page
 * and offers no way to proceed.
 * @param {Page} page
 * @param {string} link
 */
export async function expectDeadLink(page, link) {
    const response = await page.goto(link);
    expect(response?.status()).toBe(404);
    await expect(page.getByRole('heading', { name: "There's no drop at this link" })).toBeVisible();
    await expect(page.getByRole('button', { name: /^Proceed to / })).toHaveCount(0);
}
