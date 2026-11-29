# dune-watch

Sends a notification to my phone when Cue Cinemas (Lahore) posts showtimes for *Dune: Part Three*.

Cue lists the film as coming soon, but booking only opens when showtimes go up. This script checks the film's page every 15 minutes and alerts me the moment they appear, with every date, time and screen.

## How it works

1. GitHub Actions runs `dune_watch.py` on a timer, about every 15 minutes.
2. The script opens the film's page on cuecinemas.com and reads the Show Times section.
3. It compares the showtimes with the list saved in `state.json` from the last run.
4. If there are showtimes it hasn't seen before, it sends a push notification through [ntfy](https://ntfy.sh), a free notification app. Tapping the notification opens the booking page.
5. It saves the new list, so each showtime is announced once.

If the script can't read the page three times in a row, it sends a warning, so it never fails without telling you. It sends another message when it recovers.

## Files

| File | What it does |
|---|---|
| `dune_watch.py` | Reads the page, spots new showtimes, sends the alert. Standard library only, nothing to install. |
| `.github/workflows/watch.yml` | The timer. Runs the script and saves `state.json` back to the repository. |
| `state.json` | Created by the first run. Holds the showtimes already announced. |

## Set it up yourself

1. Install the ntfy app on your phone and allow notifications.
2. Subscribe to a topic with a name nobody could guess, such as `dune-cue-` plus 10 random letters and numbers.
3. Fork this repository, or copy the two files into a new public one.
4. Go to Settings, then "Secrets and variables", then "Actions".
5. Add a repository secret named `NTFY_TOPIC`. The value is your topic name only, without `ntfy.sh/`.
6. Open the Actions tab, pick "Dune ticket watch", and click "Run workflow" with the test box ticked.

A test notification should arrive within a minute. It tells you whether the script could read Cue's page and how many showtimes are listed right now. After that the scheduled checks start on their own.

### Email as well (optional)

Add these secrets to get an email alongside the push notification:

| Secret | Value |
|---|---|
| `EMAIL_USER` | The Gmail address to send from |
| `EMAIL_APP_PASSWORD` | A Gmail app password for that address |
| `EMAIL_TO` | Where to send it. Defaults to `EMAIL_USER`. |

## Watch a different film

Change three lines near the top of `dune_watch.py`:

```python
FILM_NAME = "Dune: Part Three"
TITLE_KEYWORD = "dune"
FILM_URL = os.environ.get(
    "FILM_URL", "https://cuecinemas.com/Browsing/Movies/Details/f-F000001484"
)
```

Replace the name, the keyword and the link. Take the link from the film's page on cuecinemas.com. Delete `state.json` when you switch films, so old showtimes don't carry over.

## Run it on your own machine

```bash
python3 dune_watch.py --dry-run                         # print the alert, send nothing
NTFY_TOPIC=your-topic python3 dune_watch.py --test      # send a test alert
NTFY_TOPIC=your-topic python3 dune_watch.py             # a real check
```

## Things to know

- GitHub's timer is approximate. Runs can start 10 minutes late or more when GitHub is busy.
- Anyone who knows an ntfy topic name can read its messages. Keep the name in the secret, never in the code.
- Cue lists after-midnight shows under the evening before. The alert marks these "(after midnight)".
- The script reads Cue's page layout as it was in November 2026. If Cue redesigns the site, the failure warning fires and the reading code needs an update.
- Once the film is out, Cue adds showtimes every week and each batch triggers an alert. Disable the workflow from the Actions tab when you've booked.

This is a personal project and has no connection to Cue Cinemas. It makes a couple of page requests every 15 minutes, about what a person refreshing the page would.

