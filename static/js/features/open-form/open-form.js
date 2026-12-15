// The password form that opens a drop on the view page or collects a
// submission on the collect page, and what came out of it: a note
// shown with its Copy button, or a file saved. The page makes the attempt,
// since the two protocols differ, and says how it ended; this feature locks
// and reopens the form around it and puts the ending into words.

import { formatNumber } from '../../lib/format.js';
import { hexToBytes } from '../../lib/hex.js';
import { required } from '../../lib/required.js';

/** @typedef {import('../../lib/hex.js').Bytes} Bytes */

/**
 * What an attempt recovered.
 * @typedef {object} Opened
 * @property {'opened'} kind
 * @property {'file' | 'text'} type
 * @property {Bytes} data
 * @property {string} name - the filename recovered from the ciphertext
 */

/**
 * How an attempt ended. `retry` is a wrong password with attempts left
 * (`remaining` when the server said how many). `gone` means nothing more can
 * be opened here, for the reason the strings' 'gone' names. After any other
 * ending the same try can be made again, and `kind` is its string's key.
 * @typedef {Opened
 *   | { kind: 'retry', remaining: number | null }
 *   | { kind: 'gone', reason: string }
 *   | { kind: 'unreachable' | 'throttled' | 'noSubmission' | 'sessionExpired' }} Outcome
 */

/**
 * @template Sealed
 * @typedef {object} OpenFormOptions
 * @property {HTMLFormElement} form
 * @property {HTMLButtonElement} button - its submit button, which the
 *   template renders disabled
 * @property {import('../../lib/strings.js').Strings} strings - the page's own
 *   section (templates/_view_strings.html, templates/_collect_strings.html)
 * @property {string | null} salt - the envelope's salt, hex
 * @property {(salt: Bytes) => Sealed} unseal - reads the salt; throws when
 *   this app never made it
 * @property {(sealed: Sealed, password: string) => Promise<Outcome>} attempt
 * @property {(button: HTMLButtonElement, text: string, status: HTMLElement) => void} copyNote -
 *   copies an opened note, announcing it in the status line
 */

/**
 * Wire up the form.
 * @template Sealed
 * @param {Document} root
 * @param {OpenFormOptions<Sealed>} options
 * @returns {HTMLInputElement | null} the password field, ready for a
 *   password; null when the salt can't be used, which the status line then says
 */
export function initOpenForm(root, { form, button, strings, salt, unseal, attempt, copyNote }) {
    const passInput = required(root, '#password-input', 'input');
    const status = required(root, '#status', 'p');
    // Counts the attempts before the first one; after that the status line
    // says what is left, so the warning would only contradict it.
    const attemptsWarning = required(root, '#attempts-warning', 'p');
    // For the numbers in its words, like the plural forms readStrings picks.
    const lang = root.documentElement.lang || 'en';

    // Shuts the password step while a try is in flight, or for good when
    // there is nothing to open; the attempts warning doesn't come back either
    // way. The field stops pointing at it too: a description reference reads
    // even hidden text, so it would keep announcing the count it no longer shows.
    function lock() {
        button.disabled = true;
        passInput.disabled = true;
        attemptsWarning.hidden = true;
        passInput.removeAttribute('aria-describedby');
    }

    /** @type {Sealed} */
    let sealed;
    try {
        sealed = unseal(hexToBytes(typeof salt === 'string' ? salt : ''));
    } catch {
        lock();
        status.textContent = strings.text('unsupported');
        return null;
    }

    /** @param {Bytes} data */
    function showNote(data) {
        const text = new TextDecoder().decode(data);
        required(root, '#text-content', 'pre').textContent = text;
        required(root, '#text-display', 'div').style.display = 'block';
        status.textContent = strings.text('textDecrypted');
        form.style.display = 'none';

        const copyBtn = required(root, '#copy-text-btn', 'button');
        copyBtn.addEventListener('click', () => copyNote(copyBtn, text, status));
    }

    /**
     * @param {Bytes} data
     * @param {string} name
     */
    function saveFile(data, name) {
        const blob = new Blob([data], { type: 'application/octet-stream' });
        const a = root.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = name || 'download';
        root.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(a.href);
        status.textContent = strings.text('downloadComplete');
    }

    /**
     * What the status line says when an attempt ends without the plaintext.
     * @param {Exclude<Outcome, Opened>} outcome
     * @returns {string}
     */
    function failureMessage(outcome) {
        switch (outcome.kind) {
        case 'retry': {
            const { remaining } = outcome;
            return remaining === null
                ? strings.text('incorrectPassword')
                : strings.plural('attemptsRemaining', remaining, { count: formatNumber(remaining, lang) });
        }
        case 'gone':
            return strings.section('gone').text(outcome.reason);
        default:
            return strings.text(outcome.kind);
        }
    }

    // Submitting the form (its button or Enter in the field) makes the
    // attempt in place; the form never navigates.
    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        const password = passInput.value;
        if (!password) return;
        lock();

        const outcome = await attempt(sealed, password);
        if (outcome.kind === 'opened') {
            // If showing or saving it throws, an earlier try's message must not stay.
            status.textContent = '';
            if (outcome.type === 'text') showNote(outcome.data);
            else saveFile(outcome.data, outcome.name);
            return;
        }
        status.textContent = failureMessage(outcome);
        if (outcome.kind !== 'gone') {
            button.disabled = false;
            passInput.disabled = false;
            passInput.select();
        }
    });
    // The template renders the button disabled so nothing submits natively
    // before this listener exists; only now does submit stay on the page.
    button.disabled = false;
    return passInput;
}
