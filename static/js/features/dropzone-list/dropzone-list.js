// The dropzone list on the index page. The server sends the zones as JSON,
// the page adds one when the form makes it, and Delete takes one out;
// each row is the template's #dropzone-row-template, filled in. Search,
// filter, sort and paging are the list table's (features/list-table), which
// the page passes in.

import { showTime } from '../../lib/format.js';
import { required, requiredData } from '../../lib/required.js';

/**
 * A dropzone as the index route (and GET /api/dropzones) gives it.
 * @typedef {object} Zone
 * @property {string} id
 * @property {string | null} [memo]
 * @property {string} [status] - 'active' or 'expired'
 * @property {string | null} [created_at]
 * @property {string | null} [expiry_at]
 * @property {string | null} [link_consumed_at] - when the submission landed
 * @property {string | null} [collected_at]
 * @property {number} [attempts_remaining]
 * @property {string | null} [submission_type] - 'text' for a note
 * @property {string | null} [submitted_by_ip]
 */

/** @typedef {'awaiting' | 'ready' | 'collected' | 'locked' | 'expired'} ZoneState */

/**
 * @typedef {object} DropzoneListDeps
 * @property {() => number} now - epoch milliseconds, for the relative times
 * @property {import('../../lib/strings.js').Strings} strings - the page
 *   strings' 'dropzones' section (templates/_dropzones_strings.html)
 * @property {{ setRows: (rows: HTMLElement[]) => void }} table
 * @property {(zone: Zone) => void} onCollect
 * @property {(row: HTMLTableRowElement) => Promise<boolean>} confirmDelete - asks before a delete
 * @property {(zone: Zone) => Promise<{ kind: 'deleted' } | { kind: 'refused', code: string | undefined }>} deleteZone -
 *   rejects when the server gives no answer
 * @property {(count: number) => void} onCount - the list's length, each time it is shown
 */

/**
 * What a zone is waiting for, or how it ended.
 * @param {Zone} zone
 * @returns {ZoneState}
 */
export function zoneState(zone) {
    if (zone.status === 'expired') return 'expired';
    if (zone.collected_at) return 'collected';
    if (zone.attempts_remaining === 0) return 'locked';
    if (zone.link_consumed_at) return 'ready';
    return 'awaiting';
}

/**
 * @param {Document} root
 * @param {Zone[]} initialZones - as the server sent them
 * @param {DropzoneListDeps} deps
 * @returns {{ add: (zone: Zone) => void }}
 */
export function initDropzoneList(root, initialZones, { now, strings, table, onCollect, confirmDelete, deleteZone, onCount }) {
    const zones = [...initialZones];
    /** The zones whose delete the server hasn't answered yet. @type {Set<Zone>} */
    const deleting = new Set();
    const locale = root.documentElement.lang || 'en';
    const statuses = strings.section('statuses');
    const refusals = strings.section('refusals');
    const template = required(root, '#dropzone-row-template', 'template');
    const filled = required(root, '#dz-filled', 'div');
    const empty = required(root, '#dz-empty', 'div');
    const linkNote = required(root, '#dz-link-note', 'p');
    const error = required(root, '#dz-list-error', 'p');

    /** @param {Zone} zone */
    function rowFor(zone) {
        const row = /** @type {HTMLTableRowElement} */ (
            required(/** @type {DocumentFragment} */ (template.content.cloneNode(true)), 'tr', 'tr'));
        const state = zoneState(zone);
        const name = zone.memo || zone.id;
        const label = statuses.text(state);

        const title = required(row, '[data-zone-name]', 'span');
        title.id = `dropzone-name-${zone.id}`;
        title.textContent = name;
        title.title = name;
        row.setAttribute('aria-labelledby', title.id);

        const badge = required(row, '[data-zone-status]', 'span');
        badge.textContent = label;
        badge.dataset.status = state;
        const kind = zone.submission_type
            ? strings.text(zone.submission_type === 'text' ? 'noteKind' : 'fileKind') : '';
        required(row, '[data-zone-kind]', 'span').textContent = kind;

        /** @type {NodeListOf<HTMLElement>} */ (row.querySelectorAll('[data-zone-time]')).forEach((cell) => {
            const iso = zone[/** @type {'created_at'} */ (requiredData(cell, 'zoneTime'))];
            const time = root.createElement('time');
            // Without a time, the template's own words stay ("Not yet").
            if (!showTime(time, iso ?? '', now(), { locale })) return;
            cell.replaceChildren(time);
            cell.removeAttribute('data-empty');
        });
        if (zone.submitted_by_ip) {
            const from = required(row, '[data-zone-from]', 'td');
            from.textContent = zone.submitted_by_ip;
            from.title = zone.submitted_by_ip;
            from.removeAttribute('data-empty');
        }

        const collect = required(row, '[data-zone-collect]', 'button');
        collect.hidden = state !== 'ready';
        collect.addEventListener('click', () => onCollect(zone));
        required(row, '[data-zone-delete]', 'button').addEventListener('click', () => remove(zone, row));

        Object.assign(row.dataset, {
            name,
            status: state,
            statusLabel: label,
            from: zone.submitted_by_ip ?? '',
            createdAt: zone.created_at ?? '',
            expiryAt: zone.expiry_at ?? '',
            submittedAt: zone.link_consumed_at ?? '',
            collectedAt: zone.collected_at ?? '',
            searchText: `${name} ${label} ${kind} ${zone.submitted_by_ip ?? ''}`.toLowerCase(),
        });
        return row;
    }

    function show() {
        filled.hidden = zones.length === 0;
        empty.hidden = zones.length > 0;
        // Only a zone still waiting needs its link.
        linkNote.hidden = !zones.some((zone) => zoneState(zone) === 'awaiting');
        table.setRows(zones.map(rowFor));
        onCount(zones.length);
    }

    /**
     * Words for a refused delete's code; one the page can't explain gets the
     * general refusal.
     * @param {string | undefined} code
     */
    function refusalMessage(code) {
        try { return refusals.text(code || 'delete_failed'); } catch { return refusals.text('delete_failed'); }
    }

    /**
     * @param {Zone} zone
     * @param {HTMLTableRowElement} row
     */
    async function remove(zone, row) {
        // A second delete would race the first: its failure could outlive the row.
        if (deleting.has(zone)) return;
        // Cleared before the dialog, not after: another dropzone's delete may
        // fail while it is open, and that message has to stay.
        error.textContent = '';
        if (!await confirmDelete(row)) return;
        deleting.add(zone);
        let result;
        try {
            result = await deleteZone(zone);
        } catch {
            error.textContent = strings.text('unreachable');
            return;
        } finally {
            deleting.delete(zone);
        }
        if (result.kind === 'deleted') {
            zones.splice(zones.indexOf(zone), 1);
            show();
        } else {
            error.textContent = refusalMessage(result.code);
        }
    }

    show();
    return {
        add(zone) {
            zones.push(zone);
            show();
        },
    };
}
