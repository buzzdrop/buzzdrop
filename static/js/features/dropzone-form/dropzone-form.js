// The New dropzone form on the index page: its password (which passes the
// same gate as a drop's), expiry, memo and notification, and the request link
// it shows once. The link carries the dropzone's secret, so the server can't
// show it again.

import { expiryOf } from '../../lib/format.js';
import { bytesToHex } from '../../lib/hex.js';
import { required } from '../../lib/required.js';

/** @typedef {import('../../lib/hex.js').Bytes} Bytes */

/**
 * A dropzone just made, as the index route would list it.
 * @typedef {object} CreatedDropzone
 * @property {string} id
 * @property {'active'} status
 * @property {string | null} memo
 * @property {string} created_at
 * @property {string | null} expiry_at
 */

/**
 * @typedef {object} DropzoneFormDeps
 * @property {import('../../lib/strings.js').Strings} strings - the page
 *   strings' 'dropzones' section (templates/_dropzones_strings.html)
 * @property {{ input: HTMLInputElement, accept: (password: string) => boolean }} passwordGate
 * @property {(password: string, options: { expiry: string | null, memo: string | null, notifyOnSubmission: boolean }) => Promise<{ dropzoneId: string, s: Bytes }>} create -
 *   rejects with the refusal's `code`
 * @property {string} respondBase - the request link up to the dropzone's id
 * @property {() => number} now - epoch milliseconds
 * @property {(zone: CreatedDropzone) => void} onCreated
 * @property {(button: HTMLButtonElement, link: HTMLInputElement, status: HTMLElement) => void} copyLink -
 *   copies the request link, announcing how it went in the status line
 */

/**
 * @param {Document} root
 * @param {DropzoneFormDeps} deps
 */
export function initDropzoneForm(root, { strings, passwordGate, create, respondBase, now, onCreated, copyLink }) {
    const refusals = strings.section('refusals');
    const createBtn = required(root, '#dz-create-btn', 'button');
    const expiryInput = required(root, '#dz-expiry', 'input');
    const memoInput = required(root, '#dz-memo', 'input');
    const memoMax = Number(memoInput.dataset.memoMax);
    const notifyInput = required(root, '#dz-notify', 'input');
    const errorEl = required(root, '#dz-error', 'p');
    const linkOut = required(root, '#dz-link-out', 'div');
    const linkInput = required(root, '#dz-link', 'input');
    const linkStatus = required(root, '#dz-link-status', 'p');
    const copyBtn = required(root, '#dz-copy-btn', 'button');
    const copyStatus = required(root, '#dz-copy-status', 'p');

    copyBtn.addEventListener('click', () => copyLink(copyBtn, linkInput, copyStatus));

    createBtn.addEventListener('click', async () => {
        errorEl.textContent = '';
        const password = passwordGate.input.value;
        if (!passwordGate.accept(password)) return;
        // A half-filled expiry, or one that has come, would go out as none
        // or be born dead (#573).
        const chosen = expiryOf(expiryInput, now());
        if (!chosen.ok) {
            errorEl.textContent = refusals.text('invalid_expiry');
            return;
        }
        const { expiry } = chosen;
        const memo = memoInput.value.trim() || null;
        // maxlength counts UTF-16 units, half a memo of emoji; the server
        // counts code points, so the check is done here (#571).
        if (memo !== null && [...memo].length > memoMax) {
            errorEl.textContent = refusals.text('invalid_memo');
            return;
        }
        createBtn.disabled = true;
        try {
            const { dropzoneId, s } = await create(password, { expiry, memo, notifyOnSubmission: notifyInput.checked });
            linkInput.value = respondBase + dropzoneId + '#s=' + bytesToHex(s);
            linkStatus.textContent = strings.text('created');
            // What it says is about the last link.
            copyStatus.textContent = '';
            linkOut.hidden = false;
            onCreated({
                id: dropzoneId, status: 'active', memo,
                created_at: new Date(now()).toISOString(), expiry_at: expiry,
            });
        } catch (err) {
            errorEl.textContent = refusals.textOr(/** @type {any} */ (err)?.code, 'create_failed');
        } finally {
            createBtn.disabled = false;
        }
    });
}
