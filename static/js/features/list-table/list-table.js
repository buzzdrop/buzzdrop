// The controls around a management table (templates/_list_table.html): the
// search, the status filter, the sort (the column headers, and the Sort menu
// where the narrow layout has no headers) and the paging. The caller owns the
// rows; each carries what is searched, filtered and sorted in its data
// attributes (rows.js).

import { required, requiredClosest, requiredData, requiredWindow } from '../../lib/required.js';
import { formatNumber } from '../../lib/format.js';
import { buildTableUrl, compareRows, getTablePage } from './rows.js';

/**
 * @typedef {object} ListTable
 * @property {(rows: HTMLElement[]) => void} setRows - the rows the table holds now
 * @property {() => void} refresh - show them again after their data changed
 */

/**
 * @typedef {object} ListTableOptions
 * @property {string} idPrefix - what the template's ids start with
 * @property {string} param - what its address parameters start with
 * @property {import('../../lib/strings.js').Strings} strings - the words for
 *   'noMatches', 'page' and the plural 'summary'
 * @property {(rows: HTMLElement[]) => void} [onPage] - told the rows on
 *   screen after the user turned the page, Back and Forward included
 */

/**
 * @param {Document} root
 * @param {ListTableOptions} options
 * @returns {ListTable}
 */
export function initListTable(root, { idPrefix, param, strings, onPage }) {
    const window = requiredWindow(root);
    const lang = root.documentElement.lang || 'en';
    /** @param {number} value */
    const number = (value) => formatNumber(value, lang);

    const body = required(root, `#${idPrefix}-list`, 'tbody');
    const searchInput = required(root, `#${idPrefix}-search`, 'input');
    const statusInput = required(root, `#${idPrefix}-status`, 'select');
    const sortInput = required(root, `#${idPrefix}-sort`, 'select');
    const summary = required(root, `#${idPrefix}-summary`, 'p');
    const emptyState = required(root, `#${idPrefix}-empty-state`, 'p');
    const pagination = required(root, `#${idPrefix}-pagination`, 'div');
    const pageLabel = required(root, `#${idPrefix}-page`, 'span');
    const prevButton = required(root, `#${idPrefix}-prev`, 'button');
    const nextButton = required(root, `#${idPrefix}-next`, 'button');
    /** @type {HTMLButtonElement[]} */
    const sortButtons = Array.from(root.querySelectorAll(`button[data-sort-for="${idPrefix}"]`));

    const pageSize = Math.max(parseInt(requiredData(body, 'pageSize'), 10) || 1, 1);
    let currentPage = 1;
    /** Take the search, the filter and the page from the address. */
    const readAddress = () => {
        const params = new URLSearchParams(window.location.search);
        searchInput.value = params.get(`${param}_search`) || '';
        const status = params.get(`${param}_status`) || '';
        // An address may name a status that isn't one: then it filters nothing.
        statusInput.value = Array.from(statusInput.options).some((option) => option.value === status) ? status : '';
        currentPage = Math.max(parseInt(params.get(`${param}_page`) || '', 10) || 1, 1);
    };
    readAddress();

    /** @type {HTMLElement[]} */
    let rows = [];

    const filter = () => ({ search: searchInput.value, status: statusInput.value });

    const render = () => {
        const sorted = [...rows].sort(compareRows(sortInput.value, lang));
        const page = getTablePage(sorted, filter(), pageSize, currentPage);
        const total = page.filteredRows.length;
        currentPage = page.currentPage;
        body.replaceChildren(...page.visibleRows);

        emptyState.hidden = total > 0;
        summary.textContent = total === 0 ? strings.text('noMatches') : strings.plural('summary', total, {
            first: number(page.startIndex + 1),
            last: number(page.startIndex + page.visibleRows.length),
            count: number(total),
        });
        pageLabel.textContent = strings.text('page', { page: number(currentPage), total: number(page.totalPages) });
        pagination.hidden = page.totalPages <= 1;
        prevButton.disabled = currentPage <= 1;
        nextButton.disabled = currentPage >= page.totalPages;

        const [field, direction] = sortInput.value.split(':');
        for (const button of sortButtons) {
            const header = requiredClosest(button, 'th', 'th');
            if (button.dataset.sortField !== field) header.removeAttribute('aria-sort');
            else header.setAttribute('aria-sort', direction === 'desc' ? 'descending' : 'ascending');
        }
        return page;
    };

    // The page and the filter live in the address, so a reload or a bookmark
    // lands on the same view; replaced, so paging adds no history entries.
    const remember = () => window.history.replaceState(window.history.state, '',
        buildTableUrl(window.location.href, param, { page: currentPage, ...filter() }));

    const fromTheStart = () => {
        currentPage = 1;
        render();
        remember();
    };
    searchInput.addEventListener('input', fromTheStart);
    statusInput.addEventListener('change', fromTheStart);
    sortInput.addEventListener('change', fromTheStart);

    for (const button of sortButtons) {
        const field = requiredData(button, 'sortField');
        button.addEventListener('click', () => {
            const [current, direction] = sortInput.value.split(':');
            const next = current === field
                ? (direction === 'desc' ? 'asc' : 'desc') : requiredData(button, 'sortFirst');
            sortInput.value = `${field}:${next}`;
            fromTheStart();
        });
    }

    /** @param {number} step */
    const turn = (step) => {
        currentPage += step;
        const page = render();
        remember();
        onPage?.(page.visibleRows);
    };
    prevButton.addEventListener('click', () => turn(-1));
    nextButton.addEventListener('click', () => turn(1));

    // Back and Forward bring back an address with its own search, filter and page.
    window.addEventListener('popstate', () => {
        const before = currentPage;
        readAddress();
        const page = render();
        if (currentPage !== before) onPage?.(page.visibleRows);
    });

    return {
        setRows(next) {
            rows = next;
            render();
        },
        refresh() {
            render();
            remember();
        },
    };
}
