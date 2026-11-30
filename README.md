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
```

The bot Lambda also uses:
- **DynamoDB** for organizers, their events and the bot's config ([Database](#database))

## One-time setup

1. **Discord app.** The Teatime app exists in the
   [Developer Portal](https://discord.com/developers/applications).
   - **Public Key** is already in [config.env](./config.env) as `DISCORD_PUBLIC_KEY_PROD` (public, safe to commit)
   - **Application ID** → repo **variable** `DISCORD_APP_ID_PROD` = `1577053139000102973`
   - **Bot Token** (Bot tab → Reset Token) → repo **secret** `DISCORD_BOT_TOKEN_PROD`.
     Only command registration uses it; the Lambda doesn't.
2. **AWS access.** The pipelines use the org-level secrets
   `AWS_ROLE_ARN_LAMBDA_APIGW_DDB_SQS` (Terraform) and `AWS_ROLE_ARN_S3`
   (artifact upload). Repos in the `enpicie` org inherit them.
3. **Deploy.** Push a version tag (`git tag 1.0.0 && git push origin 1.0.0`).
   The Release Pipeline runs the tests, deploys prod and registers every command.
4. **Point Discord at it.** Copy the `interactions_endpoint_url` Terraform output
   (in the deploy job's log) into the app's **General Information →
   Interactions Endpoint URL**. It has the shape
   `https://<api-id>.execute-api.<region>.amazonaws.com/prod/teatime`.
   Discord pings it to verify when you save, and the bot answers the ping.
5. **Invite the bot** to the organizer server (OAuth2 → URL Generator → scopes
   `bot` + `applications.commands`) and try `/ping`.
6. **Create the CONFIG record** by hand in the DynamoDB console (table
   `teatime-data-prod`): `PK` = `CONFIG`, `SK` = `CONFIG`,
   `organizer_role_id` = the organizer role's id (a string), and
   `admin_discord_ids` = a list of Discord user ids (strings). Until it exists,
   every command answers that Teatime isn't set up yet.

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

## Starter commands

| Command | Group | Shows |
|---|---|---|
| `/ping` | `general` | The minimum: endpoint, signature check, dispatch |
| `/note name [content]` | `notes` | DynamoDB reads and writes, a permission check (saving needs Manage Server), autocomplete |

Replace the example groups with your own (and update their lines in
`command_map.py`) once you've built your own commands.

## Database

There's one DynamoDB table (`teatime-data-<env>`) with on-demand billing.
Every record for a Discord server shares `PK = SERVER#<server_id>`, and the
`SK` prefix says what kind of record it is, so one Query can return every record
of a kind for a server. [src/database/](./src/database/) holds the access
functions and dataclass models. Each model has a `Keys` class, fields with
`db_key` metadata, and `from_dynamodb`.

To make a record expire automatically, set an `expires_at` attribute (epoch
seconds). Test against a fake table with `moto` (`mock_aws`), started in `setUp` as
[tests/commands/event/test_event_commands.py](./tests/commands/event/test_event_commands.py)
does.

## CI/CD

| Trigger | Pipeline | Does |
|---|---|---|
| Push tag `X.Y.Z` (or manual) | Release Pipeline | tests + lint + `terraform validate` → deploy prod → register all commands |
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

Time zones come from the system's zone data, which Linux (CI, Lambda) has and
Windows lacks. On Windows, point `PYTHONTZPATH` at a `tzdata/zoneinfo`
directory before running the tests.

## Conventions

The code style is the same as Adomi's: imports through module aliases, mentions
through `message_helper`, a `[name]` prefix on every `print` in `src/`, and
`logger` in `jobs/`. The full rules are in [CLAUDE.md](./CLAUDE.md).
