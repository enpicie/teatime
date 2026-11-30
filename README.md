# teatime

Teatime is the Discord bot trusted organizers use to put Melty Blood events on
the meltysite events page. Organizers add, edit and remove their own events
with slash commands and a short form; the site reads the same table.

It is a serverless Discord bot on AWS Lambda, generated from
[discord-bot-template](https://github.com/enpicie/discord-bot-template). There
is one deployment, prod.

Discord sends each slash command as an HTTP POST to API Gateway, which invokes
the bot Lambda. The Lambda checks Discord's signature, looks the command up in
the command map, runs it, and returns the reply.

```
Discord ──POST──▶ API Gateway ──▶ bot Lambda (src/) ──reply──▶ Discord
                                       │ start.gg dates
                                       ▼
                                  SQS ──▶ worker Lambda (jobs/deferred_worker/) ──edit reply──▶ Discord
```

The bot Lambda also uses:
- **DynamoDB** for organizers, their events and the bot's config ([Database](#database))
- **SQS → deferred worker Lambda** to read a major's or regional's dates from
  start.gg, which can take longer than Discord's 3 seconds ([Deferred work](#deferred-work))

## Setup

Everything Noah configures, in order. Most of it is by hand, once.

1. **Repo variable and secret** (GitHub → Settings → Secrets and variables → Actions):
   - variable `DISCORD_APP_ID_PROD` = `1577053139000102973`
   - secret `DISCORD_BOT_TOKEN_PROD` = the bot token (Developer Portal → Bot → Reset Token).
     Only command registration uses it; the Lambdas don't.

   The pipelines also use the org-level secrets `AWS_ROLE_ARN_LAMBDA_APIGW_DDB_SQS`
   (Terraform) and `AWS_ROLE_ARN_S3` (artifact upload), which repos in the
   `enpicie` org inherit.
2. **[config.env](./config.env)** is already filled in: the app name, region
   `us-east-2`, the artifact bucket and the public key
   (`DISCORD_PUBLIC_KEY_PROD`, public, safe to commit). Nothing to change.

   Then deploy: push a version tag (`git tag 1.0.0 && git push origin 1.0.0`).
   The Release Pipeline runs the tests, deploys prod, **and registers every
   command with Discord** (step 6). The next three steps need what the deploy
   creates.
3. **The start.gg token.** Terraform creates the secret
   `teatime-startgg-api-token-prod` empty. Put a start.gg API token
   (start.gg → Developer Settings) in it, in the console or with:

   ```bash
   aws secretsmanager put-secret-value --region us-east-2 \
     --secret-id teatime-startgg-api-token-prod \
     --secret-string '<start.gg API token>'
   ```

   Until it has a value, a major or regional saves without dates and the reply
   says the start.gg token isn't set up.
4. **Starting data.** [scripts/seed_events.py](./scripts/seed_events.py)
   writes the `CONFIG` record and the first events into `teatime-data-prod`
   from one file. `CONFIG` says who may use the bot (`organizer_role_id`, the
   organizer role) and who is admin (`admin_discord_ids`). Each event is
   written under its owner (`owner_discord_id`, default the first admin), who
   can then edit and remove it in Discord like one they posted. Events go
   through the bot's own rules, and a major's or regional's dates come from
   start.gg, so do step 3 first.

   Copy the example and fill it in. Discord ids go in quotes (Discord →
   Settings → Advanced → Developer Mode, then right-click a name → Copy User
   ID). Then, in Windows PowerShell from the repo, with your AWS login (the
   same credentials the `aws` CLI uses; set `$env:AWS_PROFILE` for a named
   profile):

   ```powershell
   Copy-Item seed\events.example.json seed\events.json
   $env:PYTHONTZPATH = "$env:APPDATA\Python\Python314\site-packages\tzdata\zoneinfo"
   .venv\Scripts\python.exe scripts\seed_events.py seed\events.json
   .venv\Scripts\python.exe scripts\seed_events.py seed\events.json --apply
   ```

   The first run is a dry run: it prints every record it would write and
   every problem (a link left out, a failed date lookup, a refused record),
   and writes nothing. Fix the file until it reads right, then run with
   `--apply`. Running it again is safe: an event with the same owner and name
   is updated, never duplicated. `PYTHONTZPATH` points at time zone data,
   which Windows lacks; without it the script stops, since dates could come
   out a day off. To use a start.gg token without the secret, set
   `$env:STARTGG_API_TOKEN`. `seed/events.json` is git-ignored.

   Until `CONFIG` exists, every command answers that Teatime isn't set up
   yet. Changing the role or the admins later is an edit to the file and
   another run (or to the record in the console), with no release.
5. **The interactions URL.** Copy the `interactions_endpoint_url` Terraform
   output (in the deploy job's log) into the Developer Portal → General
   Information → **Interactions Endpoint URL**. It has the shape
   `https://<api-id>.execute-api.us-east-2.amazonaws.com/prod/teatime`. Discord
   pings it when you save, and the bot answers the ping. Then invite the bot to
   the organizer server (OAuth2 → URL Generator → scopes `bot` +
   `applications.commands`) and try `/ping`.
6. **Registering commands.** Every release registers every command
   automatically, after the deploy. To register by hand instead, run **Register
   Discord Bot Slash Commands** from the Actions tab
   ([Command registration](#command-registration)).

## Command registration

Slash commands must be registered with Discord before they show up in the
client. [scripts/register_commands.py](./scripts/register_commands.py) reads
`command_map` and registers each entry through Discord's API, using the
`DISCORD_APP_ID_PROD` repo variable and `DISCORD_BOT_TOKEN_PROD` secret.

| When | How | What gets registered |
|---|---|---|
| Every release (tag push) | Automatic: the Release Pipeline's `register-commands` job runs after deploy | All commands |
| Any time | Run **Register Discord Bot Slash Commands** from the Actions tab | One command (`ping`), a prefix (`event` → every `event-*` command), or `all` |

The script waits 10s between commands to stay under Discord's rate limit.

Run this to list every command name the map defines:

```bash
PYTHONPATH=src python scripts/list_commands.py
```

Registration creates and updates commands, but it never deletes them. If you
rename or remove a command, delete the old one through Discord's API.
Global commands can take a while to appear in the Discord client.

## How commands work

Commands are discovered from a single dict, `command_map`.

- Each group lives in `src/commands/<group>/` and exports a `CommandMapping` from
  its `mapping.py`.
- [src/commands/command_map.py](./src/commands/command_map.py) merges the groups.
- [src/bot.py](./src/bot.py) dispatches from that dict, and
  [scripts/register_commands.py](./scripts/register_commands.py) registers every
  entry with Discord. So adding an entry to a `mapping.py` is all it takes for a
  command to be dispatched and registered.

```python
"echo": {
    "function": my_commands.echo,                 # (DiscordEvent, AWSServices) -> ResponseMessage
    "description": "Repeat what you say",         # ≤100 chars (Discord limit)
    "params": [
        CommandParam(
            name="text", description="What to repeat",
            param_type=AppCommandOptionType.string, required=True, choices=None,
            # autocomplete=True, autocomplete_handler=my_handlers.text_autocomplete,
        ),
    ]
},
```

**To add a group:** create `src/commands/<group>/` with `__init__.py`,
`<group>_commands.py` and `mapping.py`, then add one line for it to
`command_map.py`.

Buttons and modal submits are routed the same way, by the part of their
`custom_id` before the first `|`: each group's `mapping.py` also exports a
`CustomIdMapping` for its modals and one for its buttons, merged into
`modal_map` and `button_map` in `command_map.py`. An unknown prefix gets a short
private reply and changes nothing.

Every reply is private to the caller, pings nobody and shows no link previews
(`ResponseMessage`).

Error handling:
- Raise `ValueError("message")` from a command, button or modal handler, and the user sees that message.
- Any other exception is logged, and the user gets `bot_messages.GENERAL_ERROR`.
- `tests/commands/test_command_map.py` checks every entry against Discord's
  registration rules, so a bad name or a description over 100 characters fails
  in CI, not at registration.

## Commands

| Command | Does |
|---|---|
| `/ping` | The minimum: endpoint, signature check, dispatch |
| `/event-add type region [host]` | Opens the form for that type; Submit saves |
| `/event-edit event [type] [region] [host]` | Opens the event's form pre-filled; a new type, region or host is saved on Submit |
| `/event-remove event` | Asks first, with Remove and Cancel buttons |
| `/event-list` | The caller's events |

`type` is Online, Major or Regional; `region` is one of the site's five tabs;
`host` is a Discord user and defaults to whoever runs the command. The form
(design: meltysite's `docs/events-design.md`, section 4.1):

| Online ("New online event") | Major or regional ("New major" / "New regional") |
|---|---|
| Event name *, Frequency *, Description, Event link, Community link | Event name *, Event link * (a start.gg tournament), Description, Community link |

A major's or regional's dates are never typed: Teatime reads them from its
start.gg tournament, on add and whenever its link changes. The reply says
"Saving…" and the [deferred worker](#deferred-work) edits it into the result.
A link that isn't a start.gg tournament, or a failed lookup, saves the event
without dates (the page leaves it off) and the reply says why. A start.gg link
is stored as `https://www.start.gg/tournament/<slug>`; anything after the slug
is dropped. Every save replies with an **Edit details** button that reopens
the form.

Access, checked on every command, button and form:
1. **The role.** The caller needs `organizer_role_id` from the `CONFIG`
   record. Discord sends the caller's roles with each interaction, so this
   needs no bot token. A DM has no roles and is refused.
2. **Ownership.** Edit, remove and the buttons act only on the caller's own
   events, and each save checks again. The `event` option lists only those.
   Naming someone as host gives them no rights.
3. **Admin.** Ids in `admin_discord_ids` edit and remove any event, see every
   event in the `event` list, and pass step 1 without the role.

Rules on what is saved ([event_helper.py](./src/commands/event/event_helper.py)):
name up to 80 characters, frequency up to 60, description up to 500, links up
to 200, all plain text; links must be `https` on the `LINK_HOSTS` list
(start.gg, challonge.com, tonamel.com, discord.gg, discord.com,
discordapp.com, and their subdomains), and a link that fails is left out with the reason in the reply.
Add a host by adding it to `LINK_HOSTS`. The events page link in replies is
`EVENTS_PAGE_URL` in [constants.py](./src/constants.py).

## Database

There's one DynamoDB table (`teatime-data-prod`) with on-demand billing:

| PK | SK | Holds |
|---|---|---|
| `ORG#<organizer_id>` | `PROFILE` | who the organizer is (created on their first event) |
| `ORG#<organizer_id>` | `EVENT#<event_id>` | one of that organizer's events |
| `CONFIG` | `CONFIG` | `organizer_role_id` and `admin_discord_ids`, written by the seed script (Setup step 4) |

An event has `event_id`, `organizer_id`, `type`, `region`, `name`,
`host_discord_id`, `host_name`, then `frequency` (online) or `start_date` and
`end_date` (major, regional; from start.gg), and optional `description`,
`event_url` and `community_url`, plus `created_at` and `updated_at`
([models/event.py](./src/database/models/event.py)).

An organizer who arrives through the bot has `organizer_id` = `d<discord user
id>`. Ownership comes from the key: every write touches only records under one
organizer's `PK`. [src/database/](./src/database/) holds the access functions
and dataclass models. Each model has a `Keys` class, fields with `db_key`
metadata, and `from_dynamodb`. Test against a fake table with `moto`
(`mock_aws`), started in `setUp` as
[tests/commands/event/test_event_commands.py](./tests/commands/event/test_event_commands.py)
does.

## Deferred work

Discord drops any reply that takes longer than **3 seconds**, and a start.gg
lookup can take longer. So saving a major or regional is split in two:

1. **Bot Lambda:** check access and the form, save the event without dates,
   call `deferred_dispatch.dispatch("startgg-dates", event, aws_services, details)`,
   and reply "Saving…".
2. **Worker Lambda** ([jobs/deferred_worker/](./jobs/deferred_worker/)): SQS
   triggers it with the interaction and the details. It reads the tournament's
   dates from start.gg (token from the Secrets Manager secret named by
   `STARTGG_SECRET_NAME`), writes them only if the event still exists with the
   same link, and edits the "Saving…" reply into the result.

The edit is authenticated by the interaction's own token, which is valid for
15 minutes, so the worker doesn't need the bot token. The worker is packaged
on its own and **cannot import `src/`**. Code needed on both sides is copied,
with a `MIRROR:` comment on each copy.

If the job raises, the worker answers with the general error instead of
re-raising. That stops SQS from re-running it. A message that still fails 3
times (e.g. the Discord edit itself failed) moves to the `-dlq` queue, where
you can inspect it.

## CI/CD

| Trigger | Pipeline | Does |
|---|---|---|
| Push tag `X.Y.Z` (or manual) | Release Pipeline | tests + lint + `terraform validate` → deploy prod (bot and worker) → register all commands |
| Manual | Register Discord Bot Slash Commands | register one command, a prefix (`event` = `event-*`), or `all` |

There is one deployment, prod (Noah, 2026-11-30: "one bot deployment is fine"),
so a push to a branch deploys nothing. API Gateway throttles the bot's route
to 10 requests a second with bursts of 20 (`terraform/infra/main.tf`).

Deploys run as one Terraform root (`terraform/infra`). State is stored in S3 at
`projects/teatime/prod/infra.tfstate`, managed by
`enpicie/gh-action-workflow-terraform-run`. Lambda layers are rebuilt only when a
`requirements.txt` changes. Use *force_rebuild_layer* to override.

Local checks:

```bash
make test
```

```bash
make lint
```

There is no local Discord stack. Interactions need the deployed endpoint, so
end-to-end testing happens on the one (prod) deployment.

Tests never reach AWS or start.gg: [conftest.py](./conftest.py) pins fake AWS
credentials, moto answers every AWS call, and start.gg is mocked.

Time zones (start.gg dates are read in the tournament's zone) come from the
system's zone data, which Linux (CI, Lambda) has and Windows lacks. On Windows,
point `PYTHONTZPATH` at a `tzdata/zoneinfo` directory before running the tests.

## Conventions

The code style is the same as Adomi's: imports through module aliases, mentions
through `message_helper`, a `[name]` prefix on every `print` in `src/`, and
`logger` in `jobs/`. The full rules are in [CLAUDE.md](./CLAUDE.md).
