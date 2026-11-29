#!/usr/bin/env python3
"""
Watches five Lahore cinemas for Dune: Part Three showtimes:
Cue Cinemas, CineStar Xinhua Mall, CineStar DHA Raya,
Cinepax Packages Mall and DHA Cinema (Lalik Jan Road).

Each run:
  1. Reads the film's listing on each cinema's website.
  2. Pulls out every showtime listed (cinema, date, time, screen).
  3. Compares that list with the one saved from the last run (state.json).
  4. If there are showtimes it has not seen before, sends an alert,
     one per cinema. IMAX shows are marked.

It also tells you when a cinema opens advance booking or first lists
the film, when a cinema changes the release date, and once a day
(10 AM Pakistan time) that it is still running.

Alerts go to your phone through ntfy (a free push-notification app),
and to email as well if you set that up.

The watcher switches itself off a few days after the film comes out
(see RELEASE_DATE and STOP_DAYS_AFTER_RELEASE below).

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
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

# ----- What to watch --------------------------------------------------------

FILM_NAME = "Dune: Part Three"
TITLE_KEYWORD = "dune"  # used to spot extra listings, e.g. a dubbed version

# The watcher stops itself this many days after the film comes out.
RELEASE_DATE = date(2026, 12, 18)
STOP_DAYS_AFTER_RELEASE = 4
PAKISTAN_TIME = timezone(timedelta(hours=5))

# A quiet "still running" message goes out once a day at this hour,
# Pakistan time. Set it to None to turn the daily message off.
DAILY_MESSAGE_HOUR = 10

# A show is marked IMAX when the site's own labels say so. If a cinema
# only shows its IMAX hall as a screen name, list that name here, e.g.
# {"CineStar Xinhua Mall": ["Screen 1"]}.
IMAX_SCREENS = {}

# One entry per website. Cue and CineStar run the same ticketing system
# ("vista"), so one reader covers both. Cinepax and DHA Cinema each have
# their own data feed.
SOURCES = [
    {
        "name": "Cue Cinemas",
        "kind": "vista",
        "site": "https://cuecinemas.com",
        "film": "f-F000001484",   # the end of the film page's address
        "cinemas": None,          # None = every cinema on the site
    },
    {
        "name": "CineStar",
        "kind": "vista",
        "site": "https://cinestar.pk",
        "film": "f-DUNEPT003",
        # CineStar lists all its cinemas on one page. Keep only these,
        # by the cinema code in each cinema's link on the site.
        "cinemas": {
            "0001": "CineStar Xinhua Mall",
            "0002": "CineStar DHA Raya",
        },
    },
    {
        "name": "Cinepax Packages Mall",
        "kind": "cinepax",
        "site": "https://web.cinepax.com",
        "cinema_id": "0000000014",
        # Film codes known today (English, Urdu). Any other listing with
        # the keyword in its title is picked up as well.
        "films": ["F000003122", "F000003208"],
    },
    {
        # The cinema on Lalik Jan Road, DHA Phase 2. Its website shows
        # what its booking partner, Bookkaru, has on sale. Dune is not
        # listed there yet, so this one is found by the title keyword.
        "name": "DHA Cinema",
        "kind": "bookkaru",
        "site": "https://dhacinemas.pk",
        "feed": "https://app.bookkaru.com/api/web/movie/list",
        "booking": "https://bookkaru.com/cinema/schedule",
        "cinema_id": "77900f8c-1ad9-497b-838f-4988342deee4",
    },
]
DAYS_AHEAD = 60  # how far ahead to ask DHA Cinema's feed for showtimes

STATE_FILE = Path(__file__).with_name("state.json")
FAILS_BEFORE_ALERT = 3  # warn you after this many failed checks in a row
MAX_BODY_CHARS = 3500   # ntfy cuts messages off at about 4,000 characters
DAY_FORMAT = "%A, %d %B %Y"  # e.g. Friday, 18 December 2026

DRY_RUN = "--dry-run" in sys.argv
TEST = "--test" in sys.argv


class PageError(Exception):
    """The page loaded but did not look the way this script expects."""


# ----- Reading the websites -------------------------------------------------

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


def icon_names(snippet):
    """Screen and format names sit in the alt text of small icons."""
    return ", ".join(html.unescape(n) for n in re.findall(r'alt="([^"]*)"', snippet))


# --- Cue and CineStar ("vista" sites) ---

# The showtimes block is a run of five kinds of thing, in page order:
# a cinema heading, a date heading, the start of a group of times, a list
# of screen names for that group, and each time. Cue names the screen once
# per group; CineStar puts a screen icon next to each time instead.
TOKEN = re.compile(
    r'Cinemas/Details/(?P<code>[^"]+)">\s*<h3 class="film-title">(?P<cinema>.*?)</h3>'
    r'|<h4 class="session-date">(?P<date>.*?)</h4>'
    r'|<div class="session-times">(?P<group>)'
    r'|<div class="session-attributes-list">(?P<screens>.*?)</div>'
    r'|class="session-time[^"]*"[^>]*>(?P<icons>(?:\s*<img[^>]*>)*)\s*'
    r'<time datetime="(?P<when>[^"]+)">(?P<label>.*?)</time>',
    re.S,
)


def is_after_midnight(day, when):
    """These sites list a 12:45 AM show under the evening before."""
    try:
        listed = datetime.strptime(day, DAY_FORMAT).date()
        return datetime.fromisoformat(when).date() > listed
    except ValueError:
        return False


def parse_vista(page, source, link):
    """Return (film title on the page, showtimes, opening date or None)."""
    block = re.search(r'<article id="show-times".*?</article>', page, re.S)
    if not block:
        raise PageError("the Show Times section is missing from the page")
    block = block.group(0)

    heading = re.search(r"<h2>(.*?)<em>", block, re.S)
    title = clean(heading.group(1)) if heading else FILM_NAME

    wanted = source["cinemas"]
    sessions = []
    found = 0
    cinema = source["name"]
    day = screen = ""
    for match in TOKEN.finditer(block):
        if match.group("code") is not None:
            if wanted is None:
                cinema = source["name"]
            else:
                cinema = wanted.get(match.group("code"))  # None = skip it
            day = screen = ""
        elif match.group("date") is not None:
            day = clean(match.group("date"))
        elif match.group("group") is not None:
            screen = ""
        elif match.group("screens") is not None:
            screen = icon_names(match.group("screens"))
        else:
            found += 1
            if cinema is None:
                continue
            when = match.group("when")              # e.g. 2026-12-18T18:30:00
            sessions.append({
                "cinema": cinema,
                "when": when,
                "day": day or when[:10],
                "time": clean(match.group("label")),  # e.g. 06:30 PM
                "screen": icon_names(match.group("icons")) or screen,
                "title": title,
                "late": is_after_midnight(day, when),
                "link": link,
            })

    if not found and "no sessions scheduled" not in block.lower():
        raise PageError("the Show Times section has changed layout")

    opening = None  # shown on the page until the film opens
    listed = re.search(r"<label>Opening Date:</label>\s*<span>(.*?)</span>", page, re.S)
    if listed:
        try:
            opening = datetime.strptime(clean(listed.group(1)), DAY_FORMAT).date().isoformat()
        except ValueError:
            pass
    return title, sessions, opening


def vista_other_listings(source, main_url):
    """Other Dune pages on the site, such as a dubbed or IMAX version."""
    found = []
    pattern = (r'<a href="([^"]*Movies/Details/[^"]+)">\s*'
               r'<h3 class="item-title">(.*?)</h3>')
    for listing in ("NowShowing", "ComingSoon"):
        url = f'{source["site"]}/Browsing/Movies/{listing}'
        try:
            page = fetch(url)
        except Exception as error:  # not fatal: the main page is what matters
            print(f"Could not read {url} ({error}); skipping that check.")
            continue
        for link, raw_title in re.findall(pattern, page, re.S):
            link = "https:" + link if link.startswith("//") else link
            if (TITLE_KEYWORD in clean(raw_title).lower()
                    and link.lower() != main_url.lower() and link not in found):
                found.append(link)
    return found


def read_vista(source):
    found = new_findings()
    main_url = f'{source["site"]}/Browsing/Movies/Details/{source["film"]}'
    title, sessions, opening = parse_vista(fetch(main_url), source, main_url)
    if TITLE_KEYWORD not in title.lower():
        raise PageError(f'the page is now for "{title}", not {FILM_NAME}')
    found["sessions"] += sessions
    add_release_date(found, source, title, opening)
    for url in vista_other_listings(source, main_url):
        try:
            title, sessions, opening = parse_vista(fetch(url), source, url)
        except Exception as error:
            print(f"Could not read extra listing {url} ({error}).")
            continue
        found["sessions"] += sessions
        add_release_date(found, source, title, opening)
    return found


# --- Cinepax ---

def fetch_json(url):
    return json.loads(fetch(url))


def parse_cinepax(data, source, title, link):
    """Showtimes from one film's entry in Cinepax's data feed."""
    if not isinstance(data, dict) or not isinstance(data.get("days"), list):
        raise PageError("Cinepax's showtimes feed has changed layout")
    groups = [data.get("screens") or {}]
    for day in data["days"]:
        groups += [day.get("screens") or {}, day.get("lateNightScreens") or {}]

    sessions = []
    for group in groups:
        for screen_name, screen in group.items():
            for item in screen.get("sessions") or []:
                when = item["showtime"]             # e.g. 2026-12-18T18:30:00
                listed = item.get("businessDate") or when[:10]
                try:
                    day = datetime.strptime(listed, "%Y-%m-%d").strftime(DAY_FORMAT)
                except ValueError:
                    day = listed
                extras = [a for a in item.get("attributes") or [] if a]
                sessions.append({
                    "cinema": source["name"],
                    "when": when,
                    "day": day,
                    "time": item.get("displayTime") or when[11:16],
                    "screen": ", ".join([item.get("screenName") or screen_name] + extras),
                    "title": title,
                    "late": bool(item.get("lateNight")) or when[:10] > listed,
                    "link": link,
                })
    return sessions


def read_cinepax(source):
    found = new_findings()
    api = f'{source["site"]}/api'
    cinema = f'cinemaId={source["cinema_id"]}'
    page = f'{source["site"]}/pages/movie-details.html?filmCode='

    titles = {code: FILM_NAME for code in source["films"]}
    for listing in ("upcoming", "advance-booking", "movies"):
        try:
            films = fetch_json(f"{api}/{listing}?{cinema}")
        except Exception as error:  # not fatal: the known film codes remain
            print(f"Could not read Cinepax's {listing} list ({error}).")
            continue
        for film in films:
            title = film.get("title") or ""
            if TITLE_KEYWORD not in title.lower():
                continue
            code = film.get("filmCode") or film["id"]
            titles[code] = title
            add_release_date(found, source, title, film.get("releaseDate"))
            if listing == "advance-booking":
                found["notices"].append({
                    "id": f'advance|{source["name"]}|{code}',
                    "cinema": source["name"],
                    "subject": f'{FILM_NAME}: advance booking is open at {source["name"]}',
                    "body": f"{title} is now on Cinepax's advance booking list. "
                            "The showtimes come in their own alert.",
                    "link": page + code,
                })

    for code, title in titles.items():
        data = fetch_json(f"{api}/showtimes?filmCode={code}&{cinema}")
        found["sessions"] += parse_cinepax(data, source, title, page + code)
    return found


# --- DHA Cinema (sold through Bookkaru) ---

def sale_time(text):
    """When tickets go on sale, in Pakistan time, as plain words."""
    try:
        opens = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if opens.tzinfo:
        opens = opens.astimezone(PAKISTAN_TIME)
    return f"{opens:%I:%M %p} on {opens.strftime(DAY_FORMAT)}"


def parse_bookkaru(data, source):
    """Dune showtimes and listings from one page of DHA Cinema's film list."""
    films = data.get("Content") if isinstance(data, dict) else None
    if not isinstance(films, list) or data.get("Error"):
        raise PageError(f'{source["name"]}\'s film list has changed layout')

    found = new_findings()
    sessions = found["sessions"]
    for film in films:
        title = (film.get("name") or "").strip()
        if TITLE_KEYWORD not in title.lower():
            continue
        slug = film.get("slug")
        link = f'{source["booking"]}/{slug}' if slug else source["site"]
        body = f'{title} has appeared on {source["name"]}\'s site.'
        if film.get("tickets_active_from"):
            body += f' Tickets go on sale at {sale_time(film["tickets_active_from"])}.'
        found["notices"].append({
            "id": f'listed|{source["name"]}|{film.get("id") or slug or title}',
            "cinema": source["name"],
            "subject": f'{FILM_NAME} is now listed at {source["name"]}',
            "body": body + " The showtimes come in their own alert.",
            "link": link,
        })
        for item in film.get("schedules") or []:
            listed = item["schedule_date"][:10]     # e.g. 2026-12-18
            start = item["start_time"]              # e.g. 18:30:00
            try:
                day = datetime.strptime(listed, "%Y-%m-%d").strftime(DAY_FORMAT)
                time = datetime.strptime(start, "%H:%M:%S").strftime("%I:%M %p")
            except ValueError:
                day, time = listed, start
            sessions.append({
                "cinema": source["name"],
                "when": f"{listed}T{start}",
                "day": day,
                "time": time,
                "screen": f'Screen {item.get("screen_number", "?")}',
                "title": title,
                "late": False,  # the feed doesn't say how it files these
                "link": link,
            })
    return found


def read_bookkaru(source):
    today = datetime.now(PAKISTAN_TIME).date()
    dates = f"from_date={today}&to_date={today + timedelta(days=DAYS_AHEAD)}"
    found = new_findings()
    # The feed keeps films on sale and films marked "coming soon" apart.
    for coming_soon in ("false", "true"):
        url = (f'{source["feed"]}?cinema_id={source["cinema_id"]}'
               f"&{dates}&coming_soon={coming_soon}")
        merge(found, parse_bookkaru(fetch_json(url), source))
    return found


# --- All of them together ---

READERS = {
    "vista": read_vista,
    "cinepax": read_cinepax,
    "bookkaru": read_bookkaru,
}


def new_findings():
    """What one read of a site can turn up."""
    return {
        "sessions": [],  # showtimes
        "notices": [],   # one-off news, e.g. advance booking has opened
        "dates": {},     # the release date each listing gives
    }


def merge(found, more):
    found["sessions"] += more["sessions"]
    found["notices"] += more["notices"]
    found["dates"].update(more["dates"])


def add_release_date(found, source, title, listed):
    """Note the release date a site gives for the film itself."""
    if listed and FILM_NAME.lower() in title.lower():
        version = version_label(title)
        label = f'{source["name"]} ({version})' if version else source["name"]
        found["dates"][label] = str(listed)[:10]


def cinema_names(source):
    return list((source.get("cinemas") or {}).values()) or [source["name"]]


def source_link(source):
    if source["kind"] == "vista":
        return f'{source["site"]}/Browsing/Movies/Details/{source["film"]}'
    if source["kind"] == "cinepax":
        return f'{source["site"]}/pages/movie-details.html?filmCode={source["films"][0]}'
    return source["site"]


def collect():
    """Everything about Dune on every site right now.

    Returns (findings, errors). A site that could not be read shows up
    in errors by name; the other sites are still checked.
    """
    found, errors = new_findings(), {}
    for source in SOURCES:
        try:
            merge(found, READERS[source["kind"]](source))
        except Exception as error:
            errors[source["name"]] = error
    unique = {}
    for session in found["sessions"]:
        unique.setdefault(key(session), session)
    found["sessions"] = sorted(unique.values(), key=lambda s: (s["cinema"], s["when"]))
    return found, errors


def key(session):
    return (f'{session["cinema"]}|{session["when"]}|'
            f'{session["screen"]}|{session["title"]}')


# ----- Sending alerts -------------------------------------------------------

def version_label(title):
    """What sets this listing apart, e.g. "Urdu" for "Dune: Part Three (Urdu)"."""
    rest = re.sub(re.escape(FILM_NAME), "", title, flags=re.I)
    if rest == title:
        return title  # a different title altogether, so show all of it
    return rest.strip(" ()[]-:")


def is_imax(session):
    if session["screen"] in IMAX_SCREENS.get(session["cinema"], []):
        return True
    return "imax" in f'{session["title"]} {session["screen"]}'.lower()


def format_sessions(sessions):
    """Lines for one cinema's showtimes, grouped by day."""
    lines, day = [], None
    for session in sessions:
        if session["day"] != day:
            day = session["day"]
            lines.append("")
            lines.append(day)
        line = f'  {session["time"]}  {session["screen"]}'.rstrip()
        if is_imax(session):
            line += "  \u2605 IMAX"
        if session["late"]:
            line += "  (after midnight)"
        label = version_label(session["title"])
        if label:
            line += f"  [{label}]"
        lines.append(line)
    text = "\n".join(lines).strip()
    if len(text) > MAX_BODY_CHARS:
        text = text[:MAX_BODY_CHARS].rsplit("\n", 1)[0] + "\n...more on the site"
    return text


def notify(subject, body, link=None, quiet=False):
    if link:
        body = f"{body}\n\nBook: {link}"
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
        payload = {
            "topic": topic,
            "title": subject,
            "message": body,
            # 5 is ntfy's highest level, so it stands out. 2 makes no sound.
            "priority": 2 if quiet else 5,
            "tags": ["clapper"],
        }
        if link:
            payload["click"] = link  # tapping the notification opens the page
        request = urllib.request.Request(
            os.environ.get("NTFY_SERVER", "https://ntfy.sh"),
            data=json.dumps(payload).encode("utf-8"),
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
        state = json.loads(STATE_FILE.read_text())
    except (FileNotFoundError, ValueError):
        state = {}
    state.setdefault("known", [])
    state.setdefault("sites", {})
    state.setdefault("stopped", False)
    state.setdefault("notices", [])        # one-off news already sent
    state.setdefault("release_dates", {})  # the date each listing gave last
    state.setdefault("daily_message", "")  # the day the last one went out
    return state


def save_state(state):
    if not DRY_RUN:
        STATE_FILE.write_text(json.dumps(state, indent=2) + "\n")


# ----- Switching off after the release --------------------------------------

def long_date(day):
    return f"{day.day} {day:%B %Y}"


def release_date(state):
    """RELEASE_DATE, or a later date if a cinema now lists one.

    Only ever moves later, so a wrong date on one site can't switch
    the watcher off early.
    """
    dates = [RELEASE_DATE]
    for listed in state["release_dates"].values():
        try:
            dates.append(date.fromisoformat(listed))
        except ValueError:
            pass
    return max(dates)


def stop_date(state):
    return release_date(state) + timedelta(days=STOP_DAYS_AFTER_RELEASE)


def past_stop_date(state):
    return datetime.now(PAKISTAN_TIME).date() >= stop_date(state)


def switch_off(state):
    """Tell the workflow to disable itself, and say goodbye once."""
    print(f"Stop date ({long_date(stop_date(state))}) reached; nothing checked.")
    output = os.environ.get("GITHUB_OUTPUT")
    if output and not DRY_RUN:
        with open(output, "a") as handle:
            handle.write("stop=true\n")
    if not state["stopped"]:
        notify("Dune watcher has switched itself off",
               f"{FILM_NAME} came out on {long_date(release_date(state))}, "
               f"{STOP_DAYS_AFTER_RELEASE} days ago, so the checks have stopped. "
               "To keep it going, change STOP_DAYS_AFTER_RELEASE in "
               "dune_watch.py and enable the workflow again.")
        state["stopped"] = True
        save_state(state)


# ----- The check itself -----------------------------------------------------

def run_test():
    found, errors = collect()
    lines = []
    for source in SOURCES:
        name = source["name"]
        if name in errors:
            lines.append(f"{name}: could NOT read the site ({errors[name]})")
        else:
            names = cinema_names(source)
            count = sum(1 for s in found["sessions"] if s["cinema"] in names)
            lines.append(f"{name}: readable, {count} showtimes listed")
    lines.append("")
    lines.append(f"Switches itself off on {long_date(stop_date(load_state()))}.")
    notify("Test: Dune watcher is set up", "\n".join(lines))


def report_site_health(state, errors):
    """Warn once when a site keeps failing, and once when it recovers."""
    for source in SOURCES:
        name = source["name"]
        health = state["sites"].setdefault(name, {"fails": 0, "alerted": False})
        if name in errors:
            health["fails"] += 1
            print(f'{name}: check failed ({health["fails"]} in a row): {errors[name]}')
            if health["fails"] >= FAILS_BEFORE_ALERT and not health["alerted"]:
                notify(f"Dune watcher can't read {name}",
                       f'The last {health["fails"]} checks failed: {errors[name]}\n'
                       "Check the site by hand until this clears.",
                       source_link(source))
                health["alerted"] = True
        else:
            if health["alerted"]:
                notify(f"Dune watcher can read {name} again",
                       "Checks on this site are working again.")
            health["fails"] = 0
            health["alerted"] = False


def announce(state, sessions):
    """Send one alert per cinema that has showtimes we haven't seen."""
    known = set(state["known"])
    by_cinema = {}
    for session in sessions:
        if key(session) not in known:
            by_cinema.setdefault(session["cinema"], []).append(session)
    new_count = sum(len(batch) for batch in by_cinema.values())
    print(f"{len(sessions)} showtimes on the sites, {new_count} new.")

    for cinema, batch in by_cinema.items():
        if any(k.startswith(cinema + "|") for k in known):
            more = "1 more showtime" if len(batch) == 1 else f"{len(batch)} more showtimes"
            subject = f"{FILM_NAME}: {more} at {cinema}"
        else:
            subject = f"{FILM_NAME} tickets are up at {cinema}!"
        if any(is_imax(s) for s in batch):
            subject += " IMAX included"
        # If sending fails this raises before the showtimes are recorded,
        # so the next run tries them again.
        notify(subject, format_sessions(batch), batch[0]["link"])
        state["known"] = sorted(set(state["known"]) | {key(s) for s in batch})


def send_notices(state, found):
    """One-off news: advance booking has opened, or a cinema lists the film."""
    for notice in found["notices"]:
        if notice["id"] in state["notices"]:
            continue
        # Old news once that cinema's showtimes have been announced.
        if not any(k.startswith(notice["cinema"] + "|") for k in state["known"]):
            notify(notice["subject"], notice["body"], notice["link"])
        state["notices"].append(notice["id"])


def report_release_dates(state, dates):
    """Say so when a cinema lists a different release date than before."""
    for label, listed in dates.items():
        before = state["release_dates"].get(label, RELEASE_DATE.isoformat())
        if listed != before:
            try:
                new, old = (long_date(date.fromisoformat(d)) for d in (listed, before))
            except ValueError:
                new, old = listed, before
            after = {**state, "release_dates": {**state["release_dates"], label: listed}}
            notify(f"{FILM_NAME}: release date changed at {label}",
                   f"{label} now lists the release as {new}. It was {old}.\n"
                   f"The watcher will switch itself off on {long_date(stop_date(after))}.")
        state["release_dates"][label] = listed


def daily_message(state, found, errors):
    """A quiet once-a-day note that the watcher is alive."""
    now = datetime.now(PAKISTAN_TIME)
    today = now.date()
    if (DAILY_MESSAGE_HOUR is None or now.hour < DAILY_MESSAGE_HOUR
            or state["daily_message"] == today.isoformat()):
        return

    release = release_date(state)
    days = (release - today).days
    if days > 0:
        lines = [f'{days} day{"" if days == 1 else "s"} until release ({long_date(release)}).']
    elif days == 0:
        lines = ["Out today."]
    else:
        lines = [f"Released on {long_date(release)}."]
    lines.append("")
    for source in SOURCES:
        if source["name"] in errors:
            lines.append(f'{source["name"]}: can\'t be read right now')
            continue
        for cinema in cinema_names(source):
            count = sum(1 for s in found["sessions"] if s["cinema"] == cinema)
            listed = f'{count} showtime{"" if count == 1 else "s"} listed'
            lines.append(f'{cinema}: {listed if count else "no showtimes yet"}')
    lines.append("")
    lines.append(f"Switches itself off on {long_date(stop_date(state))}.")
    notify("Dune watcher: still running", "\n".join(lines), quiet=True)
    state["daily_message"] = today.isoformat()


def main():
    if TEST:
        run_test()
        return

    state = load_state()
    if past_stop_date(state):
        switch_off(state)
        return

    found, errors = collect()
    try:
        report_site_health(state, errors)
        announce(state, found["sessions"])
        send_notices(state, found)
        report_release_dates(state, found["dates"])
        daily_message(state, found, errors)
    finally:
        save_state(state)  # keep whatever was announced before any failure


if __name__ == "__main__":
    main()
