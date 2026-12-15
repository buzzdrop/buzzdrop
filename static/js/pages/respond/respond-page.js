// The responder's page (/dropzone/<id>#s=<s>): takes the link's secret from
// the fragment, and submits a file or note into the dropzone, once. The
// sealing and the upload are the dropzone protocol's (features/dropzone); the
// composer (tabs, drop zone, file chip, note panel) is the feature the index
// page shares (features/composer).

import { required, requiredWindow } from '../../lib/required.js';
import * as dropzoneCrypto from '../../lib/dropzone-crypto.js';
import { restoreFragmentAfterLanguageSwitch, stashFragmentForLanguageSwitch } from '../../lib/one-click-link.js';
import { initComposer } from '../../features/composer/index.js';
import { submitToDropzone } from '../../features/dropzone/index.js';
import { createProgressBar } from '../../features/progress-bar/index.js';
import { readStrings } from '../../lib/strings.js';
import { hexToBytes } from '../../lib/hex.js';

/** @typedef {import('../../lib/hex.js').Bytes} Bytes */

/**
 * @typedef {object} RespondDeps
 * @property {typeof XMLHttpRequest} XMLHttpRequest - supplies upload.onprogress
 * @property {Pick<import('../../lib/dropzone-crypto.js').DropzoneCrypto, 'sealSubmission'>} crypto
 */

export function browserDeps() {
    return { XMLHttpRequest: window.XMLHttpRequest, crypto: dropzoneCrypto };
}

/**
 * @param {Window} win
 * @returns {Bytes | null}
 */
function takeFragmentSecret(win) {
    const match = /^#s=([0-9a-f]{64})$/.exec(win.location.hash);
    return match ? hexToBytes(match[1]) : null;
}

/**
 * @param {Document} root
 * @param {RespondDeps} deps
 */
export function initRespond(root, deps) {
    const window = requiredWindow(root);
    const config = JSON.parse(required(root, '#respond-config-json', 'script').text);
    const pageStrings = readStrings(required(root, '#page-strings-json', 'script'));
    const strings = pageStrings.section('respond');
    const refusals = strings.section('refusals');

    const submitBtn = required(root, '#submit-btn', 'button');
    const composerEl = required(root, '#respond-composer', 'div');
    const errorEl = required(root, '#submit-error', 'p');
    const progress = createProgressBar(required(root, '#submit-progress', 'div'));
    const statusEl = required(root, '#status', 'p');

    // A language switch just landed: pick the fragment back up before
    // takeFragmentSecret looks for it.
    restoreFragmentAfterLanguageSwitch(root);
    const fragment = window.location.hash;
    const s = takeFragmentSecret(window);
    // The language menu redirects through POST /set_language — the
    // fragment can't ride along (and must never be POSTed), so it waits
    // in sessionStorage for the round-trip. A page without the menu has
    // nothing to stash for.
    if (s) {
        const langMenu = root.querySelector('#language-menu-list');
        if (langMenu) stashFragmentForLanguageSwitch(langMenu.querySelectorAll('form'), fragment);
    }
    if (!s) {
        submitBtn.disabled = true;
        errorEl.hidden = false;
        errorEl.textContent = strings.text('badLink');
        return;
    }

    const composer = initComposer(root, {
        strings: pageStrings.section('composer'),
        allowedExtensions: config.allowedExtensions,
        maxBytes: config.maxBytes,
    });
    if (!composer) throw new Error('Expected the composer in the page');

    /** @param {string} message */
    function fail(message) {
        errorEl.hidden = false;
        errorEl.textContent = message;
        statusEl.textContent = '';
        submitBtn.disabled = false;
    }

    /**
     * Words for a refusal's code; one the page can't explain gets the
     * general refusal.
     * @param {string | undefined} code
     */
    function refusalMessage(code) {
        try { return refusals.text(code || 'invalid_submission'); } catch { return refusals.text('invalid_submission'); }
    }

    submitBtn.addEventListener('click', async () => {
        errorEl.hidden = true;
        const payload = composer.getPayload();
        if (!payload) return;
        // Before the file is read: a second press during the read would send
        // a second submission, whose 'consumed' refusal hides the success.
        submitBtn.disabled = true;
        statusEl.textContent = strings.text('encrypting');
        /** @type {Bytes} */
        let plaintext;
        try {
            plaintext = payload.kind === 'text'
                ? new TextEncoder().encode(payload.text)
                : new Uint8Array(await payload.file.arrayBuffer());
        } catch {
            // e.g. the file was moved or deleted after it was chosen.
            fail(strings.text('readFailed'));
            return;
        }
        /** @type {import('../../features/dropzone/index.js').SubmitResult} */
        let result;
        try {
            result = await submitToDropzone(
                payload.kind === 'text'
                    ? { kind: 'text', bytes: plaintext }
                    : { kind: 'file', name: payload.file.name, bytes: plaintext },
                s, {
                    XMLHttpRequest: deps.XMLHttpRequest,
                    crypto: deps.crypto,
                    url: config.submitUrl,
                    onSealed: () => { statusEl.textContent = strings.text('submitting'); },
                    onProgress: (percent) => progress.show(percent),
                });
        } catch {
            // e.g. crypto.subtle missing on an insecure origin — surface it.
            progress.hide();
            fail(strings.text('encryptFailed'));
            return;
        }
        progress.hide();
        if (result.kind === 'refused') {
            fail(refusalMessage(result.code));
            return;
        }
        if (result.kind !== 'submitted') {
            fail(strings.text(result.kind));
            return;
        }
        // Scrub the fragment like takeFragmentPassword does — no extra
        // history entry, no back-button landmine.
        window.history.replaceState(
            null, '', window.location.pathname + window.location.search);
        // Scrub the plaintext and hide the composer — the zone is spent,
        // a second submit can only bounce off 'consumed'.
        composer.reset();
        statusEl.textContent = strings.text('submitted');
        submitBtn.hidden = true;
        composerEl.hidden = true;
    });
}
