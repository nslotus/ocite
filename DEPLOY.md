# Ocite on cPanel

## The live setup (checked 2026-12-04)
- App folder: `/home/<cpanel-user>/onfile` (Python 3.13, virtualenv `/home/<cpanel-user>/virtualenv/onfile/3.13`)
- The bot runs by polling, from cron, every minute:
  `cd /home/<cpanel-user>/onfile && <virtualenv>/bin/python -m citebot poll --seconds 55 >> data/poll.log 2>&1`
- No webhook and no domain are needed for polling.
- `.env`, `data/` (pack, orders, billing, Jev cache) and `travel/` live only on the server. Never overwrite them with a code update.

## Updating the code
1. On the PC, run the tests, then zip the changed files with their `citebot/` paths.
2. File Manager > `onfile` > Upload the zip, then Extract it into `/home/<cpanel-user>/onfile` (overwrite).
3. The next cron run uses the new code. For the web app, also edit `tmp/restart.txt`.

Rollback: upload the previous versions of the same files (`git show <commit>:on-file/citebot/<file>`). Before the Stars update the server ran `bot.py` and `__main__.py` from 46cb992 and `pay.py` from 1b27263.

## Optional settings in the server `.env`
- `FREE_UNLOCKS=0` turns off the one free article per person (on by default).
- Explain simply: `LLM_PROVIDER=openai` and `LLM_API_KEY=` (your OpenAI key; each tap costs money). Without them the button is hidden.

## After a payment change
Pay one reply in Stars from your own Telegram, check it arrives, then refund it:
`python -m citebot refund <order id>` (cPanel has no Terminal tile here; run it as a one-off cron job if there is no SSH).

## Updating the law pack
See "Strict packs, weekly updates and rollback" in README.md.

## Web API
The same folder is a Passenger app (`passenger_wsgi.py`). `X402_MODE` demo accepts unsigned payments: do not issue API keys on the server while it is in demo mode.
