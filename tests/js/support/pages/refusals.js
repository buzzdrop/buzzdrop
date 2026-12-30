// What each page says when a route it calls refuses it, for the list of every
// refusal there is (tests/parity/refusals.json, #579). A page's own tests cover
// how it then behaves; here a refusal is only put on the server and read off
// the screen.
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { formatNumber } from '../../../../static/js/lib/format.js';
import { readStrings } from '../../../../static/js/lib/strings.js';
import { browserView, loadFixture } from '../dom-fixture.js';
import { DEFAULT_PASSWORD, screen as collectScreen, openCollectPage } from './collect.js';
import { openRespondPage, screen as respondScreen } from './respond.js';
import { openUploadPage, screen as uploadScreen } from './upload.js';
import { openUsersPage, screen as usersScreen } from './users.js';
import { openShare, screen as viewScreen } from './view.js';

/** @typedef {import('./page.js').Screen} Screen */
/** @typedef {{ status: number, body: { error: string, code: string } }} Refusal */

/**
 * A code's place on the list: the page has words of its own for it (`text`),
 * says what it says of any refusal (`generic`, why), or says nothing (`silent`, why).
 * @typedef {{ status: number, text?: string, generic?: string, silent?: string, fields?: { attempts_remaining: number } }} ListedCode
 */

// Paths, not URLs: under the happy-dom environment the global URL is happy-dom's.
const LIST_FILE = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..', 'parity', 'refusals.json');

/** @type {{ routes: Record<string, { unknown: string, codes: Record<string, ListedCode> } | { unshown: string, codes: Record<string, { status: number }> }> }} */
const LIST = JSON.parse(readFileSync(LIST_FILE, 'utf8'));

/** The routes whose refusals a page shows, each with its part of the list. */
export const SHOWN_ROUTES = Object.entries(LIST.routes)
    .flatMap(([route, listed]) => ('unshown' in listed ? [] : [{ route, ...listed }]));

/** The page's error regions that say something. @param {Screen} screen */
const alerts = (screen) => screen.queryAllByRole('alert').map((alert) => alert.textContent?.trim()).filter(Boolean).join('\n');
/** @param {Screen} screen */
const statusLine = (screen) => screen.getByRole('status').textContent?.trim() ?? '';

/**
 * Send a drop, and read why it was refused.
 * @param {'/upload/begin' | '/upload'} route
 */
const sendDrop = (route) => async (/** @type {Refusal} */ refusal) => {
    const upload = openUploadPage();
    upload.backend.failNext(route, refusal);
    await upload.sendFile('report.pdf');
    return upload.sendError();
};

/** @param {'/release' | '/download'} route */
const openDrop = (route) => async (/** @type {Refusal} */ refusal) => {
    const share = await openShare();
    share.backend.failNext(route, refusal);
    await share.decryptWithPassword(DEFAULT_PASSWORD);
    return statusLine(viewScreen);
};

/** @param {'/dropzones/<id>/release' | '/api/dropzones/<id>' | '/dropzones/<id>/submission'} route */
const collectSubmission = (route) => async (/** @type {Refusal} */ refusal) => {
    const collect = await openCollectPage();
    collect.backend.failNext(route, refusal);
    await collect.collectWith(DEFAULT_PASSWORD);
    return statusLine(collectScreen);
};

/**
 * For each route: the fixture whose page calls it, and what that page says,
 * '' for nothing, when the user does what calls it and it is refused.
 * @type {Record<string, { fixture: string, whatThePageSays: (refusal: Refusal) => Promise<string> }>}
 */
const PAGES = {
    'POST /upload/begin': { fixture: 'index--files', whatThePageSays: sendDrop('/upload/begin') },
    'POST /upload': { fixture: 'index--files', whatThePageSays: sendDrop('/upload') },
    'POST /release/<file_id>': { fixture: 'view--text', whatThePageSays: openDrop('/release') },
    'GET /download/<file_id>': { fixture: 'view--text', whatThePageSays: openDrop('/download') },
    'POST /api/dropzones': {
        fixture: 'index--files',
        async whatThePageSays(refusal) {
            const upload = openUploadPage({ path: '/dropzones/new' });
            upload.backend.failNext('/api/dropzones', refusal);
            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.createDropzone();
            return alerts(uploadScreen);
        },
    },
    'POST /dropzones/<dropzone_id>/delete': {
        fixture: 'index--files',
        async whatThePageSays(refusal) {
            const upload = openUploadPage({ path: '/dropzones' });
            upload.backend.failNext('/dropzones/<id>/delete', refusal);
            await upload.deleteDropzone('Tax documents', { confirm: true });
            return alerts(uploadScreen);
        },
    },
    'POST /dropzones/<dropzone_id>/release': { fixture: 'collect--open', whatThePageSays: collectSubmission('/dropzones/<id>/release') },
    'GET /api/dropzones/<dropzone_id>': { fixture: 'collect--open', whatThePageSays: collectSubmission('/api/dropzones/<id>') },
    'GET /dropzones/<dropzone_id>/submission': { fixture: 'collect--open', whatThePageSays: collectSubmission('/dropzones/<id>/submission') },
    'POST /dropzone/<dropzone_id>/submit': {
        fixture: 'respond--open',
        async whatThePageSays(refusal) {
            const respond = await openRespondPage();
            respond.backend.failNext('/dropzone/<id>/submit', refusal);
            await respond.submitFile('report.pdf');
            return alerts(respondScreen);
        },
    },
    'POST /api/token': {
        fixture: 'users--admin',
        async whatThePageSays(refusal) {
            const users = openUsersPage({ refusal });
            await users.generateToken('testuser');
            return alerts(usersScreen);
        },
    },
};

/** The routes a page is known to call. */
export const PAGE_ROUTES = Object.keys(PAGES);

/** The server's own words, which no page shows. */
const ENGLISH_ERROR = 'What the server says to API clients';

/** A code no page knows, as an error handler answers it. */
const UNKNOWN = { code: 'server_error', listed: { status: 500 } };

/**
 * What the page says when `route` refuses with `code`, as the list has it;
 * without one, with a code the page doesn't know.
 * @param {string} route
 * @param {{ code: string, listed: ListedCode }} [refusal]
 */
export function saidOf(route, { code, listed: { status, fields } } = UNKNOWN) {
    return PAGES[route].whatThePageSays({ status, body: { error: ENGLISH_ERROR, code, ...fields } });
}

/**
 * The words at `path` in the page strings a fixture was rendered with, e.g.
 * 'composer.refusals.file_too_large'. Throws when there are none.
 * @param {string} route - whose page's strings
 * @param {string} path
 * @param {ListedCode['fields']} [fields] - of the refusal; an `attempts_remaining` picks a plural form
 * @returns {string}
 */
export function wordsAt(route, path, fields) {
    const { document } = browserView(loadFixture(PAGES[route].fixture));
    const sections = path.split('.');
    const key = /** @type {string} */ (sections.pop());
    const strings = sections.reduce((table, name) => table.section(name),
        readStrings(/** @type {HTMLScriptElement} */ (document.getElementById('page-strings-json'))));
    const count = fields?.attempts_remaining;
    return count === undefined ? strings.text(key)
        : strings.plural(key, count, { count: formatNumber(count, document.documentElement.lang) });
}
