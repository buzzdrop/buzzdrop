// The browser gives every shared name and expiry its outcome (#579). The memos
// and labels, whose rule is in the page, are in dom/parity.test.js.
import assert from 'node:assert/strict';
import test from 'node:test';
import { fileExtension, isAllowedFile } from '../../static/js/lib/file-extensions.js';
import { expiryOf } from '../../static/js/lib/format.js';
import { ACCEPTED, PARITY, browserCases, browserOutcome } from './support/parity.js';

// A zone behind UTC, whatever the host's, so that every moment the cases name
// has a wall-clock time in years a `datetime-local` holds.
process.env.TZ = 'America/New_York';

for (const nameCase of browserCases(PARITY.names)) {
    test(`a file's name: ${nameCase.note}`, () => {
        assert.equal(fileExtension(nameCase.name), nameCase.extension);
        assert.equal(isAllowedFile(nameCase.name, PARITY.allowed_extensions), browserOutcome(nameCase) === ACCEPTED);
    });
}

/**
 * What a `datetime-local` field holds when the viewer picks the moment `raw`
 * names: its wall-clock time in their zone. A `raw` that names no zone is
 * already one, or isn't a time.
 * @param {string} raw
 * @returns {string}
 */
function fieldValue(raw) {
    if (!/(Z|[+-]\d\d:\d\d)$/.test(raw)) return raw;
    const moment = new Date(raw);
    /** @param {number} part @param {number} [digits] */
    const padded = (part, digits = 2) => String(part).padStart(digits, '0');
    return `${padded(moment.getFullYear(), 4)}-${padded(moment.getMonth() + 1)}-${padded(moment.getDate())}`
        + `T${padded(moment.getHours())}:${padded(moment.getMinutes())}:${padded(moment.getSeconds())}`
        + `.${padded(moment.getMilliseconds(), 3)}`;
}

for (const expiryCase of browserCases(PARITY.expiries)) {
    test(`an expiry: ${expiryCase.note}`, () => {
        const field = { value: fieldValue(expiryCase.raw), validity: { badInput: false } };
        assert.equal(expiryOf(field, Date.parse(PARITY.now)).ok, browserOutcome(expiryCase) === ACCEPTED);
    });
}
