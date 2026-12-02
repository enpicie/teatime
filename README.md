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
- **DynamoDB** for organizers and their events ([Database](#database))
- **SQS → deferred worker Lambda** to read a major's or regional's dates from
  start.gg, which can take longer than Discord's 3 seconds ([Deferred work](#deferred-work))

## Setup

Everything Noah configures, in order. Most of it is by hand, once.

1. **Repo variable and secrets** (GitHub → Settings → Secrets and variables → Actions):
   - variable `DISCORD_APP_ID_PROD` = `1577053139000102973`
   - secret `DISCORD_BOT_TOKEN_PROD` = the bot token (Developer Portal → Bot → Reset Token).
     Only command registration uses it; the Lambdas don't.
   - secret `STARTGG_API_KEY` = a start.gg API token (start.gg → Developer
     Settings). Each release writes it into the AWS secret
     `teatime-startgg-api-token-prod`, which the deferred worker reads to get a
     major's or regional's dates. The release fails without it.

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
| `/event-add type region [organizer]` | Opens the form for that type; Submit saves |
| `/event-edit event [type] [region] [organizer]` | Opens the event's form pre-filled; a new type, region or organizer is saved on Submit |
| `/event-remove event` | Asks first, with Remove and Cancel buttons |
| `/event-list` | The caller's events |
| `/help` | What each command does; answers anyone, with no role check, and changes nothing |

`type` is Online, Major or Regional; `region` is one of the site's five tabs.
`organizer` is a Discord user with no default, shown on the events page.
An online event must have one: `/event-add type:Online` without it, or an
`/event-edit` that would leave an online event without one, gets a private
reply saying so and opens no form. An online event keeps its organizer when
`/event-edit` leaves the option out. Majors and regionals have no organizer:
one given is not saved (the reply says so), and switching an event to major or
regional drops its organizer. The form
(design: meltysite's `docs/events-design.md`, section 4.1):

| Online ("New online event") | Major or regional ("New major" / "New regional") |
|---|---|
| Event name *, Frequency *, Description, Event link, Community link | Event name *, Event link * (a start.gg tournament), Description, Community link |

Every event whose link is a start.gg tournament or short link goes through
one start.gg lookup, on add and on every save. A major's or regional's dates
are never typed: the lookup reads its start and end times from the tournament
and stores them in UTC. For every type, it also stores links to the
tournament's images, kept for the events page and never shown in replies: start.gg's `profile` image becomes
`icon_url` and its `banner` image `banner_url` (the first of each), only when
the link is `https` on `images.start.gg` exactly, at most 2000 characters, with
no login or port. An image the tournament no longer has is removed. A failed
lookup changes nothing, and the reply keeps the dates the event already had. Replies show them as Discord timestamps, which each reader's
Discord writes in their own time zone (`<t:UNIX:f>`, long date with short time;
Discord's [message formatting reference](https://docs.discord.com/developers/reference),
Timestamp Styles). The reply says
"Saving…" and the [deferred worker](#deferred-work) edits it into the result.
A link that isn't a start.gg tournament, or a failed lookup on an event with no
dates yet, saves the event without dates (the page leaves it off) and the reply
says why. Changing the link clears the dates and images; switching to online
clears the dates. An online event gets only the images: it keeps its link as
saved, so a series' short link keeps leading to its newest edition. A start.gg link
is stored as `https://www.start.gg/tournament/<slug>`; anything after the slug
is dropped. A start.gg short link (`https://www.start.gg/house-party`, with or
without `/details`) works too: start.gg's API can't look one up, so the worker
reads the redirect start.gg's website gives for it
(`/tournament/<slug>/details`); on a major or regional it stores the
tournament's own link along with the dates. Only a one-part path is a short
link: other start.gg pages (`/league/<name>/details`, `/user/<id>`) are kept as
typed and get no lookup. A short link that doesn't lead to a tournament gets no
dates or images, and the reply says so. Every save replies with an **Edit details** button that reopens
the form.

Access, checked on every command, button and form:
1. **The role.** The caller needs the `ORGANIZER_ROLE_ID` role
   ([Setup](#setup) step 2). Discord sends the caller's roles with each
   interaction, so this needs no bot token. A DM has no roles and is refused.
2. **Ownership.** Edit, remove and the buttons act only on the caller's own
   events, and each save checks again. The `event` option lists only those.
   Naming someone as organizer gives them no rights.
3. **Admin.** Ids in `ADMIN_DISCORD_IDS` edit and remove any event, see every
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
| `ORG#<owner_id>` | `EVENT#<event_id>` | one of that owner's events |

An event has `event_id`, `owner_id` (who posted it), `type`, `region`, `name`,
then `organizer_discord_id`, `organizer_name` and `frequency` (online) or
`start_at` and `end_at` (major, regional; UTC ISO 8601 such as `2027-02-14T15:00:00Z`, straight
from start.gg's `startAt` and `endAt`; with no `endAt`, `end_at` is `start_at`)
and optional `icon_url` and `banner_url` (any type; links to the `profile` and
`banner` images of the start.gg tournament its link leads to, stored only when
there is one),
and optional `description`,
`event_url` and `community_url`, plus `created_at` and `updated_at`
([models/event.py](./src/database/models/event.py)).

Someone who posts through the bot has `owner_id` = `d<discord user id>`.
Ownership comes from the key, never an attribute: every write touches only
records under one owner's `PK`, and the owner is read back from the `PK`.
Events saved by 1.1.1 and earlier carry the owner as `organizer_id` and a
`host_*` pair; they work unchanged, and the next save rewrites them without
those (an online one needs `organizer` before it can be edited).

[src/database/](./src/database/) holds the access functions
and dataclass models. Each model has a `Keys` class, fields with `db_key`
metadata, and `from_dynamodb`. Test against a fake table with `moto`
(`mock_aws`), started in `setUp` as
[tests/commands/event/test_event_commands.py](./tests/commands/event/test_event_commands.py)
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
   (and, for a major or regional, the dates) in one update only if the event
   still exists with the same link and is still dated or still online, and edits
   the "Saving…" reply into the result.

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
