# n8n workflows (ADR 0012)

Three workflows, exported as JSON with **no credential, no bot token and no chat id**. `tests/test_n8n_workflows.py` checks this. n8n runs only with `--profile n8n` (`make live-up`), on 127.0.0.1:5678. It is pinned to `n8nio/n8n:2.50.8` and licensed under the Sustainable Use License (fair-code, not OSI), which allows self-hosted internal use.

| File | Trigger | What it does |
|---|---|---|
| `ingest.json` | Daily cron (`TW_INGEST_CRON`, default `0 6 * * *`, America/Asuncion), or `POST /webhook/tenderwatch-backfill` with `{"year": 2025}` | Starts a live job (`POST /live/jobs`) and polls it every 30 s. When the job is done it calls the review workflow. If the job failed, it sends one Telegram message with the step and the error. |
| `review.json` | Called by `ingest.json` | Fetches at most 5 cards (`GET /live/cards/batch?limit=5`). The API builds and validates the card text, so it is tender-only. Each card is sent to Telegram (HTML, link previews off) and then marked sent. |
| `watch.json` | Daily cron (`TW_DIGEST_CRON`, default `0 8 * * *`) | Starts a `watch` job, which reads new DNCP debarments at 1 request per second and at most 5 pages. It then builds the digest (`POST /live/digest`) and sends it. |

The workflows only call `http://api-live:8000`, the live API on the compose network. The Telegram chat id comes back from the API (`TW_TELEGRAM_CHAT_ID` in `.env`), so n8n keeps its default `N8N_BLOCK_ENV_ACCESS_IN_NODE=true`.

## One-time setup (Checkpoint A, done by the user)

1. **Create the bot.** In Telegram, open `@BotFather` and send `/newbot`. Choose a name and a username, then copy the bot token it gives you. Do not paste it anywhere else.
2. **Choose the chat.** Send `/start` to your new bot, or add it to a private group and post one message there.
3. **Find the chat id.** Open `https://api.telegram.org/bot<token>/getUpdates` in your browser and find `"chat":{"id": …}`. Put that number in `.env` as `TW_TELEGRAM_CHAT_ID=…`.
4. **Start the services.** Run `make live-up`, then open http://127.0.0.1:5678 and create the local owner account.
5. **Add the credential.** In n8n, go to **Credentials → Add credential → Telegram API**. Name it exactly `TenderWatch Telegram`, paste the token, and save. The token is stored encrypted in the `n8n_data` volume with `N8N_ENCRYPTION_KEY`.
6. **Import the workflows.** Run `make n8n-import`. It reads the credential's id (only the id) and fills it in, sets the crons from `.env`, imports the three workflows and publishes them. Then restart n8n: `docker compose --profile n8n restart n8n`.

Nothing is sent to Telegram before step 6.

## Re-exporting

When a workflow is changed in the UI, export it with `n8n export:workflow --id=<id> --pretty`. Before committing, replace the credential id with `__TW_TELEGRAM_CREDENTIAL_ID__` and put the crons back to their defaults, then run `uv run pytest tests/test_n8n_workflows.py`.
