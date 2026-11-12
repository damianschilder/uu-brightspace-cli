"""tentlog commands: search, course, show, login, logout, status, form, new.

No command reads more than the one course or protocol asked for: tentlog keeps a daily reading
limit to prevent mass copying of its archive.
"""

from __future__ import annotations

import datetime as _dt
import getpass
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

from uu_cli.services.tentlog import api
from uu_cli.services.tentlog.api import BASE_URL, TentlogError


def _print_json(data) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


# ---- reading -------------------------------------------------------------------------------

def cmd_search(args) -> int:
    """Courses whose code or name matches the text."""
    courses = api.search_courses(api.session(), args.text)
    if args.json:
        _print_json(courses)
        return 0
    if not courses:
        print("No courses found.")
        return 0
    for c in courses:
        print(api.course_line(c))
    return 0


def cmd_course(args) -> int:
    """One course and the protocols on its page."""
    s = api.session()
    found = api.resolve_course(s, args.course)
    page = api.get(s, f"/course/{found['id']}")
    course = api.parse_course(page.text, found["id"])
    for key in ("school", "faculty"):
        if key in found:
            course[key] = found[key]
    if args.json:
        _print_json(course)
        return 0
    print(f"{course['code']} {course['name']}".strip())
    where = " · ".join(x for x in (course.get("school"), course.get("faculty"), course["details"]) if x)
    if where:
        print(where)
    print(course["url"])
    if not course["protocols"]:
        print("\nNo protocols yet.")
        return 0
    print()
    for p in course["protocols"]:
        exam = " · ".join(x for x in (p["year"], p["period"], p["type"]) if x)
        added = f"added {p['added']}" if p["added"] else ""
        print(f"#{p['id']:<6} {exam:<24} {added:<17} {p['url']}")
    return 0


def cmd_show(args) -> int:
    """One protocol as text; logged out, tentlog shows only its first lines."""
    page = api.get(api.session(), f"/p/{args.id}")
    p = api.parse_protocol(page.text, args.id)
    if args.json:
        _print_json(p)
        return 0
    print(f"{p['code']} {p['name']}".strip())
    exam = " · ".join(x for x in (p["year"], p["period"], p["type"]) if x)
    if exam:
        print(exam)
    print(p["url"])
    if p["body"]:
        print(f"\n{p['body']}")
    if p["gated"]:
        print("\n[Only the first lines: tentlog shows the full protocol to members. "
              "`uu tentlog login` gives the full text.]")
    dates = ", ".join(x for x in (p["added"] and f"added {p['added']}", p["edited"] and f"edited {p['edited']}") if x)
    if dates:
        print(f"\n{dates}")
    return 0


# ---- logging in ----------------------------------------------------------------------------

def _verify(cookie: str) -> bool:
    """One GET of / with the cookie: logged in when the header has no [log in] link."""
    return api.logged_in(api.get(api.new_session(cookie), "/").text)


def cmd_login(args) -> int:
    """Store the tentlog_session cookie, from the browser or from an invite link, and check it."""
    if args.invite:
        host = urlparse(args.invite).hostname
        if host != api.HOST:
            raise TentlogError(f"An invite link starts with {BASE_URL}/, not {args.invite.split('?')[0]}")
        s = api.new_session()
        try:
            r = s.get(args.invite, timeout=api.TIMEOUT)
        except Exception as err:
            raise TentlogError(f"tentlog.nl did not answer: {err}") from err
        if r.status_code == 404:
            # A used-up or switched-off link is a 404 with tentlog's own explanation in the page.
            main = api.parse_html(r.text).find("main")
            reason = main.clean_text() if main is not None else ""
            raise TentlogError(f"The invite link didn't let you in: {reason or 'not found (HTTP 404)'}")
        api.check(r, "the invite link")
        cookie = s.cookies.get(api.COOKIE, domain=api.HOST) or s.cookies.get(api.COOKIE)
        if not cookie:
            print("The invite link did not log in (tentlog set no login cookie). It may be used up "
                  "or expired.", file=sys.stderr)
            return 1
    else:
        print("Paste the value of the tentlog_session cookie from a browser where you are logged in\n"
              "(developer tools → Application or Storage → Cookies → https://tentlog.nl). "
              "It is not shown as you type.", file=sys.stderr)
        cookie = getpass.getpass("tentlog_session: ").strip()
        cookie = re.sub(rf"^{api.COOKIE}=", "", cookie).strip().strip(";").strip('"')
        if not cookie:
            print("No cookie given.", file=sys.stderr)
            return 1
    target = api.save_cookie(cookie)
    print(f"Saved the cookie to {target} (owner-only).")
    if _verify(cookie):
        print("logged in")
        return 0
    print("the cookie did not log in", file=sys.stderr)
    return 1


def cmd_logout(args) -> int:
    """Delete the saved cookie (the session on the site itself stays until it expires)."""
    if api.forget_cookie():
        print(f"Deleted {api.session_file()}.")
    else:
        print("No saved tentlog cookie.")
    return 0


def cmd_status(args) -> int:
    """Whether the saved cookie still logs in."""
    cookie = api.saved_cookie()
    if not cookie:
        print(f"Not logged in: no saved cookie ({api.session_file()}).")
        return 1
    if _verify(cookie):
        print("logged in")
        return 0
    print("the cookie did not log in (it may have expired: `uu tentlog login` again)")
    return 1


# ---- writing -------------------------------------------------------------------------------

def _logged_in_session():
    cookie = api.saved_cookie()
    if not cookie:
        raise TentlogError("Not logged in to tentlog: run `uu tentlog login` first.")
    return api.new_session(cookie)


def _new_form(s, course: dict | None) -> api.Form:
    path = f"/new?course={course['id']}" if course else "/new"
    try:
        r = api.get(s, path, login_needed=True)
    except api.NotLoggedIn:
        raise TentlogError("The saved cookie no longer logs in: run `uu tentlog login` again.") from None
    return api.protocol_form(r.text, r.url)


def describe_form(form: api.Form) -> str:
    """Every field: name, type, required, current value and options."""
    lines = [f"{form.method} {form.action}"]
    for f in form.fields:
        value = f.value
        if f.name == "csrf_token" and value:
            value = f"(as served, {len(value)} characters)"
        elif len(value) > 60:
            value = value[:60] + "…"
        req = " required" if f.required else ""
        unticked = " (not ticked)" if not f.checked else ""
        lines.append(f"  {f.name:<20} {f.type}{req}{unticked}  value={value!r}")
        for v, label in f.options:
            lines.append(f"      {v!r}" + (f"  {label}" if label and label != v else ""))
    return "\n".join(lines)


def cmd_form(args) -> int:
    """Print the new-protocol form as tentlog serves it, to see its fields."""
    s = _logged_in_session()
    course = api.resolve_course(s, args.course) if args.course else None
    form = _new_form(s, course)
    if args.json:
        _print_json({"method": form.method, "action": form.action,
                     "fields": [f.as_dict() for f in form.fields]})
        return 0
    print(describe_form(form))
    return 0


def academic_year(today: _dt.date | None = None) -> str:
    """The academic year (September to August) of today, as tentlog writes it: 2026/27."""
    today = today or _dt.date.today()
    start = today.year if today.month >= 9 else today.year - 1
    return f"{start}/{(start + 1) % 100:02d}"


# Which wanted value goes into a field, by the field's name.
CONCEPTS = [("course", re.compile(r"course", re.I)), ("year", re.compile(r"year", re.I)),
            ("period", re.compile(r"period", re.I)), ("type", re.compile(r"type|kind", re.I))]


def _match_option(f: api.Field, wanted: list[str]) -> str | None:
    for w in wanted:
        for v, label in f.options:
            if w and w.casefold() in (v.casefold(), label.casefold()):
                return v
    for w in wanted:  # a course code inside a label such as "INFOMAIS Adaptive interactive systems"
        for v, label in f.options:
            if w and re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", label, re.I):
                return v
    return None


def fill_form(form: api.Form, body: str, course: dict, year: str, period: str | None,
              kind: str | None, extra: dict[str, str]) -> tuple[dict, list[str]]:
    """The fields to send, and what couldn't be filled (field: why)."""
    # tentlog shows a period as "P1" but its form's options are "1" … "4" and "summer".
    periods = [period, re.sub(r"^(?:p|period)\s*(?=\d)", "", period.strip(), flags=re.I)] if period else []
    wanted = {"course": [str(course.get("id", "")), str(course.get("code", ""))],
              "year": [year], "period": periods, "type": [kind] if kind else []}
    data: dict[str, str] = {}
    problems: list[str] = []
    for f in form.fields:
        if f.name in extra:
            data[f.name] = extra[f.name]
            continue
        if f.name == "body_md":
            data[f.name] = body
            continue
        if f.type == "hidden":
            data[f.name] = f.value
            continue
        concept = next((c for c, rx in CONCEPTS if rx.search(f.name)), None)
        if concept and f.options:
            v = _match_option(f, wanted[concept])
            if v is not None:
                data[f.name] = v
            elif not any(wanted[concept]) and (f.value or not f.required):
                data[f.name] = f.value  # nothing asked: what the form has selected
            elif not any(wanted[concept]):
                problems.append(f"{f.name}: required, and no --{concept} given")
            else:
                problems.append(f"{f.name}: none of its options is {' or '.join(map(repr, wanted[concept])) or 'given'}")
            continue
        if concept and not f.options and f.type not in ("checkbox",):
            value = f.value or (wanted[concept][0] if wanted[concept] else "")
            if value:
                data[f.name] = value
            elif f.required:
                problems.append(f"{f.name}: required, and no --{concept} given")
            continue
        if f.type == "checkbox":
            if f.checked:
                data[f.name] = f.value
            elif f.required:
                problems.append(f"{f.name}: a required checkbox (tick it with --field {f.name}=on)")
            continue
        if f.required and not f.value:
            problems.append(f"{f.name}: required, and the CLI doesn't know what goes in it")
            continue
        data[f.name] = f.value
    for name in extra:
        if form.field(name) is None:
            problems.append(f"{name}: the form has no such field")
    return data, problems


def _parse_extra(pairs: list[str]) -> dict[str, str]:
    extra = {}
    for pair in pairs or []:
        name, sep, value = pair.partition("=")
        if not sep or not name:
            raise TentlogError(f"--field takes name=value, not {pair!r}")
        extra[name] = value
    return extra


def _short(value: str, name: str) -> str:
    if name == "csrf_token" and value:
        return f"(as served, {len(value)} characters)"
    if len(value) > 60 or "\n" in value:
        first = value.replace("\n", " ⏎ ")[:60]
        return f"{first}… ({len(value)} characters)"
    return repr(value)


def cmd_new(args) -> int:
    """Fill in the new-protocol form from a Markdown file and send it (or, with --dry-run, show it)."""
    body = _read_body(args.file)
    extra = _parse_extra(args.field)
    if getattr(args, "resit", False):
        extra.setdefault("attempt", "resit")
    s = _logged_in_session()
    course = api.resolve_course(s, args.course)
    form = _new_form(s, course)
    data, problems = fill_form(form, body, course, args.year or academic_year(), args.period,
                               args.type, extra)
    return _send_form(s, form, data, problems, args.dry_run)


def cmd_edit(args) -> int:
    """Replace one of your protocols' text from a Markdown file, through its edit form."""
    body = _read_body(args.file)
    extra = _parse_extra(args.field)
    if getattr(args, "resit", False):
        extra.setdefault("attempt", "resit")
    s = _logged_in_session()
    try:
        r = api.get(s, f"/p/{args.id}/edit", login_needed=True)
    except api.NotLoggedIn:
        raise TentlogError("The saved cookie no longer logs in: run `uu tentlog login` again.") from None
    form = api.protocol_form(r.text, r.url)
    # Course, year, period and type stay as the form serves them unless given.
    data, problems = fill_form(form, body, {}, args.year, args.period, args.type, extra)
    return _send_form(s, form, data, problems, args.dry_run)


def _read_body(file: str) -> str:
    body = Path(file).read_text(encoding="utf-8")
    if not body.strip():
        raise TentlogError(f"{file} is empty.")
    return body


def _send_form(s, form: api.Form, data: dict, problems: list[str], dry_run: bool) -> int:
    """Stop on what couldn't be filled, print a dry run, or send the form and print the protocol's link."""
    if problems:
        print("Could not fill in the form:", file=sys.stderr)
        for p in problems:
            print(f"  {p}", file=sys.stderr)
        print(f"\nThe form's fields (set any with --field name=value):\n{describe_form(form)}",
              file=sys.stderr)
        return 1
    if dry_run:
        print(f"{form.method} {form.action}")
        for name, value in data.items():
            print(f"  {name:<20} {_short(value, name)}")
        print("\n(dry run: nothing sent)")
        return 0
    try:
        r = s.post(form.action, data=data, timeout=api.TIMEOUT, allow_redirects=True)
    except Exception as err:
        raise TentlogError(f"tentlog.nl did not answer: {err}") from err
    api.check(r, urlparse(form.action).path)
    # A new protocol lands on /p/<id>/thanks (measured 12-11-2026); a saved edit on the protocol.
    m = re.match(r"/p/(\d+)(?:/thanks)?/?\Z", urlparse(r.url).path)
    if not m:
        raise TentlogError(f"tentlog did not show the protocol afterwards (ended on {r.url}); the form "
                           "may have an error. Check with --dry-run and `uu tentlog form`.")
    print(f"{BASE_URL}/p/{m.group(1)}")
    return 0
