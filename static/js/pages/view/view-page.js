// --- Secure File Download & Decryption Logic ---
// This script handles the process of downloading, decrypting, and saving the file client-side
// Steps:
// 1. Build the share from the salt the server rendered into the page —
//    the ciphertext is NOT fetched up front (a blob without H is dead,
//    so fetching it early protects nothing; docs/true-one-time.md §6.4)
// 2. Wait for user to enter password and click 'Decrypt'
// 3. Prove the password to /release, which hands out the server share H;
//    derive the one-time download ticket from H, then fetch the
//    ciphertext with it
// 4. Save file to disk (or show the note) and notify server
// The form itself, and what it shows, are features/open-form.

import { copyWithFeedback } from '../../features/clipboard-feedback/index.js';
import { initOpenForm } from '../../features/open-form/index.js';
import { createProgressBar } from '../../features/progress-bar/index.js';
import { claimShare } from '../../features/share-protocol/index.js';
import * as shareCrypto from '../../lib/crypto.js';
import { takeFragmentPassword } from '../../lib/one-click-link.js';
import { required, requiredWindow } from '../../lib/required.js';
import { readStrings } from '../../lib/strings.js';

/**
 * @typedef {object} ViewDeps
 * @property {typeof fetch} fetch
 * @property {Pick<import('../../lib/crypto.js').ShareCrypto, 'openSalted'>} crypto
 */

/**
 * The per-share config the template injects as `view-config-json`.
 * @typedef {object} ViewConfig
 * @property {string} downloadUrl
 * @property {string} releaseUrl
 * @property {string} reportDecryptionUrl
 * @property {'file' | 'text'} fileType
 * @property {string | null} salt - the BKV3 envelope salt, hex
 */

/**
 * `fetch` is bound to the window: called unbound, as deps.fetch(...), the
 * browser's fetch throws "Illegal invocation".
 * @returns {ViewDeps}
 */
export function browserDeps() {
    return { fetch: window.fetch.bind(window), crypto: shareCrypto };
}

/**
 * Builds the share from the rendered salt, then wires up decryption.
 * Resolves once the page is ready for a password.
 * @param {Document} root - the view.html document
 * @param {ViewDeps} deps
 * @returns {Promise<void>}
 */
export async function initView(root, deps) {
    const window = requiredWindow(root);

    /**
     * Per-share config injected as a type="application/json" data island —
     * CSP does not treat it as script, so script-src can stay 'self'.
     * @type {ViewConfig}
     */
    const {
        downloadUrl,
        releaseUrl,
        reportDecryptionUrl,
        fileType,
        salt,
    } = JSON.parse(required(root, '#view-config-json', 'script').text);

    // One-click links carry the password in the URL fragment. Taken before
    // anything else, so it is scrubbed whatever happens to the share.
    const fragmentPassword = takeFragmentPassword(window);

    const decryptBtn = required(root, '#decrypt-btn', 'button');
    const pageStrings = readStrings(required(root, '#page-strings-json', 'script'));
    const strings = pageStrings.section('view');
    const clipboardStrings = pageStrings.section('clipboard-feedback');
    const progress = createProgressBar(required(root, '#decryption-progress', 'div'));

    /**
     * What the progress bar calls a step of opening the share.
     * @param {import('../../features/share-protocol/index.js').ClaimStep} step
     */
    const stepName = (step) => strings.section('steps').text(step);

    const passInput = initOpenForm(root, {
        form: required(root, '#decrypt-form', 'form'),
        button: decryptBtn,
        strings,
        salt,
        unseal: (bytes) => deps.crypto.openSalted(bytes),
        // The blob alone is mathematically dead: the password must be
        // proven to /release first, which hands out the server share H and
        // the one-time ticket the ciphertext download requires.
        attempt: async (sealed, password) => {
            const result = await claimShare(sealed, password, {
                fetch: deps.fetch,
                urls: { release: releaseUrl, download: downloadUrl, report: reportDecryptionUrl },
                // Only the download reports a percentage; the other steps are
                // single Web Crypto calls or a round trip, so the bar shows them busy.
                onStep: (step) => {
                    if (step === 'downloading') progress.show(0, stepName('downloading'));
                    else progress.busy(stepName(step));
                },
                onProgress: (percent) => progress.show(percent, stepName('downloading')),
            });
            progress.hide();
            return result.kind === 'opened' ? { ...result, type: fileType } : result;
        },
        // The status line also reports the decryption, so the copy's
        // message stays on it after the flash.
        copyNote: (button, text, status) => copyWithFeedback(button, text, {
            status, keepStatus: true, strings: clipboardStrings, subject: 'text',
        }),
    });

    if (passInput && fragmentPassword) {
        passInput.value = fragmentPassword;
        // Files show a press-Decrypt hint; notes render none.
        const passwordStatus = /** @type {HTMLElement | null} */ (root.querySelector('#password-status'));
        if (passwordStatus) passwordStatus.style.display = 'flex';
        // Focus the decrypt button so user can easily press Enter to proceed
        decryptBtn.focus();
    }
}
