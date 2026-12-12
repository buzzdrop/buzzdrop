// What a management table shows: which rows match, in what order, on which
// page, and how that is kept in the address. Pure; list-table.js wires it.

import { parseTimestamp } from '../../lib/format.js';

/**
 * A row as the search and the status filter read it.
 * @typedef {{ dataset: { searchText?: string, status?: string } }} FilterableRow
 */

/**
 * What the toolbar asks for; an empty status means every status.
 * @typedef {{ search: string, status: string }} TableFilter
 */

/**
 * @template {FilterableRow} Row
 * @param {Row[]} rows
 * @param {TableFilter} filter
 * @param {number} pageSize
 * @param {number} requestedPage
 * @returns {{filteredRows: Row[], visibleRows: Row[], currentPage: number, totalPages: number, startIndex: number}}
 */
export function getTablePage(rows, { search, status }, pageSize, requestedPage) {
    const safePageSize = Math.max(pageSize, 1);
    const normalizedSearch = search.trim().toLowerCase();
    const filteredRows = rows.filter((row) => (row.dataset.searchText ?? '').includes(normalizedSearch)
        && (!status || row.dataset.status === status));
    const totalPages = Math.max(Math.ceil(filteredRows.length / safePageSize), 1);
    const currentPage = Math.min(Math.max(requestedPage, 1), totalPages);
    const startIndex = (currentPage - 1) * safePageSize;

    return {
        filteredRows,
        visibleRows: filteredRows.slice(startIndex, startIndex + safePageSize),
        currentPage,
        totalPages,
        startIndex,
    };
}

/**
 * The order a table is in.
 * @typedef {{ field: string, direction: 'asc' | 'desc' }} Sort
 */

/**
 * Read a Sort menu's value.
 * @param {string} value - '<field>:<asc|desc>'
 * @returns {Sort}
 */
export function parseSort(value) {
    const [field, direction] = value.split(':');
    return { field, direction: direction === 'desc' ? 'desc' : 'asc' };
}

/**
 * The sort fields that are text, and the data attribute each is read from;
 * any other field is a time.
 * @type {Record<string, string>}
 */
const TEXT_FIELDS = { name: 'name', status: 'statusLabel', from: 'from' };

/**
 * A row as the sort reads it: `data-name`, `data-status-label` (the status in
 * the page's language) and `data-from` (an IP address), and for each time
 * column `data-<field>-at`, an ISO timestamp with its offset. Empty when there
 * is none.
 * @typedef {{ dataset: Record<string, string | undefined> }} SortableRow
 */

/**
 * The comparator for a sort such as 'uploaded:desc' or 'name:asc'. Times are
 * compared as instants, since CET and CEST strings don't sort lexically;
 * rows without the value go last in either direction, and rows it can't tell
 * apart keep their order.
 * @param {string} sort - '<field>:<asc|desc>'
 * @param {string} [lang] - the language text is ordered in
 * @returns {(a: SortableRow, b: SortableRow) => number}
 */
export function compareRows(sort, lang) {
    const { field, direction } = parseSort(sort);
    const sign = direction === 'desc' ? -1 : 1;
    const textKey = TEXT_FIELDS[field];
    if (textKey) {
        const texts = new Intl.Collator(lang, { numeric: true, sensitivity: 'base' });
        return (a, b) => {
            const at = a.dataset[textKey] ?? '';
            const bt = b.dataset[textKey] ?? '';
            if (!at || !bt) return at ? -1 : bt ? 1 : 0;
            return texts.compare(at, bt) * sign;
        };
    }
    /** @param {SortableRow} row */
    const instant = (row) => parseTimestamp(row.dataset[`${field}At`] || '');
    return (a, b) => {
        const at = instant(a);
        const bt = instant(b);
        if (Number.isNaN(at) || Number.isNaN(bt)) {
            return !Number.isNaN(at) ? -1 : !Number.isNaN(bt) ? 1 : 0;
        }
        if (at === bt) return 0;
        return (at < bt ? -1 : 1) * sign;
    };
}

/**
 * The address with the table's page, search, status and sort in it, the rest
 * kept. An empty sort is the table's own default.
 * @param {string} currentUrl
 * @param {string} param - the table's parameter prefix, e.g. 'shared'
 * @param {TableFilter & { page: number, sort: string }} view
 * @returns {URL}
 */
export function buildTableUrl(currentUrl, param, { page, search, status, sort }) {
    const url = new URL(currentUrl);
    const values = { page: page > 1 ? String(page) : '', search: search.trim(), status, sort };
    for (const [key, value] of Object.entries(values)) {
        if (value) url.searchParams.set(`${param}_${key}`, value);
        else url.searchParams.delete(`${param}_${key}`);
    }
    return url;
}
