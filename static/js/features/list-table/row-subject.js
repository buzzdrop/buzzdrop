// A list row in words, for the dialog that asks before deleting it.

import { required, requiredClosest, requiredData } from '../../lib/required.js';

/**
 * A list row as the delete dialog names it: its title, then its status and
 * when it was sent or created, in full, since titles repeat.
 * @param {HTMLTableRowElement} row
 * @returns {{ name: string, detail: string }}
 */
export function rowSubject(row) {
    const status = required(row, '.status-badge', 'span').textContent;
    const made = /** @type {HTMLTimeElement | null} */ (row.querySelector('.list-made time'));
    const when = made && `${requiredClosest(made, 'td', 'td').dataset.label} ${made.title}`;
    return { name: requiredData(row, 'name'), detail: [status, when].filter(Boolean).join(' · ') };
}
