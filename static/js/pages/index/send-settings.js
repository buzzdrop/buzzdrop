// The send settings under the composer: expiry, memo and open notifications.

import { expiryOf, timeZoneName } from '../../lib/format.js';
import { required } from '../../lib/required.js';

/**
 * The settings as they stand. `ok` is false when the expiry can't go out
 * (`lib/format.js` expiryOf, #573); `options` then still carries the memo
 * and the email, with no expiry, so the drop's room can be worked out.
 * @typedef {{ ok: boolean, memoTooLong: boolean, options: import('../../features/share-protocol/index.js').ShareOptions }} SettingsRead
 */

/**
 * @param {Document} root
 * @param {import('../../lib/strings.js').Strings} strings - the page strings'
 *   'composer' section (templates/_composer_strings.html)
 * @returns {{ read: (now: number) => SettingsRead }} `read` gives the
 *   settings as they currently stand; `now` is epoch milliseconds
 */
export function initSendSettings(root, strings) {
    const expiry = required(root, '#shared-expiry', 'input');
    const memo = required(root, '#shared-private-note', 'textarea');
    const memoMax = Number(memo.dataset.memoMax);
    const notify = required(root, '#notify-on-open', 'input');

    // The expiry field takes a wall-clock time in the viewer's zone, so the
    // hint names that zone the way their language does (#266).
    const expiryZone = required(root, '#expiry-zone', 'p');
    const zone = timeZoneName(root.documentElement.lang, new Intl.DateTimeFormat().resolvedOptions().timeZone);
    expiryZone.textContent = strings.text('expiryZone', { zone });
    expiryZone.hidden = false;

    // The account email (rendered only when there is one) shows while the
    // box is ticked.
    const emailField = root.getElementById('notification-email-field');
    if (emailField) notify.addEventListener('change', () => { emailField.hidden = !notify.checked; });

    return {
        read: (now) => {
            const chosen = expiryOf(expiry, now);
            return {
                ok: chosen.ok,
                // Counted in code points, as the server counts (#571).
                memoTooLong: [...memo.value.trim()].length > memoMax,
                options: {
                    expiry: (chosen.ok && chosen.expiry) || '',
                    privateNote: memo.value.trim(),
                    notifyOnOpen: notify.checked,
                    notificationEmail: /** @type {HTMLInputElement | null} */ (
                        root.getElementById('notification-email'))?.value.trim() ?? '',
                },
            };
        },
    };
}
