// --- Users page logic ---
// "Generate token" buttons on /users POST /api/token and render the raw token
// inline. The token is returned exactly once and is never stored server-side,
// so the result panel stays visible until the page is reloaded. Revoke asks
// first, naming the token by its label, or by its creation time when it has
// none: a revoked token can't come back.
import { copyWithFeedback } from '../../features/clipboard-feedback/index.js';
import { confirmBeforeSubmit, confirmDialog } from '../../features/confirm-dialog/index.js';
import { csrfToken } from '../../features/csrf/index.js';
import { fullTime, parseTimestamp } from '../../lib/format.js';
import { required, requiredClosest, requiredData } from '../../lib/required.js';
import { readStrings } from '../../lib/strings.js';

/**
 * @typedef {object} UsersDeps
 * @property {typeof fetch} fetch
 */

/**
 * What POST /api/token answers: the raw token (shown once) and its expiry on
 * success, `{error, code}` otherwise. `error` is English for API clients;
 * the page shows the message for `code` (#285).
 * @typedef {object} TokenResponse
 * @property {string} [token]
 * @property {string} [expires_at]
 * @property {string} [code]
 */

// The refusals of POST /api/token the page can explain, each by its `code`
// under the 'refusals' strings; any other refusal is the 'failed' string.
const EXPLAINED_CODES = /** @type {const} */ (['admin_required', 'unknown_user', 'csrf_failed', 'rate_limited', 'login_required', 'invalid_label']);

/** @typedef {typeof EXPLAINED_CODES[number]} ExplainedCode */

/**
 * @param {string | undefined} code
 * @returns {code is ExplainedCode}
 */
function isExplained(code) {
    return /** @type {readonly (string | undefined)[]} */ (EXPLAINED_CODES).includes(code);
}

/**
 * `fetch` is bound to the window: called unbound, as deps.fetch(...), the
 * browser's fetch throws "Illegal invocation".
 * @returns {UsersDeps}
 */
export function browserDeps() {
    return { fetch: window.fetch.bind(window) };
}

/**
 * @param {Document} root - the users.html document
 * @param {UsersDeps} deps
 */
export function initUsers(root, deps) {
    const csrf = csrfToken(root);
    const pageStrings = readStrings(required(root, '#page-strings-json', 'script'));
    const clipboardStrings = pageStrings.section('clipboard-feedback');
    const strings = pageStrings.section('users');
    /** @param {string | undefined} code - why POST /api/token refused; none without an answer */
    const refusal = (code) => (isExplained(code) ? strings.section('refusals').text(code) : strings.text('failed'));
    // In the page's language and the viewer's zone: the server writes UTC.
    /** @type {import('../../lib/format.js').TimeFormat} */
    const format = { locale: root.documentElement.lang || 'en' };
    /**
     * @param {string} iso - an offset-aware timestamp from the server
     * @param {string} fallback - shown when `iso` doesn't parse
     */
    const inViewerZone = (iso, fallback) => fullTime(parseTimestamp(iso), format) ?? fallback;

    /** @type {NodeListOf<HTMLTimeElement>} */ (root.querySelectorAll('time[datetime]')).forEach((time) => {
        time.textContent = inViewerZone(time.dateTime, time.textContent ?? '');
    });

    /** @param {HTMLButtonElement} button */
    async function generateToken(button) {
        const card = requiredClosest(button, '.token-card', 'section');
        const labelInput = required(card, '.token-label-input', 'input');
        const result = required(card, '.token-result', 'div');
        const tokenInput = required(card, '.generated-token-input', 'input');
        const expires = required(card, '.token-expires', 'p');
        const error = required(card, '.token-error', 'p');

        // Counted as the server counts, in code points: an emoji's `length`
        // is 2 or more (#572). Which characters a label may hold is left to
        // the server, whose refusal reads the same.
        if ([...labelInput.value.trim()].length > Number(requiredData(labelInput, 'maxCharacters'))) {
            result.hidden = false;
            error.hidden = false;
            error.textContent = refusal('invalid_label');
            return;
        }

        button.disabled = true;
        error.hidden = true;
        /** @type {Response | null} */
        let resp = null;
        try {
            resp = await deps.fetch('/api/token', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRF-Token': csrf,
                },
                // A blank label is no label; the server trims it the same way.
                body: JSON.stringify({ username: button.dataset.username, ...(labelInput.value.trim() && { label: labelInput.value }) }),
            });
        } catch {
            // No answer at all (offline, server down). The browser's own
            // message is English, so the page says its generic one below:
            // with no body, there is no code.
        }
        /** @type {TokenResponse} */
        const body = resp ? await resp.json().catch(() => ({})) : {};
        result.hidden = false;
        button.disabled = false;
        // A proxy in front of the app can answer 2xx with its own page.
        if (resp?.ok && body.token && body.expires_at) {
            tokenInput.value = body.token;
            labelInput.value = '';
            expires.textContent = strings.text('expires', { time: inViewerZone(body.expires_at, body.expires_at) });
        } else {
            error.hidden = false;
            error.textContent = refusal(body.code);
        }
    }

    /** @type {NodeListOf<HTMLButtonElement>} */ (root.querySelectorAll('.generate-token-btn')).forEach((button) => {
        button.addEventListener('click', () => generateToken(button));
    });

    const ask = confirmDialog(root);
    /** @type {NodeListOf<HTMLFormElement>} */ (root.querySelectorAll('.revoke-token-form')).forEach((form) => {
        const user = requiredData(form, 'username');
        const label = requiredData(form, 'tokenLabel');
        // A token with no creation time shows '—' in its row; so does the question.
        confirmBeforeSubmit(form, ask, {
            question: label
                ? strings.text('confirmRevokeLabelled', { user, label })
                : strings.text('confirmRevoke', { user, created: inViewerZone(requiredData(form, 'created'), '—') }),
            action: strings.text('revoke'),
        });
    });

    /** @type {NodeListOf<HTMLButtonElement>} */ (root.querySelectorAll('.copy-token-btn')).forEach((button) => {
        button.addEventListener('click', () => {
            const input = required(requiredClosest(button, '.copy-field', 'div'), 'input', 'input');
            copyWithFeedback(button, input, {
                status: required(root, '#copy-status', 'p'), strings: clipboardStrings, subject: 'token',
            });
        });
    });
}
