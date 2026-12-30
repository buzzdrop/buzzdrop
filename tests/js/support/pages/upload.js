// Page driver for the index page: the composer where a logged-in user shares a
// file or a message, and the list of their shares
// (docs/frontend-test-strategy.md §7a). Uploads go to the protocol fake; the
// DOM layer runs the page with the stub crypto, the JS-integration layer with
// the real crypto.js. The shared-files status refresh is not one of the
// fake's routes, so the driver answers it itself.
import { within } from '@testing-library/dom';
import { computeAccessibleDescription, computeAccessibleName } from 'dom-accessibility-api';
import { expect, vi } from 'vitest';
import { initIndex } from '../../../../static/js/pages/index/index-page.js';
import * as dropzoneCrypto from '../../../../static/js/lib/dropzone-crypto.js';
import { makeProtocolFake } from '../protocol-fake.js';
import { makeStubDropzoneCrypto } from '../stub-crypto.js';
import { DEFAULT_PASSWORD, NEWER_CSRF_TOKEN, answerConfirmation, cryptoFor, inLanguage, openPage, recordProgress, replaceInFixture, typeable, waitUntil } from './page.js';

export { screen } from './page.js';

/**
 * @typedef {import('../../../../static/js/lib/crypto.js').Bytes} Bytes
 * @typedef {ReturnType<typeof makeProtocolFake>} Fake
 * @typedef {import('./page.js').Page} Page
 */

/**
 * The rows of the with-shares fixture, by name, newest upload first. The
 * note without a memo goes by its time, which the page writes in New York's
 * zone (vitest.config.js) and in the page's language.
 */
const SHARE_IDS = {
    'Note · 15:35': '00000000-0000-4000-8000-000000000006',
    'Notatka · 15:35': '00000000-0000-4000-8000-000000000006',
    'report.pdf': '00000000-0000-4000-8000-000000000001',
    'For the auditor': '00000000-0000-4000-8000-000000000002',
    'photo.png': '00000000-0000-4000-8000-000000000003',
    'old.txt': '00000000-0000-4000-8000-000000000004',
    'locked.zip': '00000000-0000-4000-8000-000000000007',
};

/** The with-shares account's one dropzone (render_dom_fixtures.py's LISTED_DROPZONE). */
const DROPZONE = {
    id: '00000000-0000-4000-8000-0000000000d1', memo: 'Tax documents', createdAt: '2025-01-05T11:00:00.000000+00:00',
};

/** The composer's controls, as each language names them. */
const COMPOSER_WORDS = {
    en: {
        password: 'Password', fileField: 'Drop a file here, or browse', noteTab: 'Note', fileTab: 'File',
        noteField: 'Your note', generate: 'Generate', send: /^Send (file|note)$/,
        modes: { send: 'Send', collect: 'Collect' },
        views: { new_drop: 'New drop', drop_list: 'Your drops', new_dropzone: 'New dropzone', dropzone_list: 'Your dropzones' },
    },
    pl: {
        password: 'Hasło', fileField: 'Upuść tu plik albo wybierz go', noteTab: 'Notatka', fileTab: 'Plik',
        noteField: 'Treść notatki', generate: 'Wygeneruj', send: /^Wyślij (plik|notatkę)$/,
        modes: { send: 'Wyślij', collect: 'Odbierz' },
        views: { new_drop: 'Nowa przesyłka', drop_list: 'Twoje przesyłki', new_dropzone: 'Nowa skrytka', dropzone_list: 'Twoje skrytki' },
    },
};

/** The dropzone form's controls, as each language names them. */
const DROPZONE_WORDS = {
    en: { password: 'Dropzone password', create: 'Create dropzone', created: /^Dropzone created/, copyLink: 'Copy request link' },
    pl: { password: 'Hasło do skrytki', create: 'Utwórz skrytkę', created: /^Skrytka utworzona/, copyLink: 'Skopiuj link do skrytki' },
};

/** The drop list's controls, as each language names them. */
const LIST_WORDS = {
    en: {
        list: 'Your drops', zones: 'Your dropzones', search: 'Quick search', status: 'Status', sort: 'Sort by', next: 'Next', previous: 'Previous', delete: 'Delete',
        copyLinkFor: (/** @type {string} */ name) => `Copy link for ${name}`,
    },
    pl: {
        list: 'Twoje przesyłki', zones: 'Twoje skrytki', search: 'Szybkie wyszukiwanie', status: 'Status', sort: 'Sortuj według', next: 'Następna', previous: 'Poprzednia', delete: 'Usuń',
        copyLinkFor: (/** @type {string} */ name) => `Skopiuj link: ${name}`,
    },
};

/** The size cap the fixtures' upload endpoints carry (MAX_CONTENT_LENGTH), as the JSON says it. */
const FIXTURE_MAX_BYTES_JSON = '"maxBytes": 104857600';

/** When the page is looked at: the day after the fixture's newest upload. */
const NOW = '2025-01-07T12:00:00+01:00';

/** @typedef {keyof typeof SHARE_IDS} ShareName */

/** Which fixture renders the page for each kind of account. */
const ACCOUNTS = {
    'with-shares': { fixture: 'index--files', user: 'testuser' },
    'no-shares': { fixture: 'index--empty', user: 'testuser' },
    // An account with an email configured, so it may ask to be notified.
    'with-email': { fixture: 'index--notification-email', user: 'notifyuser' },
};

/** Passwords of each strength, as the meter rates them. */
export const PASSWORDS = {
    weak: 'password',
    fair: DEFAULT_PASSWORD,
    // Six EFF words: ~77.5 bits. Distinctive enough that a leak of it into a
    // request can't be a coincidence.
    strong: 'abacus-abdomen-abdominal-abide-abiding-ability',
};

/**
 * How the server meets the next upload, as the protocol fake records app.py
 * answering: busy (rate limit on /upload/begin), failing (a 500 with an HTML
 * body from /upload), too-large (413), memo-refused (400 `invalid_memo`),
 * rate-limited (429 on /upload), signed-out (the session has expired).
 * @typedef {'ok' | 'busy' | 'failing' | 'too-large' | 'memo-refused' | 'rate-limited' | 'signed-out'} UploadServer
 */

/**
 * How the server meets the next dropzone create: rate-limited (429 on
 * /api/dropzones), failing (a 500 with an HTML body from it), unreachable
 * (the connection drops), signed-out (the session has expired). Since the
 * page was rendered, the server may also have changed so that it can't send
 * a notification: notifications-off (SMTP is no longer set up),
 * account-email-removed or account-email-invalid (the account's email).
 * @typedef {'ok' | 'rate-limited' | 'failing' | 'unreachable' | 'signed-out'
 *   | 'notifications-off' | 'account-email-removed' | 'account-email-invalid'} DropzoneServer
 */

/** What a server error looks like from behind the proxy. */
const SERVER_ERROR_PAGE = { status: 500, body: '<!doctype html><title>500 Internal Server Error</title>' };

/** @param {Fake} server */
const signOut = (server) => { server.state.user = null; };

/** @type {Partial<Record<UploadServer, (server: Fake) => void>>} */
const UPLOAD_SITUATIONS = {
    busy: (server) => server.failNext('/upload/begin', 429),
    failing: (server) => server.failNext('/upload', SERVER_ERROR_PAGE),
    'too-large': (server) => server.failNext('/upload', 413),
    'memo-refused': (server) => server.failNext('/upload', { status: 400, body: { error: 'Memo too long', code: 'invalid_memo' } }),
    'rate-limited': (server) => server.failNext('/upload', 429),
    'signed-out': signOut,
};

/** @type {Partial<Record<DropzoneServer, (server: Fake) => void>>} */
const DROPZONE_SITUATIONS = {
    'rate-limited': (server) => server.failNext('/api/dropzones', 429),
    failing: (server) => server.failNext('/api/dropzones', SERVER_ERROR_PAGE),
    unreachable: (server) => server.failNext('/api/dropzones', 'network'),
    'signed-out': signOut,
    'notifications-off': (server) => { server.state.notificationsConfigured = false; },
    'account-email-removed': (server) => { delete server.state.accountEmails[ownerOf(server)]; },
    'account-email-invalid': (server) => { server.state.accountEmails[ownerOf(server)] = '@example.test'; },
};

/** @param {Fake} server */
function ownerOf(server) {
    if (server.state.user === null) throw new Error('nobody is signed in');
    return server.state.user;
}

/**
 * How the server meets the next dropzone delete: gone (the dropzone was
 * already deleted, as in another tab), failing (a 500 with an HTML body),
 * unreachable (the connection drops), signed-out (the session has expired).
 * @typedef {'ok' | 'gone' | 'failing' | 'unreachable' | 'signed-out'} DeleteServer
 */

/** @type {Partial<Record<DeleteServer, (server: Fake) => void>>} */
const DELETE_SITUATIONS = {
    gone: (server) => server.state.dropzones.clear(),
    failing: (server) => server.failNext('/dropzones/<id>/delete', SERVER_ERROR_PAGE),
    unreachable: (server) => server.failNext('/dropzones/<id>/delete', 'network'),
    'signed-out': signOut,
};

/**
 * @typedef {object} UploadOptions
 * @property {keyof typeof ACCOUNTS} [account]
 * @property {string} [path] - the address, e.g. '/drops?shared_search=cet'
 * @property {number} [sharesPerPage] - the list's page size (25 as rendered)
 * @property {Array<{ name: ShareName, openedAt: string, openedFrom: string }>} [openedMeanwhile] -
 *   shares opened since the page was rendered, at an ISO time with an offset
 *   (Warsaw's, as the server sends): the status refresh reports them
 * @property {import('./page.js').ClipboardKind} [clipboard]
 * @property {import('./page.js').CryptoKind} [crypto] - real in the JS-integration layer
 * @property {Fake} [backend] - the server uploads go to, when a test needs one it made
 * @property {'en' | 'pl'} [language] - the language the browser asked for; Polish is
 *   rendered for the no-shares and with-shares accounts
 * @property {'current' | 'stale'} [session] - stale: the page's CSRF token is no
 *   longer the session's
 * @property {'ok' | 'malformed'} [dropzoneSecrets] - malformed: what the browser
 *   derives for a new dropzone is something the server won't store
 * @property {'awaiting' | 'ready'} [dropzone] - the with-shares account's
 *   dropzone; ready: a submission has landed in it
 * @property {number} [maxBytes] - the server's size cap, when it matters
 */

/**
 * @typedef {object} UploadFile
 * @property {string} name
 * @property {Bytes} [bytes]
 */

/**
 * The page's dependencies, recording what it navigates to.
 * @param {typeof globalThis.fetch} fetch
 * @param {import('../../../../static/js/pages/index/index-page.js').IndexDeps['crypto']} crypto
 * @param {typeof XMLHttpRequest} xhr
 * @param {import('../../../../static/js/pages/index/index-page.js').IndexDeps['dropzoneCrypto']} zoneCrypto
 */
function indexDeps(fetch, crypto, xhr, zoneCrypto) {
    const now = Date.parse(NOW);
    /** @type {string[]} */
    const navigations = [];
    /** @type {string[]} */
    const dropzonePasswords = [];
    return {
        navigations,
        dropzonePasswords,
        deps: {
            fetch,
            XMLHttpRequest: xhr,
            navigate: (/** @type {string} */ url) => { navigations.push(url); },
            crypto,
            // Recording the password it is handed: a gate test has to see
            // what would have been sealed.
            dropzoneCrypto: {
                createDropzoneSecrets(/** @type {string} */ password) {
                    dropzonePasswords.push(password);
                    return zoneCrypto.createDropzoneSecrets(password);
                },
            },
            now: () => now,
        },
    };
}

/**
 * Open the index page as a logged-in user.
 * @param {UploadOptions} [options]
 */
export function openUploadPage({
    account = 'with-shares',
    path = '/drops/new',
    sharesPerPage,
    openedMeanwhile = [],
    clipboard = 'ok',
    crypto = 'stub',
    backend,
    language = 'en',
    session = 'current',
    dropzoneSecrets = 'ok',
    dropzone = 'awaiting',
    maxBytes,
} = {}) {
    const { fixture, user: owner } = ACCOUNTS[account];
    const server = backend ?? makeProtocolFake({
        owner, now: () => Date.parse(NOW), ...(session === 'stale' ? { csrfToken: NEWER_CSRF_TOKEN } : {}),
    });
    // The fake holds what the fixture rendered, so the zone can be deleted.
    if (!backend && account === 'with-shares') server.seedDropzone(DROPZONE);
    const page = openPage(inLanguage(fixture, language), {
        path,
        clipboard,
        edit: (html) => {
            const paged = sharesPerPage
                ? replaceInFixture(html, 'id="shared-files-list" role="rowgroup" data-page-size="25"',
                    `id="shared-files-list" role="rowgroup" data-page-size="${sharesPerPage}"`) : html;
            const withDropzone = dropzone === 'ready'
                ? replaceInFixture(paged, '"link_consumed_at": null', `"link_consumed_at": "${DROPZONE.createdAt}"`)
                : paged;
            return maxBytes === undefined ? withDropzone
                : replaceInFixture(withDropzone, FIXTURE_MAX_BYTES_JSON, `"maxBytes": ${maxBytes}`);
        },
    });
    const { window, screen, user } = page;
    const { service: cryptoService, timeout } = cryptoFor(crypto);

    /** @type {Array<{ file_id: string, h: string }>} */
    const issued = [];
    /** @type {string[][]} */
    const statusChecks = [];
    /** Settles when a create may reach the server (createDropzone's `meanwhile`). */
    let createHeldBack = Promise.resolve();
    /** The same for a delete (deleteDropzone's `meanwhile`). */
    let deleteHeldBack = Promise.resolve();
    /**
     * A request held back while the user does `meanwhile`: `until` is what the
     * request waits for, `run` does it and then lets the request through.
     * @param {() => void | Promise<void>} meanwhile
     */
    const holdBack = (meanwhile) => {
        let letThrough = () => {};
        /** @type {Promise<void>} */
        const until = new Promise((resolve) => { letThrough = resolve; });
        return { until, run: async () => { try { await meanwhile(); } finally { letThrough(); } } };
    };
    /** @type {typeof globalThis.fetch} */
    const fetch = async (input, init) => {
        const url = String(input);
        if (url.startsWith('/api/user/files/status?')) {
            const ids = new URLSearchParams(url.split('?')[1]).getAll('id');
            statusChecks.push(ids.map(shareName));
            const files = openedMeanwhile.map(({ name, openedAt, openedFrom }) => ({
                id: SHARE_IDS[name],
                status: 'active',
                status_key: 'downloaded',
                status_display: 'Opened',
                downloaded_at: displayTime(openedAt),
                downloaded_at_iso: openedAt,
                downloaded_by_ip: openedFrom,
            }));
            return new window.Response(JSON.stringify({ files }));
        }
        if (url === '/api/dropzones') await createHeldBack;
        if (/^\/dropzones\/[^/]+\/delete$/.test(url)) await deleteHeldBack;
        const response = await server.fetch(input, init);
        if (response.ok && url.endsWith('/upload/begin')) issued.push(await response.clone().json());
        return response;
    };
    const zoneCrypto = crypto === 'stub'
        ? makeStubDropzoneCrypto({ malformedSecrets: dropzoneSecrets === 'malformed' }) : dropzoneCrypto;
    const { deps, navigations, dropzonePasswords } = indexDeps(
        fetch, cryptoService, server.XMLHttpRequest, zoneCrypto);
    initIndex(window.document, deps);

    // Every value the upload bar shows while it is on screen.
    const progressShown = recordProgress(page);

    const words = COMPOSER_WORDS[language];
    const listWords = LIST_WORDS[language];
    const dropzoneWords = DROPZONE_WORDS[language];
    // The Collect half has its own Expiry and Memo fields.
    const sendPanel = () => within(screen.getByRole('tabpanel', { name: words.modes.send }));
    const passwordField = () => screen.getByLabelText(words.password);
    const fileField = () => screen.getByLabelText(words.fileField);
    /** @param {ShareName} name */
    const shareRow = (name) => screen.getByRole('row', { name });
    /**
     * A table's rows but its header, which names no row.
     * @param {string} table
     * @returns {HTMLElement[]}
     */
    const bodyRows = (table) => screen.queryAllByRole('table', { name: table })
        .flatMap((element) => within(element).getAllByRole('row'))
        .filter((row) => within(row).queryByRole('rowheader') !== null);
    const zoneRows = () => bodyRows(listWords.zones);
    /**
     * A dropzone's row, by its memo; undefined once it is gone.
     * @param {string} memo
     */
    const zoneRow = (memo) => zoneRows().find((row) => computeAccessibleName(row) === memo);
    /** Whether an error region of the page says anything. */
    const saysWhyNot = () => screen.queryAllByRole('alert').some((region) => region.textContent?.trim());
    const zoneDeletes = () => server.log
        .filter((r) => r.method === 'POST' && /^\/dropzones\/[^/]+\/delete$/.test(new URL(r.url).pathname)).length;
    /** @param {string} name */
    const toFile = (name, bytes = new Uint8Array([120])) => new window.File([bytes], name);

    const driver = {
        url: page.url,
        historyLength: page.historyLength,
        clipboardText: page.clipboardText,
        backend: server,
        /** What the page sent to the server, in order. */
        requestsSent: () => [...server.log],

        /**
         * Pick Send or Collect in the page's top switch.
         * @param {'send' | 'collect'} mode
         */
        chooseMode: (mode) => user.click(screen.getByRole('tab', { name: words.modes[mode] })),
        /** The half the top switch has selected. */
        selectedMode: () => /** @type {const} */ (['send', 'collect']).find((mode) =>
            screen.getByRole('tab', { name: words.modes[mode] }).getAttribute('aria-selected') === 'true'),
        /**
         * Pick a view in the selected half's second switch.
         * @param {'new_drop' | 'drop_list' | 'new_dropzone' | 'dropzone_list'} view
         */
        chooseView: (view) => user.click(screen.getByRole('tab', { name: words.views[view] })),
        /** The view on screen. */
        selectedView: () => /** @type {const} */ (['new_drop', 'drop_list', 'new_dropzone', 'dropzone_list'])
            .find((view) => screen.queryByRole('tab', { name: words.views[view] })?.getAttribute('aria-selected') === 'true'),
        /**
         * The count a list tab shows.
         * @param {'drop_list' | 'dropzone_list'} view
         */
        countOn: (view) => screen.getByRole('tab', { name: words.views[view] }).querySelector('[data-view-count]')?.textContent,
        /** @param {string} name - a link on the page, by its text */
        followLink: (name) => user.click(screen.getByRole('link', { name })),
        /** Go back a step in the tab's history, as the Back button does. */
        async goBack() {
            const popped = new Promise((resolve) => window.addEventListener('popstate', resolve, { once: true }));
            window.history.back();
            await popped;
        },
        switchToNote: () => user.click(screen.getByRole('tab', { name: words.noteTab })),
        switchToFile: () => user.click(screen.getByRole('tab', { name: words.fileTab })),
        /** @param {string} text */
        async writeNote(text) {
            const field = screen.getByLabelText(words.noteField);
            await user.clear(field);
            if (text) await user.type(field, typeable(text));
        },
        /** @param {string | UploadFile} file */
        selectFile: (file) => user.upload(fileField(),
            typeof file === 'string' ? toFile(file) : toFile(file.name, file.bytes)),
        /** The names of the files the form would upload. */
        filesChosen: () => Array.from(/** @type {HTMLInputElement} */ (fileField()).files ?? []).map((file) => file.name),
        /**
         * Drag a file onto the dropzone. user-event has no file drag and drop,
         * so this is the drop event a browser fires.
         * @param {string} name
         */
        dropFile(name) {
            const transfer = new window.DataTransfer();
            transfer.items.add(toFile(name));
            // happy-dom's DragEvent ignores a dataTransfer passed to its constructor.
            const drop = new window.DragEvent('drop', { bubbles: true, cancelable: true });
            Object.defineProperty(drop, 'dataTransfer', { value: transfer });
            screen.getByText(/^Drop a file here/).dispatchEvent(drop);
        },
        /** @param {string | { strength: keyof typeof PASSWORDS }} password */
        async enterPassword(password) {
            const text = typeof password === 'string' ? password : PASSWORDS[password.strength];
            await user.clear(passwordField());
            if (text) await user.type(passwordField(), typeable(text));
        },
        clearPassword: () => user.clear(passwordField()),
        generatePassword: () => user.click(screen.getByRole('button', { name: words.generate })),
        copyPassword: () => user.click(screen.getByRole('button', { name: 'Copy password' })),
        // One toggle, named "Show password" either way; pressed while shown (#326).
        showPassword: () => user.click(screen.getByRole('button', { name: 'Show password', pressed: false })),
        hidePassword: () => user.click(screen.getByRole('button', { name: 'Show password', pressed: true })),
        /**
         * How full the strength meter's bar is drawn, e.g. '68%'. The width is
         * visual, so it is read from the meter that carries it for the bar
         * (jest-dom's toHaveStyle can't check a custom property).
         */
        strengthBarFill: () => window.getComputedStyle(screen.getByRole('meter', { name: 'Password strength' }))
            .getPropertyValue('--strength-fill'),
        /**
         * Leave an expiry field half filled: a browser empties the value of a
         * `datetime-local` it can't read as a whole time and flags
         * `validity.badInput`, which happy-dom never does, so the flag is set
         * by hand on that one field.
         * @param {'send' | 'dropzone'} form
         */
        leaveExpiryHalfFilled(form) {
            const field = /** @type {HTMLInputElement} */ (form === 'send'
                ? screen.getByLabelText(/^Expiry date/)
                : within(screen.getByRole('tabpanel', { name: words.views.new_dropzone })).getByLabelText(/^Expiry/));
            field.value = '';
            Object.defineProperty(field, 'validity', { value: { ...field.validity, badInput: true, valid: false } });
        },
        /**
         * The optional send settings.
         * @param {{ expiry?: string, memo?: string, notify?: boolean }} options
         */
        async setSendOptions({ expiry, memo, notify }) {
            if (expiry !== undefined) await user.type(screen.getByLabelText(/^Expiry date/), expiry);
            if (memo !== undefined) await user.type(sendPanel().getByLabelText(/^Memo/), typeable(memo));
            if (notify) await user.click(screen.getByRole('checkbox', { name: /^Notify me when this is opened/ }));
        },
        /**
         * Paste a memo into a form's memo field.
         * @param {'send' | 'dropzone'} form
         * @param {string} memo
         */
        async pasteMemo(form, memo) {
            const panel = form === 'send' ? sendPanel()
                : within(screen.getByRole('tabpanel', { name: words.views.new_dropzone }));
            await user.click(panel.getByLabelText(/^Memo/));
            await user.paste(memo);
        },
        /** The most characters the New drop form's memo field says a memo may have. */
        sendMemoLimit: () => Number(sendPanel().getByLabelText(/^Memo/).dataset.maxCharacters),
        /**
         * Press the send button and wait for the outcome: the page leaves for
         * the success page, or says why not inline (the server refused the
         * drop or could not be reached, a missing file, note or password, or
         * a weak password). Pressing it clears the last send's failure.
         * `whileReadingFile` is what the user does while the page reads the
         * chosen file, after the press and before anything is sealed.
         * @param {{ server?: UploadServer, whileReadingFile?: () => Promise<void> }} [options]
         */
        async send({ server: situation = 'ok', whileReadingFile } = {}) {
            UPLOAD_SITUATIONS[situation]?.(server);
            const chosen = /** @type {HTMLInputElement} */ (fileField()).files?.[0];
            if (whileReadingFile && chosen) {
                const read = chosen.arrayBuffer.bind(chosen);
                chosen.arrayBuffer = async () => { await whileReadingFile(); return read(); };
            }
            const outcomes = navigations.length;
            await user.click(screen.getByRole('button', { name: words.send }));
            await waitUntil(() => expect(navigations.length > outcomes
                || saysWhyNot()).toBe(true), timeout);
        },
        /**
         * Choose a file, enter the password and send it.
         * @param {string | UploadFile} file
         * @param {string} [password]
         * @param {{ server?: UploadServer, whileReadingFile?: () => Promise<void> }} [options]
         */
        async sendFile(file, password = PASSWORDS.strong, options) {
            await driver.switchToFile();
            await driver.selectFile(file);
            await driver.enterPassword(password);
            await driver.send(options);
        },
        /**
         * Write a note, enter the password and send it.
         * @param {string} text
         * @param {string} [password]
         * @param {{ server?: UploadServer }} [options]
         */
        async sendNote(text, password = PASSWORDS.strong, options) {
            await driver.switchToNote();
            await driver.writeNote(text);
            await driver.enterPassword(password);
            await driver.send(options);
        },
        /**
         * Press a key where the focus is. 'handled' when the page took the
         * key over (cancelling what the browser would do with it, such as
         * scrolling), 'ignored' otherwise.
         * @param {string} key - a key name such as 'ArrowRight', or a character
         * @returns {Promise<'handled' | 'ignored'>}
         */
        async press(key) {
            let handled = false;
            // On the window, this runs after the page's own listeners.
            const listener = (/** @type {Event} */ event) => { handled = event.defaultPrevented; };
            window.addEventListener('keydown', listener);
            await user.keyboard(key.length === 1 ? key : `{${key}}`);
            window.removeEventListener('keydown', listener);
            return handled ? 'handled' : 'ignored';
        },

        /** @param {string} text */
        async searchShares(text) {
            const field = screen.getByRole('searchbox', { name: listWords.search });
            await user.clear(field);
            await user.type(field, typeable(text));
        },
        /** @param {string} order - the option as the menu shows it */
        sortSharesBy: (order) => user.selectOptions(screen.getByRole('combobox', { name: listWords.sort }), order),
        nextSharesPage: () => user.click(screen.getByRole('button', { name: listWords.next })),
        previousSharesPage: () => user.click(screen.getByRole('button', { name: listWords.previous })),
        /** The names of the shares on screen, in order. */
        sharesShown: () => bodyRows(listWords.list).map((row) => computeAccessibleName(row)),
        /** The memos of the dropzones on screen, in order. */
        dropzonesShown: () => zoneRows().map((row) => computeAccessibleName(row)),
        /**
         * Press a column's header, which sorts by it.
         * @param {string} column
         */
        sortByColumn: (column) => user.click(screen.getByRole('button', { name: column })),
        /** The column the list on screen is sorted by, and which way. */
        sortedColumn() {
            const header = screen.getAllByRole('columnheader').find((cell) => cell.hasAttribute('aria-sort'));
            return header && [header.textContent?.trim(), header.getAttribute('aria-sort')];
        },
        /** @param {string} status - the option as the menu shows it */
        filterByStatus: (status) => user.selectOptions(screen.getByRole('combobox', { name: listWords.status }), status),
        /** @param {ShareName} name */
        copyShareLink: (name) => user.click(
            within(shareRow(name)).getByRole('button', { name: listWords.copyLinkFor(name) })),

        /**
         * Press Delete on a share and answer the dialog: its Delete or its
         * Cancel.
         * @param {ShareName} name
         * @param {{ confirm: boolean }} answer
         * @returns {Promise<{ question: string, subject: string, deleted: boolean }>}
         */
        async deleteShare(name, { confirm }) {
            const { question, subject, sent } = await answerConfirmation(page,
                () => user.click(within(shareRow(name)).getByRole('button', { name: listWords.delete })),
                { confirm, action: listWords.delete, language });
            return { question, subject, deleted: sent };
        },
        /** The path and query the last confirmed delete went to. */
        deleteSentTo() {
            const { pathname, search } = new URL(/** @type {{ action: string }} */ (page.formsSubmitted().at(-1)).action);
            return pathname + search;
        },
        /**
         * Press Delete on a dropzone and answer the dialog: its Delete or its
         * Cancel. Confirmed, it waits for the outcome: the row is gone, or
         * the page says why not.
         * @param {string} memo
         * @param {{ confirm: boolean, server?: DeleteServer, meanwhile?: () => Promise<void> }} answer -
         *   meanwhile: what the user does before the server answers
         * @returns {Promise<{ question: string, subject: string, deleted: boolean }>}
         */
        async deleteDropzone(memo, { confirm, server: situation = 'ok', meanwhile }) {
            DELETE_SITUATIONS[situation]?.(server);
            const row = zoneRow(memo);
            if (!row) throw new Error(`no dropzone ${memo} on the page`);
            const before = zoneDeletes();
            const held = meanwhile && holdBack(meanwhile);
            if (held) deleteHeldBack = held.until;
            const { question, subject } = await answerConfirmation(page,
                () => user.click(within(row).getByRole('button', { name: listWords.delete })),
                { confirm, action: listWords.delete, language });
            await held?.run();
            if (confirm) {
                await waitUntil(() => expect(zoneRow(memo) === undefined
                    || saysWhyNot()).toBe(true));
            }
            return { question, subject, deleted: zoneDeletes() > before };
        },
        /**
         * Type into the Collect half's password field. The composer's
         * Generate, Show password and strength meter are out of view there,
         * so the same driver calls reach this form's.
         * @param {string | { strength: keyof typeof PASSWORDS }} password
         */
        async enterDropzonePassword(password) {
            const text = typeof password === 'string' ? password : PASSWORDS[password.strength];
            const field = screen.getByLabelText(dropzoneWords.password);
            await user.clear(field);
            if (text) await user.type(field, typeable(text));
        },
        /**
         * The optional dropzone settings. An expiry or memo replaces what
         * the field held.
         * @param {{ expiry?: string, memo?: string, notify?: boolean }} options
         */
        async setDropzoneOptions({ expiry, memo, notify }) {
            const panel = within(screen.getByRole('tabpanel', { name: words.views.new_dropzone }));
            for (const [label, text] of /** @type {const} */ ([[/^Expiry/, expiry], [/^Memo/, memo]])) {
                if (text === undefined) continue;
                const field = panel.getByLabelText(label);
                await user.clear(field);
                await user.type(field, typeable(text));
            }
            if (notify) await user.click(panel.getByRole('checkbox', { name: 'Email me when a submission lands' }));
        },
        /** The most characters the New dropzone form's memo field says a memo may have. */
        dropzoneMemoLimit: () => Number(within(screen.getByRole('tabpanel', { name: words.views.new_dropzone }))
            .getByLabelText(/^Memo/).dataset.maxCharacters),
        /**
         * Press Create dropzone and wait for the outcome: the request link
         * is shown, or the form says why not.
         * @param {{ server?: DropzoneServer, meanwhile?: () => void | Promise<void> }} [options] -
         *   meanwhile: what the user does, or sees, before the server answers
         */
        async createDropzone({ server: situation = 'ok', meanwhile } = {}) {
            DROPZONE_SITUATIONS[situation]?.(server);
            const button = screen.getByRole('button', { name: dropzoneWords.create });
            const held = meanwhile && holdBack(meanwhile);
            if (held) createHeldBack = held.until;
            await user.click(button);
            await held?.run();
            await waitUntil(() => expect(screen.queryByText(dropzoneWords.created) !== null
                || saysWhyNot()).toBe(true), timeout);
        },
        /** Copy the new dropzone's request link; what was copied is clipboardText(). */
        copyRequestLink: () => user.click(screen.getByRole('button', { name: dropzoneWords.copyLink })),
        /**
         * Press Delete on a dropzone, and leave any dialog it opens unanswered.
         * @param {string} memo
         */
        pressDeleteDropzone: (memo) => user.click(
            within(/** @type {HTMLElement} */ (zoneRow(memo))).getByRole('button', { name: listWords.delete })),
        /** Confirm the dropzone delete whose dialog pressDeleteDropzone left open. */
        confirmOpenDropzoneDelete: () => answerConfirmation(page, async () => {},
            { confirm: true, action: listWords.delete, language }),
        /** How many dropzone deletes the server has received. */
        dropzoneDeletes: zoneDeletes,
        /** Press Collect on a dropzone with a submission. */
        collectDropzone: (/** @type {string} */ memo) => user.click(
            within(/** @type {HTMLElement} */ (zoneRow(memo))).getByRole('button', { name: 'Collect' })),
        /** The ids of the dropzones the server holds, oldest first. */
        dropzoneIds: () => [...server.state.dropzones.keys()],
        /** Whether the page says the dropzone was created. */
        dropzoneCreated: () => screen.queryByText(dropzoneWords.created) !== null,
        /** The passwords handed to the dropzone crypto, in order. */
        dropzonePasswordsUsed: () => [...dropzonePasswords],
        /** What each create sent about the dropzone, in order, its key material left out. */
        dropzoneOptionsSent: () => server.log
            .filter((r) => r.method === 'POST' && new URL(r.url).pathname === '/api/dropzones')
            .map((r) => {
                const { expiry, memo, notify_on_submission: notify } = JSON.parse(String(r.body));
                return { expiry, memo, notify };
            }),
        /** How many creates reached the server. */
        dropzoneCreates: () => server.log
            .filter((r) => r.method === 'POST' && new URL(r.url).pathname === '/api/dropzones').length,
        /** @param {string} memo */
        dropzoneShown: (memo) => zoneRow(memo) !== undefined,
        /** The shares each status refresh asked about, by name. */
        statusChecks: () => statusChecks.map((names) => [...names]),

        /** Where the page went after an upload. */
        navigatedTo: () => [...navigations],
        /**
         * Why the last send failed, as the send button's description; '' when
         * it didn't. While the progress bar stands in for the button, nothing
         * has failed: pressing it cleared the last failure.
         */
        sendError() {
            const button = screen.queryByRole('button', { name: words.send });
            return button ? computeAccessibleDescription(button) : '';
        },
        /** The shares /upload/begin issued, in order. */
        sharesIssued: () => [...issued],
        progressShown,
        storage: page.storage,
    };
    return driver;
}

/**
 * @param {string} id
 * @returns {string}
 */
function shareName(id) {
    const entry = Object.entries(SHARE_IDS).find(([, shareId]) => shareId === id);
    return entry ? entry[0] : id;
}

/**
 * An ISO time with Warsaw's offset as the server displays it, e.g.
 * '2025-01-07T10:00:00+01:00' -> '2025-01-07 10:00:00 CET'.
 * @param {string} iso
 */
function displayTime(iso) {
    return `${iso.slice(0, 19).replace('T', ' ')} ${iso.endsWith('+02:00') ? 'CEST' : 'CET'}`;
}
