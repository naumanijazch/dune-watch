# This file goes in your GitHub repository at:
#   .github/workflows/watch.yml
# It tells GitHub to run dune_watch.py on a schedule.

name: Dune ticket watch

on:
  schedule:
    # Every 15 minutes. GitHub is busiest on the hour, so these minutes
    # are offset to cut down on delays. Times here are in UTC.
    - cron: "7,22,37,52 * * * *"
  workflow_dispatch:   # adds a "Run workflow" button for manual runs
    inputs:
      test:
        description: "Send a test alert instead of a real check"
        type: boolean
        default: true

permissions:
  contents: write   # lets the run save state.json back to the repository

concurrency:
  group: dune-watch   # never run two checks at the same time
  cancel-in-progress: false

jobs:
  check:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@v4

      - name: Check Cue Cinemas
        env:
          NTFY_TOPIC: ${{ secrets.NTFY_TOPIC }}
          EMAIL_USER: ${{ secrets.EMAIL_USER }}
          EMAIL_APP_PASSWORD: ${{ secrets.EMAIL_APP_PASSWORD }}
          EMAIL_TO: ${{ secrets.EMAIL_TO }}
        run: python3 dune_watch.py ${{ (github.event_name == 'workflow_dispatch' && inputs.test) && '--test' || '' }}

      - name: Remember what has been seen
        run: |
          if [ -f state.json ]; then
            git config user.name "dune-watch"
            git config user.email "dune-watch@users.noreply.github.com"
            git add state.json
            git diff --cached --quiet || (git commit -m "Update seen showtimes" && git push)
          fi
