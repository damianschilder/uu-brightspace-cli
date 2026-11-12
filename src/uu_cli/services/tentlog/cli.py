"""`uu tentlog <command>`."""

from __future__ import annotations

import argparse
import sys

from uu_cli.services.tentlog import api
from uu_cli.services.tentlog.commands import (
    cmd_course, cmd_edit, cmd_form, cmd_login, cmd_logout, cmd_new, cmd_search, cmd_show, cmd_status,
)

COMMANDS = {
    "search": cmd_search,
    "course": cmd_course,
    "show": cmd_show,
    "login": cmd_login,
    "logout": cmd_logout,
    "status": cmd_status,
    "form": cmd_form,
    "new": cmd_new,
    "edit": cmd_edit,
}

NEW_HELP = """\
Write a protocol from a Markdown file: the questions as headings (## Question 1: <topic>), what
you remember under each. A protocol must not name lecturers, examiners or students.

The CLI fetches the form as tentlog serves it, keeps its hidden fields (csrf_token and the like),
puts the file in body_md, and fills course, year, period and type into the fields named after
them, matching an option's value or label. A field it can't fill stops it with the form's fields
and options: set those with --field name=value. Try --dry-run first."""

LOGIN_HELP = """\
Without options: paste the value of the tentlog_session cookie from a browser where you are
logged in (developer tools → Application or Storage → Cookies → https://tentlog.nl). It is read
without echo and saved owner-only, never printed.

With --invite: open an invite link and keep the login it gives. That joins tentlog through the
link, which makes a new account; to use an account you already have, take the cookie route."""


def main(argv: list[str] | None = None, prog: str | None = None) -> None:
    p = argparse.ArgumentParser(
        prog=prog, description="tentlog.nl: exam memory protocols for UU and HU courses, by students "
        "(not affiliated with UU). One course or protocol per command: the site keeps a daily "
        "reading limit against mass copying, so there is no download-everything command.")
    sub = p.add_subparsers(dest="cmd", required=True)

    se = sub.add_parser("search", help="Find courses by code or name")
    se.add_argument("text", help="Course code or part of the name")
    se.add_argument("--json", action="store_true", help="Print the courses as JSON")
    co = sub.add_parser("course", help="A course and its protocols")
    co.add_argument("course", metavar="CODE|id", help="Course code (exact) or tentlog's course id")
    co.add_argument("--json", action="store_true", help="Print the course as JSON")
    sh = sub.add_parser("show", help="Read one protocol (logged out: only its first lines)")
    sh.add_argument("id", type=int, help="The protocol's id, as in /p/<id>")
    sh.add_argument("--json", action="store_true", help="Print the protocol as JSON")

    lo = sub.add_parser("login", help="Save your tentlog login (a cookie, or an invite link)",
                        description=LOGIN_HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
    lo.add_argument("--invite", metavar="URL",
                    help="Join through this invite link (makes a new account) and keep its login")
    sub.add_parser("logout", help="Delete the saved login cookie")
    sub.add_parser("status", help="Say whether the saved cookie still logs in")

    fo = sub.add_parser("form", help="Show the new-protocol form's fields (needs a login)")
    fo.add_argument("--course", metavar="CODE|id", help="The form as opened for this course")
    fo.add_argument("--json", action="store_true", help="Print the fields as JSON")
    ne = sub.add_parser("new", help="Add a protocol from a Markdown file (needs a login)",
                        description=NEW_HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
    ne.add_argument("--course", required=True, metavar="CODE|id", help="Course code or id")
    ne.add_argument("--file", required=True, help="The protocol as Markdown")
    ne.add_argument("--year", help="Exam year, e.g. 2026/27 (default: this academic year)")
    ne.add_argument("--period", help="Exam period: 1 to 4 (or P1 to P4), or summer")
    ne.add_argument("--type", help="Exam type: written, oral or other")
    ne.add_argument("--resit", action="store_true", help="The exam was a resit (default: the regular attempt)")
    ne.add_argument("--field", action="append", metavar="NAME=VALUE",
                    help="Set a form field yourself (repeatable)")
    ne.add_argument("--dry-run", action="store_true",
                    help="Print what would be sent, and send nothing")
    ed = sub.add_parser("edit", help="Replace the text of one of your protocols from a Markdown file",
                        description="Replace the text of one of your own protocols. Year, period, type and "
                        "attempt stay as they are unless given.")
    ed.add_argument("id", type=int, help="The protocol's id, as in /p/<id>")
    ed.add_argument("--file", required=True, help="The new text as Markdown")
    ed.add_argument("--year", help="Change the exam year, e.g. 2026/27")
    ed.add_argument("--period", help="Change the exam period: 1 to 4 (or P1 to P4), or summer")
    ed.add_argument("--type", help="Change the exam type: written, oral or other")
    ed.add_argument("--resit", action="store_true", help="Mark the exam as a resit")
    ed.add_argument("--field", action="append", metavar="NAME=VALUE",
                    help="Set a form field yourself (repeatable)")
    ed.add_argument("--dry-run", action="store_true",
                    help="Print what would be sent, and send nothing")

    args = p.parse_args(argv)
    try:
        status = COMMANDS[args.cmd](args)
    except api.TentlogError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        status = 1
    except OSError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        status = 1
    sys.exit(status)
