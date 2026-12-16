// --- Index page ---
// The signed-in page: sending a drop, the new-dropzone form, and the drop and
// dropzone lists, each in a list table. This page only composes them: the
// slices are features, and the two parts only this template has, the
// Send/Collect switch and the New drop view, are page-mode.js and
// send-drop.js beside it.

import { copyWithFeedback } from '../../features/clipboard-feedback/index.js';
import { confirmBeforeSubmit, confirmDialog } from '../../features/confirm-dialog/index.js';
import { csrfToken } from '../../features/csrf/index.js';
import { createDropzone, deleteDropzone } from '../../features/dropzone/index.js';
import { initDropzoneForm } from '../../features/dropzone-form/index.js';
import { initDropzoneList } from '../../features/dropzone-list/index.js';
import { initListTable, rowSubject } from '../../features/list-table/index.js';
import { initPasswordGate } from '../../features/password-gate/index.js';
import { initSharedFilesList } from '../../features/shared-files/index.js';
import * as shareCrypto from '../../lib/crypto.js';
import * as dropzoneCrypto from '../../lib/dropzone-crypto.js';
import { takeFragmentPassword } from '../../lib/one-click-link.js';
import { required, requiredWindow } from '../../lib/required.js';
import { readStrings } from '../../lib/strings.js';
import { initPageMode } from './page-mode.js';
import { initSendDrop } from './send-drop.js';

/**
 * @typedef {object} IndexDeps
 * @property {typeof fetch} fetch
 * @property {typeof XMLHttpRequest} XMLHttpRequest - supplies upload.onprogress
 * @property {(url: string) => void} navigate
 * @property {import('../../features/share-protocol/index.js').CreateDeps['crypto']} crypto
 * @property {Pick<import('../../lib/dropzone-crypto.js').DropzoneCrypto, 'createDropzoneSecrets'>} dropzoneCrypto
 * @property {() => number} now - epoch milliseconds, for the drop list's relative times
 */

/**
 * The user's dropzones and their endpoints (`dropzones-json`).
 * @typedef {object} DropzonesData
 * @property {import('../../features/dropzone-list/index.js').Zone[]} zones
 * @property {{ createUrl: string, actionBase: string, respondBase: string }} endpoints
 */

/**
 * `fetch` is bound to the window: called unbound, as deps.fetch(...), the
 * browser's fetch throws "Illegal invocation".
 * @returns {IndexDeps}
 */
export function browserDeps() {
    return {
        fetch: window.fetch.bind(window),
        XMLHttpRequest: window.XMLHttpRequest,
        navigate: (url) => { window.location.href = url; },
        crypto: shareCrypto,
        dropzoneCrypto,
        now: () => Date.now(),
    };
}

/**
 * @param {Document} root - the index.html document
 * @param {IndexDeps} deps
 */
export function initIndex(root, deps) {
    // The index page never uses URL fragments — a stray one here can only be a
    // password leaked by fragment inheritance across a redirect (e.g. a dead
    // one-click link). Taking it scrubs it from the address bar and history.
    takeFragmentPassword(requiredWindow(root));

    const views = initPageMode(root);

    const pageStrings = readStrings(required(root, '#page-strings-json', 'script'));
    const { lang } = root.documentElement;
    // Read once, reused per request.
    const csrf = csrfToken(root);
    const ask = confirmDialog(root);

    initSendDrop(root, deps, { pageStrings, csrfToken: csrf });

    // --- Dropzones (ADR-0001) ---
    // The password opens every future submission, so it passes the same gate
    // as a drop's. Collecting one has its own page, /dropzones/<id>/collect.
    const dropzoneGate = initPasswordGate(root, {
        strings: pageStrings.section('password-gate'), lang, idPrefix: 'dz-',
    });
    const dropzoneStrings = pageStrings.section('dropzones');
    /** @type {DropzonesData} */
    const { zones, endpoints } = JSON.parse(required(root, '#dropzones-json', 'script').text);
    const list = initDropzoneList(root, zones, {
        now: deps.now,
        strings: dropzoneStrings,
        table: initListTable(root, { idPrefix: 'dropzones', param: 'zone', strings: dropzoneStrings }),
        onCollect: (zone) => deps.navigate(`${endpoints.actionBase}${zone.id}/collect`),
        confirmDelete: (row) => ask({
            question: dropzoneStrings.text('confirmDelete'), action: dropzoneStrings.text('deleteZone'), subject: rowSubject(row),
        }),
        deleteZone: (zone) => deleteDropzone(`${endpoints.actionBase}${zone.id}/delete`, deps.fetch, csrf),
        onCount: (count) => views.setCount('dropzone_list', count),
    });
    initDropzoneForm(root, {
        strings: dropzoneStrings,
        passwordGate: dropzoneGate,
        create: (password, options) => createDropzone(
            endpoints, deps.fetch, deps.dropzoneCrypto, password, { ...options, csrfToken: csrf }),
        respondBase: endpoints.respondBase,
        now: deps.now,
        onCreated: list.add,
        // The outcome stays on screen: the link is shown only this once, so
        // whoever missed the button's flash must still see that it failed.
        copyLink: (button, link, status) => copyWithFeedback(button, link, {
            status, keepStatus: true, strings: pageStrings.section('clipboard-feedback'), subject: 'requestLink',
        }),
    });

    // --- Drop list ---
    const sharedFilesStrings = pageStrings.section('shared-files');
    initSharedFilesList(root, {
        fetch: deps.fetch,
        now: deps.now,
        strings: sharedFilesStrings,
        createTable: (onPage) => initListTable(root, {
            idPrefix: 'shared-files', param: 'shared', strings: sharedFilesStrings, onPage,
        }),
        copyLink: (button, link, status) => copyWithFeedback(button, link, {
            status, strings: pageStrings.section('clipboard-feedback'), subject: 'dropLink',
        }),
        confirmBeforeDelete: (form, row, words) => confirmBeforeSubmit(form, ask, () => ({ ...words, subject: rowSubject(row) })),
    });
}
