// The New drop view: the composer, its password and send settings, and the
// send button, which encrypts what they hold, uploads it and leaves for the
// success page.

import { copyWithFeedback } from '../../features/clipboard-feedback/index.js';
import { initComposer } from '../../features/composer/index.js';
import { initPasswordGate } from '../../features/password-gate/index.js';
import { createProgressBar } from '../../features/progress-bar/index.js';
import { createShare, maxDropFileBytes, maxDropNoteBytes } from '../../features/share-protocol/index.js';
import { buildOneClickLink } from '../../lib/one-click-link.js';
import { required } from '../../lib/required.js';
import { initSendSettings } from './send-settings.js';

/**
 * @typedef {import('../../features/share-protocol/index.js').Payload} Payload
 * @typedef {import('../../features/share-protocol/index.js').ShareOptions} ShareOptions
 * @typedef {import('../../features/share-protocol/index.js').CreateResult} CreateResult
 * @typedef {import('../../features/share-protocol/index.js').RefusalReason} RefusalReason
 */

/**
 * The extensions the upload form accepts (`allowed-extensions-json`):
 * lowercase, without the dot.
 * @typedef {string[]} AllowedExtensions
 */

/**
 * The upload endpoints (`upload-endpoints-json`), and the server's cap on a
 * whole request (MAX_CONTENT_LENGTH).
 * @typedef {object} UploadEndpoints
 * @property {string} uploadBeginUrl
 * @property {string} uploadUrl
 * @property {number} maxBytes
 */

/**
 * @param {Document} root
 * @param {Pick<import('./index-page.js').IndexDeps, 'fetch' | 'XMLHttpRequest' | 'navigate' | 'crypto' | 'now'>} deps
 * @param {{ pageStrings: import('../../lib/strings.js').Strings, csrfToken: string }} page
 */
export function initSendDrop(root, deps, { pageStrings, csrfToken }) {
    // Both come as type="application/json" data islands, which CSP does not
    // treat as script.
    /** @type {AllowedExtensions} */
    const allowedExtensions = JSON.parse(required(root, '#allowed-extensions-json', 'script').text);
    /** @type {UploadEndpoints} */
    const { uploadBeginUrl, uploadUrl, maxBytes } = JSON.parse(required(root, '#upload-endpoints-json', 'script').text);
    const strings = pageStrings.section('composer');
    const refusals = strings.section('refusals');
    const sendBtn = required(root, '#share-action-btn', 'button');
    const sendLabel = required(sendBtn, '#share-action-label', 'span');
    // Always present: only its text changes, so assistive tech announces
    // every refusal rather than a one-time reveal. The composer's own
    // refusals live in its regions.
    const error = required(root, '#share-error', 'p');
    const progress = createProgressBar(required(root, '#share-progress', 'div'));
    const settings = initSendSettings(root, strings);

    // What would not fit under the server's cap is refused before anything
    // is sealed or sent. The memo and the email take room in the request too,
    // so each press of the button reads the settings once, and the room is
    // worked out from the very options that are then sent: a memo typed
    // while the file is read changes neither.
    let sendOptions = settings.read(deps.now()).options;
    const composer = initComposer(root, {
        strings,
        allowedExtensions,
        maxFileSizeGivenName: (name) => maxDropFileBytes(maxBytes, name, sendOptions),
        maxNoteBytes: () => maxDropNoteBytes(maxBytes, sendOptions),
        onModeChange: (mode) => {
            // The button holds an icon too, so only its label is rewritten.
            const label = strings.text(mode === 'file' ? 'sendFile' : 'sendNote');
            sendLabel.textContent = label;
            sendBtn.setAttribute('aria-label', label);
        },
    });

    // Copy has nothing to copy until there is a password; the template
    // renders it disabled.
    const copyPasswordBtn = required(root, '#copy-password-btn', 'button');
    const passwordGate = initPasswordGate(root, {
        strings: pageStrings.section('password-gate'),
        lang: root.documentElement.lang,
        onChange: (password) => { copyPasswordBtn.disabled = !password; },
    });
    const copyFeedback = {
        status: required(root, '#password-copy-status', 'p'),
        label: required(copyPasswordBtn, '#copy-password-label', 'span'),
        strings: pageStrings.section('clipboard-feedback'),
        subject: 'password',
    };
    copyPasswordBtn.addEventListener('click', () =>
        copyWithFeedback(copyPasswordBtn, passwordGate.input.value, copyFeedback));

    let uploadInProgress = false;

    /**
     * Seal the payload and upload it, with the progress bar standing in for
     * the send button while the upload runs. On success the page leaves for
     * the success page; otherwise it says why under the button, in the words
     * for the refusal's reason, and the button comes back.
     * @param {Payload} payload
     * @param {string} password - carried to the success page in the URL fragment
     * @param {ShareOptions} options - what the room was worked out for
     */
    async function send(payload, password, options) {
        uploadInProgress = true;
        /** @type {CreateResult} */
        let result;
        try {
            result = await createShare(payload, password, options, {
                fetch: deps.fetch,
                XMLHttpRequest: deps.XMLHttpRequest,
                crypto: deps.crypto,
                urls: { begin: uploadBeginUrl, upload: uploadUrl },
                csrfToken,
                onProgress: (percent) => {
                    sendBtn.disabled = true;
                    sendBtn.hidden = true;
                    progress.show(percent);
                },
            });
        } catch {
            // Sealing itself failed.
            result = { kind: 'refused', reason: 'send_failed' };
        }

        if (result.kind === 'created') {
            // Hand the password to the success page via the URL fragment —
            // the same in-memory-only channel as one-click links. It is read
            // once there and scrubbed; nothing is persisted.
            deps.navigate(buildOneClickLink(`/success/${result.fileId}`, password));
            return;
        }
        error.textContent = result.kind === 'refused'
            ? refusals.text(refusalReason(result.reason, payload)) : strings.text('unreachable');
        uploadInProgress = false;
        sendBtn.disabled = false;
        sendBtn.hidden = false;
        progress.hide();
    }

    // The button asks the composer for what to encrypt; a refusal it shows
    // itself, a missing or weak password the gate reports.
    sendBtn.addEventListener('click', async () => {
        if (uploadInProgress) return;
        // A new attempt: the last one's failure no longer applies.
        error.textContent = '';
        const { ok: expiryOk, memoTooLong, options } = settings.read(deps.now());
        // Taken even when the expiry is refused below: the composer works out
        // the room from the memo and email as they now stand, and a refused
        // press sends nothing, so its empty expiry never goes out.
        sendOptions = options;
        const payload = composer.getPayload();
        if (!payload) return;
        const password = passwordGate.input.value;
        if (!passwordGate.accept(password)) return;
        // A half-filled expiry, or one that has come, would go out as none
        // or be born dead (#573): said before anything is sealed, after the
        // composer and the password, as the New dropzone form does.
        if (!expiryOk) {
            error.textContent = refusals.text('invalid_expiry');
            return;
        }
        // Refused like the expiry: said before anything is sealed (#571).
        if (memoTooLong) {
            error.textContent = refusals.text('invalid_memo');
            return;
        }

        if (payload.kind === 'file') {
            const file = payload.file;
            await send({ kind: 'file', name: file.name, bytes: new Uint8Array(await file.arrayBuffer()) }, password, options);
        } else {
            await send({ kind: 'text', bytes: new TextEncoder().encode(payload.text) }, password, options);
        }
    });
}

/**
 * The reason a refused drop is worded by. The server has one code for a
 * request over its cap, a note's too, so a note over it gets the note's.
 * @param {RefusalReason} reason
 * @param {Payload} payload
 * @returns {RefusalReason | 'note_too_large'}
 */
function refusalReason(reason, payload) {
    return reason === 'file_too_large' && payload.kind === 'text' ? 'note_too_large' : reason;
}
