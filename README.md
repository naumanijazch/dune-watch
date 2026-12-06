# dune-watch

Sends a notification to my phone when a Lahore cinema posts showtimes for *Dune: Part Three*.

> **Stopped on 6 December 2026.** The schedule is switched off, so no checks run. To restart it, put the `schedule` lines back in `.github/workflows/watch.yml` (they are kept there as a comment).

It watches five cinemas:

| Cinema | Website |
|---|---|
| Cue Cinemas | cuecinemas.com |
| CineStar Xinhua Mall | cinestar.pk |
| CineStar DHA Raya (Phase 6) | cinestar.pk |
| Cinepax Packages Mall | web.cinepax.com |
| DHA Cinema (Lalik Jan Road, Phase 2) | dhacinemas.pk |

Most of them list the film as coming soon, but booking only opens when showtimes go up. This script checks every 15 minutes and alerts me the moment they appear, with every date, time and screen.

## How it works

1. GitHub Actions runs `dune_watch.py` on a timer, about every 15 minutes.
2. The script reads the film's listing on each cinema's website.
3. It compares the showtimes with the list saved in `state.json` from the last run.
4. If there are showtimes it hasn't seen before, it sends a push notification through [ntfy](https://ntfy.sh), a free notification app. Each cinema gets its own notification, and tapping it opens that cinema's booking page.
5. It saves the new list, so each showtime is announced once.

If the script can't read one of the sites three times in a row, it sends a warning, so it never fails without telling you. It sends another message when that site recovers. The other sites are still checked in the meantime.

## What else it tells you

| Message | When |
|---|---|
| Advance booking is open | Cinepax puts the film on its advance booking list. |
| Now listed at DHA Cinema | DHA Cinema adds the film to its site. It isn't there yet. The message includes the time tickets go on sale, if the site gives one. |
| Release date changed | A cinema lists a different release date than before. |
| Still running | Once a day at 10 AM Pakistan time, at low priority so it makes no sound. It shows the days left, the showtime count per cinema, and any site that can't be read. |

IMAX shows are marked "★ IMAX" in the showtime alert, and the alert's title says "IMAX included". A show counts as IMAX when the site labels it so. None of the sites labels a screen as IMAX today, so if a cinema only shows its IMAX hall as a screen name, add that name to `IMAX_SCREENS` near the top of `dune_watch.py`.

To move or turn off the daily message, change `DAILY_MESSAGE_HOUR` in the same place.

## It switches itself off

The film comes out on 18 December 2026. Four days later, on 22 December (Pakistan time), the script sends one last message, stops checking, and disables the workflow.

If a cinema lists a later release date, the stop date moves later with it. It never moves earlier than the date set in the script.

Both numbers are near the top of `dune_watch.py`:

```python
RELEASE_DATE = date(2026, 12, 18)
STOP_DAYS_AFTER_RELEASE = 4
```

To keep it running for longer, raise the second number. If it has already stopped, also enable the workflow again from the Actions tab.

## Files

| File | What it does |
|---|---|
| `dune_watch.py` | Reads the sites, spots new showtimes, sends the alerts. Standard library only, nothing to install. |
| `.github/workflows/watch.yml` | The timer. Runs the script, saves `state.json` back to the repository, and disables itself after the stop date. |
| `state.json` | Created by the first run. Holds the showtimes already announced. |

## Set it up yourself

1. Install the ntfy app on your phone and allow notifications.
2. Subscribe to a topic with a name nobody could guess, such as `dune-cue-` plus 10 random letters and numbers.
3. Fork this repository, or copy the two files into a new public one.
4. Go to Settings, then "Secrets and variables", then "Actions".
5. Add a repository secret named `NTFY_TOPIC`. The value is your topic name only, without `ntfy.sh/`.
6. Open the Actions tab, pick "Dune ticket watch", and click "Run workflow" with the test box ticked.

A test notification should arrive within a minute. It tells you whether the script could read each site, how many showtimes are listed right now, and the date it will switch off. After that the scheduled checks start on their own.

### Email as well (optional)

Add these secrets to get an email alongside the push notification:

| Secret | Value |
|---|---|
| `EMAIL_USER` | The Gmail address to send from |
| `EMAIL_APP_PASSWORD` | A Gmail app password for that address |
| `EMAIL_TO` | Where to send it. Defaults to `EMAIL_USER`. |

## Change the cinemas or the film

Everything to change is near the top of `dune_watch.py`.

**The film.** Replace `FILM_NAME`, `TITLE_KEYWORD`, `RELEASE_DATE`, and the film code in each entry of `SOURCES`:

- Cue and CineStar: `film` is the end of the film page's address, such as `f-DUNEPT003` in `cinestar.pk/Browsing/Movies/Details/f-DUNEPT003`.
- Cinepax: `films` holds the `filmCode` values from the film page's address on web.cinepax.com.
- DHA Cinema: nothing to change. It is found by `TITLE_KEYWORD`.

Delete `state.json` when you switch films, so old showtimes don't carry over.

**The cinemas.** Remove an entry from `SOURCES` to stop watching that site. CineStar shows all its cinemas on one page, so its entry has a `cinemas` list that picks which ones count. The codes come from each cinema's link on cinestar.pk/Browsing/Cinemas (Township is `0005`).

Cue and CineStar run the same ticketing system, so another cinema on that system only needs a new entry. Any other site needs its own reading code.

## Run it on your own machine

```bash
python3 dune_watch.py --dry-run                         # print the alert, send nothing
NTFY_TOPIC=your-topic python3 dune_watch.py --test      # send a test alert
NTFY_TOPIC=your-topic python3 dune_watch.py             # a real check
```

## Things to know

- GitHub's timer is approximate. Runs can start 10 minutes late or more when GitHub is busy.
- Anyone who knows an ntfy topic name can read its messages. Keep the name in the secret, never in the code.
- Cue, CineStar and Cinepax list after-midnight shows under the evening before. The alert marks these "(after midnight)". DHA Cinema's times are shown as its site lists them.
- When this was written, DHA Cinema's site only showed the current day's showtimes. If it posts Dune the same way, its alert will come late.
- Separate listings of the film, such as an Urdu dub, are picked up too. The alert marks them, for example "[Urdu]".
- The script reads each site's layout as it was in November 2026. If a site is redesigned, the failure warning fires and the reading code needs an update.
- Once the film is out, cinemas add showtimes every week and each batch triggers an alert. Disable the workflow from the Actions tab if you've booked before the stop date.

This is a personal project and has no connection to Cue Cinemas, CineStar, Cinepax, DHA Cinema or Bookkaru. It makes about a dozen page requests every 15 minutes across the four sites, about what a person refreshing the pages would.
