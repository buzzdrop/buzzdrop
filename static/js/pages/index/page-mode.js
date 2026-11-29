// --- The page's views: Send / Collect (#410), then new or list (#491) ---
// Sending and collecting are the index page's two halves, an ARIA tab set:
// #page-mode-rail is the tablist, each tab names its panel in aria-controls.
// Each half splits again into creating and its list, a second tab set whose
// tabs carry their view's address in data-href (/drops/new, /drops,
// /dropzones/new, /dropzones). The server renders the view the address
// names; switching here swaps panels in place, so what is typed in the
// composer survives a look at a list, and pushes the view's address, so
// reload, Back and a bookmark all land on it. The language menu's way back
// follows along.

import { formatNumber } from '../../lib/format.js';
import { required, requiredClosest, requiredData, requiredWindow } from '../../lib/required.js';

/** @typedef {'send' | 'collect'} PageMode */
/** @typedef {'new_drop' | 'drop_list' | 'new_dropzone' | 'dropzone_list'} PageView */

/** The half each view belongs to. @type {Record<PageView, PageMode>} */
const VIEW_MODE = {
    new_drop: 'send',
    drop_list: 'send',
    new_dropzone: 'collect',
    dropzone_list: 'collect',
};

/** @type {PageMode[]} */
const MODES = ['send', 'collect'];

/** @type {PageView[]} */
const VIEWS = /** @type {PageView[]} */ (Object.keys(VIEW_MODE));

/**
 * One value for each view.
 * @template V
 * @param {(view: PageView) => V} make
 * @returns {Record<PageView, V>}
 */
function perView(make) {
    return /** @type {Record<PageView, V>} */ (/** @type {unknown} */ (
        Object.fromEntries(VIEWS.map((view) => [view, make(view)]))));
}

/**
 * The address of the view at `path`, keeping the current query and hash but
 * not #410's ?mode=, which the path now says.
 * @param {string} href - the current address
 * @param {string} path - the view's path, as its tab's data-href gives it
 * @returns {string}
 */
export function viewHref(href, path) {
    const url = new URL(href);
    url.searchParams.delete('mode');
    return path + url.search + url.hash;
}

/**
 * @typedef {object} PageViews
 * @property {(view: PageView, count: number) => void} setCount - a list tab's count
 */

/**
 * Wire the switches. Does nothing on a page without them (an anonymous visitor).
 * @param {Document} root
 * @returns {PageViews | null}
 */
export function initPageMode(root) {
    const rail = root.getElementById('page-mode-rail');
    if (!rail) return null;
    const window = requiredWindow(root);
    const lang = root.documentElement.lang || 'en';

    /** @type {Record<PageMode, HTMLButtonElement>} */
    const modeTabs = {
        send: required(rail, '#send-mode-tab', 'button'),
        collect: required(rail, '#collect-mode-tab', 'button'),
    };
    /** @type {Record<PageMode, HTMLElement>} */
    const modePanels = {
        send: required(root, '#send-mode-panel', 'div'),
        collect: required(root, '#collect-mode-panel', 'div'),
    };
    /** @param {PageView} view */
    const slug = (view) => view.replaceAll('_', '-');
    const viewTabs = perView((view) => required(root, `#${slug(view)}-tab`, 'button'));
    const viewPanels = perView((view) => required(root, `#${slug(view)}-panel`, 'div'));
    const viewPaths = perView((view) => requiredData(viewTabs[view], 'href'));

    /**
     * @param {HTMLButtonElement} tab
     * @param {boolean} on
     * @param {string} activeClass
     */
    const markTab = (tab, on, activeClass) => {
        tab.classList.toggle(activeClass, on);
        tab.setAttribute('aria-selected', String(on));
        // Roving tabindex: Tab reaches a rail once, arrows move within it.
        tab.tabIndex = on ? 0 : -1;
    };

    /** @param {PageMode} mode */
    const selectedIn = (mode) => /** @type {PageView} */ (VIEWS.find((view) =>
        VIEW_MODE[view] === mode && viewTabs[view].getAttribute('aria-selected') === 'true'));

    /** @type {PageMode} */
    let activeMode = modeTabs.collect.getAttribute('aria-selected') === 'true' ? 'collect' : 'send';
    // The view each half shows when its tab is picked: the one it last showed.
    /** @type {Record<PageMode, PageView>} */
    const lastView = {
        send: selectedIn('send') ?? 'new_drop',
        collect: selectedIn('collect') ?? 'new_dropzone',
    };
    let active = lastView[activeMode];

    /** @param {string} pathname */
    const viewAt = (pathname) => VIEWS.find((view) => viewPaths[view] === pathname);

    /**
     * @param {PageView} view
     * @param {{ focus?: 'mode' | 'view', remember?: boolean }} [options] -
     *   remember: push the view's address (false when the address already says it)
     */
    function select(view, { focus, remember = true } = {}) {
        const mode = VIEW_MODE[view];
        if (focus === 'mode') modeTabs[mode].focus();
        if (focus === 'view') viewTabs[view].focus();
        if (view === active) return;
        active = view;
        activeMode = mode;
        lastView[mode] = view;
        for (const name of MODES) {
            markTab(modeTabs[name], name === mode, 'mode-tab-active');
            modePanels[name].hidden = name !== mode;
        }
        for (const name of VIEWS) {
            if (VIEW_MODE[name] !== mode) continue;
            markTab(viewTabs[name], name === view, 'view-tab-active');
            viewPanels[name].hidden = name !== view;
        }

        const href = viewHref(window.location.href, viewPaths[view]);
        if (remember) window.history.pushState({ view }, '', href);
        /** @type {NodeListOf<HTMLInputElement>} */ (root.querySelectorAll('#language-menu input[name="next"]'))
            .forEach((input) => { input.value = href; });
    }

    for (const mode of MODES) modeTabs[mode].addEventListener('click', () => select(lastView[mode]));
    for (const view of VIEWS) viewTabs[view].addEventListener('click', () => select(view));

    // A link to a view (an empty list's "New drop", "See it in your
    // dropzones") switches in place; a modified click still opens a tab.
    root.querySelectorAll('a[data-view-link]').forEach((link) => {
        link.addEventListener('click', (e) => {
            const event = /** @type {MouseEvent} */ (e);
            if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
            const view = /** @type {PageView} */ (/** @type {HTMLElement} */ (link).dataset.viewLink);
            if (!(view in VIEW_MODE)) return;
            event.preventDefault();
            select(view, { focus: 'view' });
        });
    });

    // Back and Forward move between views; the address already says which.
    window.addEventListener('popstate', () => {
        const view = viewAt(window.location.pathname);
        if (view) select(view, { remember: false });
    });

    // The tab role promises a keyboard contract: with two tabs, any arrow
    // moves to the other one, Home and End to the ends.
    /**
     * @template {string} T
     * @param {HTMLElement} tablist
     * @param {[T, T]} ends - its first and last tab
     * @param {() => T} current - the tab selected in it
     * @param {(next: T) => void} go
     */
    const keyboard = (tablist, [first, last], current, go) => {
        tablist.addEventListener('keydown', (e) => {
            let next;
            if (['ArrowRight', 'ArrowDown', 'ArrowLeft', 'ArrowUp'].includes(e.key)) {
                next = current() === first ? last : first;
            } else if (e.key === 'Home') {
                next = first;
            } else if (e.key === 'End') {
                next = last;
            } else {
                return;
            }
            e.preventDefault();
            go(next);
        });
    };
    keyboard(rail, /** @type {[PageMode, PageMode]} */ (['send', 'collect']), () => activeMode,
        (mode) => select(lastView[mode], { focus: 'mode' }));
    for (const mode of MODES) {
        const ends = /** @type {[PageView, PageView]} */ (VIEWS.filter((view) => VIEW_MODE[view] === mode));
        const viewRail = requiredClosest(viewTabs[ends[0]], '[role="tablist"]', 'div');
        keyboard(viewRail, ends, () => lastView[mode], (view) => select(view, { focus: 'view' }));
    }

    // The address may name another view than the page was rendered on (a
    // page restored from history); the address wins.
    const named = viewAt(window.location.pathname);
    if (named) select(named, { remember: false });

    return {
        setCount(view, count) {
            required(root, `#${slug(view)}-count`, 'span').textContent = formatNumber(count, lang);
        },
    };
}
