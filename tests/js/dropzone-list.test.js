import assert from 'node:assert/strict';
import test from 'node:test';
import { zoneState } from '../../static/js/features/dropzone-list/dropzone-list.js';

const SUBMITTED = { id: 'z', status: 'active', attempts_remaining: 3, link_consumed_at: '2025-01-05T11:00:00+00:00' };

test('names what a dropzone waits for, or how it ended', () => {
    assert.equal(zoneState({ id: 'z', status: 'active', attempts_remaining: 3 }), 'awaiting');
    assert.equal(zoneState(SUBMITTED), 'ready');
    assert.equal(zoneState({ ...SUBMITTED, attempts_remaining: 0 }), 'locked');
    assert.equal(zoneState({ ...SUBMITTED, attempts_remaining: 1 }), 'ready');
    assert.equal(zoneState({ ...SUBMITTED, collected_at: '2025-01-06T11:00:00+00:00' }), 'collected');
    assert.equal(zoneState({ ...SUBMITTED, status: 'expired' }), 'expired');
});
