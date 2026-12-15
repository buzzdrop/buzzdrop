// A password field's Show/Hide button: the one toggle every password field
// uses. The caller looks the elements up and passes them in.

/**
 * @typedef {object} PasswordToggleOptions
 * @property {HTMLInputElement} input - the password field
 * @property {HTMLButtonElement} button
 * @property {HTMLElement} label - the button's visible label
 * @property {import('./strings.js').Strings} strings - a section of the page
 *   strings with 'show' and 'hide'
 * @property {number} [hideAfterMs] - mask the password again this long after
 *   the button reveals it; left out, it stays until Hide
 */

/**
 * Wire up the button.
 * @param {PasswordToggleOptions} options
 * @returns {{ setVisible: (visible: boolean) => void }} for a reveal that
 *   isn't the button's, such as a generated password; it stays until Hide,
 *   whatever hideAfterMs says
 */
export function initPasswordToggle({ input, button, label, strings, hideAfterMs }) {
    /**
     * A reveal's auto-hide; every later change of visibility cancels it, so it
     * can't cut a later reveal short.
     * @type {ReturnType<typeof setTimeout> | undefined}
     */
    let hideTimer;

    /**
     * Mask or reveal the password. The toggle keeps one name, "Show
     * password", and says whether it is on with aria-pressed (#326); only
     * its visible label flips between Show and Hide.
     * @param {boolean} visible
     */
    function setVisible(visible) {
        clearTimeout(hideTimer);
        input.type = visible ? 'text' : 'password';
        label.textContent = strings.text(visible ? 'hide' : 'show');
        button.setAttribute('aria-pressed', String(visible));
    }

    button.addEventListener('click', () => {
        const visible = input.type === 'password';
        setVisible(visible);
        if (visible && hideAfterMs !== undefined) hideTimer = setTimeout(() => setVisible(false), hideAfterMs);
    });

    return { setVisible };
}
