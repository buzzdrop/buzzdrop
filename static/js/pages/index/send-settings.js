// The send settings under the composer: expiry, memo and open notifications.

import { localInstant, timeZoneName } from '../../lib/format.js';
import { required } from '../../lib/required.js';

/**
 * @param {Document} root
 * @param {import('../../lib/strings.js').Strings} strings - the page strings'
 *   'composer' section (templates/_composer_strings.html)
 * @returns {{ read: () => import('../../features/share-protocol/index.js').ShareOptions }}
 *   `read` gives the options as the settings currently hold them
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
        read: () => ({
            expiry: localInstant(expiry.value) ?? '',
            privateNote: memo.value.trim(),
            notifyOnOpen: notify.checked,
            notificationEmail: /** @type {HTMLInputElement | null} */ (
                root.getElementById('notification-email'))?.value.trim() ?? '',
        }),
    };
}
