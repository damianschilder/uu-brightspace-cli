"""uu tentlog against canned pages, no network.

The logged-out pages are trimmed copies of tentlog.nl as served on 12-11-2026. The logged-in
header and a course with protocols are INVENTED, in the site's style. The /new form has the real
form's fields, types and options as `uu tentlog form` printed them on 12-11-2026; its markup
around them is a guess.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import types
from urllib.parse import urlencode, urlparse

import pytest
import requests

from uu_cli.services.tentlog import api, commands
from uu_cli.services.tentlog.cli import main as tentlog

SEARCH_ADAPTIVE = json.dumps([
    {"code": "INFOMAIS", "faculty": "Science", "id": 2290, "name": "Adaptive interactive systems",
     "protocols": 0, "school": "UU"},
    {"code": "OOBA-T4OOM-23", "faculty": "Education", "id": 8645,
     "name": "Adaptive Education for Language, Maths and Pedagogy", "protocols": 0, "school": "HU"},
    {"code": "INFOB2IAS", "faculty": "Science", "id": 2249, "name": "Introduction to adaptive systems",
     "protocols": 0, "school": "UU"},
])
SEARCH_INFOMAIS = json.dumps([json.loads(SEARCH_ADAPTIVE)[0]])

HEAD_OUT = """<!doctype html><html lang="en"><head><title>tentlog</title></head><body>
  <header class="top">
    <a href="/" class="brand"><span is-="badge">tentlog</span></a>
    <nav>
      <a href="/login?next=/?">[log in]</a>
    </nav>
    <form method="get" action="/search" class="searchbar">
      <label for="q">search&gt;</label>
      <input id="q" name="q" type="search" value="" placeholder="course code, name or topic">
    </form>
  </header>
  <main>"""
# INVENTED: the header of a logged-in page.
HEAD_IN = HEAD_OUT.replace('<a href="/login?next=/?">[log in]</a>',
                           '<a href="/new">[+ write]</a> <a href="/account">[account]</a>')
FOOT = """</main><footer><p>tentlog · <a href="/feedback?from=/">feedback</a></p></footer></body></html>"""

HOME_OUT = HEAD_OUT + """
<section box-="double" class="gate"><h1>What was on last year's exam?</h1>
  <p>Browse freely. <a href="/login">How do I get in?</a></p></section>""" + FOOT
HOME_IN = HEAD_IN + "<section><h1>What was on last year's exam?</h1></section>" + FOOT

COURSE_2290 = HEAD_OUT + """
<p class="crumbs"><a href="/">~</a> /
  UU / <a href="/faculty/5">Science</a> / INFOMAIS</p>
<section box-="round">
  <h1>INFOMAIS Adaptive interactive systems</h1>
  <p class="muted">M (Master) · 7.5 EC</p>
  <p><a href="/login?next=/course/2290">[log in to add a protocol]</a></p>
</section>
<section box-="round" shear-="top" id="rating" class="ratings">
  <span is-="badge" variant-="background0">student ratings</span>
  <p class="muted">No ratings yet.</p>
</section>
<section box-="round">
  <p>No protocols for INFOMAIS yet. Be the hero the next group needs:
    <a href="/login?next=/new?course%3D2290">log in and write the first one</a>.</p>
</section>""" + FOOT

# INVENTED: a course page with two protocols, rows as on the home page's "recently added" table.
COURSE_2308 = HEAD_OUT + """
<section box-="round"><h1>INFOMDIS Data intensive systems</h1>
  <p class="muted">M (Master) · 7.5 EC</p></section>
<section box-="round"><table><tbody>
<tr><td><a href="/p/2">#2</a></td>
  <td><span is-="badge" variant-="background2">2026/27 · P1</span>
<span is-="badge" variant-="background1">written</span></td>
  <td class="muted">2026-11-11</td></tr>
<tr><td><a href="/p/7">#7</a></td>
  <td><span is-="badge" variant-="background2">2025/26 · P3</span>
<span is-="badge" variant-="background1">resit</span></td>
  <td class="muted">2026-04-02</td></tr>
</tbody></table></section>""" + FOOT

P2 = HEAD_OUT + """
<p class="crumbs"><a href="/">~</a> /
  <a href="/course/2308">INFOMDIS</a> / #2</p>
<article box-="round">
  <h1>INFOMDIS Data intensive systems</h1>
  <p><span is-="badge" variant-="background2">2026/27 · P1</span>
<span is-="badge" variant-="background1">written</span> </p>
  <span is-="separator"></span>
  <div class="prose preview"><p>All questions MC unless specified otherwise, aprox. three questions are missing</p>
<h2>Q1: What does BASE stand for?</h2>
<ul>
<li>Free text answer</li>
</ul>
</div>
  <div box-="double" class="gate">
    <p><strong>Join to read the full protocol.</strong></p>
    <p class="muted">tentlog is invite only for now: ask a fellow student for their invite link.</p>
  </div>
  <span is-="separator"></span>
  <p class="muted">added 2026-11-11, edited 2026-11-11</p>
</article>""" + FOOT

LOGIN_PAGE = HEAD_OUT + "<section><h1>Invite only, for now</h1></section>" + FOOT

# The /new form: fields, types and options as on the real form (12-11-2026); the markup is a guess.
NEW_FORM = HEAD_IN + """
<section box-="round"><h1>write a protocol</h1>
  <form method="post" class="stack">
    <input type="hidden" name="csrf_token" value="tok-123456">
    <input type="hidden" name="course_id" value="2290">
    <select name="academic_year" required>
      <option value="2026/27" selected>2026/27</option>
      <option value="2025/26">2025/26</option>
    </select>
    <select name="period" required>
      <option value="1" selected>1</option><option value="2">2</option><option value="3">3</option>
      <option value="4">4</option><option value="summer">summer</option>
    </select>
    <select name="kind" required>
      <option value="written" selected>written</option><option value="oral">oral</option>
      <option value="other">other</option>
    </select>
    <select name="attempt" required>
      <option value="regular" selected>regular</option><option value="resit">resit</option>
    </select>
    <div data-md-editor data-preview-url="/preview">
      <textarea name="body_md" required></textarea>
    </div>
    <button type="submit">publish</button>
  </form>
</section>""" + FOOT

# /p/<id>/edit: the same form, filled in as saved, plus a delete form (as on tentlog, 12-11-2026).
EDIT_FORM = (NEW_FORM
             .replace('<option value="1" selected>1</option><option value="2">2</option>',
                      '<option value="1">1</option><option value="2" selected>2</option>')
             .replace('<textarea name="body_md" required></textarea>',
                      '<textarea name="body_md" required>## Question 1: old text</textarea>')
             .replace("</section>", '<form method="post" action="/p/3/delete" class="danger">'
                      '<input type="hidden" name="csrf_token" value="tok-123456">'
                      '<button type="submit">delete</button></form></section>'))

LOGGED_OUT = {"/": HOME_OUT, "/login": LOGIN_PAGE}


class Response:
    def __init__(self, url, status=200, text=""):
        self.url, self.status_code, self.text = url, status, text

    def json(self):
        return json.loads(self.text)


class FakeSite:
    """tentlog's pages by path; records every request; a request with the right cookie is logged in."""

    def __init__(self, pages: dict, cookie: str = "s3cret-value"):
        self.pages, self.cookie, self.requests, self.posts = pages, cookie, [], []
        self.invites: dict[str, str] = {}

    def session(self):
        site = self
        s = types.SimpleNamespace(headers={}, cookies=requests.cookies.RequestsCookieJar())

        def answer(method, url, params=None, data=None, **kw):
            path = urlparse(url).path + (f"?{urlparse(url).query}" if urlparse(url).query else "")
            if params:
                path += "?" + urlencode(params)
            site.requests.append((method, path, dict(s.headers)))
            logged = s.cookies.get(api.COOKIE) == site.cookie
            if method == "POST":
                site.posts.append((url, data))
                if url.endswith("/edit"):  # a saved edit lands on the protocol itself
                    return Response(url[:-len("/edit")])
                return Response(api.BASE_URL + "/p/42/thanks")  # where tentlog lands after a new protocol
            if path in site.invites:
                s.cookies.set(api.COOKIE, site.invites[path], domain=api.HOST, path="/")
                return Response(api.BASE_URL + "/")
            page = site.pages.get(path)
            if logged and path == "/":
                page = HOME_IN
            if path.startswith("/new") and not logged:
                return Response(api.BASE_URL + "/login", 200, LOGIN_PAGE)
            if isinstance(page, int):
                return Response(api.BASE_URL + path, page, "Internal Server Error")
            if isinstance(page, tuple):  # (status, body)
                return Response(api.BASE_URL + path, *page)
            if page is None:
                return Response(api.BASE_URL + path, 404, "not found")
            return Response(api.BASE_URL + path, 200, page)

        s.get = lambda url, params=None, **kw: answer("GET", url, params)
        s.post = lambda url, data=None, **kw: answer("POST", url, data=data)
        return s


@pytest.fixture
def site(monkeypatch, tmp_path):
    fake = FakeSite({
        "/api/courses?q=adaptive": SEARCH_ADAPTIVE,
        "/api/courses?q=INFOMAIS": SEARCH_INFOMAIS,
        "/api/courses?q=infomais": SEARCH_INFOMAIS,
        "/api/courses?q=INFOMDIS": json.dumps([{"code": "INFOMDIS", "id": 2308, "name": "Data intensive "
                                               "systems", "faculty": "Science", "school": "UU",
                                               "protocols": 2}]),
        "/api/courses?q=2308": "[]",
        "/api/courses?q=nothing": "[]",
        "/course/2290": COURSE_2290,
        "/course/2308": COURSE_2308,
        "/p/2": P2,
        "/p/9": 500,
        "/new?course=2290": NEW_FORM,
        "/new?course=2308": NEW_FORM,
        "/new": NEW_FORM,
        "/p/3/edit": EDIT_FORM,
        **LOGGED_OUT,
    })
    monkeypatch.setattr(api, "_client", fake.session)
    monkeypatch.setenv("UU_TENTLOG_SESSION_FILE", str(tmp_path / "tentlog-session.json"))
    return fake


def run(argv, capsys):
    with pytest.raises(SystemExit) as exc:
        tentlog(argv)
    out, err = capsys.readouterr()
    return exc.value.code, out, err


def logged_in(site):
    api.save_cookie(site.cookie)


# ---- reading ----

def test_search_prints_each_course_with_its_id(site, capsys):
    code, out, _ = run(["search", "adaptive"], capsys)

    assert code == 0
    assert "INFOMAIS" in out and "Adaptive interactive systems" in out and "id 2290" in out
    assert "HU" in out and "Education" in out and "0 protocols" in out
    assert site.requests == [("GET", "/api/courses?q=adaptive", api.HEADERS)]
    assert api.CLIENT_NAME.startswith("uu-cli/")


def test_search_json(site, capsys):
    code, out, _ = run(["search", "adaptive", "--json"], capsys)

    assert code == 0 and [c["id"] for c in json.loads(out)] == [2290, 8645, 2249]


def test_a_code_resolves_to_its_id_only_on_an_exact_match(site):
    s = api.session()
    assert api.resolve_course(s, "infomais")["id"] == 2290
    assert api.resolve_course(s, "2308") == {"id": 2308}  # no course has it as a code: an id
    with pytest.raises(api.TentlogError, match="Candidates:(.|\n)*INFOB2IAS"):
        api.resolve_course(s, "adaptive")
    with pytest.raises(api.TentlogError, match="No course with code nothing"):
        api.resolve_course(s, "nothing")


def test_course_without_protocols(site, capsys):
    code, out, _ = run(["course", "INFOMAIS"], capsys)

    assert code == 0
    assert "INFOMAIS Adaptive interactive systems" in out
    assert "M (Master) · 7.5 EC" in out and "No protocols yet." in out


def test_course_page_lists_protocols(site, capsys):
    code, out, _ = run(["course", "INFOMDIS", "--json"], capsys)

    assert code == 0
    course = json.loads(out)
    assert course["code"] == "INFOMDIS" and course["name"] == "Data intensive systems"
    assert course["protocols"] == [
        {"id": 2, "year": "2026/27", "period": "P1", "type": "written", "added": "2026-11-11",
         "url": f"{api.BASE_URL}/p/2"},
        {"id": 7, "year": "2025/26", "period": "P3", "type": "resit", "added": "2026-04-02",
         "url": f"{api.BASE_URL}/p/7"}]


def test_course_list_as_text(site, capsys):
    _, out, _ = run(["course", "2308"], capsys)

    assert "#2" in out and "2026/27 · P1 · written" in out and "added 2026-11-11" in out


def test_show_protocol_behind_the_gate(site, capsys):
    code, out, _ = run(["show", "2"], capsys)

    assert code == 0
    assert out.splitlines()[:2] == ["INFOMDIS Data intensive systems", "2026/27 · P1 · written"]
    assert "## Q1: What does BASE stand for?" in out and "- Free text answer" in out
    assert "`uu tentlog login` gives the full text" in out
    assert "added 2026-11-11, edited 2026-11-11" in out


def test_show_json(site, capsys):
    _, out, _ = run(["show", "2", "--json"], capsys)

    p = json.loads(out)
    assert p["gated"] is True and p["course_id"] == 2308 and p["type"] == "written"
    assert p["body"].startswith("All questions MC")


def test_a_server_error_is_one_clear_error(site, capsys):
    code, _, err = run(["show", "9"], capsys)

    assert code == 1 and "HTTP 500" in err and "Try again later" in err
    assert len(site.requests) == 1  # no retry


# ---- logging in ----

def test_login_with_the_cookie_keeps_it_owner_only_and_never_prints_it(site, monkeypatch, capsys):
    monkeypatch.setattr("getpass.getpass", lambda prompt="": f"{api.COOKIE}={site.cookie}")

    code, out, err = run(["login"], capsys)

    assert code == 0 and "logged in" in out
    target = api.session_file()
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o600
    assert json.loads(target.read_text()) == {api.COOKIE: site.cookie}
    assert site.cookie not in out + err
    assert "Application or Storage → Cookies" in err


def test_a_wrong_cookie_says_so(site, monkeypatch, capsys):
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "expired")

    code, out, err = run(["login"], capsys)

    assert code == 1 and "the cookie did not log in" in err and "expired" not in out + err


def test_login_through_an_invite_link(site, capsys):
    site.invites["/invite/abc"] = site.cookie

    code, out, err = run(["login", "--invite", f"{api.BASE_URL}/invite/abc"], capsys)

    assert code == 0 and "logged in" in out and site.cookie not in out + err
    assert api.saved_cookie() == site.cookie


def test_a_full_invite_link_says_why(site, capsys):
    # As tentlog answered on 12-11-2026 for a used-up link: a 404 with its own explanation.
    site.pages["/i/full"] = (404, "<html><body><nav><a href='/login'>log in</a></nav><main><h1>This link is full</h1>"
                                  "<p>This invite link isn't taking new people right now.</p></main></body></html>")

    code, _, err = run(["login", "--invite", f"{api.BASE_URL}/i/full"], capsys)

    assert code == 1 and "This link is full" in err and api.saved_cookie() is None


def test_invite_link_elsewhere_is_refused(site, capsys):
    code, _, err = run(["login", "--invite", "https://example.org/invite/abc"], capsys)

    assert code == 1 and "invite link starts with" in err and site.requests == []


def test_login_help_says_an_invite_makes_a_new_account(capsys):
    code, out, _ = run(["login", "--help"], capsys)

    assert code == 0 and "makes a new account" in out and "tentlog_session" in out


def test_status_and_logout(site, capsys):
    assert run(["status"], capsys)[0] == 1
    logged_in(site)
    code, out, _ = run(["status"], capsys)
    assert code == 0 and out.strip() == "logged in"

    code, out, _ = run(["logout"], capsys)
    assert code == 0 and "Deleted" in out and not api.session_file().exists()


# ---- the form and a new protocol ----

def test_form_lists_every_field_and_option(site, capsys):
    logged_in(site)

    code, out, _ = run(["form", "--course", "INFOMAIS"], capsys)

    assert code == 0
    assert out.splitlines()[0] == f"POST {api.BASE_URL}/new?course=2290"
    assert "course_id" in out and "hidden  value='2290'" in out
    assert "kind" in out and "select required" in out and "'oral'" in out and "'resit'" in out
    assert "body_md" in out and "textarea required" in out
    assert "tok-123456" not in out  # the token is shown as "as served"


def test_form_needs_a_login(site, capsys):
    code, _, err = run(["form"], capsys)

    assert code == 1 and "uu tentlog login" in err


def test_form_json(site, capsys):
    logged_in(site)
    _, out, _ = run(["form", "--json"], capsys)

    fields = {f["name"]: f for f in json.loads(out)["fields"]}
    assert fields["period"]["options"][-1] == {"value": "summer", "label": "summer"}
    assert fields["kind"]["value"] == "written" and fields["csrf_token"]["type"] == "hidden"


@pytest.mark.parametrize("period", ["P3", "period 3", "3"])
def test_new_fills_the_form(site, period):
    form = api.protocol_form(NEW_FORM, api.BASE_URL + "/new?course=2290")
    data, problems = commands.fill_form(form, "## Question 1: joins\n...", {"id": 2290, "code": "INFOMAIS"},
                                        "2025/26", period, "oral", {})

    assert problems == []
    assert data == {"csrf_token": "tok-123456", "course_id": "2290", "academic_year": "2025/26",
                    "period": "3", "kind": "oral", "attempt": "regular",
                    "body_md": "## Question 1: joins\n..."}


def test_new_dry_run_sends_nothing(site, tmp_path, capsys):
    logged_in(site)
    md = tmp_path / "p.md"
    md.write_text("## Question 1: indexes\n" + "B-trees and hashing, compared at length. " * 5)

    code, out, err = run(["new", "--course", "INFOMAIS", "--file", str(md), "--period", "P1", "--dry-run"],
                         capsys)

    assert code == 0, err
    assert out.splitlines()[0] == f"POST {api.BASE_URL}/new?course=2290"
    assert "course_id            '2290'" in out and "kind                 'written'" in out
    assert "period               '1'" in out and "attempt              'regular'" in out
    assert "characters)" in out and "nothing sent" in out
    assert site.posts == []


def test_new_without_a_mappable_value_stops_and_lists_the_fields(site, tmp_path, capsys):
    logged_in(site)
    md = tmp_path / "p.md"
    md.write_text("## Question 1: x\nsomething")

    code, out, err = run(["new", "--course", "INFOMAIS", "--file", str(md), "--period", "P9"], capsys)

    assert code == 1
    assert "period: none of its options is 'P9'" in err
    assert "--field name=value" in err and "'summer'" in err
    assert site.posts == []


def test_new_field_overrides_and_submits(site, tmp_path, capsys):
    logged_in(site)
    md = tmp_path / "p.md"
    md.write_text("## Question 1: x\nsomething")

    code, out, err = run(["new", "--course", "INFOMAIS", "--file", str(md), "--field", "period=summer",
                          "--resit"], capsys)

    assert code == 0, err
    assert out.strip() == f"{api.BASE_URL}/p/42"
    (url, data), = site.posts
    assert url == f"{api.BASE_URL}/new?course=2290"
    assert data["period"] == "summer" and data["attempt"] == "resit" and data["csrf_token"] == "tok-123456"
    assert data["body_md"] == "## Question 1: x\nsomething"


def test_new_help_says_who_not_to_name(capsys):
    _, out, _ = run(["new", "--help"], capsys)

    assert "must not name lecturers, examiners or students" in out


def test_academic_year():
    import datetime as dt
    assert commands.academic_year(dt.date(2026, 11, 12)) == "2026/27"
    assert commands.academic_year(dt.date(2027, 8, 31)) == "2026/27"
    assert commands.academic_year(dt.date(2027, 9, 1)) == "2027/28"


def test_logged_in_reads_the_header_only():
    assert api.logged_in(HOME_IN) and not api.logged_in(HOME_OUT)
    assert not api.logged_in(P2)


def test_edit_replaces_the_text_and_keeps_the_rest(site, tmp_path, capsys):
    logged_in(site)
    md = tmp_path / "p.md"
    md.write_text("## Question 1: new text")

    code, out, err = run(["edit", "3", "--file", str(md)], capsys)

    assert code == 0, err
    assert out.strip() == f"{api.BASE_URL}/p/3"
    (url, data), = site.posts  # the edit form, not the delete form
    assert url == f"{api.BASE_URL}/p/3/edit"
    assert data == {"csrf_token": "tok-123456", "course_id": "2290", "academic_year": "2026/27",
                    "period": "2", "kind": "written", "attempt": "regular",
                    "body_md": "## Question 1: new text"}


def test_edit_dry_run_and_a_changed_period(site, tmp_path, capsys):
    logged_in(site)
    md = tmp_path / "p.md"
    md.write_text("## Question 1: new text")

    code, out, _ = run(["edit", "3", "--file", str(md), "--period", "P1", "--dry-run"], capsys)

    assert code == 0 and "period               '1'" in out and "nothing sent" in out
    assert site.posts == []


def test_uu_routes_tentlog():
    from uu_cli import cli
    assert cli.SERVICES["tentlog"][0] == "uu_cli.services.tentlog.cli"
    assert "tentlog" not in cli.LOGINS
    assert sys.modules  # imported without a browser
