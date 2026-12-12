// The drop list on the index page: its rows' relative times and titles in the
// viewer's zone, and a status refresh for the rows on screen. Search, filter,
// sort and paging are the list table's (features/list-table), which the page
// passes in.

import { required } from '../../lib/required.js';
import { clockTime, fullTime, relativeTime } from '../../lib/format.js';
import { rowSearchText } from './shared-files.js';

/**
 * What the shared-files status endpoint answers.
 * @typedef {{files: Array<import('./shared-files.js').FileStatus & {id: string}>}} FileStatusesResponse
 */

/**
 * A shared-files row; the template sets all of these data attributes.
 * @typedef {HTMLElement & {dataset: DOMStringMap & {fileId: string, name: string, status: string, statusLabel: string, from: string, searchBase: string, searchText: string, uploadedAt: string, expiryAt: string, downloadedAt: string}}} SharedFileRow
 */

/**
 * The table the rows are shown in.
 * @typedef {{ setRows: (rows: HTMLElement[]) => void, refresh: () => void }} Table
 */

/**
 * @typedef {object} SharedFilesDeps
 * @property {typeof fetch} fetch - for the status refresh
 * @property {() => number} now - epoch milliseconds, for the relative times
 * @property {import('../../lib/strings.js').Strings} strings - the page
 *   strings' 'shared-files' section (templates/_shared_files_strings.html)
 * @property {(onPage: (rows: HTMLElement[]) => void) => Table} createTable -
 *   the controls around the rows, telling `onPage` which are on screen after
 *   a page turn
 */

/**
 * Wire up the list, if the page has one with rows in it.
 * @param {Document} root
 * @param {SharedFilesDeps} deps
 */
export function initSharedFilesList(root, deps) {
    const list = root.getElementById('shared-files-list');
    const rows = Array.from(/** @type {NodeListOf<SharedFileRow>} */ (
        root.querySelectorAll('#shared-files-list .shared-file-row')));
    if (!list || rows.length === 0) return;

    // In the page's language and the viewer's zone: the server writes UTC.
    /** @type {import('../../lib/format.js').TimeFormat} */
    const format = { locale: root.documentElement.lang || 'en' };
    const { strings } = deps;
    const statuses = strings.section('statuses');

    /**
     * Swap each full timestamp for one relative to now, and put the full one,
     * in the viewer's zone, in the element's title.
     * @param {ParentNode} container
     */
    const showRelativeTimes = (container) => {
        const now = deps.now();
        /** @type {NodeListOf<HTMLTimeElement>} */ (container.querySelectorAll('time[datetime]')).forEach((time) => {
            const then = Date.parse(time.dateTime);
            const relative = relativeTime(then, now, format);
            if (relative) time.textContent = relative;
            time.title = fullTime(then, format) ?? time.title;
        });
    };
    showRelativeTimes(list);

    // A drop without a memo is titled by its kind and time — "File · HH:MM"
    // or "Note · HH:MM": put that in the viewer's zone too, wherever the
    // title appears, the search included. Times are not searched (#266):
    // the table sorts by them.
    rows.forEach((row) => {
        const heading = /** @type {HTMLElement | null} */ (row.querySelector('[data-timed-title]'));
        const clock = heading && clockTime(Date.parse(heading.dataset.timedTitle || ''), format);
        if (heading && clock) {
            const key = heading.dataset.titleKind === 'note' ? 'noteTitle' : 'fileTitle';
            const name = strings.text(key, { time: clock });
            heading.textContent = name;
            heading.title = name;
            row.dataset.name = name;
            required(row, '.copy-url', 'button').setAttribute('aria-label', strings.text('copyLinkFor', { name }));
            const extra = ` ${name}`.toLowerCase();
            row.dataset.searchBase += extra;
            row.dataset.searchText += extra;
        }
    });

    /** @param {HTMLElement[]} pageRows */
    const refreshStatuses = async (pageRows) => {
        const statusUrl = list.dataset.statusUrl;
        if (!statusUrl || pageRows.length === 0) {
            return;
        }

        const params = new URLSearchParams();
        pageRows.forEach((row) => params.append('id', /** @type {SharedFileRow} */ (row).dataset.fileId));

        try {
            const response = await deps.fetch(`${statusUrl}?${params}`, {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
            });
            if (!response.ok) {
                return;
            }
            /** @type {FileStatusesResponse} */
            const { files } = await response.json();
            let updated = false;
            files.forEach((file) => {
                const row = rows.find((item) => item.dataset.fileId === file.id);
                if (!row) {
                    return;
                }
                const downloadedAt = required(row, '[data-file-downloaded-at]', 'td');
                const downloadedBy = required(row, '[data-file-downloaded-by]', 'td');
                const statusBadge = required(row, '[data-file-status]', 'span');
                const copyButton = required(row, '.copy-url', 'button');
                if (file.downloaded_at) {
                    const time = root.createElement('time');
                    time.dateTime = file.downloaded_at_iso || '';
                    time.title = file.downloaded_at;
                    time.textContent = file.downloaded_at;
                    // showRelativeTimes puts the title in the viewer's zone.
                    downloadedAt.replaceChildren(time);
                    showRelativeTimes(downloadedAt);
                } else {
                    downloadedAt.textContent = strings.text('notYet');
                }
                downloadedAt.toggleAttribute('data-empty', !file.downloaded_at);
                downloadedBy.textContent = file.downloaded_by_ip || '—';
                downloadedBy.title = file.downloaded_by_ip || '';
                downloadedBy.toggleAttribute('data-empty', !file.downloaded_by_ip);
                row.dataset.downloadedAt = file.downloaded_at_iso || '';
                row.dataset.status = file.status_key;
                const label = statuses.text(file.status_key);
                statusBadge.textContent = label;
                row.dataset.statusLabel = label;
                row.dataset.from = file.downloaded_by_ip || '';
                statusBadge.dataset.status = file.status_key;
                copyButton.hidden = file.status_key !== 'active';
                row.dataset.searchText = rowSearchText(row.dataset.searchBase, file, label);
                updated = true;
            });
            if (updated) table.refresh();
        } catch {
            return;
        }
    };

    const table = deps.createTable(refreshStatuses);
    table.setRows(rows);
}
