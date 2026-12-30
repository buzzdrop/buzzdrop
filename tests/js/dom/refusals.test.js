// Every code the server refuses with has words on the page that gets it, or a
// reason on the list why it is explained generically (#579). That the list
// has every code is tests/unit/test_refusal_codes.py's.
import { describe, expect, it } from 'vitest';
import { PAGE_ROUTES, SHOWN_ROUTES, saidOf, wordsAt } from '../support/pages/refusals.js';

it('knows which page calls each route on the list', () => {
    expect([...PAGE_ROUTES].sort()).toEqual(SHOWN_ROUTES.map(({ route }) => route).sort());
});

describe.each(SHOWN_ROUTES)('$route', ({ route, unknown, codes }) => {
    it.each(Object.entries(codes))('%s', async (code, listed) => {
        const { text, silent, fields } = listed;

        expect(await saidOf(route, { code, listed })).toBe(silent ? '' : wordsAt(route, text ?? unknown, fields));
    });

    it('words of their own are not the generic ones', () => {
        const ownWords = Object.values(codes).flatMap(({ text, fields }) => (text ? [wordsAt(route, text, fields)] : []));

        expect(ownWords).not.toContain(wordsAt(route, unknown));
    });

    it('a code the page doesn\'t know, such as an error handler\'s, gets the generic words', async () => {
        expect(await saidOf(route)).toBe(wordsAt(route, unknown));
    });
});
