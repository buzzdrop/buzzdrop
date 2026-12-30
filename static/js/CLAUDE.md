# static/js

The browser code is its own codebase with three layers. `tests/js/architecture.test.js` (run by `pnpm test:unit`) enforces the import rules below and names the file, the import and the broken rule.

## Layers

- **`lib/`**: domain primitives and generic helpers (the BKV3 format in `crypto.js`, hex, passphrases, the length of a text for a limit `count-characters.js`, one-click links, `required`, the page-strings reader `strings.js`, number and time formatting `format.js`, a password field's Show/Hide `password-toggle.js`). Pure of the page: no template selectors (`#id`), no `window`/`document` globals. Use `globalThis.crypto`, or take what is needed as an argument (`takeFragmentPassword(window)`).
- **`features/<name>/`**: a behavioural slice (share protocol, dropzone protocol, clipboard feedback, password gate, the open form of the view and collect pages, list table, shared-files list, dropzone form, dropzone list, progress bar, flash toasts, language menu). Its public surface is `index.js`, which re-exports functions and `@typedef`s; every other file in the folder is internal.
- **`pages/<name>/`**: one folder per template. `<name>-page.js` is the page's composition root (`init<Page>(root, deps)` + `browserDeps()`), and `entry.js` is the only file a template loads (`init<Page>(document, browserDeps())`). Nothing composes pages. `pages/base/` belongs to `base.html`: it composes what every page shares (the flash toasts, the language menu), and `base.html` loads its entry on every page.

## Import rules

| From ↓ may import → | `lib/*` | `features/<same>/*` | `features/<other>/index.js` | `pages/*` |
|---|---|---|---|---|
| `lib/`              | ✓ | ✗ | ✗ | ✗ |
| `features/<name>/`  | ✓ | ✓ | ✗ | ✗ |
| `pages/<name>/`     | ✓ | – | ✓ (only `index.js`) | own folder only |

Features are composed in a page: when one feature needs another's output, the page passes it in (the index page wires the password gate's field to `copyWithFeedback`, and hands both lists their list table). The rules bind `static/js` only: a unit test may import a feature's internal pure module directly (`tests/js/shared-files.test.js`). Every import is a relative specifier under `static/js`, which is what the import map's SRI covers (`tests/integration/test_module_integrity.py`).

## Text

JS holds no user-facing text (#265): the server translates it. A feature or page that writes text has a `templates/_<name>_strings.html` partial whose `strings` dict the page imports `with context` and renders into its `page-strings-json` island (`templates/_page_strings.html`), one section per feature or page. The page reads it with `readStrings(required(root, '#page-strings-json', 'script'))` from `lib/strings.js` and hands a feature its section; `text(key, values)` fills `%(name)s` (the partial renders such a string with `script_gettext`), `textOr(code, fallback)` gives a server code's words or the fallback's, `plural(key, count, values)` picks a form by `Intl.PluralRules` (the forms come from `i18n.plural_forms`), and an unknown key throws. Numbers go into a string already formatted by `lib/format.js`. A converted module is listed in `tests/js/js-literals.test.js`, which fails on literal text written into `textContent`, aria attributes, `title`, `placeholder`, `alt` or `alert()`.

## Showing and hiding

A page script shows and hides with the `hidden` attribute, not the `.hidden` class, since the DOM tests run in happy-dom, which can't see Tailwind's CSS.

## Where a new module goes

1. Reused by several pages, or a slice of behaviour with its own state and markup, such as a list or a form → a feature, exposed through its `index.js`, even when one page uses it (`features/dropzone-form`).
2. Pure logic with no page knowledge → `lib/`. So does a small helper that a feature and a page both need, since a feature can't import another: it takes its elements as arguments (`lib/password-toggle.js`).
3. One template's own layout, or a part of it that mostly composes features (which a feature can't do) → a module beside `<name>-page.js`, which then only calls it (`pages/index/page-mode.js`, `pages/index/send-drop.js`). Such a module may keep a part of itself in a file of its own, which only it imports (`pages/index/send-settings.js`).
4. A new template → `pages/<name>/` with `<name>-page.js` and `entry.js`, loaded by `{{ url_for('static', filename='js/pages/<name>/entry.js') }}` with its `sri_hash`.

The browser seams stay `fetch`/`XMLHttpRequest` and `crypto` (the `ShareCrypto` interface of `lib/crypto.js`), injected through each page's `deps`. Tests swap them for `tests/js/support/protocol-fake.js` and `tests/js/support/stub-crypto.js`; `docs/frontend-test-strategy.md` is the spec for those tests.
