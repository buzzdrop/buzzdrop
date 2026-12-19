// A password field with its strength meter, Show/Hide, Generate, and the gate
// every upload and new dropzone passes through. The server never sees the
// password (encryption is client-side), so each client must refuse a weak
// key itself: this gate in the browser, password_refusal in the `buzz` CLI
// (#546).

import { formatNumber } from '../../lib/format.js';
import { assessPassword, generatePassphrase } from '../../lib/passphrase.js';
import { initPasswordToggle } from '../../lib/password-toggle.js';
import { required } from '../../lib/required.js';

/**
 * @typedef {import('../../lib/strings.js').Strings} Strings
 */

/**
 * @typedef {object} PasswordGate
 * @property {HTMLInputElement} input - the password field
 * @property {(password: string) => boolean} accept - whether `password` may
 *   be used; a missing or weak one is refused inline in the gate's error
 *   region, with the field focused
 */

// Per level: the bar's and the message's colour, and the key in `levels` of
// the word the meter reports to assistive tech (the colour carries it on
// screen).
const WEAK = { fill: 'pw-fill-weak', text: 'pw-text-weak', levelKey: 'weak' };
// Per strength, its level: a common password is drawn weak, and its
// message says why.
/** @type {Record<Exclude<import('../../lib/passphrase.js').Strength, 'empty'>, typeof WEAK>} */
const LEVEL = {
    common: WEAK,
    weak: WEAK,
    fair: { fill: 'pw-fill-fair', text: 'pw-text-fair', levelKey: 'fair' },
    strong: { fill: 'pw-fill-strong', text: 'pw-text-strong', levelKey: 'strong' },
};

/**
 * @typedef {object} PasswordGateOptions
 * @property {Strings} strings - the gate's section of the page strings
 *   (templates/_password_gate_strings.html)
 * @property {string} lang - the page's language, for the numbers in its words
 * @property {(password: string) => void} [onChange] - after every change to
 *   the password, typed or generated, for the page's own controls that act
 *   on it (the index page's Copy)
 * @property {string} [idPrefix] - what the ids of a second gate on the page
 *   start with, its field being `<prefix>password`; left out, the gate is the
 *   composer's, whose field is 'shared-password' (templates/_password_gate.html)
 */

/** The bits that fill the strength meter: well past "strong", so that "fair"
 * doesn't read as nearly done. */
export const METER_FULL_BITS = 90;

/**
 * Wire up the password field.
 * @param {Document} root
 * @param {PasswordGateOptions} options
 * @returns {PasswordGate}
 */
export function initPasswordGate(root, { strings, lang, onChange, idPrefix = '' }) {
    const input = required(root, idPrefix ? `#${idPrefix}password` : '#shared-password', 'input');
    const levels = strings.section('levels');
    const messages = strings.section('messages');
    const generateBtn = required(root, `#${idPrefix}generate-password-btn`, 'button');
    const toggleBtn = required(root, `#${idPrefix}toggle-password-btn`, 'button');
    const strengthRegion = required(root, `#${idPrefix}password-strength`, 'div');
    const strengthMeter = required(root, `#${idPrefix}password-strength-meter`, 'div');
    const strengthBar = required(root, `#${idPrefix}password-strength-bar`, 'div');
    const strengthText = required(root, `#${idPrefix}password-strength-text`, 'p');
    // Always present: only its text changes, so assistive tech announces
    // every refusal rather than a one-time reveal.
    const refusal = required(root, `#${idPrefix}password-error`, 'p');

    /**
     * What the meter says about an assessment, in the page's language.
     * @param {import('../../lib/passphrase.js').Assessment} result
     */
    const message = (result) => messages.text(result.strength, { bits: formatNumber(Math.round(result.bits), lang) });

    function updateStrength() {
        const result = assessPassword(input.value);
        if (result.strength === 'empty') {
            strengthRegion.hidden = true;
            return;
        }
        strengthRegion.hidden = false;
        const level = LEVEL[result.strength];
        strengthBar.className = `pw-fill ${level.fill}`;
        // The meter holds the fill once, for the bar's width and for
        // assistive tech alike.
        const fill = Math.min(100, Math.round((result.bits / METER_FULL_BITS) * 100));
        strengthMeter.style.setProperty('--strength-fill', `${fill}%`);
        strengthMeter.setAttribute('aria-valuenow', String(fill));
        strengthMeter.setAttribute('aria-valuetext', levels.text(level.levelKey));
        strengthText.className = `field-help ${level.text}`;
        strengthText.textContent = message(result);
    }

    const toggle = initPasswordToggle({
        input, button: toggleBtn, label: required(toggleBtn, `#${idPrefix}toggle-password-label`, 'span'), strings,
    });

    /** Show/Hide, and whatever the page wires to onChange, have nothing to act on until there is a password. */
    function changed() {
        toggleBtn.disabled = !input.value;
        onChange?.(input.value);
    }

    input.addEventListener('input', () => {
        updateStrength();
        changed();
        // Re-typing clears a stale refusal so the user sees progress.
        refusal.textContent = '';
    });

    generateBtn.addEventListener('click', () => {
        input.value = generatePassphrase();
        // Show the phrase so the sender can read it back on another channel;
        // the success page reveals it again via the URL fragment.
        toggle.setVisible(true);
        refusal.textContent = '';
        updateStrength();
        changed();
        input.focus();
    });

    return {
        input,
        accept(password) {
            if (!password) {
                refusal.textContent = strings.text('missing');
                input.focus();
                return false;
            }
            const result = assessPassword(password);
            if (result.blocked) {
                updateStrength();
                refusal.textContent = strings.text('rejected', { reason: message(result) });
                input.focus();
                return false;
            }
            return true;
        },
    };
}
