"""An article through UU's library proxy, in a browser window on your screen.

UU's library reaches publishers through an EZproxy at utrechtuniversity.idm.oclc.org: its
login link logs you in with your Solis-id and then opens the article as a UU subscriber. The
CLI builds that link and opens it in a window with your UU session. With `open`, finding the
PDF and opening or downloading it is up to you, as on any other day; with `get`, the window
opens the PDF the article page names in its citation_pdf_url tag (the one Google Scholar
reads), and you take over when it can't. Every PDF opened or downloaded there is saved, so one
window works for most publishers without code per publisher. Two kinds of site need a rule of
their own (see _DOI_PAGE): one whose page names no PDF, and one whose "PDF" button opens a
reader, a web page that shows the PDF, so no file ever reaches the window. A download that
isn't a PDF (a whole issue as a ZIP) is kept too, but doesn't count as the article. The window
says on stderr which pages it opens and what it downloads, so you can see where it got stuck.
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

from playwright.sync_api import (
    BrowserContext, Download, Error as PlaywrightError, Frame, Page, Response,
)

from uu_cli import browser
from uu_cli.services.library.articles import doi_of, save_file, save_pdf

PROXY = "https://utrechtuniversity.idm.oclc.org"
PROXY_HOST = urlparse(PROXY).hostname

# How long the window stays open for you to find the PDF.
WINDOW_TIMEOUT_S = 900

# How long `get` waits for the PDF it opened before it asks you to open it.
FETCH_WAIT_S = 30

# How long a tab opened through the proxy's login link gets to move on. The proxy only stays on
# that link to say it doesn't serve the address.
LOGIN_WAIT_S = 3

# The PDF an article page names for search engines, as an absolute address.
CITATION_PDF = """() => {
  const meta = document.querySelector('meta[name="citation_pdf_url"]')
  return meta && meta.content ? new URL(meta.content, location.href).href : null
}"""

# The links on a page that can lead to an article's PDF on Atypon's platform, as absolute addresses.
PDF_LINKS = """() => [...document.querySelectorAll('a[href]')].map(a => a.href)
  .filter(href => href.includes('/doi/')).slice(0, 500)"""

# Publishers on Atypon's platform (Taylor & Francis, SAGE, ACM, Hogrefe, Wiley) keep an article at
# /doi/<kind>/<doi>: full and abs are the article's page, epdf, reader and epub a reader that
# shows the PDF inside a web page, pdf the PDF, which a browser is often sent on from to the
# reader. Most of their pages carry no citation_pdf_url tag. Measured in the log of a service
# that runs `get` (18 to 29-11-2026, hosts and statuses only): 0 of 27 at Taylor & Francis and 0
# of 15 at SAGE saved a PDF, every one on an article page that answered 200 and named no PDF; and
# of 4 windows where someone clicked "PDF" at Taylor & Francis, 3 ended on the reader without a
# file. The file itself is at /doi/pdf/<doi>?download=true (at Wiley /doi/pdfdirect/<doi>), sent
# as a download: the addresses Zotero's translators for these sites use (Atypon Journals, ACM
# Digital Library, Wiley Online Library; read 29-11-2026). JSTOR's is
# /stable/pdfplus/<id>.pdf?acceptTC=true (Zotero's JSTOR translator).
# Not verified against the publishers' sites from here: that needs a UU session.
_DOI_PAGE = re.compile(r"^/doi/(?:([a-z]+)/)?(10\.\d{4,9}/[^?#]+)$")
READER_KINDS = frozenset({"epdf", "epub", "reader", "pdf", "pdfplus"})
FILE_KINDS = frozenset({"pdfdirect"})
_JSTOR_PAGE = re.compile(r"^/stable/(10\.\d{4,9}/[^/?#]+|[A-Za-z0-9.]+)$")


def proxy_url(article: str) -> str:
    """The proxy's login link for article; auth=uushibboleth is its "Universiteit Utrecht" choice
    (the other one is UMC Utrecht), so the proxy goes straight to UU's login."""
    return f"{PROXY}/login?auth=uushibboleth&url={article}"


def open_article(ctx: BrowserContext, article: str, out_dir: Path, doi: str | None,
                 keep_open: bool = False,
                 fetch: bool = False) -> tuple[list[Path], list[Path]]:
    """Open article through the proxy in a window with ctx's session; returns the PDFs saved,
    and the other files downloaded there.

    fetch: once the article page is there, open the PDF it names in a tab of the window (`get`).
    A PDF is named after its own DOI when its address has one, else after the article's doi:
    a chapter page can also offer the whole book. A download that isn't a PDF keeps its own
    name and leaves the window open. The window closes once a PDF is saved (unless keep_open),
    when you close it, or after WINDOW_TIMEOUT_S. Its session goes back into ctx, so the next
    run skips the logins.
    """
    window = browser.open_window(ctx)
    found: list[Download | Response] = []  # saved from the loop below, not from the handlers

    def watch(page: Page) -> None:
        page.on("download", lambda d: found.append(d))
        page.on("framenavigated", lambda frame: _say_where(frame) if not frame.parent_frame else None)

    window.on("page", watch)
    window.on("response", lambda r: found.append(r) if _is_pdf(r) else None)
    saved: list[Path] = []
    others: list[Path] = []  # downloads that aren't a PDF
    fetched_at = 0.0  # when `get` opened the PDF; 0 while it hasn't
    login_tab: Page | None = None  # the tab that went through the proxy's login link
    tried: set[str] = set()  # the files opened for a reader page: each one once
    taken: set[str] = set()  # the addresses a PDF was saved from
    try:
        page = window.new_page()
        try:
            page.goto(proxy_url(article), wait_until="commit", timeout=60_000)
        except PlaywrightError as err:
            # A link that is the PDF itself, sent as an attachment, ends this first navigation in a
            # download: the page's download handler has it, and the loop below saves it. Measured
            # 16-11-2026 with a direct PDF link and a live library session: the proxy goes straight
            # to the PDF, and uu stopped here without saving it.
            if "Download is starting" not in str(err):
                raise
        deadline = time.monotonic() + WINDOW_TIMEOUT_S
        while time.monotonic() < deadline:
            # One PDF closes the window, so what else waits then is left: a PDF shown in a tab
            # comes by twice (the tab's own answer and the viewer's), and a site that stamps
            # every copy (JSTOR, 29-11-2026) made that two files. With keep_open, an address
            # that gave its PDF gives it once.
            while found and not (saved and not keep_open):
                item = found.pop(0)
                if _where(item.url) in taken:
                    continue
                own = doi_of(item.url)
                path = _save(item, window, out_dir, own or doi or "article", others)
                if path:
                    taken.add(_where(item.url))
                if path and path not in saved:
                    saved.append(path)
                    print(f"Saved: {path}")
                    if own and doi and own != doi:
                        print(f"[LIBRARY] That PDF has its own DOI, {own}, not the article's: "
                              "probably the whole book or issue.", file=sys.stderr)
            if saved and not keep_open:
                break
            pages = [p for p in window.pages if not p.is_closed()]
            if not pages:
                break
            if fetch and not fetched_at and (named := _citation_pdf(pages)):
                pdf, page_url = named
                print(f"[LIBRARY] Opening the article's PDF: {pdf.split('?')[0]}", file=sys.stderr)
                login_tab = _open_pdf(window, pdf, page_url)
                fetched_at = time.monotonic()
            elif fetch and fetched_at and not saved and time.monotonic() > fetched_at + FETCH_WAIT_S:
                print("[LIBRARY] The PDF didn't come by itself: open or download it in the window.",
                      file=sys.stderr)
                fetch = False
            # A tab on a publisher's reader, whoever opened it (you, with the "PDF" button, or
            # the address a page named): no file comes from there, so open the file itself.
            # Not while a PDF waits to be saved: /doi/pdf/ can also be the PDF itself.
            if not found and (reader := _reader_file(pages, tried)):
                file, page_url = reader
                print("[LIBRARY] That page shows the PDF in a reader: opening the file itself: "
                      f"{_where(file)}", file=sys.stderr)
                _open_pdf(window, file, page_url)
            if login_tab and time.monotonic() > fetched_at + LOGIN_WAIT_S:
                if not saved:  # a PDF that came as a download leaves its tab on the link as well
                    _close_if_refused(login_tab)
                login_tab = None
            try:
                pages[0].wait_for_timeout(250)
            except PlaywrightError:
                pass  # closed meanwhile; the next round sees it
        else:
            print(f"[LIBRARY] Closing the window after {WINDOW_TIMEOUT_S // 60} minutes.",
                  file=sys.stderr)
        try:
            ctx.add_cookies(window.cookies())
        except PlaywrightError:
            pass  # you closed the browser itself; the next run just logs in again
    finally:
        try:
            window.browser.close()
        except Exception:  # Ctrl+C stops Playwright's driver too: then there's nothing to close
            pass
    return saved, others


def _say_where(frame: Frame) -> None:
    print(f"[LIBRARY] Page: {_where(frame.url)}", file=sys.stderr)


def _where(url: str) -> str:
    """url without its query, which can hold a login ticket or a signed download link."""
    parts = urlparse(url)
    return f"{parts.netloc}{parts.path}" if parts.netloc else url


def _citation_pdf(pages: list[Page]) -> tuple[str, str] | None:
    """The PDF address an open page names, and that page's address: its citation_pdf_url tag, or
    else the file its publisher keeps for it (linked_pdf)."""
    for page in pages:
        try:
            pdf = page.evaluate(CITATION_PDF) or linked_pdf(page.url, page.evaluate(PDF_LINKS))
        except PlaywrightError:
            continue  # on its way to the next page
        if pdf:
            return pdf, page.url
    return None


def _site(url: str) -> str:
    """The publisher's host in url, which the proxy serves as www-jstor-org.utrechtuniversity…"""
    return (urlparse(url).hostname or "").removesuffix(f".{PROXY_HOST}")


def _same_doi(a: str, b: str) -> bool:
    return unquote(a).lower() == unquote(b).lower()


def reader_file(url: str) -> str | None:
    """The PDF file behind a reader page at url, on its own site; None when url is no reader, or
    is the file's own address already."""
    parts = urlparse(url)
    page = _DOI_PAGE.match(parts.path)
    if not page or page[1] not in READER_KINDS or "download=true" in parts.query:
        return None
    kind = "pdfdirect" if "wiley" in _site(url) else "pdf"
    return f"{parts.scheme}://{parts.netloc}/doi/{kind}/{page[2]}?download=true"


def linked_pdf(page_url: str, links: list[str]) -> str | None:
    """The PDF file of the article whose page is at page_url, for a page without a citation_pdf_url
    tag; links are the addresses that page links to.

    On Atypon's platform only when the page itself links to its own article's PDF or reader, as
    Zotero does: a page without that link gives no access, or isn't on that platform at all (APA's
    addresses look the same). A link to another article's PDF (a list of related articles) is not
    this article's.
    """
    here = urlparse(page_url)
    if "jstor" in _site(page_url) and (stable := _JSTOR_PAGE.match(here.path)):
        return f"{here.scheme}://{here.netloc}/stable/pdfplus/{stable[1]}.pdf?acceptTC=true"
    article = _DOI_PAGE.match(here.path)
    if not article or article[1] in READER_KINDS | FILE_KINDS:
        return None  # a reader is _reader_file's, in `open` as well
    for link in links:
        there = _DOI_PAGE.match(urlparse(link).path)
        if there and there[1] in READER_KINDS | FILE_KINDS and _same_doi(there[2], article[2]):
            return reader_file(link) or link
    return None


def _reader_file(pages: list[Page], tried: set[str]) -> tuple[str, str] | None:
    """The file behind an open reader page that wasn't opened yet, and that page's address.

    Once per file: where you have no access, the file's address sends the tab back to the reader.
    """
    for page in pages:
        file = reader_file(page.url)
        if file and file not in tried:
            tried.add(file)
            return file, page.url
    return None


def _through_proxy(url: str) -> bool:
    """Is url served by the proxy (a publisher's site comes as link-springer-com.utrechtuniversity…)?"""
    host = urlparse(url).hostname or ""
    return host == PROXY_HOST or host.endswith(f".{PROXY_HOST}")


def _open_pdf(window: BrowserContext, pdf: str, page_url: str) -> Page | None:
    """Open pdf, named by the page at page_url, in a new tab; the tab, if it took the login link.

    A page outside the proxy names an address the proxy doesn't serve (an open access site: on
    07-11-2026 MDPI's), so that tab goes there directly. A page through the proxy can name the
    publisher's own address: that one goes through the proxy's login link.
    """
    login = _through_proxy(page_url) and not _through_proxy(pdf)
    tab = window.new_page()
    try:
        tab.goto(proxy_url(pdf) if login else pdf, wait_until="commit", timeout=60_000)
    except PlaywrightError:
        pass  # a download ends the navigation; the loop saves it, or asks you to take over
    return tab if login else None


def _close_if_refused(tab: Page) -> None:
    """Close a tab still on the proxy's login link, so you stay on the article and its button.

    Only some time after opening it: right away, a link the proxy serves looks just the same.
    """
    here = urlparse(tab.url)
    if tab.is_closed() or here.hostname != PROXY_HOST or here.path != "/login":
        return
    print("[LIBRARY] UU's proxy doesn't serve that PDF's address: download it from the article's "
          "page.", file=sys.stderr)
    try:
        tab.close()
    except PlaywrightError:
        pass  # you closed it yourself


def _is_pdf(response: Response) -> bool:
    """Is response a PDF that opened in a tab or a frame? One a tab was sent as an attachment is a
    download: the page's download handler has it, and reading it here would fetch it twice."""
    content_type = response.headers.get("content-type", "")
    if response.status != 200 or content_type.split(";")[0].strip() != "application/pdf":
        return False
    attachment = response.headers.get("content-disposition", "").lower().startswith("attachment")
    return not (attachment and response.request.is_navigation_request())


def _save(item: Download | Response, window: BrowserContext, out_dir: Path, name: str,
          others: list[Path]) -> Path | None:
    """Save a download or a PDF that opened in a tab; None when it turns out not to be a PDF.

    A download that isn't a PDF is kept under its own name and added to others.
    """
    if isinstance(item, Download):
        print(f"[LIBRARY] Download: {item.suggested_filename}", file=sys.stderr)
    try:
        if isinstance(item, Download):
            data = Path(item.path()).read_bytes()
        else:
            try:
                data = item.body()
            except PlaywrightError:  # shown in Chromium's PDF viewer: fetch it once more
                data = window.request.get(item.url).body()
    except (PlaywrightError, OSError, TypeError) as err:
        print(f"[LIBRARY] Couldn't read {_where(item.url)}: {err}", file=sys.stderr)
        return None
    if data.startswith(b"%PDF"):
        return save_pdf(out_dir, data, name)
    if not isinstance(item, Download):
        print(f"[LIBRARY] Skipped {_where(item.url)}: sent as a PDF, but it's {_kind(data)}.",
              file=sys.stderr)
        return None
    own = Path(item.suggested_filename)
    path = save_file(out_dir, data, own.stem, own.suffix)
    if path not in others:
        others.append(path)
        print(f"[LIBRARY] Kept {path}: it's {_kind(data)}, not a PDF, so it isn't the article. "
              "Open the article's own PDF in the window, or close it.", file=sys.stderr)
    return None


def _kind(data: bytes) -> str:
    """What a file that isn't a PDF looks like, for the message about it."""
    size = f"{len(data) / 1e6:.1f} MB" if len(data) >= 100_000 else f"{len(data)} bytes"
    if data.startswith(b"PK"):
        return f"a ZIP archive ({size})"
    if data.lstrip()[:1] == b"<":
        return f"a web page ({size})"
    return f"a file of {size}"
