"""tentlog.nl over plain HTTP: the course search API, and the server-rendered pages read with html.parser.

tentlog keeps a daily reading limit against mass copying of its archive, so every function here
makes one request, and nothing in this service walks the archive.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests

from uu_cli import __version__, env, paths

BASE_URL = env.get("UU_TENTLOG_URL", "https://tentlog.nl").rstrip("/")
HOST = urlparse(BASE_URL).hostname
COOKIE = "tentlog_session"
CLIENT_NAME = f"uu-cli/{__version__}"
HEADERS = {"User-Agent": CLIENT_NAME}
TIMEOUT = 30


class TentlogError(Exception):
    """A request to tentlog.nl failed, or a page wasn't what the CLI expects."""


class NotLoggedIn(TentlogError):
    """The page wants a login (tentlog sent us to /login)."""


# ---- the saved login cookie ----------------------------------------------------------------

def session_file() -> Path:
    """Where the tentlog_session cookie is kept: $TENTLOG_SESSION_FILE, else next to the other state."""
    return Path(os.environ.get("TENTLOG_SESSION_FILE") or paths.STATE_PARENT / "tentlog" / "session.json")


def saved_cookie() -> str | None:
    """The saved tentlog_session value, or None."""
    try:
        return json.loads(session_file().read_text()).get(COOKIE) or None
    except (OSError, ValueError):
        return None


def save_cookie(value: str) -> Path:
    """Store the cookie owner-only; returns the file."""
    target = session_file()
    paths.write_private(target, json.dumps({COOKIE: value}))
    return target


def forget_cookie() -> bool:
    """Delete the saved cookie; False when there was none."""
    try:
        session_file().unlink()
        return True
    except FileNotFoundError:
        return False


def new_session(cookie: str | None = None) -> requests.Session:
    """A requests session that names the CLI as its client and, when given, has the login cookie."""
    s = _client()
    s.headers.update(HEADERS)
    if cookie:
        s.cookies.set(COOKIE, cookie, domain=HOST, path="/")
    return s


def _client() -> requests.Session:
    return requests.Session()


def session() -> requests.Session:
    """A session with the saved cookie, if there is one."""
    return new_session(saved_cookie())


def get(s: requests.Session, path: str, params: dict | None = None,
        login_needed: bool = False) -> requests.Response:
    """GET a path once. A server error is an error (no retry); landing on /login raises NotLoggedIn."""
    url = urljoin(BASE_URL + "/", path.lstrip("/"))
    try:
        r = s.get(url, params=params, timeout=TIMEOUT)
    except requests.RequestException as err:
        raise TentlogError(f"tentlog.nl did not answer: {err}") from err
    if login_needed and urlparse(r.url).path == "/login":
        raise NotLoggedIn(path)
    check(r, path)
    return r


def check(r: requests.Response, path: str) -> None:
    if r.status_code >= 500:
        raise TentlogError(f"tentlog.nl {path}: HTTP {r.status_code}, an error on the site's side. "
                           "Try again later.")
    if r.status_code == 404:
        raise TentlogError(f"tentlog.nl {path}: not found (HTTP 404)")
    if r.status_code == 429:
        raise TentlogError(f"tentlog.nl {path}: HTTP 429, the site's reading limit. Try again tomorrow.")
    if not 200 <= r.status_code < 300:
        raise TentlogError(f"tentlog.nl {path}: HTTP {r.status_code}")


# ---- courses -------------------------------------------------------------------------------

def search_courses(s: requests.Session, text: str) -> list[dict]:
    """/api/courses?q=text: [{code, faculty, id, name, protocols, school}, ...]."""
    r = get(s, "/api/courses", {"q": text})
    try:
        data = r.json()
    except ValueError as err:
        raise TentlogError("tentlog.nl /api/courses: the answer is not JSON") from err
    if not isinstance(data, list):
        raise TentlogError("tentlog.nl /api/courses: expected a list of courses")
    return data


def resolve_course(s: requests.Session, ref: str) -> dict:
    """A course from its code (exact match, any case) or its tentlog id.

    Codes can be all digits (201900050), so the code search goes first and a number is taken as an
    id only when no course has it as its code.
    """
    ref = ref.strip()
    found = search_courses(s, ref)
    exact = [c for c in found if str(c.get("code", "")).casefold() == ref.casefold()]
    if len(exact) == 1:
        return exact[0]
    if ref.isdigit():
        return {"id": int(ref)}
    if not found:
        raise TentlogError(f"No course with code {ref} on tentlog.")
    candidates = "\n".join(f"  {course_line(c)}" for c in (exact or found)[:15])
    raise TentlogError(f"No single course with code {ref}. Candidates:\n{candidates}\n"
                       "Give the exact code, or the id.")


def course_line(c: dict) -> str:
    """code · school · faculty · name · N protocols · id N."""
    n = c.get("protocols", 0)
    return (f"{c.get('code', '?'):<16} {c.get('school', ''):<3} {c.get('faculty', '')} · "
            f"{c.get('name', '')} · {n} protocol{'' if n == 1 else 's'} · id {c.get('id')}")


# ---- a small HTML tree ---------------------------------------------------------------------

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
        "source", "track", "wbr"}


@dataclass
class Node:
    tag: str
    attrs: dict = field(default_factory=dict)
    children: list = field(default_factory=list)  # Node or str
    parent: Node | None = None

    def iter(self):
        yield self
        for c in self.children:
            if isinstance(c, Node):
                yield from c.iter()

    def find_all(self, tag: str | None = None, **attrs) -> list[Node]:
        return [n for n in self.iter() if (tag is None or n.tag == tag)
                and all(n.attrs.get(k.replace("_", "-")) == v for k, v in attrs.items())]

    def find(self, tag: str | None = None, **attrs) -> Node | None:
        hits = self.find_all(tag, **attrs)
        return hits[0] if hits else None

    def has_class(self, name: str) -> bool:
        return name in (self.attrs.get("class") or "").split()

    def text(self) -> str:
        parts = []
        for c in self.children:
            parts.append(c.text() if isinstance(c, Node) else c)
        return "".join(parts)

    def clean_text(self) -> str:
        return re.sub(r"\s+", " ", self.text()).strip()

    def ancestor(self, *tags: str) -> Node | None:
        n = self.parent
        while n is not None and n.tag not in tags:
            n = n.parent
        return n


class _TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root")
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {k: (v if v is not None else "") for k, v in attrs}, parent=self.cur)
        self.cur.children.append(node)
        if tag not in VOID:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(Node(tag, {k: (v if v is not None else "") for k, v in attrs},
                                      parent=self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is not None and n.parent is not None:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.children.append(data)


def parse_html(page: str) -> Node:
    b = _TreeBuilder()
    b.feed(page)
    b.close()
    return b.root


def logged_in(page: str) -> bool:
    """The header shows a [log in] link to /login only when you're logged out."""
    tree = parse_html(page)
    header = tree.find("header") or tree
    nav = header.find("nav") or header
    return not any(a.attrs.get("href", "").startswith("/login") for a in nav.find_all("a"))


EXAM = re.compile(r"(\d{4}/\d{2})\s*·\s*(\S+)")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _badges(node: Node) -> tuple[str, str, str]:
    """(year, period, type) from the badges '2026/27 · P1' and 'written'."""
    year = period = kind = ""
    for b in node.find_all("span", is_="badge"):
        t = b.clean_text()
        m = EXAM.match(t)
        m = m if m and m.end() == len(t) else None
        if m:
            year, period = m.groups()
        elif t and not kind:
            kind = t
    return year, period, kind


def parse_course(page: str, course_id: int) -> dict:
    """A course page: its title, details line and the protocols it lists."""
    tree = parse_html(page)
    main = tree.find("main") or tree
    h1 = main.find("h1")
    title = h1.clean_text() if h1 else ""
    code, _, name = title.partition(" ")
    details = ""
    if h1 is not None and h1.parent is not None:
        muted = [p for p in h1.parent.find_all("p") if p.has_class("muted")]
        details = muted[0].clean_text() if muted else ""
    protocols, seen = [], set()
    for a in main.find_all("a"):
        m = re.match(r"/p/(\d+)\Z", a.attrs.get("href", ""))
        if not m or m.group(1) in seen:
            continue
        seen.add(m.group(1))
        row = a.ancestor("tr", "li", "article") or a.parent or a
        year, period, kind = _badges(row)
        date = DATE.search(row.text())
        protocols.append({"id": int(m.group(1)), "year": year, "period": period, "type": kind,
                          "added": date.group(0) if date else "", "url": f"{BASE_URL}/p/{m.group(1)}"})
    return {"id": course_id, "code": code, "name": name, "details": details,
            "url": f"{BASE_URL}/course/{course_id}", "protocols": protocols}


GATE = "Join to read the full protocol"


def parse_protocol(page: str, protocol_id: int) -> dict:
    """A protocol page: course, exam badges, the text as Markdown-like lines, and whether it's cut off."""
    tree = parse_html(page)
    article = tree.find("article") or tree.find("main") or tree
    h1 = article.find("h1")
    title = h1.clean_text() if h1 else ""
    code, _, name = title.partition(" ")
    year, period, kind = _badges(article)
    prose = next((d for d in article.find_all("div") if d.has_class("prose")), None)
    body = prose_to_text(prose) if prose is not None else ""
    added = edited = ""
    for p in article.find_all("p"):
        m = re.search(r"added (\d{4}-\d{2}-\d{2})(?:, edited (\d{4}-\d{2}-\d{2}))?", p.clean_text())
        if m:
            added, edited = m.group(1), m.group(2) or ""
    course_id = None
    crumbs = next((p for p in tree.find_all("p") if p.has_class("crumbs")), None)
    for a in (crumbs.find_all("a") if crumbs else []):
        m = re.match(r"/course/(\d+)\Z", a.attrs.get("href", ""))
        if m:
            course_id = int(m.group(1))
    return {"id": protocol_id, "code": code, "name": name, "course_id": course_id, "year": year,
            "period": period, "type": kind, "body": body, "added": added, "edited": edited,
            "gated": GATE in tree.text(), "url": f"{BASE_URL}/p/{protocol_id}"}


def prose_to_text(node: Node) -> str:
    """Rendered Markdown back to plain lines: headings as ## ..., list items as - ..., paragraphs apart."""
    out: list[str] = []

    def walk(n: Node, depth: int = 0):
        for c in n.children:
            if isinstance(c, str):
                continue
            if re.match(r"h[1-6]\Z", c.tag):
                out.extend(["", "#" * int(c.tag[1]) + " " + c.clean_text(), ""])
            elif c.tag == "li":
                own = Node("li", children=[x for x in c.children
                                           if not (isinstance(x, Node) and x.tag in ("ul", "ol"))])
                out.append("  " * depth + "- " + own.clean_text())
                for sub in c.children:
                    if isinstance(sub, Node) and sub.tag in ("ul", "ol"):
                        walk(sub, depth + 1)
            elif c.tag in ("ul", "ol"):
                walk(c, depth)
                out.append("")
            elif c.tag == "pre":
                out.extend(["```", c.text().rstrip("\n"), "```", ""])
            elif c.tag in ("p", "blockquote"):
                out.extend([("> " if c.tag == "blockquote" else "") + c.clean_text(), ""])
            else:
                walk(c, depth)

    walk(node)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


# ---- forms ---------------------------------------------------------------------------------

@dataclass
class Field:
    name: str
    type: str
    required: bool = False
    value: str = ""
    options: list = field(default_factory=list)  # [(value, label), ...] for a select or radio group
    checked: bool = True  # False for a checkbox that isn't ticked

    def as_dict(self) -> dict:
        d = {"name": self.name, "type": self.type, "required": self.required, "value": self.value}
        if self.options:
            d["options"] = [{"value": v, "label": label} for v, label in self.options]
        return d


@dataclass
class Form:
    method: str
    action: str
    fields: list

    def field(self, name: str) -> Field | None:
        return next((f for f in self.fields if f.name == name), None)


def _label_for(node: Node, tree: Node) -> str:
    wrap = node.ancestor("label")
    if wrap is not None:
        return wrap.clean_text()
    nid = node.attrs.get("id")
    lab = tree.find("label", **{"for": nid}) if nid else None
    return lab.clean_text() if lab else ""


def parse_forms(page: str, page_url: str) -> list[Form]:
    """Every POST form on a page, with its fields as served (the search box's GET form left out)."""
    tree = parse_html(page)
    forms = []
    for f in tree.find_all("form"):
        method = (f.attrs.get("method") or "get").upper()
        if method != "POST":
            continue
        fields: list[Field] = []
        for n in f.iter():
            name = n.attrs.get("name")
            if not name or n.tag not in ("input", "select", "textarea"):
                continue
            required = "required" in n.attrs
            if n.tag == "select":
                opts, value = [], ""
                for o in n.find_all("option"):
                    v = o.attrs.get("value", o.clean_text())
                    opts.append((v, o.clean_text()))
                    if "selected" in o.attrs:
                        value = v
                fields.append(Field(name, "select", required, value or (opts[0][0] if opts else ""), opts))
            elif n.tag == "textarea":
                fields.append(Field(name, "textarea", required, n.text().lstrip("\n")))
            else:
                kind = (n.attrs.get("type") or "text").lower()
                if kind in ("submit", "button", "reset", "image", "file"):
                    continue
                value = n.attrs.get("value", "on" if kind in ("radio", "checkbox") else "")
                if kind == "radio":
                    group = next((x for x in fields if x.name == name and x.type == "radio"), None)
                    if group is None:
                        group = Field(name, "radio", required, "")
                        fields.append(group)
                    group.options.append((value, _label_for(n, tree)))
                    group.required = group.required or required
                    if "checked" in n.attrs:
                        group.value = value
                else:
                    fields.append(Field(name, kind, required, value, checked=kind != "checkbox"
                                        or "checked" in n.attrs))
        forms.append(Form(method, urljoin(page_url, f.attrs.get("action") or page_url), fields))
    return forms


def protocol_form(page: str, page_url: str) -> Form:
    """The new-protocol form: the POST form with the body_md textarea (else the only POST form)."""
    forms = parse_forms(page, page_url)
    for f in forms:
        if f.field("body_md"):
            return f
    if len(forms) == 1:
        return forms[0]
    raise TentlogError(f"No protocol form on {page_url} ({len(forms)} POST forms, none with body_md).")
