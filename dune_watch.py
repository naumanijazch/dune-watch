#!/usr/bin/env python3
"""
Watches Cue Cinemas (Lahore) for Dune: Part Three showtimes.

Each run:
  1. Reads the film's page on cuecinemas.com.
  2. Pulls out every showtime listed (date, time, screen).
  3. Compares that list with the one saved from the last run (state.json).
  4. If there are showtimes it has not seen before, sends an alert.

Alerts go to your phone through ntfy (a free push-notification app),
and to email as well if you set that up.

Settings come from environment variables:
  NTFY_TOPIC           your private ntfy topic name (required for phone alerts)
  EMAIL_USER           Gmail address to send from          (optional)
  EMAIL_APP_PASSWORD   Gmail app password for that address (optional)
  EMAIL_TO             where to send the email; defaults to EMAIL_USER

Run modes:
  python3 dune_watch.py            normal check
  python3 dune_watch.py --test     send a test alert, change nothing
  python3 dune_watch.py --dry-run  print the alert instead of sending it

Uses only Python's standard library, so there is nothing to install.
"""

import html
import json
import os
import re
import smtplib
import sys
import urllib.request
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

# ----- What to watch --------------------------------------------------------

FILM_NAME = "Dune: Part Three"
TITLE_KEYWORD = "dune"  # used to spot extra listings, e.g. a dubbed version
FILM_URL = os.environ.get(
    "FILM_URL", "https://cuecinemas.com/Browsing/Movies/Details/f-F000001484"
)
NOW_SHOWING_URL = "https://cuecinemas.com/Browsing/Movies/NowShowing"

STATE_FILE = Path(__file__).with_name("state.json")
FAILS_BEFORE_ALERT = 3  # warn you after this many failed checks in a row
MAX_BODY_CHARS = 3500   # ntfy cuts messages off at about 4,000 characters

DRY_RUN = "--dry-run" in sys.argv
TEST = "--test" in sys.argv


class PageError(Exception):
    """The page loaded but did not look the way this script expects."""


# ----- Reading the website --------------------------------------------------

def fetch(url):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
            "Accept-Language": "en",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", errors="replace")


def clean(text):
    """Strip tags and tidy the spacing in a snippet of HTML."""
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


# The showtimes block is a run of three kinds of thing, in page order:
# a date heading, a list of screen names, and the times for that screen.
TOKEN = re.compile(
    r'<h4 class="session-date">(?P<date>.*?)</h4>'
    r'|<div class="session-attributes-list">(?P<screens>.*?)</div>'
    r'|class="session-time[^"]*"[^>]*>\s*<time datetime="(?P<when>[^"]+)">(?P<label>.*?)</time>',
    re.S,
)


def parse_sessions(page):
    """Return (film title on the page, list of showtimes)."""
    block = re.search(r'<article id="show-times".*?</article>', page, re.S)
    if not block:
        raise PageError("the Show Times section is missing from the page")
    block = block.group(0)

    heading = re.search(r"<h2>(.*?)<em>", block, re.S)
    title = clean(heading.group(1)) if heading else FILM_NAME

    sessions = []
    day = screen = ""
    for match in TOKEN.finditer(block):
        if match.group("date") is not None:
            day = clean(match.group("date"))
        elif match.group("screens") is not None:
            names = re.findall(r'alt="([^"]*)"', match.group("screens"))
            screen = ", ".join(html.unescape(n) for n in names)
        else:
            sessions.append({
                "when": match.group("when"),          # e.g. 2026-12-18T18:30:00
                "day": day or match.group("when")[:10],
                "time": clean(match.group("label")),  # e.g. 06:30 PM
                "screen": screen,
                "title": title,
            })

    if not sessions and "no sessions scheduled" not in block.lower():
        raise PageError("the Show Times section has changed layout")
    return title, sessions


def extra_listings(main_title):
    """Other Dune entries on Now Showing, such as a dubbed version."""
    try:
        page = fetch(NOW_SHOWING_URL)
    except Exception as error:  # not fatal: the main page is what matters
        print(f"Could not read Now Showing ({error}); skipping that check.")
        return []
    found = []
    pattern = (r'<a href="([^"]*Movies/Details/[^"]+)">\s*'
               r'<h3 class="item-title">(.*?)</h3>')
    for link, raw_title in re.findall(pattern, page, re.S):
        title = clean(raw_title)
        if TITLE_KEYWORD in title.lower() and title != main_title:
            found.append("https:" + link if link.startswith("//") else link)
    return found


def collect_sessions():
    """All Dune showtimes on the site right now, without duplicates."""
    title, sessions = parse_sessions(fetch(FILM_URL))
    if TITLE_KEYWORD not in title.lower():
        raise PageError(f'the page is now for "{title}", not {FILM_NAME}')
    for url in extra_listings(title):
        try:
            sessions += parse_sessions(fetch(url))[1]
        except Exception as error:
            print(f"Could not read extra listing {url} ({error}).")
    unique = {}
    for session in sessions:
        unique.setdefault(key(session), session)
    return sorted(unique.values(), key=lambda s: s["when"])


def key(session):
    return f'{session["when"]}|{session["screen"]}|{session["title"]}'


# ----- Sending alerts -------------------------------------------------------

def after_midnight(session):
    """Cue lists a 12:45 AM show under the evening before. Flag those."""
    try:
        listed = datetime.strptime(session["day"], "%A, %d %B %Y").date()
        return datetime.fromisoformat(session["when"]).date() > listed
    except ValueError:
        return False


def format_sessions(sessions):
    lines, day = [], None
    for session in sessions:
        if session["day"] != day:
            day = session["day"]
            lines.append("")
            lines.append(day)
        line = f'  {session["time"]}  {session["screen"]}'.rstrip()
        if after_midnight(session):
            line += "  (after midnight)"
        if session["title"] != FILM_NAME:
            line += f'  [{session["title"]}]'
        lines.append(line)
    text = "\n".join(lines).strip()
    if len(text) > MAX_BODY_CHARS:
        text = text[:MAX_BODY_CHARS].rsplit("\n", 1)[0] + "\n...more on the site"
    return text


def notify(subject, body):
    body = f"{body}\n\nBook: {FILM_URL}"
    if DRY_RUN:
        print(f"--- {subject} ---\n{body}\n")
        return

    topic = os.environ.get("NTFY_TOPIC", "").strip()
    user = os.environ.get("EMAIL_USER", "").strip()
    password = os.environ.get("EMAIL_APP_PASSWORD", "").strip()
    if not topic and not (user and password):
        raise RuntimeError("no alert method is set up: add NTFY_TOPIC "
                           "or EMAIL_USER and EMAIL_APP_PASSWORD")

    if topic:
        payload = json.dumps({
            "topic": topic,
            "title": subject,
            "message": body,
            "click": FILM_URL,   # tapping the notification opens the page
            "priority": 5,       # ntfy's highest level, so it stands out
            "tags": ["clapper"],
        }).encode("utf-8")
        request = urllib.request.Request(
            os.environ.get("NTFY_SERVER", "https://ntfy.sh"),
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(request, timeout=30).read()
        print("Phone alert sent.")

    if user and password:
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = user
        message["To"] = os.environ.get("EMAIL_TO", "").strip() or user
        message.set_content(body)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as server:
            server.login(user, password)
            server.send_message(message)
        print("Email sent.")


# ----- Remembering what we've already seen ----------------------------------

def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except (FileNotFoundError, ValueError):
        return {"known": [], "fails": 0, "fail_alert_sent": False}


def save_state(state):
    if not DRY_RUN:
        STATE_FILE.write_text(json.dumps(state, indent=2) + "\n")


# ----- The check itself -----------------------------------------------------

def run_test():
    try:
        sessions = collect_sessions()
        status = (f"I can read Cue's page. {FILM_NAME} showtimes listed "
                  f"right now: {len(sessions)}.")
        if sessions:
            status += "\n\n" + format_sessions(sessions)
    except Exception as error:
        status = f"Alerts work, but I could NOT read Cue's page: {error}"
    notify("Test: Dune watcher is set up", status)


def main():
    if TEST:
        run_test()
        return

    state = load_state()

    try:
        sessions = collect_sessions()
    except Exception as error:
        state["fails"] = state.get("fails", 0) + 1
        print(f"Check failed ({state['fails']} in a row): {error}")
        if state["fails"] >= FAILS_BEFORE_ALERT and not state.get("fail_alert_sent"):
            notify("Dune watcher can't read Cue's site",
                   f"The last {state['fails']} checks failed: {error}\n"
                   "Check the site by hand until this clears.")
            state["fail_alert_sent"] = True
        save_state(state)
        return

    if state.get("fail_alert_sent"):
        notify("Dune watcher is working again", "It can read Cue's site again.")
    state["fails"] = 0
    state["fail_alert_sent"] = False

    known = set(state.get("known", []))
    new = [s for s in sessions if key(s) not in known]
    print(f"{len(sessions)} showtimes on the site, {len(new)} new.")

    if new:
        if known:
            subject = f"{FILM_NAME}: {len(new)} more showtimes at Cue"
        else:
            subject = f"{FILM_NAME} tickets are up at Cue!"
        # If sending fails this raises, the state is not saved,
        # and the next run tries again.
        notify(subject, format_sessions(new))
        state["known"] = sorted(known | {key(s) for s in new})

    save_state(state)


if __name__ == "__main__":
    main()
