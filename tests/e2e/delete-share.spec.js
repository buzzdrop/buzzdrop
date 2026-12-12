// Journey 6 (docs/frontend-test-strategy.md §7): the uploader deletes a file
// from the index list, and its share link is dead: the page, the ciphertext
// and the key share are all gone.
import { randomBytes } from 'node:crypto';
import { test, expect } from './fixtures.js';
import { expectDeadLink, flash, logIn, shareFile, shareUrl, uniqueFile, verifierStatus } from './support.js';

test('the uploader deletes a file and the link is dead', async ({ page, recipient, sharePassword }) => {
    const file = uniqueFile();

    await logIn(page);
    // The list no longer names files (#246): the memo is the row's title.
    const link = await shareFile(page, file, sharePassword(), { memo: file.name });

    // Other tests' files share the drop list (its own view, #491), so search
    // for this one's own row.
    await page.goto('/drops');
    await page.getByRole('searchbox', { name: 'Quick search' }).fill(file.name);
    const row = page.getByRole('row', { name: file.name });
    await expect(row).toHaveCount(1);

    // The dialog opens on Cancel, and Esc declines: the drop stays.
    // (happy-dom doesn't close a dialog on Esc, so only E2E can check it.)
    await row.getByRole('button', { name: 'Delete' }).click();
    const confirm = page.getByRole('alertdialog', { name: 'Delete this drop?' });
    await expect(confirm.getByRole('button', { name: 'Cancel' })).toBeFocused();
    await expect(confirm.getByText(file.name)).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(confirm).toBeHidden();
    await expect(row).toHaveCount(1);

    await row.getByRole('button', { name: 'Delete' }).click();
    await confirm.getByRole('button', { name: 'Delete' }).click();
    await expect(flash(page)).toHaveText('Drop deleted');
    await expect(row).toHaveCount(0);

    await expectDeadLink(recipient, link);

    // /download without a ticket answers a uniform 403 — the same a
    // live drop gives (#240).
    const dl = await recipient.goto(shareUrl(link, 'download'));
    expect(dl?.status()).toBe(403);

    // With the file deleted no salt is left to derive V from, so any
    // well-formed verifier will do. A key share that outlived its file would
    // count it as a wrong guess (403 or 429) instead of answering 404.
    expect(await verifierStatus(recipient, link, randomBytes(32).toString('hex'))).toBe(404);
});
