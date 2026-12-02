# Teatime events — design

Status: **approved to build release 1, 2026-12-01.** Noah: "you can go ahead and build". Release 1
(sections 2–3 and the stream, 2.8) is built on branch `event-kinds-games`, not yet released. The
read API (section 4) is designed and **held**. The start.gg sync (Appendix B) is **proposed, not
approved**.

How to read it:

- Quotes from Noah are his decisions, with their dates.
- **Default (amendable)** marks a choice made while writing or building; each can be changed.
- Sections 1–7 are what a builder needs. **Appendix A** holds one-time steps (migration, rollback,
  the change-over for sites); they expire once done. **Appendix B** is the unapproved sync.
- Teatime names no consuming site. Sites are "sites that read the table".

## 1. What Teatime is for

Noah, 2026-12-01:

> "Teatime was originally built to store event data for Melty Blood Actress Again Current Code
> Events to show on a website. It's been a custom built solution from the start.
>
> Now the scope broadens slightly: this is a tool for event awareness for Melty Blood. This now
> includes also the current version of the game: Type Lumina (and eventually Twi-Lumina when it
> is out, eclipsing Type Lumina)."

> "Teatime is now the Melty Blood event awareness product that owns data for melty blood events."

> "Teatime as a whole is now built around supporting storing the data for events of the above
> types in dynamodb so that their data can be used to make the events visible."

> "this bot may be the core of more future ops and thus getting the data model and flow right is
> really critical."

Teatime has the table (section 2), the bot that trusted organizers use to add, edit and remove
events (section 3), a stream of changes to the table (2.8), and, when Noah releases it, a public
read API (section 4). How a site shows events is the site's business, not Teatime's.

Earlier direction that still holds: organizers "submit their events and update independent of me";
"schema should be simple, information should be simple" (2026-11-28); "this is info about the event
series going on to provide a high level view of options" (2026-11-30).

## 2. The data

Noah, 2026-12-01: "The core of ths is the data. The data model doesnt need to change as the data
should always encapsulate a high-level description of an event."

### 2.1 Records and keys

One table, `teatime-data-prod` (us-east-2, pay-per-request), created by `terraform/infra/dynamodb.tf`.
One kind of record Teatime writes:

| PK | SK | Holds |
|---|---|---|
| `ORG#<owner_id>` | `EVENT#<event_id>` | one event |

- `owner_id` is `d<discord user id>`, whoever posted it through the bot. The owner is read from the
  key, never from an attribute.
- Every reader reads only `EVENT#` items. Older `SK = PROFILE` items may still be in the table;
  nothing reads them, and Noah may delete them by hand. Events saved before 1.1.2 may carry
  `organizer_id` and `host_*`; they are ignored and dropped on the next save.

### 2.2 Kinds and types

Noah, 2026-12-01:

> "so now we have this event dichotomy:
> * Online event series
> * Standalone events - subtypes are Online, Major, Regional"

> "Majors and Regionals are offline cases of standalone events. [...] However, standalone events
> now includes online events."

| `kind` | `type` | Called in the bot |
|---|---|---|
| `series` | `online` | Online series |
| `standalone` | `online` | Online event |
| `standalone` | `major` | Major |
| `standalone` | `regional` | Regional |

No other pair is valid. Noah ruled **kind + type**, 2026-12-01. `type` keeps its three values so a
reader that knows only `type` keeps working.

### 2.3 Games

Noah, 2026-12-01: "commands should have a required parameter for game with options "Actress Again
Current Code", "Type Lumina", or "Both" and now game is an added field on any event." He ruled
**a list, code `lumina`**, 2026-12-01.

- `games`: a DynamoDB list of strings, never empty, no repeats, in this fixed order:

  | Code | Name |
  |---|---|
  | `aacc` | Actress Again Current Code |
  | `lumina` | Type Lumina |

- "Both" is stored as `["aacc", "lumina"]`. Twi-Lumina, when it exists, gets its own code
  (`twilumina`); stored lists stay true, and only the command's choices change.

### 2.4 Event fields

"Typed" means an organizer enters it in the bot; "start.gg" means only the lookup writes it.

| Field | Series | Online event | Major, Regional | Rule | Source |
|---|---|---|---|---|---|
| `event_id` | ✓ | ✓ | ✓ | 6 random lowercase letters and digits | bot |
| `owner_id` | ✓ | ✓ | ✓ | from the key | bot |
| `kind`, `type` | `series`, `online` | `standalone`, `online` | `standalone`, `major`/`regional` | 2.2 | typed (command) |
| `games` | ✓ | ✓ | ✓ | 2.3; required | typed (command) |
| `region` | ✓ | ✓ | ✓ | `north-america`, `latam-north`, `south-america`, `emea`, `asia`; required | typed (command) |
| `name` | ✓ | ✓ | ✓ | required, up to 80 | typed (command) |
| `organizer_discord_id` | required | optional | never | Discord user id, 17–20 digits | typed (user picker) |
| `organizer_name` | required | with the id | never | display name when saved, up to 80 | from Discord with the pick |
| `frequency` | required | never | never | free text up to 60 | typed (form) |
| `start_at` | never (Appendix B proposes it) | needed to be listed | needed to be listed | UTC `2027-02-14T15:00:00Z` | start.gg when the link is a start.gg one and the lookup works, else typed (2.5) |
| `end_at` | never | when `start_at` is | when `start_at` is | same form, on or after `start_at`; `start_at` when no end is known | the same |
| `description` | ✓ | ✓ | ✓ | optional, up to 500, newlines kept | typed (form) |
| `event_url` | optional | optional | optional | link rule; a start.gg link is cleaned (3.5) | typed (form) |
| `community_url` | ✓ | ✓ | ✓ | optional, link rule | typed (form) |
| `icon_url`, `banner_url` | ✓ | ✓ | ✓ | the tournament's first `profile` / `banner` image; image rule | start.gg |
| `created_at`, `updated_at` | ✓ | ✓ | ✓ | UTC | bot |

**Organizer.** Noah, 2026-12-01, on an Online event: **Optional** — saved and shown when given, no
refusal when left out. An Online series still requires one; a Major or Regional never has one.
**Default (amendable):** an Online event's organizer can be replaced on edit but not cleared,
except by switching the event to Major or Regional.

**An Online event may have no start.gg link and no start.gg dates.** Noah, 2026-12-01: "standalone
online events won't always have a startgg link and thus manual date input would be relevant."
Readers must not expect either.

**Text rule.** Plain text, never HTML. Control characters are dropped; single-line fields have
whitespace collapsed. Caps are checked on save.

**Link rule.** `https` only, on `start.gg`, `challonge.com`, `tonamel.com`, `discord.gg`,
`discord.com`, `discordapp.com` or a subdomain; no spaces, backslash, login or port; at most 200
characters as typed. The list is `event_helper.LINK_HOSTS`; Noah adds hosts as organizers need them.

**Image rule.** `https` on `images.start.gg` exactly, at most 2000 characters, no login or port;
anything else counts as no image.

**Reading the table: the contract for sites.** This is the one place it is written; it follows the
table above.

- Read only items whose `SK` begins with `EVENT#`; ignore every other `SK` (old `PROFILE` items).
  The owner is the `PK` after `ORG#`. Scan and follow `LastEvaluatedKey`.
- Valid records have one of the four `kind`/`type` pairs (2.2), a known `region`, a non-empty
  `games` list (DynamoDB `L` of strings) and a `name`. A record missing `kind` or `games`, or with
  an invalid pair, is not valid yet (not migrated, or edited by hand): leave it out; don't guess
  `kind` from `type` or `games` as AACC.
- Game codes: `aacc`, `lumina`, in that order; a future `twilumina` may appear. Drop codes you
  don't know; if none remain, leave the record out.
- Every attribute is a string except `games`. An absent attribute has no value (empty values are
  not stored). Times are UTC `YYYY-MM-DDTHH:MM:SSZ`; `end_at` equals `start_at` when no end is known.
- A series has `frequency` and an organizer and no dates. A standalone record without `start_at`
  has no dates yet. An Online event may have no organizer, no start.gg link and no start.gg dates;
  a Major or Regional may have no `event_url`.
- All text is plain text: render it as text, never HTML. Ignore attributes not in the table,
  including the old `organizer_id`, `host_discord_id`, `host_name`.
- Changes: the table's stream is `KEYS_ONLY` (2.8): each record carries only the changed item's
  `PK` and `SK`; rescan on any record. Its ARN is the Terraform output `dynamodb_stream_arn` once
  deployed. A reader creates its own consumer and IAM.

### 2.5 Dates and time zones

Kept from earlier: times are stored in UTC and shown in each reader's zone. **One rule for every
standalone event: a working start.gg link wins, otherwise the dates are typed** (taken at the
doc's recommendation when Noah said "go ahead and build"; it relaxes "date for majors will always
be automatically retrieved", 2026-11-30, for events with no start.gg tournament).

1. A standalone form has **Starts** and **Ends**, typed as `YYYY-MM-DD HH:MM` (24-hour); a `T` in
   place of the space is accepted. **Default (amendable):** a date alone means 00:00 for Starts and
   23:59 for Ends.
2. **The zone** is the command's `timezone` option for that add or edit, else the region's default,
   and the form names it under each date field. **Default (amendable):** North America
   `America/New_York`, LATAM North `America/Mexico_City`, South America `America/Sao_Paulo`, EMEA
   `Europe/Paris`, Asia `Asia/Tokyo`. Converted with `zoneinfo` (`fold=0` in a daylight-saving gap
   or overlap). Only UTC is stored; the edit form shows stored dates in the zone for that edit, and a
   re-save converts back from the same zone.
3. **Ends** is optional; with none, `end_at` is `start_at`.
4. With a start.gg tournament or short link, the lookup runs on save (3.5) and its dates replace
   typed ones; if it fails, typed dates stay.
5. A standalone event with no dates is saved; the reply says it won't be listed until it has dates.

**`timezone` choices** (IANA values): US Pacific, US Mountain, US Central, US Eastern, Mexico City,
Bogotá, Lima, Santiago, São Paulo, Buenos Aires, UTC, UK, Central Europe, Eastern Europe, Gulf
(Dubai), India, Singapore, China, Japan, Korea, Sydney. **Default (amendable).** The bot depends on
the `tzdata` package (`requirements.txt`), not on the Lambda image's zone files.

### 2.6 Example records

An Online series (organizer, frequency and image values illustrative):

```json
{
  "PK": "ORG#d221877940508557313", "SK": "EVENT#1kroo9", "event_id": "1kroo9",
  "owner_id": "d221877940508557313",
  "kind": "series", "type": "online", "games": ["aacc"], "region": "north-america",
  "name": "Midweek Melting",
  "organizer_discord_id": "123456789012345678", "organizer_name": "Melty NA",
  "frequency": "Every Wednesday",
  "event_url": "https://www.start.gg/midweekmelty",
  "icon_url": "https://images.start.gg/images/tournament/1/image-a.png",
  "banner_url": "https://images.start.gg/images/tournament/1/image-b.png",
  "created_at": "2026-12-01T03:12:44Z", "updated_at": "2026-12-01T03:12:44Z"
}
```

An Online event with typed dates (Starts `2027-01-15 19:00`, Ends `2027-01-15 23:00`, US Eastern)
and no organizer:

```json
{
  "PK": "ORG#d123456789012345678", "SK": "EVENT#k7q2mz", "event_id": "k7q2mz",
  "owner_id": "d123456789012345678",
  "kind": "standalone", "type": "online", "games": ["lumina"], "region": "north-america",
  "name": "Lumina Winter Online Cup",
  "start_at": "2027-01-16T00:00:00Z", "end_at": "2027-01-16T04:00:00Z",
  "event_url": "https://challonge.com/lumina-winter-cup",
  "created_at": "2026-12-20T18:02:11Z", "updated_at": "2026-12-20T18:02:11Z"
}
```

A Major from start.gg: `kind: standalone`, `type: major`, `games: ["aacc"]`, `event_url` its
tournament link, `start_at`/`end_at`/`icon_url`/`banner_url` from start.gg, no organizer fields.

### 2.7 Rules about the table

- **Ownership comes from the key:** every write touches only one owner's `ORG#` records; admins are
  the exception (3.1). Naming someone as organizer gives them no rights.
- **Hand fixes** are Noah's and unchecked by the bot; each is a conditional `update-item` on the
  item's current `event_url` and `type`.
- **A record the rules don't accept** (no or unknown `kind`, `type`, `games` or `region`): the bot
  lists it and lets its owner or an admin fix it (3.7). **Default (amendable): no fallback** that
  guesses `kind` from `type` or `games` as AACC.
- Readers scan the whole table; with a few dozen events that is one page.

### 2.8 The stream

The table has a DynamoDB stream, `stream_view_type = "KEYS_ONLY"`, and the Terraform output
`dynamodb_stream_arn`
([DynamoDB Streams](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/Streams.html)).
Passed on by Noah, 2026-12-01: a consumer rescans the whole table on any change, so it never needs
item images, and a view type can't be changed without replacing the stream (a new ARN), so
`KEYS_ONLY` once. Each stream record names the changed item's `PK` and `SK` only.

- Teatime owns no consumer: no Lambda, mapping or IAM for one. Whoever consumes it creates those.
- Adding a stream updates the table in place: the AWS provider's `stream_enabled` and
  `stream_view_type` carry no `ForceNew` and are applied through `UpdateTable`
  ([provider source, v6.36.0, `internal/service/dynamodb/table.go`](https://github.com/hashicorp/terraform-provider-aws/blob/v6.36.0/internal/service/dynamodb/table.go)).
- **Default (amendable), Noah to rule:** the table has `lifecycle { prevent_destroy = true }`, so any
  plan that would replace or destroy it fails instead of deleting the data.

## 3. The bot

A separate bot, not Adomi (Noah, 2026-11-30: "i dont want to bloat adomin").

### 3.1 Access, three layers

Unchanged (`src/utils/permissions_helper.py`). Noah, 2026-11-30: "require the given role", "user
can only modify events they own/have posted", "i have admin rights to modify anything".

1. **The role.** Every event command, button and form first checks `ORGANIZER_ROLE_ID`. A DM has no
   roles and is refused.
2. **Ownership.** Edit, remove, **Edit details** and form submits act only on the caller's own
   events; the pick list shows only those, and each save checks again.
3. **Admin.** Ids in `ADMIN_DISCORD_IDS` edit and remove every event and pass layer 1 without the
   role.

Both values are public, in `config.env`. Until both hold ids, every command answers that Teatime
isn't set up. `/help` runs no checks. Every reply is private.

### 3.2 Commands and their options

Noah, 2026-12-01: "this means it may be more helpful to move event name parameter to the command
input parameter directly even if it means mutations are now awkward." Built that way (3.4).

**`/event-add`** (required options first):

| Option | Kind | Required | Notes |
|---|---|---|---|
| `name` | text, 1–80 (`max_length`) | yes | |
| `type` | choice: Online series, Online event, Major, Regional | yes | sets `kind` and `type`; one option, so an invalid pair can't be picked. **Default (amendable).** |
| `game` | choice: Actress Again Current Code, Type Lumina, Both | yes | sets `games` |
| `region` | choice of the five | yes | |
| `organizer` | user picker | no | required for Online series, optional for Online event, not used for Major and Regional |
| `timezone` | choice (2.5) | no | the zone for dates in this form |

**`/event-edit`**: `event` (required, the pick list) and the same six, optional; any given replaces
the stored value on Submit. A new `name` renames. **Default (amendable):** `game` is optional on edit.

**`/event-remove event`**, **`/event-list`**: as before; list lines read
`- Midweek Melting (North America, Online series, AACC): Every Wednesday`.

**`/help`** text (built in; Noah approves wording on sight before any release):

```text
**Teatime** keeps Melty Blood events (Actress Again Current Code and Type Lumina) for event pages.

`/event-add name type game region [organizer] [timezone]` — Add an event. A form opens for the details. Online series need an organizer.
`/event-edit event [name] [type] [game] [region] [organizer] [timezone]` — Change one of your events. Its form opens, filled in.
`/event-remove event` — Remove one of your events.
`/event-list` — List your events.

Only you can see Teatime's replies.
```

**The pick list** (`event`, autocomplete): the caller's events (all for an admin) whose name contains
what was typed, up to 25, labelled `Name (Region, Type label, games)` cut to 100, value
`<owner_id>|<event_id>`.

Discord limits relied on: 25 options per command, option names 1–32, descriptions 1–100, choice
names and values up to 100, string `max_length` up to 6000
([Application Commands](https://docs.discord.com/developers/interactions/application-commands)).

### 3.3 The forms, by type

A modal holds 1–5 components, title up to 45, and can't be opened from a modal submit
([Receiving and Responding](https://docs.discord.com/developers/interactions/receiving-and-responding)).
Each field is a Label (label up to 45, description up to 100) wrapping a text input whose own
`custom_id` (1–100) comes back with its value on submit
([Component Reference](https://docs.discord.com/developers/components/reference), "Text Input
Interaction Response Structure"). Edits open the same form pre-filled.

**Online series** — "New online series" / "Edit online series": Frequency (required, 60; "How often
this event runs (e.g. First Wed. of the month, Biweekly, etc.)"), Event link (200), Description
(500, paragraph), Community link (200).

**Online event, Major, Regional** — "New online event" / "New major" / "New regional" (and "Edit …"):

| Field | Required (cap) | Under the label |
|---|---|---|
| Event link | no (200) | A start.gg tournament link fills in the dates for you |
| Starts | no (16) | YYYY-MM-DD HH:MM, 24-hour, `<zone label>` time. Leave empty with a start.gg link |
| Ends | no (16) | Optional. Same format and time zone |
| Description | no (500, paragraph) | |
| Community link | no (200) | |

**Changing type on edit** switches the form: series → standalone drops `frequency`; standalone →
series drops the dates; to Major or Regional drops the organizer; to Online series needs an
organizer, stored or given.

### 3.4 Carrying values from the command to the form

A modal submit carries only custom_ids and typed text; the command's options are gone by then. The
name doesn't fit in the modal's own 100-character `custom_id` beside the other values (144–230
characters at full length), so the long values ride in the fields' own custom_ids (option F, taken
at the doc's recommendation when Noah said "go ahead and build"):

- **Modal id:** `event-new|<type>|<region>|<games>|<zone>|<organizer id>` (at most 39) or
  `event-save|<owner_id>|<event_id>|<type>|<region>|<games>|<zone>|<organizer id>` (at most 83).
  Codes: type `s`/`o`/`m`/`r`; region `0`–`4`; games `a`/`l`/`b` (`b` only in transit); zone `00`–`20`,
  or `--` when the option wasn't given (the region's default applies). The organizer id is empty
  when none is given. Owner ids are checked to `d` + 17–20 digits, event ids to at most 20 lowercase
  letters and digits.
- **Field ids:** the attribute the field fills (`frequency`, `event_url`, `description`,
  `community_url`), or `starts` / `ends`. The Description and Community link fields (on every form)
  carry a value after the key: `description|<event name>` (at most 92) and
  `community_url|<organizer name>` (at most 94). Each field id is split at its **first** `|`, since
  names may contain one.
- The **Edit details** button builds the ids from the stored event. Nothing is written before a
  form opens.
- **Checked again on submit**, exactly as if typed: the modal id must have the shape above (else
  the "form has expired" reply, which also answers forms from 1.1.8), codes must map to choices, the
  organizer id must be 17–20 digits, both names are cleaned, capped at 80 and the event name must not
  be blank, and
  ownership is checked against the event ref. A crafted request can save only what its sender could
  have typed.
- **Not tested live.** Discord stores custom_id as UTF-8 (staff comment on
  [discord-api-docs #6561](https://github.com/discord/discord-api-docs/issues/6561)), but how the
  100 is counted for non-ASCII text isn't documented. **Default (amendable):** a carried value whose
  field id exceeds 100 UTF-16 units is refused at the command (3.7). So an event name of emoji alone
  fits up to 44 (`description|` is 12 units, each emoji 2); any ASCII name up to 80 fits. Release 1's first live use
  saves an event named with accents, Japanese and an emoji and checks it saves exactly as typed. If
  that fails, the fallback is a short-lived draft record keyed under the caller, carrying every
  value, with only its id in the form.

Longest custom_ids: new form 39; edit form 83; fields 94 (`community_url|` and an 80-character
organizer name); **Edit details** 56; **Remove** 55; **Cancel** 12.

### 3.5 Saving and the start.gg lookup

On Submit: layer 1; read the carried values; for an edit, layers 2–3 against the named event, which
must still exist; check every value (3.7); clean a start.gg link; write (a new event only if its key
is unused, an edit only if the item still exists; a changed link clears the images); reply.

**Cleaning a start.gg link** (Noah, 2026-11-30: "if the `/details` is at the end, we can auto trim
that out silently"): a tournament link becomes `https://www.start.gg/tournament/<slug>`; a short
link (`start.gg/<name>`, with or without `/details`) becomes `https://www.start.gg/<name>`; other
start.gg pages are kept as typed and get no lookup.

**The lookup.** Noah, 2026-12-01: "anything with link should get that data ... there should be one
handling process for startgg link". Every save of an event with a start.gg tournament or short link
replies "Saving… checking start.gg." and hands the lookup to the deferred worker. One GraphQL query
reads `startAt`, `endAt` and `images { url type }`
([start.gg Tournament](https://developer.start.gg/reference/tournament.doc.html)); a short link is
first resolved through start.gg's website redirect. Then one update, only if the event still exists
with the same link, `kind` and `type`: a standalone event gets `start_at`/`end_at` (replacing typed
ones) and every event its images (removing any the tournament lacks); a short link on a standalone
event is replaced by the tournament's own link (Appendix B proposes stopping this). A failed lookup
writes nothing. A job without `kind` (queued by 1.1.8) writes nothing and answers as for a changed
event. The token lives in Secrets Manager (`teatime-startgg-api-token-prod`).

**Replies after a save.** `Saved: <name> (<region>, <type label>, <games>)`, the organizer line when
there is one, then frequency or dates as Discord timestamps (`<t:UNIX:f>`), then notes, with an
**Edit details** button. There is no link to any site (the "It's on the events page" line is
removed, at the doc's recommendation).

### 3.6 Editing, removing, listing

- `/event-edit event:<pick>` with any options opens the pre-filled form for the resulting type. An
  online event keeps its organizer when `organizer` is left out.
- **Edit details** opens the pre-filled form as stored.
- `/event-remove` asks "Remove <name>?" with Remove and Cancel; Remove deletes only if the item still
  exists.
- `/event-list` lists the caller's own events by name, cut at 2000 characters.
- Command deletion stays manual.

### 3.7 Replies for every bad path

Every reply is private. "Nothing opens" means no form appears. Wording is Noah's to approve on
sight; the behaviour is the default.

| When | What happens |
|---|---|
| Teatime's config is missing | "Teatime isn't set up yet…" |
| No organizer role, or a DM | the organizer-role refusal |
| `name` blank after cleaning | "The event name can't be blank, so I changed nothing."; nothing opens |
| A carried name too long for its field id (3.4) | "That name is too long for Discord's form once its special characters are counted, so I changed nothing. Shorten it."; nothing opens |
| `type`, `game`, `region` or `timezone` not a choice (an edited request) | "Pick a <option> from the list, so I changed nothing."; nothing opens |
| An organizer id that isn't 17–20 digits (an edited request) | "Pick the organizer from the list of server members."; nothing opens |
| Online series without an organizer (add, or edit with none stored) | "Online series need an organizer…"; nothing opens |
| An organizer given for a Major or Regional | not saved; note "I left out the organizer: majors and regionals don't list one." |
| The picked organizer isn't sent with the request | "Pick the organizer from the list of server members."; nothing opens |
| `timezone` given for an Online series | saved; note "I didn't use the time zone: online series have no dates." |
| `timezone` given and the lookup supplies the dates | no note: the zone labelled the form and read any typed dates |
| An event that's gone or not the caller's | "I couldn't find that event among the ones you can change…" |
| `/event-edit` or **Edit details** on a stored event with no or unknown `kind`/`type`, `games` or `region`, without the option that fixes it | "This event has no <field> I know, so I changed nothing. Run `/event-edit` with the `<option>` option."; nothing opens |
| Malformed modal or field ids (an edited request, or a form from 1.1.8 left open over the release) | "That button or form has expired, so I changed nothing. Run the command again." |
| A required form field missing or over its cap (edited request) | "<Field> is required / is longer than N characters, so I saved nothing." |
| A link that breaks the link rule | saved without it; note naming the link and why |
| Standalone, no start.gg link, Starts empty | saved without dates; note "No dates: give a start.gg tournament link or a start time. It won't be listed until it has dates." |
| Starts not in the format, or a date that can't be moved to UTC (year 1 or 9999 at the calendar's edge) | saved without dates; note naming the value and `YYYY-MM-DD HH:MM` |
| Ends not in the format, or at the calendar's edge | saved with `end_at` = `start_at`; note naming the value |
| Ends without Starts | Ends ignored; note |
| Ends before Starts | Ends dropped; note |
| Starts in the past | saved; note "That start time has passed, so pages that hide past events won't show it." |
| Dates typed and a start.gg link given | saved with typed dates; the lookup replaces them. The final reply notes "Dates come from start.gg for this link." only when start.gg's start or end differs from the ones saved; an edit that re-saves the dates its form showed gets no note |
| The lookup can't be queued | saved; note "I couldn't start the start.gg lookup. Use Edit details and save again to retry." |
| start.gg unreachable, no such tournament, link leads to none, no dates yet, token not set | nothing written by the lookup; reply shows dates kept and the reason |
| The event changed or was removed during the lookup | "That event was removed, or its link or type changed…"; nothing written |
| Remove pressed on an event already gone | "I couldn't find that event…" |

## 4. The read API — designed, held

Noah, 2026-12-01: "hold it as recommended. im adding the context that ill refactor the site entirely
too to just link to this new site. i still dont want to couple teatime with [the current site]."
(Bracketed words replace a site's name.) **Not built.** Sites read the table directly until Noah
releases this.

When built: a separate Lambda (never the bot's handler, which verifies Discord's signature first)
behind `GET`/`HEAD`/`OPTIONS /events` on Teatime's API Gateway. **Default (amendable):** `HEAD`
for uptime checks.

- **Filter:** `?game=<code>` (2.3); none returns all; an unknown code gets 400.
- **Response:** `{"events": [...], "generatedAt": "<UTC read time>"}`; each event has `event_id`,
  `kind`, `type`, `games`, `region`, `name`, and the fields 2.4 gives its kind and type.
  **Defaults (amendable):** sorted by region, name, `start_at`; past events sent; `event_id` sent.
- **Cleaning:** an item leaves only if it is an `EVENT#` item with a valid `kind`/`type` pair, a known
  region, at least one known game code, a name, and (series) a frequency or (standalone) a valid
  `start_at`. Text is cut to its cap; links and images follow 2.4's rules (links up to 2000); times
  must be exactly `YYYY-MM-DDTHH:MM:SSZ` and real; `end_at` only if on or after `start_at`;
  organizer fields only on online events; keys, `owner_id` and timestamps never leave. Cleaning is
  idempotent.
- **Caching, CORS, throttling — Defaults (amendable):** `cache-control: public, max-age=300`;
  60-second warm-instance cache; CORS `*`; 10 requests/s, burst 20, per route.
- **IAM:** role `LambdaExecutionRole-teatime-events-api-prod` (the deploy role may only create roles
  with that prefix), only `dynamodb:Scan` on the table.
- **Packaging, decided when built:** a second Lambda on the bot's zip with its own entry module (one
  copy of the rules, no pipeline change), or its own zip.

## 5. Where it lives

- **Repo** `enpicie/teatime`; layout per `CLAUDE.md`. Event rules and replies:
  `src/commands/event/event_helper.py`; the model: `src/database/models/event.py`; the worker:
  `jobs/deferred_worker/` (MIRROR copies of what it shares with `src/`).
- **Terraform:** one root, `terraform/infra`, state key unchanged. The stream lives on the table in
  `dynamodb.tf`.
- **Pipeline:** a version tag runs tests, deploys prod and registers every command. Release 1 changes
  no workflow.
- **Secrets:** none in code, config, comments or tests. The bot token is used only by registration.
- **Logs** name users and servers by id only.

## 6. Build order

Each push + tag needs Noah's OK: a tag deploys prod and registers every command.

### Release 1 — kinds, games, typed dates, name on the command, the stream (built)

- **Code:** `kind`, `games`; options (3.2), forms (3.3), carried values (3.4), dates (2.5), saving
  (3.5), every reply in 3.7; pick-list and list labels; the worker's guard on `kind` and `type`
  (MIRROR copies in sync); owner ids checked to `d` + 17–20 digits; the events-page line and its
  constant removed; new `/help`.
- **Dependency:** `tzdata`.
- **Terraform:** the stream and its output, and `prevent_destroy` (2.8). **Needs Noah's sign-off.**
- **Docs:** README and CLAUDE.md point at this file; stale comments fixed.
- **Tests:** every row of 3.7; each type's form; date formats accepted and refused, region default
  zones, a daylight-saving date, an edit re-saving unchanged dates in another zone; `games` order for
  each choice; custom_id lengths at their longest; carried values with `|`, accents, Japanese and
  emoji, and one too long; tampered carried values; admin editing another's event; the worker's
  guard; the stream settings, `prevent_destroy` and the output in `tests/test_infra.py`.
- **Command registration:** yes, `/event-add` and `/event-edit` change.
- **Data:** the migration (Appendix A.1), by hand, right after the deploy.
- **First live use:** the non-ASCII name check (3.4).

### Release 2 — the read API: held (section 4)

### Release 3 — only if Appendix B is approved

## 7. Open for Noah

1. **The start.gg sync (Appendix B):** approve or not.
2. **Reply and `/help` wording:** approve on sight before release 1 goes out.
3. **`prevent_destroy` on the table (2.8):** keep (recommended: it turns an accidental replacement
   into a failed plan) or remove.

---

## Appendix A. Transition (one-time)

### A.1 Migration, and its reverse

**Default (amendable): run right after release 1 deploys**, with Noah's AWS login. Until then the
three live events lack `kind` and `games` and the bot treats them as records to fix (2.7). Read each
item first (`aws dynamodb get-item`) and put its exact `event_url` into the condition. All three get
`games: ["aacc"]`. Live data is from the controller's notes, not read by this doc's author.

| Event | SK | `kind` | `type` | `event_url` |
|---|---|---|---|---|
| Midweek Melting | `EVENT#1kroo9` | `series` | `online` | `https://www.start.gg/midweekmelty` |
| Frosty Faustings 2027 | `EVENT#36rlch` | `standalone` | `major` | as read |
| House Party | `EVENT#1da07i` | `standalone` | `regional` | `https://www.start.gg/tournament/house-party-eight-crazy-fights` |

```bash
aws dynamodb update-item --region us-east-2 --table-name teatime-data-prod \
  --key '{"PK":{"S":"ORG#d221877940508557313"},"SK":{"S":"EVENT#1kroo9"}}' \
  --update-expression "SET #kind = :kind, games = :games" \
  --condition-expression "event_url = :url AND #type = :type AND attribute_not_exists(#kind)" \
  --expression-attribute-names '{"#kind":"kind","#type":"type"}' \
  --expression-attribute-values '{":kind":{"S":"series"},":games":{"L":[{"S":"aacc"}]},":url":{"S":"https://www.start.gg/midweekmelty"},":type":{"S":"online"}}'
```

The other two: the same with their SK, `kind`, `type` and `event_url` from the table.

**Reverse**, per item, conditioned the same way:

```bash
aws dynamodb update-item --region us-east-2 --table-name teatime-data-prod \
  --key '{"PK":{"S":"ORG#d221877940508557313"},"SK":{"S":"EVENT#1kroo9"}}' \
  --update-expression "REMOVE #kind, games" \
  --condition-expression "event_url = :url AND #type = :type AND attribute_exists(#kind)" \
  --expression-attribute-names '{"#kind":"kind","#type":"type"}' \
  --expression-attribute-values '{":url":{"S":"https://www.start.gg/midweekmelty"},":type":{"S":"online"}}'
```

### A.2 Rolling back release 1

Rolling back deploys 1.1.8 again, which also re-registers its commands. On 1.1.8 an edit replaces
the whole item from the fields it knows (`dynamodb_utils.put_existing_event`, `Event.to_dynamodb`),
and 1.1.8 has no Online event. Before rolling back, list every event with its `kind`, `type`, `games`
and `start_at` (`aws dynamodb scan`). Then:

- **An edit on 1.1.8 silently drops `kind` and `games`.** If temporary: make no edits; for one that
  can't wait, note it and, after rolling forward, re-run A.1 for it with the listed values (the
  condition applies only to items that lost them) — the listed `games`, not AACC, for a Type Lumina
  event.
- **Online events:** 1.1.8's edit form would demand a frequency. Leave them untouched; if permanent,
  remove them or recreate them as series.
- **Majors and regionals with typed dates and no link:** 1.1.8's form requires a start.gg link. Leave
  them; if permanent, add a link or remove them.
- **If permanent:** run the reverse for every item that has `kind`.

The stream and `prevent_destroy` are untouched by a code rollback.

### A.3 Sites that read the table today

A site that reads the table through its own cleaning rules, written before `kind` and `games`
existed, sees the new records as follows (from the current reader's rules, which drop unknown
fields and require `frequency` for `online` and `event_url` for majors and regionals):

| Record | Old reader |
|---|---|
| Online series | shown as before; `kind` and `games` ignored |
| Online event | left out (no `frequency`) |
| Major or regional with dates and a link | shown |
| Major or regional with typed dates and no link | left out |
| Type Lumina–only event | shown, since the reader doesn't know `games` |

"Left out" only hides; the last row shows an event to an AACC-only audience. **Default
(amendable):** no Type Lumina–only event is added until every site that reads the table filters on
`games`. Noah populates events himself, so this is a rule for him, not code.

---

## Appendix B. The start.gg sync — PROPOSED, NOT APPROVED

Noah's direction from an earlier session (relayed, not quoted): the short link is the source of
truth for the next upcoming event; every event's data centres on it, including a series' latest
edition's dates ("internal data at least"); a weekly job sweeps the start.gg links; consumers use the
data as they need; Teatime is the funnel. **Nothing here is approved or built.**

- **Fields:** `event_url` stays the link as the organizer gave it (the lookup never rewrites it);
  `tournament_url` (`https://www.start.gg/tournament/<slug>`, where the link leads now; cleared when
  `event_url` changes); `start_at`/`end_at` for series too; `synced_at` (last successful lookup).
  House Party's short link is restored by hand (conditional `update-item` setting `event_url` to
  `https://www.start.gg/house-party` and `tournament_url` to its tournament link, on the current
  `event_url` and `type`). **Default (amendable):** series dates stored, not published, until Noah
  says. A short link to a finished edition keeps its past dates; consumers decide.
- **One function, two callers:** `refresh_event(table, key, expected)` resolves the link, reads
  dates and images in one call, and writes `tournament_url`, dates, images and `synced_at` only if
  the item still has the same `event_url`, `kind` and `type`; nothing on failure. The save-time job
  turns its result into the reply; a weekly `startgg_sweep.handler` in the worker package calls it
  for every `EVENT#` item with a start.gg link, 1 second apart (start.gg allows an average of 80
  requests a minute, [Rate Limits](https://developer.start.gg/docs/rate-limits/)), logging a
  summary. **Default (amendable):** Monday 09:00 UTC, EventBridge `cron(0 9 ? * MON *)` (syntax is
  model knowledge,
  [scheduled rules](https://docs.aws.amazon.com/eventbridge/latest/userguide/eb-scheduled-rule-pattern.html)).
- **Infrastructure:** a second Lambda from the worker's zip (no pipeline change); `dynamodb:Scan` for
  the worker's role; an EventBridge rule, target and Lambda permission. **Blocking:** Teatime deploys
  as `tf-apigw-ddb-lambda-sqs`, which has no EventBridge permissions; `EventBridgeFullAccess` is
  attached only to `tf-eventbridge-lambda-ddb-sqs` and `tf-eventbridge-lambda`
  (`aws-tf-iam-roles/terraform/role-eventbridge-lambda.tf:9`; read from the repo, not AWS). Noah
  attaches it first.
- **Not verified:** whether start.gg's Cloudflare lets the Lambda's short-link GET through (no short
  link saved from Discord since 1.1.6). Before release 3, Noah saves Midweek Melting once through
  `/event-edit` and checks the reply.
