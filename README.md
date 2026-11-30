# NickelDrop for calibre

A [calibre](https://calibre-ebook.com) plugin that sends books to a Kobo over Wi-Fi, with
[NickelDrop](https://nickel-drop.github.io). No cable, and calibre doesn't have to stay open: the
books wait on a relay, and the Kobo collects them when its Wi-Fi is on.

You need calibre 8.0 or later, and a Kobo with NickelDrop on it. NickelDrop goes on the Kobo once,
with the [installer](https://nickel-drop.github.io/install.html).

## Install

1. Download `NickelDrop.zip` from the [latest release](https://github.com/nickel-drop/calibre-plugin/releases/latest).
   Don't unpack it.
2. In calibre: **Preferences**, **Plugins**, **Load plugin from file**, and choose it.
3. calibre asks where the button should go. Tick **The main toolbar** and
   **The context menu for the books in the calibre library**.
4. Restart calibre.

## Connect your Kobo

1. On the Kobo: **More**, **NickelDrop**, **Connect a browser or app**. It shows a code.
2. In calibre: the arrow next to **Send to Kobo**, then **Connect a Kobo…**, and type the code.
3. On the Kobo: tap **Allow**.

If your Kobo uses its own relay, tick that in the window and type the relay's address.

## Send books

Select books and press **Send to Kobo**. It's also in the right-click menu, and in calibre's own
**Send to device** menu. A keyboard shortcut can be set in **Preferences**, **Shortcuts**.

- **Formats.** It sends the first of these that a book has: KEPUB, EPUB, PDF, CBZ, CBR, MOBI, TXT,
  HTML, RTF. Other formats, like AZW3, have to be converted in calibre first.
- **KEPUB.** EPUB books are sent as KEPUB, the Kobo's own format. A book with DRM, or one that can't
  be converted, goes as EPUB.
- **Title and cover** are the ones in calibre. Custom columns are left out. Your library's files
  are never changed.
- **Limits.** The official relays take books up to 50 MB, and 100 MB or 25 items waiting. What the
  Kobo hasn't collected after 24 hours is removed.
- **Progress** is in calibre's Jobs list. Stopping the job there cancels it.

**Sent…** in the button's menu shows what's waiting, what arrived and what ran out. Things the
Kobo hasn't collected can be taken back there.

In **Settings…** you can change the order of formats, turn KEPUB off, choose the default Kobo, and
disconnect.

## Privacy

- calibre gets a key of its own when you connect, and every request is signed with it. The Kobo
  has to allow it, and can remove it at any time.
- The key is in `plugins/nickeldrop-sessions.json` in calibre's configuration folder. Someone who
  copies that file can send books to your Kobo, rename it, and see what calibre sent. If that
  happens, tap **Remove** next to calibre on the Kobo.
- The relay can see the books you send until the Kobo has collected them. Choose a relay you
  trust, or [run your own](https://nickel-drop.github.io/relay.html).
- The plugin talks to your relay, and to nickel-drop.github.io for the list of relays. There's no
  tracking.

## Building and testing

`python build.py` makes `dist/NickelDrop.zip`. It needs nothing but Python 3.11 or later.

| Test | What it does |
|---|---|
| `python -m unittest discover -s tests` | the parts that don't need calibre |
| `python tests/relay_check.py <relay>` | against a real relay, run on this computer: a clone of [nickel-drop/relay](https://github.com/nickel-drop/relay) after `npm ci` |
| `calibre-debug tests/books_check.py` | formats, metadata and KEPUB, with `CALIBRE_CONFIG_DIRECTORY` set to a new folder |
| `python tests/calibre_check.py` | the plugin in calibre, off-screen; `NICKELDROP_RELAY` is the relay's folder |

**Close calibre and unplug your e-reader before `calibre_check.py`.** It turns calibre's device
drivers off for itself, but any calibre writes to an e-reader it sees.

A tag like `v0.1.0` (the version in `plugin/__init__.py` and `plugin/client.py`) makes a release.

## Licence

GPL v3, like calibre: see [LICENSE](LICENSE). NickelDrop is an independent project, not made or
endorsed by calibre or Rakuten Kobo.
