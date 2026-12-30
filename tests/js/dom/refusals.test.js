// Every code the server refuses with has words on the page that gets it, or a
// reason on the list why it is explained generically (#579). That the list
// has every code is tests/unit/test_refusal_codes.py's.
import { describe, expect, it } from 'vitest';
import { PAGES, SHOWN_ROUTES, wordsAt } from '../support/pages/refusals.js';

/** The server's own words, which no page shows. */
const ENGLISH_ERROR = 'What the server says to API clients';

it('knows which page calls each route on the list', () => {
    expect(Object.keys(PAGES).sort()).toEqual(SHOWN_ROUTES.map(({ route }) => route).sort());
});

describe.each(SHOWN_ROUTES)('$route', ({ route, unknown, codes }) => {
    const { fixture, whatThePageSays } = PAGES[route];

    it.each(Object.entries(codes))('%s', async (code, { status, text, silent, fields }) => {
        const shown = await whatThePageSays({ status, body: { error: ENGLISH_ERROR, code, ...fields } });

        expect(shown).toBe(silent ? '' : wordsAt(fixture, text ?? unknown, fields));
    });

    it('words of their own are not the generic ones', () => {
        const paths = Object.values(codes).flatMap(({ text, fields }) => (text ? [wordsAt(fixture, text, fields)] : []));

        expect(paths).not.toContain(wordsAt(fixture, unknown));
    });

    it('a code the page doesn\'t know, such as an error handler\'s, gets the generic words', async () => {
        const shown = await whatThePageSays({ status: 500, body: { error: ENGLISH_ERROR, code: 'server_error' } });

        expect(shown).toBe(wordsAt(fixture, unknown));
    });
});
