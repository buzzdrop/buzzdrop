// The send settings under the composer: expiry, memo and open notifications.

import { exceedsMaxCharacters } from '../../lib/count-characters.js';
import { expiryOf, timeZoneName } from '../../lib/format.js';
import { required } from '../../lib/required.js';

/**
 * The settings as they stand. `refusal` says why they can't go out, null when
 * they can: an expiry that names no moment to come (`lib/format.js` expiryOf,
 * #573), or a memo over the server's limit (#571). `options` still carries the
 * memo and the email then, with no expiry when that is what was refused, so
 * the drop's room can be worked out.
 * @typedef {{ refusal: 'invalid_expiry' | 'invalid_memo' | null, options: import('../../features/share-protocol/index.js').ShareOptions }} SettingsRead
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
            const privateNote = memo.value.trim();
            /** @type {SettingsRead['refusal']} */
            let refusal = null;
            if (!chosen.ok) refusal = 'invalid_expiry';
            else if (exceedsMaxCharacters(memo, privateNote)) refusal = 'invalid_memo';
            return {
                refusal,
                options: {
                    expiry: (chosen.ok && chosen.expiry) || '',
                    privateNote,
                    notifyOnOpen: notify.checked,
                    notificationEmail: /** @type {HTMLInputElement | null} */ (
                        root.getElementById('notification-email'))?.value.trim() ?? '',
                },
            };
        },
    };
}
