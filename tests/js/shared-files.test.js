import assert from 'node:assert/strict';
import test from 'node:test';
import { rowSearchText } from '../../static/js/features/shared-files/shared-files.js';

test('builds lowercase row search text from the base and the file status', () => {
    assert.equal(
        rowSearchText('report.pdf', { status: 'active', downloaded_by_ip: '10.0.0.1' }, 'Otwarta'),
        'report.pdf active otwarta 10.0.0.1',
    );
});

test('leaves a null IP out of the search text', () => {
    const text = rowSearchText('report.pdf', { status: 'Active', downloaded_by_ip: null }, 'Opened');

    assert.equal(text, 'report.pdf active opened ');
});
