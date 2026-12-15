// The core every page driver builds on (docs/frontend-test-strategy.md §7a):
// one rendered fixture in its own happy-dom window, Testing Library queries
// bound to it, a user-event session acting in it, and the effects a test
// can't see on screen (the address, the clipboard, forms that would have
// navigated). Drivers find elements the way tests do — by role, label or
// text — never by id, class or selector.
import { isInaccessible, within } from '@testing-library/dom';
import { userEvent } from '@testing-library/user-event';
import { computeAccessibleDescription, computeAccessibleName } from 'dom-accessibility-api';
import { expect, vi } from 'vitest';
import * as shareCrypto from '../../../../static/js/lib/crypto.js';
import { browserView, loadFixture } from '../dom-fixture.js';
import { makeStubCrypto } from '../stub-crypto.js';

/** The origin every fixture is served from. */
export const ORIGIN = 'http://localhost';

/** The share password when a test doesn't name one. */
export const DEFAULT_PASSWORD = 'correct horse';

/** Picks among próba/próby/prób as the page's plural forms do. */
const POLISH_PLURAL = new Intl.PluralRules('pl');

/** The session's CSRF token, as the fixtures render it. */
export const FIXTURE_CSRF_TOKEN = 'fixture-csrf-token';

/** What the session's token has become once a page's is stale. */
export const NEWER_CSRF_TOKEN = 'a-newer-session-token';

/**
 * How the view and collect pages count the attempts before the first one, in
 * each language: the start of the warning the server renders.
 * @type {Record<'en' | 'pl', (count: number) => string>}
 */
export const ATTEMPTS_WARNING = {
    en: (count) => (count === 1 ? 'You have one attempt' : `You have ${count} attempts`),
    pl: (count) => (count === 1 ? 'Masz jedną próbę'
        : `Masz ${count} ${POLISH_PLURAL.select(count) === 'few' ? 'próby' : 'prób'}`),
};

/**
 * How long a driver waits for a step that runs the real lib/crypto.js, whose
 * 600k-iteration PBKDF2 runs on every seal and every password attempt.
 */
export const REAL_CRYPTO_TIMEOUT = 15_000;

/**
 * Which crypto a page runs: the stub in the DOM layer, the real lib/crypto.js in
 * the JS-integration layer.
 * @typedef {'stub' | 'real'} CryptoKind
 */

/**
 * The crypto service for `kind`, and how long a driver waits for a step that
 * runs it.
 * @param {CryptoKind} kind
 * @param {import('../stub-crypto.js').StubCryptoOptions} [stubOptions]
 * @returns {{ service: import('../../../../static/js/lib/crypto.js').ShareCrypto, timeout: number }}
 */
export function cryptoFor(kind, stubOptions) {
    return kind === 'real'
        ? { service: shareCrypto, timeout: REAL_CRYPTO_TIMEOUT }
        : { service: makeStubCrypto(stubOptions), timeout: 1000 };
}

/**
 * What an address carries after its path: a one-click link has the password
 * in its fragment; a mangled one has a fragment that isn't valid
 * percent-encoding.
 * @typedef {'plain' | 'one-click' | 'mangled'} LinkKind
 */

/**
 * @typedef {object} AddressOptions
 * @property {LinkKind} [link]
 * @property {string} [password] - the password a one-click link carries
 * @property {string} [query] - a query string the address carries, e.g. 'x=1'
 */

/**
 * The fixture of `name` in `language`: English has no suffix.
 * @param {string} name
 * @param {'en' | 'pl'} language
 */
export const inLanguage = (name, language) => (language === 'en' ? name : `${name}.${language}`);

/**
 * The address a page is opened at.
 * @param {string} path
 * @param {AddressOptions} [options]
 */
export function addressOf(path, { link = 'plain', password = DEFAULT_PASSWORD, query } = {}) {
    const fragment = { plain: '', 'one-click': `#${encodeURIComponent(password)}`, mangled: '#%ZZ' }[link];
    return `${path}${query ? `?${query}` : ''}${fragment}`;
}

/**
 * Testing Library's queries, bound to one page's body.
 * @typedef {import('@testing-library/dom').BoundFunctions<typeof import('@testing-library/dom').queries>} Screen
 */

/**
 * A form submission the page let through: in a browser it would navigate.
 * @typedef {object} FormSubmission
 * @property {string} action
 * @property {string} method
 * @property {Record<string, string>} fields - what the form posts, files left out
 */

/**
 * @typedef {object} Page
 * @property {Window & typeof globalThis} window
 * @property {Screen} screen
 * @property {import('@testing-library/user-event').UserEvent} user
 * @property {() => string} url - the address bar
 * @property {() => string} language - the page's declared language, `<html lang>`
 * @property {() => number} historyLength
 * @property {() => Promise<string>} clipboardText
 * @property {() => FormSubmission[]} formsSubmitted
 * @property {() => StorageUse} storage
 */

/**
 * What the page put in the browser's storage.
 * @typedef {object} StorageUse
 * @property {number} writes - setItem calls, on either storage
 * @property {number} localStorage - items held
 * @property {number} sessionStorage - items held
 */

/**
 * @typedef {object} PageOptions
 * @property {string} [path] - the address, relative to ORIGIN
 * @property {boolean} [reducedMotion] - the visitor prefers reduced motion
 * @property {(html: string) => string} [edit] - what the server would render differently
 * @property {ClipboardKind} [clipboard]
 */

/**
 * The Clipboard API the page finds. blocked: the browser refuses clipboard
 * access; unavailable: no Clipboard API at all (a non-secure context);
 * blocked-entirely: blocked, and the copy command that copies a selection fails too.
 * @typedef {'ok' | 'blocked' | 'unavailable' | 'blocked-entirely'} ClipboardKind
 */

/** @type {import('happy-dom').Window[]} */
let openWindows = [];
/** @type {Page | undefined} */
let currentPage;

/**
 * Close every page opened since the last call (the setup file runs this
 * after each test).
 */
export async function closePages() {
    const windows = openWindows;
    openWindows = [];
    currentPage = undefined;
    await Promise.all(windows.map((window) => window.happyDOM.close()));
}

/**
 * Open a rendered template fixture as a fresh page. The page's own script is
 * the driver's to start.
 * @param {string} fixture - a tests/js/fixtures/html/<fixture>.html name
 * @param {PageOptions} [options]
 * @returns {Page}
 */
export function openPage(fixture, { path = '/', reducedMotion = false, edit, clipboard = 'ok' } = {}) {
    const happyWindow = loadFixture(
        fixture,
        reducedMotion ? { device: { prefersReducedMotion: 'reduce' } } : {},
        new URL(path, ORIGIN).href,
        edit,
    );
    openWindows.push(happyWindow);
    const window = browserView(happyWindow);
    const { document } = window;

    // A submission the page didn't cancel would navigate. It is recorded, then
    // stopped, as there is no server to navigate to; listening on the window
    // runs after every listener the page put on the form.
    /** @type {FormSubmission[]} */
    const submitted = [];
    window.addEventListener('submit', (event) => {
        const form = /** @type {HTMLFormElement} */ (event.target);
        if (!event.defaultPrevented) {
            /** @type {Record<string, string>} */
            const fields = {};
            new window.FormData(form).forEach((value, name) => {
                if (typeof value === 'string') fields[name] = value;
            });
            submitted.push({ action: form.action, method: form.method, fields });
        }
        event.preventDefault();
    });

    // No delay between keystrokes, so typing works under fake timers too.
    // Setup also gives the page a clipboard the test can read, so it comes
    // before anything below that holds or changes the clipboard.
    const user = userEvent.setup({ document, delay: null });

    // The system clipboard, held before the page's view of it is changed
    // below: a copy by selection reaches it either way, and tests read it.
    const systemClipboard = window.navigator.clipboard;
    const writeToSystemClipboard = systemClipboard.writeText.bind(systemClipboard);

    // happy-dom has no copy command. This one copies the selection of the
    // input selected last into the clipboard, which is all the pages use it
    // for (happy-dom's select() doesn't focus, so the selection is tracked).
    /** @type {HTMLInputElement | null} */
    let selected = null;
    const select = window.HTMLInputElement.prototype.select;
    window.HTMLInputElement.prototype.select = function () {
        selected = this;
        return select.call(this);
    };
    document.execCommand = (command) => {
        if (command !== 'copy' || !selected || clipboard === 'blocked-entirely') return false;
        const { value, selectionStart, selectionEnd } = selected;
        void writeToSystemClipboard(value.substring(selectionStart ?? 0, selectionEnd ?? value.length));
        return true;
    };

    if (clipboard === 'blocked' || clipboard === 'blocked-entirely') {
        vi.spyOn(systemClipboard, 'writeText').mockRejectedValue(new Error('denied'));
    } else if (clipboard === 'unavailable') {
        // lib.dom types navigator.clipboard as always present; a non-secure context lacks it.
        vi.spyOn(window.navigator, 'clipboard', 'get').mockReturnValue(/** @type {any} */ (undefined));
    }

    const setItem = vi.spyOn(window.Storage.prototype, 'setItem');

    /** @type {Page} */
    const page = {
        window,
        screen: within(document.body),
        user,
        url: () => window.location.href,
        language: () => document.documentElement.lang,
        historyLength: () => window.history.length,
        clipboardText: () => systemClipboard.readText(),
        formsSubmitted: () => [...submitted],
        storage: () => ({
            writes: setItem.mock.calls.length,
            localStorage: window.localStorage.length,
            sessionStorage: window.sessionStorage.length,
        }),
    };
    currentPage = page;
    return page;
}

/**
 * Testing Library's queries on the page opened last, like its own `screen`
 * (which is bound to the global document, not to a fixture's window).
 * @type {Screen}
 */
export const screen = /** @type {Screen} */ (new Proxy({}, {
    get(_, name) {
        if (!currentPage) throw new Error('no page is open; open one with a page driver first');
        return Reflect.get(currentPage.screen, name);
    },
}));

/**
 * Wait until `check` stops throwing. Long timeouts are for the real PBKDF2 of
 * the integration layer.
 * @param {() => void} check
 * @param {number} [timeout]
 */
export function waitUntil(check, timeout = 1000) {
    return vi.waitFor(check, { timeout, interval: 20 });
}

/** The confirmation dialog's Cancel, as each language names it. */
const CANCEL = { en: 'Cancel', pl: 'Anuluj' };

/**
 * Do what opens the page's confirmation dialog (templates/_confirm_dialog.html)
 * and answer it: confirmed, by pressing the button named `action`; declined,
 * by pressing Cancel. Returns the question asked, what it said it
 * was about ('' when nothing), and whether a form was sent.
 * @param {Page} page
 * @param {() => Promise<void>} open
 * @param {{ confirm: boolean, action: string, language: 'en' | 'pl' }} answer
 * @returns {Promise<{ question: string, subject: string, sent: boolean }>}
 */
export async function answerConfirmation(page, open, { confirm, action, language }) {
    const before = page.formsSubmitted().length;
    await open();
    const dialog = page.screen.getByRole('alertdialog');
    const question = computeAccessibleName(dialog);
    const subject = computeAccessibleDescription(dialog);
    await page.user.click(within(dialog).getByRole('button', { name: confirm ? action : CANCEL[language] }));
    await waitUntil(() => expect(page.screen.queryByRole('alertdialog')).toBeNull());
    return { question, subject, sent: page.formsSubmitted().length > before };
}

/**
 * Text as user-event types it literally: `{` and `[` start key names there.
 * @param {string} text
 */
export function typeable(text) {
    return text.replace(/[{[]/g, (bracket) => bracket + bracket);
}

/**
 * Replace every occurrence of `search` in a fixture's HTML. Throws when there
 * is none, so a template change can't turn a fixture edit into a no-op.
 * @param {string} html
 * @param {string} search
 * @param {string} replacement
 */
export function replaceInFixture(html, search, replacement) {
    if (!html.includes(search)) throw new Error(`fixture edit: "${search}" is not in the fixture`);
    return html.replaceAll(search, replacement);
}

/**
 * @typedef {object} SavedFile
 * @property {string} name
 * @property {Uint8Array<ArrayBuffer>} bytes
 */

/**
 * Catch the files a page saves: a file reaches the visitor as a Blob URL on a
 * link the page clicks. Returns a reader for the one file saved.
 * @param {Page} page
 * @returns {() => Promise<SavedFile>}
 */
export function recordSavedFiles({ window }) {
    /** @type {Map<string, Blob>} */
    const blobs = new Map();
    const createObjectURL = URL.createObjectURL.bind(URL);
    vi.spyOn(URL, 'createObjectURL').mockImplementation((object) => {
        const url = createObjectURL(object);
        if (object instanceof Blob) blobs.set(url, object);
        return url;
    });
    /** @type {Array<{ name: string, blob: Blob | undefined }>} */
    const saved = [];
    vi.spyOn(window.HTMLAnchorElement.prototype, 'click').mockImplementation(/** @this {HTMLAnchorElement} */ function () {
        saved.push({ name: this.download, blob: blobs.get(this.href) });
    });
    return async () => {
        if (saved.length !== 1) throw new Error(`the page saved ${saved.length} files, not one`);
        const [{ name, blob }] = saved;
        if (!blob) throw new Error('the page saved a link that is not one of its Blobs');
        return { name, bytes: new Uint8Array(await blob.arrayBuffer()) };
    };
}

/**
 * Every value a progress bar shows while it is on screen, in order: its
 * aria-valuetext when it names a step, its percentage otherwise. A value
 * repeated back to back is recorded once. A step whose text doesn't end in
 * the bar's aria-valuenow is recorded with that number in brackets, so a
 * busy step that kept a stale percentage shows as 'Decrypting… [100%]'.
 * A page has at most one bar; without one, nothing is recorded. It is found
 * by its role alone, since a hidden element has no accessible name.
 * @param {Page} page
 * @returns {() => string[]}
 */
export function recordProgress({ window, screen }) {
    /** @type {string[]} */
    const shown = [];
    const bar = screen.queryByRole('progressbar', { hidden: true });
    if (!bar) return () => [];
    new window.MutationObserver(() => {
        if (isInaccessible(bar)) return;
        const text = bar.getAttribute('aria-valuetext');
        const now = bar.getAttribute('aria-valuenow');
        const percent = now === null ? null : `${now}%`;
        const value = text === null ? percent
            : percent === null || text.endsWith(percent) ? text : `${text} [${percent}]`;
        if (value !== null && shown.at(-1) !== value) shown.push(value);
    }).observe(bar, { attributes: true, attributeFilter: ['hidden', 'aria-valuenow', 'aria-valuetext'] });
    return () => [...shown];
}
