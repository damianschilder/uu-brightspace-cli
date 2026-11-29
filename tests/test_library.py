"""uu library: an article through UU's library in a window, or from Elsevier's API."""

from __future__ import annotations

import json
import os
import sys
import time
from types import SimpleNamespace

import pytest

from fake_uu import ARTICLE_PDF, ISSUE_ZIP, OPEN_SITE
from uu_cli.services.brightspace.cli import main as brightspace
from uu_cli.services.library import articles, elsevier, proxy
from uu_cli.services.library.cli import main as library

DOI = "10.1016/j.knosys.2025.113564"
PDF_NAME = "10.1016_j.knosys.2025.113564.pdf"


def run(main, argv, capsys):
    with pytest.raises(SystemExit) as exc:
        main(argv)
    out, err = capsys.readouterr()
    return exc.value.code, out, err


@pytest.mark.parametrize("ref, doi", [
    (DOI, DOI),
    (f"doi:{DOI}", DOI),
    (f"https://doi.org/{DOI}", DOI),
    ("https://link.springer.com/article/10.1007/s10462-023-10512-3?x=1", "10.1007/s10462-023-10512-3"),
    (f"https://doi.org/{DOI}.", DOI),
    ("https://link.springer.com/content/pdf/10.1007/978-3-319-75553-3.pdf", "10.1007/978-3-319-75553-3"),
    ("https://www.sciencedirect.com/science/article/pii/S0950705125006100", None),
])
def test_doi_of(ref, doi):
    assert articles.doi_of(ref) == doi


def test_the_proxy_link_picks_uu_and_carries_the_article():
    assert proxy.proxy_url(articles.article_url(DOI)) == (
        f"https://utrechtuniversity.idm.oclc.org/login?auth=uushibboleth&url=https://doi.org/{DOI}")


def test_link_prints_the_library_link_without_a_screen(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    springer = "https://link.springer.com/article/10.1007/s10462-023-10512-3"

    code, out, err = run(library, ["link", DOI, springer], capsys)

    assert code == 0 and not err
    assert out.splitlines() == [
        f"https://utrechtuniversity.idm.oclc.org/login?auth=uushibboleth&url=https://doi.org/{DOI}",
        f"https://utrechtuniversity.idm.oclc.org/login?auth=uushibboleth&url={springer}",
    ]


def test_link_says_which_one_is_not_an_article(capsys):
    code, out, err = run(library, ["link", DOI, "not-a-doi"], capsys)

    assert code == 2 and "Not a DOI or a web address: not-a-doi" in err
    assert len(out.splitlines()) == 1  # the good one is still printed


def test_the_same_pdf_twice_is_one_file(tmp_path):
    first = articles.save_pdf(tmp_path, b"%PDF one", DOI)
    assert articles.save_pdf(tmp_path, b"%PDF one", DOI) == first
    assert articles.save_pdf(tmp_path, b"%PDF two", DOI).name == "10.1016_j.knosys.2025.113564-2.pdf"


# ── uu library open: the library proxy in a window ─────────────────────────────

@pytest.mark.browser
def test_open_logs_in_at_the_library_and_saves_the_pdf_you_open(window, fake_uu, state, capsys):
    code, out, err = run(library, ["open", DOI, "-o", str(state / "papers")], capsys)

    assert code == 0, err
    assert (state / "papers" / PDF_NAME).read_bytes() == ARTICLE_PDF
    assert f"Saved: {state / 'papers' / PDF_NAME}" in out
    assert fake_uu.library_links == [f"auth=uushibboleth&url=https://doi.org/{DOI}"]
    assert fake_uu.library_logins == 1 and len(fake_uu.codes) == 1  # you logged in, in the window
    assert len(window) == 1 and not window[0].browser.is_connected()


@pytest.mark.browser
def test_a_pdf_with_its_own_doi_is_named_after_it(window, fake_uu, state, capsys):
    # A chapter page that also offers the whole book, as SpringerLink does.
    fake_uu.article_pdf = "/content/pdf/10.1007/978-3-319-75553-3.pdf"

    code, out, err = run(library, ["open", "10.1007/978-3-319-75553-3_9", "-o", str(state)], capsys)

    assert code == 0, err
    assert (state / "10.1007_978-3-319-75553-3.pdf").read_bytes() == ARTICLE_PDF
    assert "its own DOI, 10.1007/978-3-319-75553-3" in err and "whole book" in err


@pytest.mark.browser
def test_open_needs_no_login_while_uus_session_lasts(window, fake_uu, state, capsys):
    run(brightspace, ["login", "--auth", "browser"], capsys)

    code, _, err = run(library, ["open", DOI, "-o", str(state / "papers")], capsys)

    assert code == 0, err
    assert len(fake_uu.codes) == 1  # only the Brightspace login asked for one
    assert fake_uu.library_logins == 1


@pytest.mark.browser
def test_the_library_session_is_kept_for_the_next_article(window, fake_uu, state, capsys):
    run(library, ["open", DOI, "-o", str(state / "papers")], capsys)

    code, _, err = run(library, ["open", DOI, "-o", str(state / "papers")], capsys)

    assert code == 0, err
    assert fake_uu.library_logins == 1  # the second run went straight to the article


@pytest.mark.browser
@pytest.mark.parametrize("window", [False], indirect=True)
def test_open_gives_up_without_a_pdf(window, fake_uu, state, monkeypatch, capsys):
    monkeypatch.setattr(proxy, "WINDOW_TIMEOUT_S", 1)

    code, _, err = run(library, ["open", DOI, "-o", str(state / "papers")], capsys)

    assert code == 1 and "No PDF saved" in err
    assert not (state / "papers").exists()
    assert len(window) == 1 and not window[0].browser.is_connected()


@pytest.mark.browser
def test_a_download_that_is_not_a_pdf_is_kept_but_is_not_the_article(window, fake_uu, state,
                                                                       monkeypatch, capsys):
    # ScienceDirect's "Download full issue": a ZIP with every article of the issue.
    fake_uu.clicks_issue = True
    monkeypatch.setattr(proxy, "WINDOW_TIMEOUT_S", 2)

    code, _, err = run(library, ["open", DOI, "-o", str(state)], capsys)

    assert code == 1 and "No PDF saved" in err
    assert (state / "issue_12.zip").read_bytes() == ISSUE_ZIP
    assert "[LIBRARY] Download: issue 12.zip" in err
    assert f"Kept {state / 'issue_12.zip'}: it's a ZIP archive (" in err


@pytest.mark.browser
def test_the_window_says_where_it_goes_but_not_the_query(window, fake_uu, state, capsys):
    fake_uu.clicks_pdf = False

    code, _, err = run(library, ["get", DOI, "-o", str(state)], capsys)

    assert code == 0, err
    assert "[LIBRARY] Page: utrechtuniversity.idm.oclc.org/article\n" in err
    assert "auth=uushibboleth" not in err  # a query can hold a login ticket or a signed link


def test_ctrl_c_is_not_hidden_by_the_window_closing(tmp_path, monkeypatch):
    # Ctrl+C stops Playwright's driver too, so closing the window fails as well; the Ctrl+C
    # must still come through, for `watch` to stop quietly.
    def interrupted(*_):
        raise KeyboardInterrupt

    def driver_gone(*_):
        raise Exception("Browser.close: Connection closed while reading from the driver")

    window = SimpleNamespace(on=lambda *_: None, new_page=interrupted,
                             browser=SimpleNamespace(close=driver_gone))
    monkeypatch.setattr(proxy.browser, "open_window", lambda ctx: window)

    with pytest.raises(KeyboardInterrupt):
        proxy.open_article(None, f"https://doi.org/{DOI}", tmp_path, DOI)


@pytest.mark.parametrize("keep_open", [False, True])
def test_a_pdf_that_comes_by_twice_is_saved_once(keep_open, tmp_path, monkeypatch):
    # A PDF shown in a tab gives two answers, the tab's and the viewer's. JSTOR stamps every copy,
    # so the two differ, and on 29-11-2026 one article became two files.
    stamps = iter([b"%PDF copy 1", b"%PDF copy 2"])
    handlers = {}

    def pdf():
        return SimpleNamespace(
            url="https://www.jstor.org/stable/pdf/747969.pdf?refreqid=x", status=200,
            headers={"content-type": "application/pdf"}, body=lambda: next(stamps),
            request=SimpleNamespace(is_navigation_request=lambda: True))

    def goto(*_, **__):
        handlers["response"](pdf())
        handlers["response"](pdf())

    def wait(_ms):
        raise KeyboardInterrupt  # with keep_open the window would stay until you close it

    page = SimpleNamespace(goto=goto, is_closed=lambda: False, wait_for_timeout=wait,
                           url="https://www.jstor.org/stable/pdf/747969.pdf")
    window = SimpleNamespace(on=handlers.__setitem__, new_page=lambda: page, pages=[page],
                             cookies=lambda: [], browser=SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(proxy.browser, "open_window", lambda ctx: window)
    ctx = SimpleNamespace(add_cookies=lambda cookies: None)

    try:
        proxy.open_article(ctx, "https://doi.org/10.2307/747969", tmp_path, "10.2307/747969",
                           keep_open=keep_open)
    except KeyboardInterrupt:
        assert keep_open

    assert [p.name for p in tmp_path.iterdir()] == ["10.2307_747969.pdf"]
    assert (tmp_path / "10.2307_747969.pdf").read_bytes() == b"%PDF copy 1"


@pytest.mark.parametrize("argv", [["open", DOI], ["get", DOI], ["watch"]])
def test_the_window_needs_a_screen(argv, monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    code, _, err = run(library, argv, capsys)

    assert code == 1 and f"`uu library {argv[0]}` needs a screen" in err


# ── uu library get: the window opens the PDF itself ────────────────────────────

@pytest.mark.browser
def test_get_opens_the_pdf_the_article_names_without_a_click(window, fake_uu, state, capsys):
    fake_uu.clicks_pdf = False

    code, out, err = run(library, ["get", DOI, "-o", str(state / "papers")], capsys)

    assert code == 0, err
    assert (state / "papers" / PDF_NAME).read_bytes() == ARTICLE_PDF
    assert f"Saved: {state / 'papers' / PDF_NAME}" in out
    assert fake_uu.library_logins == 1 and len(fake_uu.codes) == 1  # you only logged in
    assert len(window) == 1 and not window[0].browser.is_connected()


@pytest.mark.browser
def test_get_opens_a_publishers_own_pdf_address_through_the_proxy(window, fake_uu, state, capsys):
    chapter = "10.1007/978-3-319-75553-3_9"
    fake_uu.clicks_pdf = False
    fake_uu.citation_pdf_url = f"https://link.springer.com/content/pdf/{chapter}.pdf"

    code, _, err = run(library, ["get", chapter, "-o", str(state)], capsys)

    assert code == 0, err
    assert (state / "10.1007_978-3-319-75553-3_9.pdf").read_bytes() == ARTICLE_PDF
    assert fake_uu.library_links[-1] == f"auth=uushibboleth&url={fake_uu.citation_pdf_url}"
    assert not any("springer.com" in url for url in fake_uu.elsewhere)  # never past the proxy
    assert "doesn't serve that PDF's address" not in err


@pytest.mark.browser
def test_get_opens_the_pdf_of_a_site_outside_the_proxy_directly(window, fake_uu, state, capsys):
    fake_uu.clicks_pdf = False
    fake_uu.after_library_login = f"{OPEN_SITE}/article"

    code, _, err = run(library, ["get", DOI, "-o", str(state)], capsys)

    assert code == 0, err
    assert (state / PDF_NAME).read_bytes() == ARTICLE_PDF
    assert len(fake_uu.library_links) == 1  # the article's: the proxy doesn't serve that site


@pytest.mark.browser
def test_get_saves_a_link_that_is_the_pdf_itself(window, fake_uu, state, capsys):
    # A direct PDF link (16-11-2026, from a Claude box): with the library session from an earlier
    # run, the proxy's login link sends the window straight to the PDF, and a PDF sent as an
    # attachment is a download. That download ended the very first goto with "Page.goto: Download
    # is starting", and uu stopped there without saving it.
    fake_uu.clicks_pdf = False
    run(library, ["get", DOI, "-o", str(state / "first")], capsys)  # the library session
    fake_uu.pdf_as_attachment = True

    code, out, err = run(library, ["get", f"https://link.springer.com/content/pdf/{DOI}.pdf",
                                   "-o", str(state)], capsys)

    assert code == 0, err
    assert "Download is starting" not in err
    assert (state / PDF_NAME).read_bytes() == ARTICLE_PDF
    assert f"Saved: {state / PDF_NAME}" in out
    assert fake_uu.library_logins == 1  # the second run went straight to the PDF


@pytest.mark.browser
def test_get_closes_the_tab_when_the_proxy_does_not_serve_the_pdf(window, fake_uu, state, monkeypatch,
                                                                   capsys):
    fake_uu.clicks_pdf = False
    fake_uu.proxy_refuses = True
    fake_uu.citation_pdf_url = "https://journals.example.org/paper.pdf"
    monkeypatch.setattr(proxy, "FETCH_WAIT_S", 0)
    monkeypatch.setattr(proxy, "LOGIN_WAIT_S", 0.5)
    monkeypatch.setattr(proxy, "WINDOW_TIMEOUT_S", 3)
    tabs = []
    close_if_refused = proxy._close_if_refused

    def counted(tab):
        ctx = tab.context
        close_if_refused(tab)
        tabs.append(len(ctx.pages))

    monkeypatch.setattr(proxy, "_close_if_refused", counted)

    code, _, err = run(library, ["get", DOI, "-o", str(state)], capsys)

    assert code == 1 and "doesn't serve that PDF's address" in err
    assert tabs == [1]  # only the article's page, with its download button


@pytest.mark.browser
def test_get_leaves_it_to_you_when_the_page_names_no_pdf(window, fake_uu, state, capsys):
    fake_uu.citation_pdf_url = None

    code, _, err = run(library, ["get", DOI, "-o", str(state)], capsys)

    assert code == 0, err  # you clicked "View PDF"
    assert (state / PDF_NAME).exists()
    assert "Opening the article's PDF" not in err


@pytest.mark.browser
def test_get_asks_you_to_take_over_when_the_pdf_does_not_come(window, fake_uu, state, monkeypatch,
                                                               capsys):
    fake_uu.clicks_pdf = False
    fake_uu.citation_pdf_url = "/article/gone.pdf"
    monkeypatch.setattr(proxy, "FETCH_WAIT_S", 0)
    monkeypatch.setattr(proxy, "WINDOW_TIMEOUT_S", 3)

    code, _, err = run(library, ["get", DOI, "-o", str(state)], capsys)

    assert code == 1 and "No PDF saved" in err
    assert "didn't come by itself: open or download it in the window" in err


# ── a publisher whose page names no PDF, or shows it in a reader ───────────────

TF_DOI = "10.1080/0163853X.2011.594421"
TF_PDF = "10.1080_0163853X.2011.594421.pdf"
TF_FILE = f"/doi/pdf/{TF_DOI}?download=true"
TF = "https://www-tandfonline-com.utrechtuniversity.idm.oclc.org"


@pytest.mark.parametrize("url, file", [
    # A reader, and the PDF's address that sends a browser on to it.
    (f"{TF}/doi/epdf/{TF_DOI}?needAccess=true", f"{TF}{TF_FILE}"),
    (f"{TF}/doi/pdf/{TF_DOI}", f"{TF}{TF_FILE}"),
    ("https://journals.sagepub.com/doi/reader/10.1177/1050651910380372",
     "https://journals.sagepub.com/doi/pdf/10.1177/1050651910380372?download=true"),
    # A DOI with a slash of its own (Hogrefe).
    ("https://econtent.hogrefe.com/doi/epdf/10.1026/0012-1924/a000225",
     "https://econtent.hogrefe.com/doi/pdf/10.1026/0012-1924/a000225?download=true"),
    # Wiley keeps the file elsewhere, through the proxy as well.
    ("https://onlinelibrary-wiley-com.utrechtuniversity.idm.oclc.org/doi/epdf/10.1002/acp.1234",
     "https://onlinelibrary-wiley-com.utrechtuniversity.idm.oclc.org/doi/pdfdirect/10.1002/acp.1234"
     "?download=true"),
    # The file's own address, an article's page, and a site with other addresses: no reader.
    (f"{TF}{TF_FILE}", None),
    (f"{TF}/doi/full/{TF_DOI}", None),
    (f"{TF}/doi/{TF_DOI}", None),
    ("https://link.springer.com/article/10.1007/s10462-023-10512-3", None),
    ("https://www.sciencedirect.com/science/article/pii/S0950705125006100", None),
])
def test_the_file_behind_a_reader(url, file):
    assert proxy.reader_file(url) == file


@pytest.mark.parametrize("page, links, file", [
    # The page links to its own reader: the file. Another article's link doesn't count.
    (f"{TF}/doi/full/{TF_DOI}",
     [f"{TF}/doi/epdf/10.1080/another.article", f"{TF}/doi/epdf/{TF_DOI}?needAccess=true"],
     f"{TF}{TF_FILE}"),
    (f"{TF}/doi/full/{TF_DOI}", [f"{TF}/doi/epdf/10.1080/another.article"], None),
    # A link that is the file already stays as the page has it.
    ("https://dl.acm.org/doi/10.1145/3290605.3300233",
     ["https://dl.acm.org/doi/pdf/10.1145/3290605.3300233?download=true"],
     "https://dl.acm.org/doi/pdf/10.1145/3290605.3300233?download=true"),
    ("https://onlinelibrary.wiley.com/doi/full/10.1002/acp.1234",
     ["https://onlinelibrary.wiley.com/doi/pdfdirect/10.1002/acp.1234"],
     "https://onlinelibrary.wiley.com/doi/pdfdirect/10.1002/acp.1234"),
    # The same DOI, written differently in the link.
    ("https://journals.sagepub.com/doi/10.1177/0022057409189001-205",
     ["https://journals.sagepub.com/doi/pdf/10.1177/0022057409189001%2D205"],
     "https://journals.sagepub.com/doi/pdf/10.1177/0022057409189001%2D205?download=true"),
    # No link to the PDF: no access, or a site whose addresses only look the same (APA).
    (f"{TF}/doi/full/{TF_DOI}", [f"{TF}/doi/abs/{TF_DOI}"], None),
    ("https://psycnet.apa.org/doi/10.1037/0278-7393.23.1.88", [], None),
    # A reader is not an article's page: the window opens its file in `open` as well.
    (f"{TF}/doi/epdf/{TF_DOI}", [f"{TF}/doi/pdf/{TF_DOI}"], None),
    # JSTOR, by its own address and through the proxy; not for a page that isn't an article.
    ("https://www.jstor.org/stable/748198", [],
     "https://www.jstor.org/stable/pdfplus/748198.pdf?acceptTC=true"),
    ("https://www-jstor-org.utrechtuniversity.idm.oclc.org/stable/10.2307/747969", [],
     "https://www-jstor-org.utrechtuniversity.idm.oclc.org/stable/pdfplus/10.2307/747969.pdf"
     "?acceptTC=true"),
    ("https://www.jstor.org/journal/readresequar", [], None),
    ("https://www.example.org/stable/748198", [], None),
])
def test_the_pdf_of_a_page_that_names_none(page, links, file):
    assert proxy.linked_pdf(page, links) == file


@pytest.fixture
def atypon(fake_uu):
    """The article is on Atypon's platform: the proxy sends the window to /doi/full/<doi>."""
    fake_uu.after_library_login = f"https://utrechtuniversity.idm.oclc.org/doi/full/{TF_DOI}"
    return fake_uu


@pytest.mark.browser
def test_get_fetches_the_file_when_the_page_names_no_pdf(window, atypon, state, capsys):
    atypon.clicks_pdf = False

    code, out, err = run(library, ["get", TF_DOI, "-o", str(state)], capsys)

    assert code == 0, err
    assert (state / TF_PDF).read_bytes() == ARTICLE_PDF
    assert f"Saved: {state / TF_PDF}" in out
    assert atypon.doi_pages == [f"/doi/full/{TF_DOI}", TF_FILE]  # no reader, no other article
    assert ("Opening the article's PDF: "
            f"https://utrechtuniversity.idm.oclc.org/doi/pdf/{TF_DOI}\n") in err
    assert "sent as a PDF, but" not in err  # the download is read once, not fetched again


@pytest.mark.browser
def test_open_fetches_the_file_when_your_click_opens_a_reader(window, atypon, state, capsys):
    code, out, err = run(library, ["open", TF_DOI, "-o", str(state)], capsys)

    assert code == 0, err
    assert (state / TF_PDF).read_bytes() == ARTICLE_PDF
    assert atypon.doi_pages == [f"/doi/full/{TF_DOI}", f"/doi/epdf/{TF_DOI}?needAccess=true", TF_FILE]
    assert "shows the PDF in a reader: opening the file itself" in err


@pytest.mark.browser
def test_open_leaves_the_article_page_to_you(window, atypon, state, monkeypatch, capsys):
    # `open` fetches nothing by itself: only your click on "PDF" leads to the file.
    atypon.clicks_pdf = False
    monkeypatch.setattr(proxy, "WINDOW_TIMEOUT_S", 2)

    code, _, err = run(library, ["open", TF_DOI, "-o", str(state)], capsys)

    assert code == 1 and "No PDF saved" in err
    assert atypon.doi_pages == [f"/doi/full/{TF_DOI}"]


@pytest.mark.browser
def test_get_guesses_no_file_the_page_does_not_link(window, atypon, state, monkeypatch, capsys):
    # No "PDF" button: you have no access there, and the file's address would be a guess.
    atypon.doi_pdf_link = False
    monkeypatch.setattr(proxy, "WINDOW_TIMEOUT_S", 2)

    code, _, err = run(library, ["get", TF_DOI, "-o", str(state)], capsys)

    assert code == 1 and "No PDF saved" in err
    assert atypon.doi_pages == [f"/doi/full/{TF_DOI}"]
    assert "Opening the article's PDF" not in err


@pytest.mark.browser
def test_a_file_that_sends_you_back_to_the_reader_is_opened_once(window, atypon, state, monkeypatch,
                                                                 capsys):
    atypon.doi_file_refused = True
    monkeypatch.setattr(proxy, "WINDOW_TIMEOUT_S", 4)

    code, _, err = run(library, ["open", TF_DOI, "-o", str(state)], capsys)

    assert code == 1 and "No PDF saved" in err
    assert atypon.doi_pages.count(TF_FILE) == 1


# ── uu library watch: get, for every DOI added to a list ───────────────────────

CHAPTER = "10.1007/978-3-319-75553-3_9"


@pytest.fixture
def wanted(state, monkeypatch):
    """Write the watch list in state, as written long enough ago for watch to read it."""
    monkeypatch.setattr("uu_cli.services.library.cli.WATCH_POLL_S", 0.05)
    monkeypatch.setattr("uu_cli.services.library.cli.WATCH_PAUSE_S", 0)

    def write(*lines: str):
        path = state / "wanted.txt"
        path.write_text("".join(f"{line}\n" for line in lines))
        os.utime(path, (time.time() - 5, time.time() - 5))
    return write


@pytest.mark.browser
def test_watch_fetches_what_is_added_to_its_list_and_logs_it(window, fake_uu, state, wanted, capsys):
    fake_uu.clicks_pdf = False
    wanted("# for chapter 2", "see Thimm's paper", f"https://doi.org/{DOI}")

    code, _, err = run(library, ["watch", "-o", str(state), "--max", "1"], capsys)

    assert code == 0, err
    assert (state / PDF_NAME).read_bytes() == ARTICLE_PDF
    assert (state / "watch.log").read_text() == (
        f"see Thimm's paper\tnot a DOI\n{DOI}\t{(state / PDF_NAME).resolve()}\n")
    assert len(window) == 1 and not window[0].browser.is_connected()
    assert "[WATCH] 1/2 see Thimm's paper: not a DOI" in err
    assert f"[WATCH] 2/2 {DOI}" in err
    assert f"[WATCH] Done: 1 of 2 with a PDF; {state / 'watch.log'} has each result.\n" in err
    assert "the most for one run" not in err  # nothing was left over


@pytest.mark.browser
def test_watch_says_when_max_leaves_some_for_the_next_run(window, fake_uu, state, wanted, capsys):
    fake_uu.clicks_pdf = False
    wanted(DOI, CHAPTER)

    code, _, err = run(library, ["watch", "-o", str(state), "--max", "1"], capsys)

    assert code == 0, err
    assert f"[WATCH] 1/2 {DOI}" in err
    assert "the most for one run (--max): start it again for more" in err
    assert "Done" not in err


@pytest.mark.browser
def test_watch_shows_a_list_line_without_its_control_characters(window, fake_uu, state, wanted,
                                                                capsys):
    wanted("look up \x1b[31mthis\x1b[0m one", DOI)
    fake_uu.clicks_pdf = False

    code, _, err = run(library, ["watch", "-o", str(state), "--max", "1"], capsys)

    assert code == 0, err
    assert "[WATCH] 1/2 look up ?[31mthis?[0m one: not a DOI" in err
    assert "\x1b" not in err


@pytest.mark.browser
def test_watch_skips_what_its_log_already_has(window, fake_uu, state, wanted, capsys):
    fake_uu.clicks_pdf = False
    (state / "watch.log").write_text(f"{DOI}\tno PDF\n")
    wanted(DOI.upper(), CHAPTER)

    code, _, err = run(library, ["watch", "-o", str(state), "--max", "1"], capsys)

    assert code == 0, err
    assert fake_uu.library_links == [f"auth=uushibboleth&url=https://doi.org/{CHAPTER}"]
    assert (state / "watch.log").read_text().splitlines()[-1].startswith(f"{CHAPTER}\t")


@pytest.mark.browser
def test_watch_opens_only_a_dois_own_link(window, fake_uu, state, wanted, capsys):
    fake_uu.clicks_pdf = False
    wanted(f"https://elsewhere.example/{DOI}?go=1")

    code, _, err = run(library, ["watch", "-o", str(state), "--max", "1"], capsys)

    assert code == 0, err
    assert fake_uu.library_links == [f"auth=uushibboleth&url=https://doi.org/{DOI}"]
    assert not any("elsewhere.example" in url for url in fake_uu.elsewhere)


@pytest.mark.browser
def test_watch_logs_a_window_without_a_pdf(window, fake_uu, state, wanted, monkeypatch, capsys):
    fake_uu.clicks_pdf = False
    fake_uu.citation_pdf_url = None
    monkeypatch.setattr(proxy, "WINDOW_TIMEOUT_S", 1)
    wanted(DOI)

    code, _, err = run(library, ["watch", "-o", str(state), "--max", "1"], capsys)

    assert code == 0, err
    assert (state / "watch.log").read_text() == f"{DOI}\tno PDF\n"


@pytest.mark.browser
def test_watch_logs_what_it_kept_when_no_pdf_came(window, fake_uu, state, wanted, monkeypatch,
                                                  capsys):
    fake_uu.clicks_issue = True
    fake_uu.citation_pdf_url = None
    monkeypatch.setattr(proxy, "WINDOW_TIMEOUT_S", 2)
    wanted(DOI)

    code, _, err = run(library, ["watch", "-o", str(state), "--max", "1"], capsys)

    assert code == 0, err
    assert (state / "watch.log").read_text() == (
        f"{DOI}\tno PDF; kept {(state / 'issue_12.zip').resolve()}\n")


# ── uu library elsevier: Elsevier's API ────────────────────────────────────────

@pytest.fixture
def api(monkeypatch):
    """Elsevier's API: answers maps a url prefix to (status, headers, body); calls lists requests."""
    api = SimpleNamespace(calls=[], answers={
        f"{elsevier.API}/entitlement/doi/": (200, {}, json.dumps(
            {"entitlement-response": {"document-entitlement": {"entitled": True}}}).encode()),
        f"{elsevier.API}/doi/": (200, {"content-type": "application/pdf"}, ARTICLE_PDF),
    })

    def get(url, headers):
        api.calls.append((url, headers))
        return next(answer for prefix, answer in api.answers.items() if url.startswith(prefix))

    monkeypatch.setattr(elsevier, "_get", get)
    monkeypatch.setattr("uu_cli.services.library.cli.PAUSE_S", 0)
    monkeypatch.setenv("ELSEVIER_API_KEY", "k3y")
    return api


def test_elsevier_saves_the_pdf(api, state, capsys):
    code, out, err = run(library, ["elsevier", f"https://doi.org/{DOI}", "-o", str(state)], capsys)

    assert code == 0, err
    assert (state / PDF_NAME).read_bytes() == ARTICLE_PDF
    assert [url for url, _ in api.calls] == [f"{elsevier.API}/entitlement/doi/{DOI}",
                                             f"{elsevier.API}/doi/{DOI}"]
    assert all(headers["X-ELS-APIKey"] == "k3y" for _, headers in api.calls)


def test_elsevier_stops_when_you_have_no_access(api, state, capsys):
    api.answers[f"{elsevier.API}/entitlement/doi/"] = (200, {}, json.dumps(
        {"entitlement-response": {"document-entitlement": {"entitled": False}}}).encode())

    code, _, err = run(library, ["elsevier", DOI, "-o", str(state)], capsys)

    assert code == 1 and "eduroam" in err and "uu library open" in err
    assert len(api.calls) == 1  # no PDF requested
    assert not (state / PDF_NAME).exists()


def test_elsevier_follows_a_redirect_without_the_key(api, state, capsys):
    api.answers[f"{elsevier.API}/doi/"] = (303, {"location": "https://cdn.example/x.pdf"}, b"")
    api.answers["https://cdn.example/"] = (200, {"content-type": "application/pdf"}, ARTICLE_PDF)

    code, _, err = run(library, ["elsevier", DOI, "-o", str(state)], capsys)

    assert code == 0, err
    url, headers = api.calls[-1]
    assert url == "https://cdn.example/x.pdf" and "X-ELS-APIKey" not in headers


def test_elsevier_says_what_a_refusal_means(api, state, capsys):
    api.answers[f"{elsevier.API}/entitlement/doi/"] = (401, {}, b"")
    api.answers[f"{elsevier.API}/doi/"] = (401, {}, b"")

    code, _, err = run(library, ["elsevier", DOI, "-o", str(state)], capsys)

    assert code == 1 and "ELSEVIER_API_KEY" in err


def test_elsevier_needs_a_key(capsys):
    code, _, err = run(library, ["elsevier", DOI], capsys)

    assert code == 1 and "ELSEVIER_API_KEY" in err and "dev.elsevier.com" in err
