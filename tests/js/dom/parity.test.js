// The browser gives every shared memo and label its outcome (#579): the pages
// trim and count them, against the limit the server renders. The names and
// expiries, whose rules are functions of lib/, are in ../parity.test.js.
import { describe, expect, it } from 'vitest';
import { ACCEPTED, PARITY, browserCases, browserOutcome, textOf } from '../support/parity.js';
import { openUploadPage, screen } from '../support/pages/upload.js';
import { openUsersPage } from '../support/pages/users.js';

const MEMO_REFUSED = (/** @type {number} */ limit) => `A memo can be at most ${limit} characters.`;

describe('the shared cases (tests/parity/cases.json)', () => {
    it.each(browserCases(PARITY.memos))('a drop\'s memo: $note', async (memoCase) => {
        const upload = openUploadPage();
        const limit = upload.sendMemoLimit();
        await upload.pasteMemo('send', textOf(memoCase, limit));

        await upload.sendFile('report.pdf');

        const accepted = browserOutcome(memoCase) === ACCEPTED;
        expect(upload.navigatedTo()).toHaveLength(accepted ? 1 : 0);
        expect(upload.sendError()).toBe(accepted ? '' : MEMO_REFUSED(limit));
    });

    // Its field is one line, which holds no line break.
    it.each(browserCases(PARITY.memos).filter(({ before }) => !before?.includes('\n')))('a dropzone\'s memo: $note', async (memoCase) => {
        const upload = openUploadPage({ path: '/dropzones/new', account: 'no-shares' });
        const limit = upload.dropzoneMemoLimit();
        await upload.enterDropzonePassword({ strength: 'strong' });
        await upload.pasteMemo('dropzone', textOf(memoCase, limit));

        await upload.createDropzone();

        const accepted = browserOutcome(memoCase) === ACCEPTED;
        expect(upload.dropzoneCreated()).toBe(accepted);
        expect(screen.queryAllByText(MEMO_REFUSED(limit))).toHaveLength(accepted ? 0 : 1);
    });

    it.each(browserCases(PARITY.labels))('a token\'s label: $note', async (labelCase) => {
        const users = openUsersPage();
        await users.pasteTokenLabel('testuser', textOf(labelCase, users.tokenLabelLimit('testuser')));

        // A refused label sends nothing, so there is no answer to wait for.
        if (browserOutcome(labelCase) === ACCEPTED) await users.generateToken('testuser');
        else await users.startGeneratingToken('testuser');

        expect(users.requestsSent()).toHaveLength(browserOutcome(labelCase) === ACCEPTED ? 1 : 0);
    });
});
