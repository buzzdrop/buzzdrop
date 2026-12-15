import assert from 'node:assert/strict';
import test from 'node:test';
import { initPasswordToggle } from '../../static/js/lib/password-toggle.js';
import { stringsFrom } from '../../static/js/lib/strings.js';

// Only what no page reaches: the success page has the auto-hide and the
// password gate reveals from code, but none does both. The rest of the
// toggle is DOM-tested through those two pages.

test('a reveal from code outlasts the auto-hide of an earlier click', (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const input = { type: 'password' };
    const button = Object.assign(new EventTarget(), { setAttribute() {} });
    const { setVisible } = initPasswordToggle({
        input: /** @type {HTMLInputElement} */ (input),
        button: /** @type {HTMLButtonElement} */ (/** @type {unknown} */ (button)),
        label: /** @type {HTMLElement} */ ({ textContent: 'Show' }),
        strings: stringsFrom({ show: 'Show', hide: 'Hide' }, 'en'),
        hideAfterMs: 5000,
    });

    button.dispatchEvent(new Event('click'));
    t.mock.timers.tick(4999);
    setVisible(true);

    t.mock.timers.tick(1);
    assert.equal(input.type, 'text', 'when the click\'s auto-hide was due');

    t.mock.timers.tick(4999);
    assert.equal(input.type, 'text', 'hideAfterMs after the reveal from code, which has no auto-hide');
});
