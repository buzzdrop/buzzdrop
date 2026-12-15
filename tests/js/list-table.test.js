import assert from 'node:assert/strict';
import test from 'node:test';
import { buildTableUrl, compareRows, getTablePage } from '../../static/js/features/list-table/rows.js';

const rows = Array.from({ length: 12 }, (_, index) => ({
    dataset: { searchText: `file-${index}.txt`, status: index % 2 ? 'active' : 'expired' },
}));

test('selects the requested page of filtered rows', () => {
    const page = getTablePage(rows, { search: ' FILE-', status: '' }, 5, 2);

    assert.equal(page.currentPage, 2);
    assert.equal(page.totalPages, 3);
    assert.deepEqual(page.visibleRows, rows.slice(5, 10));
});

test('a page takes exactly its size, and one row more starts another', () => {
    /** @param {number} count @param {number} requested */
    const page = (count, requested) => getTablePage(rows.slice(0, count), { search: '', status: '' }, 5, requested);

    assert.equal(page(5, 1).totalPages, 1);
    assert.equal(page(6, 1).totalPages, 2);
    assert.deepEqual(page(6, 2).visibleRows, [rows[5]]);
});

test('a page outside the table becomes its first or last', () => {
    /** @param {number} requested */
    const shown = (requested) => getTablePage(rows, { search: '', status: '' }, 5, requested).currentPage;

    assert.deepEqual([0, 1, 3, 4].map(shown), [1, 1, 3, 3]);
});

test('a status narrows what the search found', () => {
    const page = getTablePage(rows, { search: 'file-1', status: 'active' }, 5, 1);

    assert.deepEqual(page.filteredRows, [rows[1], rows[11]]);
});

test('preserves other URL parameters while changing the table\'s own', () => {
    const url = buildTableUrl('https://example.test/?tab=files&shared_page=3&zone_search=x', 'shared',
        { page: 2, search: ' report ', status: 'active', sort: 'name:asc' });

    assert.equal(url.search, '?tab=files&shared_page=2&zone_search=x&shared_search=report&shared_status=active&shared_sort=name%3Aasc');
    assert.equal(buildTableUrl(url.href, 'shared', { page: 1, search: '', status: '', sort: '' }).search, '?tab=files&zone_search=x');
});

test('sorts by name as a reader would, digits by their value', () => {
    const list = ['Scan 10', 'scan 2', 'Żaba', 'Zebra'].map((name) => ({ dataset: { name } }));
    /** @param {string} sort */
    const names = (sort) => [...list].sort(compareRows(sort, 'pl')).map((row) => row.dataset.name);

    assert.deepEqual(names('name:asc'), ['scan 2', 'Scan 10', 'Zebra', 'Żaba']);
    assert.deepEqual(names('name:desc'), ['Żaba', 'Zebra', 'Scan 10', 'scan 2']);
});

test('sorts by status label and by address, rows without one last', () => {
    const list = [
        { statusLabel: 'Opened', from: '203.0.113.10' },
        { statusLabel: 'Active', from: '' },
        { statusLabel: 'Locked', from: '203.0.113.9' },
    ].map((dataset) => ({ dataset }));
    /** @param {string} sort */
    const labels = (sort) => [...list].sort(compareRows(sort, 'en')).map((row) => row.dataset.statusLabel);

    assert.deepEqual(labels('status:asc'), ['Active', 'Locked', 'Opened']);
    assert.deepEqual(labels('status:desc'), ['Opened', 'Locked', 'Active']);
    assert.deepEqual(labels('from:asc'), ['Locked', 'Opened', 'Active']);
    assert.deepEqual(labels('from:desc'), ['Opened', 'Locked', 'Active']);
});

/**
 * Rows carrying the timestamps the template sets, named by `id`.
 * @param {Array<{ id: string, uploadedAt?: string, expiryAt?: string, downloadedAt?: string }>} specs
 */
const timedRows = (specs) => specs.map(({ id, ...dataset }) => ({ id, dataset }));
/** @param {Array<{ id: string }>} sorted */
const ids = (sorted) => sorted.map((row) => row.id);

test('sorts by the chosen timestamp in the chosen direction', () => {
    const list = timedRows([
        { id: 'b', uploadedAt: '2025-01-02T10:00:00+01:00' },
        { id: 'a', uploadedAt: '2025-01-01T10:00:00+01:00' },
        { id: 'c', uploadedAt: '2025-01-03T10:00:00+01:00' },
    ]);
    assert.deepEqual(ids([...list].sort(compareRows('uploaded:asc'))), ['a', 'b', 'c']);
    assert.deepEqual(ids([...list].sort(compareRows('uploaded:desc'))), ['c', 'b', 'a']);
});

test('compares times as instants, across offsets', () => {
    // 10:30 CEST is 09:30 CET: later as a string, earlier as an instant.
    const list = timedRows([
        { id: 'cest', expiryAt: '2025-03-30T10:30:00+02:00' },
        { id: 'cet', expiryAt: '2025-03-30T10:00:00+01:00' },
    ]);
    assert.deepEqual(ids([...list].sort(compareRows('expiry:asc'))), ['cest', 'cet']);
});

test('puts rows without the timestamp last, in either direction', () => {
    const list = timedRows([
        { id: 'never', downloadedAt: '' },
        { id: 'early', downloadedAt: '2025-01-01T10:00:00+01:00' },
        { id: 'late', downloadedAt: '2025-01-02T10:00:00+01:00' },
    ]);
    assert.deepEqual(ids([...list].sort(compareRows('downloaded:asc'))), ['early', 'late', 'never']);
    assert.deepEqual(ids([...list].sort(compareRows('downloaded:desc'))), ['late', 'early', 'never']);
});

test('keeps the order of rows it cannot tell apart', () => {
    const list = timedRows([
        { id: 'x', uploadedAt: '2025-01-01T10:00:00+01:00' },
        { id: 'y', uploadedAt: '2025-01-01T10:00:00+01:00' },
        { id: 'z' },
    ]);
    assert.deepEqual(ids([...list].sort(compareRows('uploaded:desc'))), ['x', 'y', 'z']);
    assert.deepEqual(ids([...list].sort(compareRows('unknown:asc'))), ['x', 'y', 'z']);
});
