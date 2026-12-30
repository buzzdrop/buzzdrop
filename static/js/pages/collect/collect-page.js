// --- Dropzone collection ---
// The requester's mirror of pages/view/view-page.js (docs/adr/0001):
// the dropzone password derives V, which the release route checks before
// handing out wS exactly once; the browser then fetches the submission
// ciphertext, unwraps s → K, decrypts and saves (or shows a note).
// Steps:
// 1. Read the per-zone config the template injected (endpoints + salt)
// 2. Wait for the dropzone password and 'Collect'
// 3. features/dropzone's collectDropzone runs the attempt end to end
// 4. Save the file (or display the note) — the receipt report is
//    fire-and-forget inside collectDropzone
// The form itself, and what it shows, are features/open-form.

import { copyWithFeedback } from '../../features/clipboard-feedback/index.js';
import { csrfToken } from '../../features/csrf/index.js';
import { collectDropzone } from '../../features/dropzone/index.js';
import { initOpenForm } from '../../features/open-form/index.js';
import { createProgressBar } from '../../features/progress-bar/index.js';
import * as dropzoneCrypto from '../../lib/dropzone-crypto.js';
import { required } from '../../lib/required.js';
import { readStrings } from '../../lib/strings.js';

/**
 * @typedef {import('../../features/open-form/index.js').Opened} Opened
 * @typedef {import('../../features/open-form/index.js').Outcome} Outcome
 */

/**
 * @typedef {object} CollectDeps
 * @property {typeof fetch} fetch
 * @property {Pick<import('../../lib/dropzone-crypto.js').DropzoneCrypto, 'openDropzone'>} crypto
 */

/**
 * The per-zone config the template injects as `collect-config-json`.
 * @typedef {object} CollectConfig
 * @property {string} zoneUrl
 * @property {string} releaseUrl
 * @property {string} submissionUrl
 * @property {string} reportUrl
 * @property {string | null} salt - the dropzone's salt, hex
 */

/**
 * `fetch` is bound to the window: called unbound, as deps.fetch(...), the
 * browser's fetch throws "Illegal invocation".
 * @returns {CollectDeps}
 */
export function browserDeps() {
    return { fetch: window.fetch.bind(window), crypto: dropzoneCrypto };
}

/**
 * How the attempt ended, from the error collectDropzone throws: a wrong
 * password with attempts left, a throttle or a missing submission can be
 * retried; everything else means this zone is spent.
 * @param {unknown} err
 * @returns {Exclude<Outcome, Opened>}
 */
function failureOutcome(err) {
    const e = /** @type {{ status?: number, code?: string, serverCode?: string, attemptsRemaining?: number } | null} */ (
        err instanceof Error ? err : null);
    const code = e && (e.serverCode || e.code);
    if (e && typeof e.attemptsRemaining === 'number') return { kind: 'retry', remaining: e.attemptsRemaining };
    // These three come before the bare 403 below: none of them looked at the password.
    if (code === 'forbidden') return { kind: 'gone', reason: 'refused' };
    if (code === 'login_required' || code === 'csrf_failed') return { kind: 'sessionExpired' };
    if (e && e.status === 403) return { kind: 'retry', remaining: null };
    if (code === 'no_submission') return { kind: 'noSubmission' };
    if (code === 'rate_limited') return { kind: 'throttled' };
    // The rate limit's 429 is `rate_limited`, taken above; any other 429
    // (`locked`, #577) is this zone's own wrong-password lockout.
    if (e && e.status === 429) return { kind: 'gone', reason: 'locked' };
    if (code === 'expired') return { kind: 'gone', reason: 'missing' };
    if (code === 'collected' || (e && e.status === 410)) return { kind: 'gone', reason: 'collected' };
    if (e && e.status === 404) return { kind: 'gone', reason: 'missing' };
    if (code === 'decrypt_failed') return { kind: 'gone', reason: 'corrupted' };
    if (e && e.status !== undefined) return { kind: 'gone', reason: 'refused' };
    // A fetch rejection carries neither status nor code — the network went.
    return { kind: 'unreachable' };
}

/**
 * Wires up collection against the injected config.
 * @param {Document} root - the collect.html document
 * @param {CollectDeps} deps
 */
export function initCollect(root, deps) {
    /** @type {CollectConfig} */
    const { zoneUrl, releaseUrl, submissionUrl, reportUrl, salt } =
        JSON.parse(required(root, '#collect-config-json', 'script').text);

    // A locked zone renders no form — the page is already the locked
    // notice, so there is nothing to wire.
    const collectForm = /** @type {HTMLFormElement | null} */ (root.querySelector('#collect-form'));
    if (!collectForm) return;

    const pageStrings = readStrings(required(root, '#page-strings-json', 'script'));
    const strings = pageStrings.section('collect');
    const clipboardStrings = pageStrings.section('clipboard-feedback');
    const progress = createProgressBar(required(root, '#collect-progress', 'div'));

    /**
     * What the progress bar calls a step of collecting.
     * @param {import('../../features/dropzone/index.js').CollectStep} step
     */
    const stepName = (step) => strings.section('steps').text(step);

    const passInput = initOpenForm(root, {
        form: collectForm,
        button: required(root, '#collect-btn', 'button'),
        strings,
        salt,
        unseal: (bytes) => deps.crypto.openDropzone(bytes),
        attempt: async (dropzone, password) => {
            try {
                const { data, name } = await collectDropzone(
                    { zoneUrl, releaseUrl, submissionUrl, reportUrl },
                    deps.fetch,
                    dropzone,
                    password,
                    csrfToken(root),
                    { onStep: (step) => progress.busy(stepName(step)) },
                );
                // A note was sealed with no name.
                return { kind: 'opened', type: name ? 'file' : 'text', data, name };
            } catch (err) {
                return failureOutcome(err);
            } finally {
                progress.hide();
            }
        },
        // The status line also reports the decryption, so the copy's
        // message stays on it after the flash.
        copyNote: (button, text, status) => copyWithFeedback(button, text, {
            status, keepStatus: true, strings: clipboardStrings, subject: 'text',
        }),
    });
    passInput?.focus();
}
