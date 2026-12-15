// Journey 12 (docs/frontend-test-strategy.md §7): the App serves its own
// font (#510). A visitor needs no Inter installed, and no other host learns
// who opened a page. Run against the image, so it also proves the font files
// are in it.
import { test, expect } from './fixtures.js';

const LATIN = '/static/fonts/inter-latin-wght-normal.woff2';
const LATIN_EXT = '/static/fonts/inter-latin-ext-wght-normal.woff2';

for (const { locale, files } of [
    { locale: 'en-US', files: [LATIN] },
    { locale: 'pl-PL', files: [LATIN, LATIN_EXT] },
]) {
    test.describe(locale, () => {
        test.use({ locale });

        test('the page loads Inter from the App, and only the files it preloads', async ({ page, baseURL }) => {
            /** @type {Set<string>} */
            const requested = new Set();
            page.on('request', (request) => requested.add(request.url()));
            await page.goto('/login');

            const loaded = await page.evaluate(async () => {
                await document.fonts.ready;
                return [...document.fonts]
                    .filter((font) => font.status === 'loaded')
                    .map((font) => font.family.replaceAll('"', ''));
            });
            expect(loaded).toEqual(files.map(() => 'Inter Variable'));

            const urls = [...requested].map((url) => new URL(url));
            const { origin } = new URL(/** @type {string} */ (baseURL));
            expect(urls.filter((url) => url.protocol !== 'data:' && url.origin !== origin)).toEqual([]);
            // Same URLs as the preloads: a mismatch would fetch a file twice.
            expect(urls.filter((url) => url.pathname.endsWith('.woff2')).map((url) => url.pathname + url.search).sort())
                .toEqual([...files].sort());
            const preloaded = await page.locator('link[rel="preload"][as="font"]')
                .evaluateAll((links) => links.map((link) => link.getAttribute('href')));
            expect(preloaded).toEqual(files);
        });
    });
}
