"""A Scopus search through UU's library, in a browser window on your screen.

Scopus is Elsevier's citation database, which UU subscribes to. Its terms forbid scripts that
harvest it, and its API needs a key plus UU's network or an institutional token. So the CLI
opens Scopus through UU's library proxy (the login `uu library open` uses), with the query in
the address of the results page, and you look at the hits and click Export there, as on any
other day. Every file you download in that window (CSV, RIS, BibTeX) is saved as
scopus-<date>.<ext> (-2, -3 and up for the next ones), and scopus.log in the same folder gets a
line per file: the date, the query, the file. The query is printed as well, to paste into the
advanced search if Scopus doesn't take it from the address.
"""

from __future__ import annotations

import datetime as dt
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote

from playwright.sync_api import BrowserContext, Download, Error as PlaywrightError, Page, Request, Response

from uu_cli import browser
from uu_cli.services.library import proxy
from uu_cli.services.library.articles import save_file

RESULTS = "https://www.scopus.com/results/results.uri"
LOG = "scopus.log"
# Content types an export or a full text comes as; any other response is a page, a script or data.
FILE_TYPES = ("csv", "research-info-systems", "bibtex", "octet-stream", "ms-excel", "spreadsheet", "zip", "pdf")

# How long the window stays open: a search with a few exports takes longer than one article.
WINDOW_TIMEOUT_S = 1800

# Turns the browser's save dialog (showSaveFilePicker) into an ordinary download. A page that
# saves through the dialog writes the file itself, so the browser reports no download and the
# window never sees the file (measured 25-10-2026: an attachment, a blob: link, a fetch saved as
# a blob, a form post and a service worker's download all arrive; the dialog alone doesn't).
# With this script the page writes into memory, and closing the file starts a download of what
# it wrote, under the name the page suggested.
SAVE_DIALOG = """(() => {
  if (!("showSaveFilePicker" in window)) return;
  window.showSaveFilePicker = async (options = {}) => {
    const name = options.suggestedName || "download";
    console.log("uu-cli: save dialog for " + name + ", saved as a download instead");
    const parts = [];
    const keep = (data) => { parts.push(data && data.type === "write" ? data.data : data); };
    const save = () => {
      const a = document.createElement("a");
      a.href = window.URL.createObjectURL(new Blob(parts));
      a.download = name;
      document.body.append(a);
      a.click();
      a.remove();
    };
    const writable = () => {
      const stream = new WritableStream({ write: keep, close: save });
      stream.write = async (data) => keep(data);
      stream.close = async () => save();
      stream.seek = async () => {};
      stream.truncate = async () => {};
      return stream;
    };
    return { kind: "file", name, createWritable: async () => writable(),
             getFile: async () => new File(parts, name),
             queryPermission: async () => "granted", requestPermission: async () => "granted" };
  };
})();"""


def results_url(query: str) -> str:
    """Scopus's results page for an advanced-search query (sot=a: an advanced search)."""
    return f"{RESULTS}?sort=plf-f&src=s&sot=a&sdt=a&origin=searchadvanced&s={quote(query, safe='')}"


def search(ctx: BrowserContext, query: str, out_dir: Path) -> list[Path]:
    """Open Scopus with query through the proxy in a window with ctx's session; returns the files
    saved. The window closes when you close it, or after WINDOW_TIMEOUT_S; its session goes
    back into ctx, so the next query skips the logins."""
    window = browser.open_window(ctx)
    downloads: list[Download] = []  # saved from the loop below, not from the handler

    def watch(page: Page) -> None:
        page.on("download", lambda d: downloads.append(d))
        page.on("framenavigated", lambda frame: proxy._say_where(frame) if not frame.parent_frame else None)
        page.on("response", _note_file)
        page.on("requestfailed", _note_failure)
        page.on("console", lambda msg: print(f"[SCOPUS] {msg.text.removeprefix('uu-cli: ')}", file=sys.stderr)
                if msg.text.startswith("uu-cli: ") else None)

    window.on("page", watch)
    window.add_init_script(SAVE_DIALOG)
    stamp = f"{dt.date.today():%Y-%m-%d}"
    saved: list[Path] = []
    try:
        window.new_page().goto(proxy.proxy_url(results_url(query)), wait_until="commit", timeout=60_000)
        deadline = time.monotonic() + WINDOW_TIMEOUT_S
        while time.monotonic() < deadline:
            while downloads:
                path = _save(downloads.pop(0), out_dir, stamp)
                if path and path not in saved:
                    saved.append(path)
                    print(f"Saved: {path}")
                    _log(out_dir, stamp, query, path)
            pages = [p for p in window.pages if not p.is_closed()]
            if not pages:
                break
            try:
                pages[0].wait_for_timeout(250)
            except PlaywrightError:
                pass  # closed meanwhile; the next round sees it
        else:
            print(f"[SCOPUS] Closing the window after {WINDOW_TIMEOUT_S // 60} minutes.", file=sys.stderr)
        try:
            ctx.add_cookies(window.cookies())
        except PlaywrightError:
            pass  # you closed the browser itself; the next run just logs in again
    finally:
        try:
            window.browser.close()
        except Exception:  # Ctrl+C stops Playwright's driver too: then there's nothing to close
            pass
    return saved


def _note_file(response: Response) -> None:
    """Say so when a file comes in (an attachment, or a type an export comes as), by its address without the query,
    which can hold a signed link: if an export arrives but no download follows, this shows where it went."""
    try:
        headers = response.headers
    except PlaywrightError:
        return
    kind = headers.get("content-type", "").split(";")[0].strip().lower()
    attached = headers.get("content-disposition", "").lower().startswith("attachment")
    if attached or any(t in kind for t in FILE_TYPES):
        print(f"[SCOPUS] File: {response.status} {kind or 'no type'}{', attachment' if attached else ''} "
              f"from {proxy._where(response.url)}", file=sys.stderr)


def _note_failure(request: Request) -> None:
    """An export request that failed: blocked, cut off when the window closed, or refused."""
    if "export" in request.url.lower():
        print(f"[SCOPUS] Failed: {proxy._where(request.url)}: {request.failure}", file=sys.stderr)


def _save(download: Download, out_dir: Path, stamp: str) -> Path | None:
    print(f"[SCOPUS] Download: {download.suggested_filename}", file=sys.stderr)
    try:
        data = Path(download.path()).read_bytes()
    except (PlaywrightError, OSError, TypeError) as err:
        print(f"[SCOPUS] Couldn't read the download: {err}", file=sys.stderr)
        return None
    return save_file(out_dir, data, f"scopus-{stamp}", Path(download.suggested_filename).suffix)


def _log(out_dir: Path, stamp: str, query: str, path: Path) -> None:
    one_line = re.sub(r"\s+", " ", query).strip()
    with (out_dir / LOG).open("a", encoding="utf-8") as f:
        f.write(f"{stamp}\t{one_line}\t{path.name}\n")
