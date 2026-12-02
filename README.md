# teatime

Teatime keeps Melty Blood events (Actress Again Current Code and Type Lumina)
in one DynamoDB table, for any site that reads the table to show. Trusted
organizers add, edit and remove their own events with slash commands and a
short form. The design, and every rule below, is
[docs/events-design.md](./docs/events-design.md).

It is a serverless Discord bot on AWS Lambda, generated from
[discord-bot-template](https://github.com/enpicie/discord-bot-template). There
is one deployment, prod.

Discord sends each slash command as an HTTP POST to API Gateway, which invokes
the bot Lambda. The Lambda checks Discord's signature, looks the command up in
the command map, runs it, and returns the reply.

```
Discord ──POST──▶ API Gateway ──▶ bot Lambda (src/) ──reply──▶ Discord
                                       │ start.gg dates and images
                                       ▼
                                  SQS ──▶ worker Lambda (jobs/deferred_worker/) ──edit reply──▶ Discord
```

The bot Lambda also uses:
- **DynamoDB** for the events, with a stream of changes for sites that read
  the table ([Database](#database))
- **SQS → deferred worker Lambda** to read an event's dates and images from
  start.gg, which can take longer than Discord's 3 seconds ([Deferred work](#deferred-work))

## Setup

Everything Noah configures, in order. Most of it is by hand, once.

1. **Repo variable and secrets** (GitHub → Settings → Secrets and variables → Actions):
   - variable `DISCORD_APP_ID_PROD` = `1577053139000102973`
   - secret `DISCORD_BOT_TOKEN_PROD` = the bot token (Developer Portal → Bot → Reset Token).
     Only command registration uses it; the Lambdas don't.
   - secret `STARTGG_API_KEY` = a start.gg API token (start.gg → Developer
     Settings). Each release writes it into the AWS secret
     `teatime-startgg-api-token-prod`, which the deferred worker reads to get an
     event's dates and images. The release fails without it.

   The pipelines also use the org-level secrets `AWS_ROLE_ARN_LAMBDA_APIGW_DDB_SQS`
   (Terraform) and `AWS_ROLE_ARN_S3` (artifact upload), which repos in the
   `enpicie` org inherit.
2. **[config.env](./config.env)** is already filled in: the app name, region
   `us-east-2`, the artifact bucket, the public key (`DISCORD_PUBLIC_KEY_PROD`),
   and who may use the bot:
   - `ORGANIZER_ROLE_ID`, the organizer role's id;
   - `ADMIN_DISCORD_IDS`, the admins' Discord user ids, comma-separated
     (`111,222`).

   All of it is public and safe to commit. The release pipeline passes the
   last two to the bot Lambda's environment. Until both are set, every command
   answers that Teatime isn't set up. To change the role or the admins later,
   edit the file and release again. (Ids: Discord → Settings → Advanced →
   Developer Mode, then right-click a name or role → Copy ID.)
3. **Deploy:** push a version tag (`git tag 1.0.0 && git push origin 1.0.0`).
   The Release Pipeline runs the tests, deploys prod, **and registers every
   command with Discord** (step 6). The next steps need what the deploy
   creates.
4. **The interactions URL.** Copy the `interactions_endpoint_url` Terraform
   output (in the deploy job's log) into the Developer Portal → General
   Information → **Interactions Endpoint URL**. It has the shape
   `https://<api-id>.execute-api.us-east-2.amazonaws.com/prod/teatime`. Discord
   pings it when you save, and the bot answers the ping.
5. **The invite.** Invite the bot to the organizer server (OAuth2 → URL
   Generator → scopes `bot` + `applications.commands`) and try `/event-list`.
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
| Any time | Run **Register Discord Bot Slash Commands** from the Actions tab | One command (`event-list`), a prefix (`event` → every `event-*` command), or `all` |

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
| `/event-add name type game region [organizer] [timezone]` | Opens the form for that type; Submit saves |
| `/event-edit event [name] [type] [game] [region] [organizer] [timezone]` | Opens the event's form pre-filled; options given are saved on Submit |
| `/event-remove event` | Asks first, with Remove and Cancel buttons |
| `/event-list` | The caller's events |
| `/help` | What each command does; answers anyone, with no role check, and changes nothing |

`type` is Online series, Online event, Major or Regional (stored as `kind` and
`type`); `game` is Actress Again Current Code, Type Lumina or Both (stored as
the list `games`); `region` is one of five. `organizer` is required for an
online series, optional for an online event, and never kept for a major or
regional. `timezone` is the zone for dates typed in the form; without it, the
region's zone. Every rule, form field and reply is in the design doc, sections
2 and 3.

The form for an online series asks for Frequency, Event link, Description and
Community link; for an online event, major or regional, Event link, Starts,
Ends, Description and Community link. The command's values reach the form's
Submit inside the form's custom_ids, the name and organizer name in the
Description and Community link fields' own ids (design doc, section 3.4), so
nothing is written before a form opens.

Every event whose link is a start.gg tournament or short link goes through one
start.gg lookup on every save: the reply says "Saving…" and the
[deferred worker](#deferred-work) edits it into the result. A standalone
event's start.gg dates replace typed ones; every event gets the tournament's
images (`icon_url`, `banner_url`). Replies show dates as Discord timestamps
(`<t:UNIX:f>`), which each reader's Discord writes in their own zone.

Access, checked on every command, button and form:
1. **The role.** The caller needs the `ORGANIZER_ROLE_ID` role
   ([Setup](#setup) step 2). Discord sends the caller's roles with each
   interaction, so this needs no bot token. A DM has no roles and is refused.
2. **Ownership.** Edit, remove and the buttons act only on the caller's own
   events, and each save checks again. The `event` option lists only those.
   Naming someone as organizer gives them no rights.
3. **Admin.** Ids in `ADMIN_DISCORD_IDS` edit and remove any event, see every
   event in the `event` list, and pass step 1 without the role.

Links must be `https` on the `LINK_HOSTS` list in
[event_helper.py](./src/commands/event/event_helper.py) (start.gg,
challonge.com, tonamel.com, discord.gg, discord.com, discordapp.com, and their
subdomains); a link that fails is left out with the reason in the reply. Add a
host by adding it to `LINK_HOSTS`.

## Database

There's one DynamoDB table (`teatime-data-prod`) with on-demand billing:

| PK | SK | Holds |
|---|---|---|
| `ORG#<owner_id>` | `EVENT#<event_id>` | one of that owner's events |

Every field, which kinds and types have it, and example records are in the
design doc, section 2 ([models/event.py](./src/database/models/event.py) holds
them in code). Someone who posts through the bot has `owner_id` =
`d<discord user id>`. Ownership comes from the key, never an attribute: every
write touches only records under one owner's `PK`.

The table has a `KEYS_ONLY` stream for sites that read the table (Terraform
output `dynamodb_stream_arn`); Teatime creates no consumer for it. The table
has `prevent_destroy`, so a plan that would replace or destroy it fails.

[src/database/](./src/database/) holds the access functions and dataclass
models. Test against a fake table with `moto` (`mock_aws`), started in `setUp`
as [tests/commands/event/test_event_commands.py](./tests/commands/event/test_event_commands.py)
does.

## Deferred work

Discord drops any reply that takes longer than **3 seconds**, and a start.gg
lookup can take longer. So saving an event with a start.gg link is split in two:

1. **Bot Lambda:** check access and the form, save the event (keeping its dates
   and images unless the link changed), call `deferred_dispatch.dispatch("startgg-lookup", event, aws_services, details)`,
   and reply "Saving…".
2. **Worker Lambda** ([jobs/deferred_worker/](./jobs/deferred_worker/)): SQS
   triggers it with the interaction and the details. It finds the tournament
   the link leads to and reads its dates and images from start.gg (token from
   the Secrets Manager secret named by `STARTGG_SECRET_NAME`), writes the images
   (and, for a standalone event, the dates) in one update only if the event
   still exists with the same link, kind and type, and edits the "Saving…" reply
   into the result.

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

## Conventions

The code style is the same as Adomi's: imports through module aliases, mentions
through `message_helper`, a `[name]` prefix on every `print` in `src/`, and
`logger` in `jobs/`. The full rules are in [CLAUDE.md](./CLAUDE.md).
