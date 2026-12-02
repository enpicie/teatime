# Teatime events — design

Status: **release 1 is live as version 1.2.0, released 2026-12-02** on Noah's go-ahead ("run that
plan, build it all"). The three live events were migrated the same day (Appendix A.1) and the refresh
was run once by hand; all three records satisfy the invariant (2.7). `/event-list` was deleted at
Discord. Noah's priority, 2026-12-02: "making sure the command behavior still works well and that the
data in the database is clean and populated". Still to do in Discord: the first live saves (section 6).
The read API (section 4) is designed and **held**. The start.gg refresh (3.8) was approved on
2026-12-02 and is built; the rest of the earlier sync proposal is not (Appendix B). **1.2.1**, game-aware
dates for online records (3.8), is built on branch `game-aware-dates` and not released (section 6).

How to read it:

- Quotes from Noah are his decisions, with their dates.
- **Default (amendable)** marks a choice made while writing or building; each can be changed.
- Sections 1–7 are what a builder needs. **Appendix A** holds one-time steps (migration, rollback,
  the change-over for sites); they expire once done. **Appendix B** notes what of the earlier sync proposal stays unapproved.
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

- `owner_id` is `d<discord user id>`, whoever created it through the bot. The owner is read from the
  key, never from an attribute.
- Every reader reads only `EVENT#` items. Attributes from older releases (`organizer_id`, `host_*`)
  are ignored and dropped on the next save; the live table holds none (read 2026-12-02).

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
| `owner_id` | ✓ | ✓ | ✓ | `d` + the creator's Discord id; from the key | bot |
| `kind`, `type` | `series`, `online` | `standalone`, `online` | `standalone`, `major`/`regional` | 2.2; fixed at creation | the command |
| `games` | ✓ | ✓ | ✓ | 2.3; fixed at creation | the command |
| `region` | ✓ | ✓ | ✓ | `north-america`, `latam-north`, `south-america`, `emea`, `asia`; fixed at creation | the command |
| `name` | ✓ | ✓ | ✓ | 1–80 characters; fixed at creation | the command |
| `organizer_discord_id` | ✓ | ✓ | ✓ | the creator's Discord id, 17–20 digits; never changes | bot |
| `organizer_name` | ✓ | ✓ | ✓ | the creator's display name, 1–80; refreshed when the owner saves | bot |
| `frequency` | required | never | never | free text up to 60 | typed (form) |
| `start_at` | never (see `current_start_at`) | needed to be listed | needed to be listed | UTC `2027-02-14T15:00:00Z` | Online event: start.gg if its link is a start.gg one and the lookup works (the start of the tournament's soonest upcoming event for its game(s), 3.8), else typed (2.5). Major, Regional: the tournament's own start, from start.gg only |
| `end_at` | never | with `start_at` | with `start_at` | the same form, on or after `start_at`; `start_at` when no end is known | the same |
| `timezone` | never | required | never | the IANA zone chosen in the form (2.5): which zone the organizer typed the dates in | typed (form) |
| `current_start_at` | with a start.gg link | never | never | UTC; when the edition its `event_url` leads to now starts: the start of that tournament's soonest upcoming start.gg event for the series' game(s), else the tournament's start (3.8); may be in the past; removed when the link changes or a lookup finds no dates; kept on a failed lookup | start.gg (3.8) |
| `synced_at` | with a start.gg link | with a start.gg link | with a start.gg link | UTC time of the last successful start.gg lookup, at save or scheduled; removed when the link changes | start.gg (3.8) |
| `description` | ✓ | ✓ | ✓ | optional, up to 500, newlines kept | typed (form) |
| `event_url` | optional | optional | required; a start.gg tournament or short link to get dates | link rule; a start.gg link is cleaned (3.5) | typed (form) |
| `community_url` | optional | never | optional | link rule | typed (form) |
| `icon_url`, `banner_url` | ✓ | ✓ | ✓ | the tournament's first `profile` / `banner` image; image rule | start.gg (3.8) |
| `created_at`, `updated_at` | ✓ | ✓ | ✓ | UTC; `updated_at` is the last save by an organizer, never a lookup | bot |

**Organizer.** Noah, 2026-12-02: "the organizer stored in the table record for data control can just
always be the organizer who created the event." **Default (amendable):** the id never changes; the
name is refreshed from the owner's display name whenever the owner saves an edit, and left alone
when an admin edits someone else's record.

**Fixed after creation.** **Default (amendable):** `name`, `games`, `region`, `kind` and `type`
can't be edited (Noah, 2026-12-02, on the edit commands' options: "if the parameters for edit are
already filled in do we even need them?" … "Yes, drop them"). Changing one means removing the record
and adding it again, which gives a new `event_id`.

**Stored zone.** **Default (amendable), Noah to confirm** (it adds one attribute to the schema
already handed to readers): an Online event stores `timezone`, so its edit form shows the dates as
they were typed (2.5). Readers may ignore it; times are UTC either way.

**A series' current edition.** Noah, 2026-12-02: "yes the scan of a startgg url should get the date of
the current event at that url"; on the names: "we shouldnt label it next, but i think current is
better since it corresponds to what's at the url at present". A series never has `start_at` /
`end_at`; its `current_start_at` says when what its link leads to now starts.

**Game-aware dates.** Noah, 2026-12-02: "for getting the current date for an event, we should take
into account what game the event is for. technically, this could cause difficulties as a startgg
tournament could have multiple events for a game. however, we will choose to get the date for the
soonest upcoming event for the determined game (AACC or Lumina, soonest between the two if both).
[another of Noah's tools] has the game ids for lumina and aacc in its list for startgg. the config that stores these
ids should denote them as startgg ids since parrygg may be a future update". Asked which records:
"online only,, both series and standalone". On a series' end: "no need to have an end. in th ese
cases, start is what's important. we are interested in what's upcoming" (bracketed words replace a
site's name), so a series has no
current end (1.2.1 removes `current_end_at`). With no event for the record's game(s) in the
tournament: the tournament's dates. Majors and Regionals keep the tournament's own dates.

**An Online event may have no start.gg link and no start.gg dates.** Noah, 2026-12-01: "standalone
online events won't always have a startgg link and thus manual date input would be relevant."

**Text rule.** Plain text, never HTML. Control characters are dropped; single-line fields have
whitespace collapsed. Caps are checked on save.

**Link rule.** `https` only, on `start.gg`, `challonge.com`, `tonamel.com`, `discord.gg`,
`discord.com`, `discordapp.com` or a subdomain; no spaces, backslash, login or port; at most 200
characters as typed. The list is `event_helper.LINK_HOSTS`; Noah adds hosts as organizers need them.
A typed link that breaks the rule is left out with a note, so a Major or Regional can lack
`event_url` only that way.

**Image rule.** `https` on `images.start.gg` exactly, at most 2000 characters, no login or port;
anything else counts as no image.

**Reading the table: the contract for sites.** This is the one place it is written; it follows the
table above.

- Read only items whose `SK` begins with `EVENT#`; ignore every other `SK`. The owner is the `PK`
  after `ORG#`. Scan and follow `LastEvaluatedKey`.
- A valid record carries what 2.7 guarantees: one of the four `kind`/`type` pairs (2.2), a known
  `region`, a non-empty `games` list (DynamoDB `L` of strings), a `name` and an organizer. A record
  missing any of them is not valid yet (not migrated, or edited by hand): leave it out; don't guess
  `kind` from `type` or `games` as AACC.
- Game codes: `aacc`, `lumina`, in that order; a future `twilumina` may appear. Drop codes you don't
  know; if none remain, leave the record out.
- Every attribute is a string except `games`. An absent attribute has no value (empty values are not
  stored). Times are UTC `YYYY-MM-DDTHH:MM:SSZ`; `end_at` equals `start_at` when no end is known.
- The organizer is the person who added the record, on every kind and type.
- `timezone` (Online events only) says which zone the organizer typed the dates in; the times are
  still UTC, and readers may ignore it.
- A series has `frequency` and never `start_at` / `end_at`. A series with a start.gg link may have
  `current_start_at`: when the edition its link leads to now starts (its game's soonest upcoming
  start.gg event, else the tournament's start), possibly past. A series has no current end. `synced_at` (any record with a start.gg link) is when start.gg was last read; it changes
  weekly, so a reader that rescans on any stream record rescans at least weekly. A standalone record without
  `start_at` has no dates yet. An Online event never has `community_url`, and may have no start.gg
  link and no start.gg dates; with a start.gg link, its `start_at` is its game's soonest upcoming
  start.gg event (else the tournament's start) and its `end_at` the tournament's end when that is
  later, else its start. A Major's or Regional's dates are the tournament's own, only from start.gg.
- All text is plain text: render it as text, never HTML. Ignore attributes not in the table,
  including the old `organizer_id`, `host_discord_id`, `host_name`.
- Changes: the table's stream is `KEYS_ONLY` (2.8): each record carries only the changed item's `PK`
  and `SK`; rescan on any record. Its ARN is the Terraform output `dynamodb_stream_arn` once
  deployed. A reader creates its own consumer and IAM.

### 2.5 Dates and time zones

Times are stored in UTC and shown in each reader's zone. **Only an Online event takes typed dates**;
a Major's or Regional's come from its start.gg tournament (**Default (amendable)**, from Noah's
2026-12-02 form ruling, which leaves majors and regionals no date fields).

1. An Online event's form has **Starts** and **Ends**, typed as `YYYY-MM-DD HH:MM` (24-hour); a `T`
   in place of the space is accepted. **Default (amendable):** a date alone means 00:00 for Starts
   and 23:59 for Ends.
2. **Time zone** is a dropdown in the same form (Noah, 2026-12-02: "for online standalone event,
   we'll change community link to a field for timezone"). The dates are read in the zone chosen, and
   the zone is stored as `timezone` (2.4). On add it opens on the region's zone (**Default
   (amendable):** North America `America/New_York`, LATAM North `America/Mexico_City`, South America
   `America/Sao_Paulo`, EMEA `Europe/Paris`, Asia `Asia/Tokyo`). On edit it opens on the stored zone,
   and the dates show in it, as they were typed; saving unchanged keeps them. Changing the dropdown on
   edit re-reads the shown times in the new zone: a deliberate change to values the organizer
   recognises, so there is no warning. Converted with `zoneinfo` (`fold=0` in a daylight-saving gap
   or overlap).
3. **Ends** is optional; with none, `end_at` is `start_at`.
4. With a start.gg tournament or short link, the lookup runs on save (3.5) and its dates replace
   typed ones; if it fails, typed dates stay.
5. A standalone event with no dates is saved; the reply says it won't be listed until it has dates.

**Time zone choices** (IANA values): US Pacific, US Mountain, US Central, US Eastern, Mexico City,
Bogotá, Lima, Santiago, São Paulo, Buenos Aires, UTC, UK, Central Europe, Eastern Europe, Gulf
(Dubai), India, Singapore, China, Japan, Korea, Sydney. **Default (amendable).** The bot depends on
the `tzdata` package (`requirements.txt`), not on the Lambda image's zone files.

### 2.6 Example records

An Online series (organizer, frequency, image and current values illustrative):

```json
{
  "PK": "ORG#d221877940508557313", "SK": "EVENT#1kroo9", "event_id": "1kroo9",
  "owner_id": "d221877940508557313",
  "kind": "series", "type": "online", "games": ["aacc"], "region": "north-america",
  "name": "Midweek Melting",
  "organizer_discord_id": "221877940508557313", "organizer_name": "enpicie",
  "frequency": "Every Wednesday",
  "event_url": "https://www.start.gg/midweekmelty",
  "community_url": "https://discord.gg/example",
  "icon_url": "https://images.start.gg/images/tournament/1/image-a.png",
  "banner_url": "https://images.start.gg/images/tournament/1/image-b.png",
  "current_start_at": "2026-12-03T01:30:00Z",
  "synced_at": "2026-12-06T10:00:04Z",
  "created_at": "2026-12-01T03:12:44Z", "updated_at": "2026-12-01T03:12:44Z"
}
```

An Online event with typed dates (Starts `2027-01-15 19:00`, Ends `2027-01-15 23:00`, Time zone US
Eastern):

```json
{
  "PK": "ORG#d123456789012345678", "SK": "EVENT#k7q2mz", "event_id": "k7q2mz",
  "owner_id": "d123456789012345678",
  "kind": "standalone", "type": "online", "games": ["lumina"], "region": "north-america",
  "name": "Lumina Winter Online Cup",
  "organizer_discord_id": "123456789012345678", "organizer_name": "Lumina NA",
  "start_at": "2027-01-16T00:00:00Z", "end_at": "2027-01-16T04:00:00Z",
  "timezone": "America/New_York",
  "event_url": "https://challonge.com/lumina-winter-cup",
  "created_at": "2026-12-20T18:02:11Z", "updated_at": "2026-12-20T18:02:11Z"
}
```

A Major: `kind: standalone`, `type: major`, `games`, its creator as organizer, `event_url` its
tournament link, `start_at`/`end_at`/`icon_url`/`banner_url` from start.gg, optional
`community_url`.

### 2.7 Rules about the table

**The record invariant.** Every record the bot writes carries `event_id`, `owner_id`, one of the
four `kind`/`type` pairs, `games` (`["aacc"]`, `["lumina"]` or `["aacc", "lumina"]`), a known
`region`, a `name` (1–80), `organizer_discord_id` (17–20 digits, equal to `owner_id` without its
`d`), `organizer_name` (1–80), `created_at` and `updated_at` (UTC), and no empty attribute and no
legacy one. In addition: a series has `frequency` and no `start_at` / `end_at`; a standalone event has no
`frequency`, and `start_at` and `end_at` together or neither, `end_at` on or after `start_at`; an
Online event has `timezone` (one of 2.5's zones) and no `community_url`; no other record has
`timezone`; only a series has `current_start_at`; no record has `current_end_at` (until the first
refresh after 1.2.1's deploy removes it, Appendix A.4); `synced_at` is a UTC time; neither
`current_start_at` nor `synced_at` without a start.gg link; every link passes the link rule and every image the image rule. The tests check every
record the bot writes after every test, and every record the worker writes, against this
(`tests/record_invariant.py`).

**A record without it** (no `kind`, `games` or organizer, or an Online event with no zone it
knows: the live records before migration, or a hand edit) can't be edited through the bot and can't
be stranded:

| Path | What happens |
|---|---|
| `/series-edit`, `/event-edit` pick lists | left out |
| `/series-edit`, `/event-edit` with its ref typed in, **Edit details**, an edit form submitted for it | "That event was saved before series, games and organizers, so I can't edit it…"; nothing changes |
| `/event-remove` pick list and the Remove button | listed and removable |
| A start.gg lookup for it, at save or scheduled | writes nothing: the scheduled job skips it, and the guard needs a matching `kind` |

The bot never writes such a record. Appendix A.1 migrates the three live ones.

- **Ownership comes from the key:** every write touches only one owner's `ORG#` records; admins are
  the exception (3.1).
- **Hand fixes** are Noah's and unchecked by the bot; each is a conditional `update-item` on the
  item's current `event_url` and `type`.
- Readers scan the whole table; with a few dozen events that is one page.

### 2.8 The stream

The table has a DynamoDB stream, `stream_view_type = "KEYS_ONLY"`, and the Terraform output
`dynamodb_stream_arn`
([DynamoDB Streams](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/Streams.html)).
Passed on by Noah, 2026-12-01: a consumer rescans the whole table on any change, so it never needs
item images, and a view type can't be changed without replacing the stream (a new ARN), so
`KEYS_ONLY` once. Each stream record names the changed item's `PK` and `SK` only.

- Teatime owns no consumer: no Lambda, mapping or IAM for one. Whoever consumes it creates those.
- The scheduled refresh writes `synced_at` on every linked record it checks (3.8), so each gives one
  stream record a week.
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

1. **The role.** Every command except `/help`, every button and every form first checks
   `ORGANIZER_ROLE_ID`. A DM has no roles and is refused.
2. **Ownership.** Edit, remove, **Edit details** and form submits act only on the caller's own
   records; the pick lists show only those, and each save checks again.
3. **Admin.** Ids in `ADMIN_DISCORD_IDS` edit and remove every record and pass layer 1 without the
   role.

Both values are public, in `config.env`. Until both hold ids, every command answers that Teatime
isn't set up. Every reply is private.

### 3.2 Commands

Noah, 2026-12-02: "we can simplify some of the overhead by having standalone event and series
commands separate." On editing: "if the parameters for edit are already filled in do we even need
them? we also don't need event-list command. the site is that" … "Yes, drop them". The set below is
the one Noah approved on 2026-12-02.

| Command | Options (all required) | Form |
|---|---|---|
| `/series-add` | `name` (text, 1–80), `game`, `region` | Online series (3.3) |
| `/series-edit` | `series` (pick list) | the same, filled in |
| `/event-add` | `name` (text, 1–80), `type` (Online, Major, Regional), `game`, `region` | by type (3.3) |
| `/event-edit` | `event` (pick list) | the same, filled in |
| `/event-remove` | `event` (pick list) | Remove / Cancel buttons |
| `/help` | none | |

- `game` choices: Actress Again Current Code (`aacc`), Type Lumina (`lumina`), Both (`both`).
  `region` choices: the five regions (2.4), values as stored. `type` values: `online`, `major`,
  `regional`.
- **Pick lists** (autocomplete): the caller's records (every record for an admin) whose name contains
  what was typed, up to 25, labelled `Name (Region, Type label, games)` cut to 100, value
  `<owner_id>|<event_id>`. `/series-edit` lists series, `/event-edit` standalone events, both only
  records that satisfy the invariant (2.7); `/event-remove` lists every record.
- `/event-edit` on a series answers "That's an online series… Edit it with `/series-edit`", and
  `/series-edit` on an event the reverse.
- `/event-list` is removed. There are no `organizer` or `timezone` options.

**`/help`** text (built in; Noah approves wording on sight before release):

```text
**Teatime** keeps Melty Blood events (Actress Again Current Code and Type Lumina) for event pages.

`/series-add name game region` — Add an online series. A form opens for the details.
`/series-edit series` — Change one of your series. Its form opens, filled in.
`/event-add name type game region` — Add an online event, major or regional. A form opens for the details.
`/event-edit event` — Change one of your events. Its form opens, filled in.
`/event-remove event` — Remove one of your series or events.

A name, game, region or type can't be changed: remove it and add it again.
Only you can see Teatime's replies.
```

Discord limits relied on: 25 options per command, option names 1–32, descriptions 1–100, choice
names and values up to 100, string `max_length` up to 6000
([Application Commands](https://docs.discord.com/developers/interactions/application-commands)).

### 3.3 The forms

A modal holds 1–5 components, title up to 45, and can't be opened from a modal submit
([Receiving and Responding](https://docs.discord.com/developers/interactions/receiving-and-responding)).
Each field is a Label (label up to 45, description up to 100) wrapping a text input or a String
Select ([Component Reference](https://docs.discord.com/developers/components/reference): "String
Selects are available in messages and modals. They must be placed inside an Action Row in messages
and a Label in modals."). On submit a text input returns its `value`, a String Select its `values`,
a list of the chosen option values. Edits open the same form filled in.

| Form | Fields (field id) |
|---|---|
| Online series ("New online series" / "Edit online series") | Frequency (`frequency`, required, 60; "How often this event runs (e.g. First Wed. of the month, Biweekly, etc.)"), Event link (`event_url`, 200), Description (`description`, 500, paragraph), Community link (`community_url`, 200) |
| Online event ("New online event" / "Edit online event") | Event link (`event_url`, 200; "A start.gg tournament link fills in the dates for you"), Starts (`starts`, 16; "YYYY-MM-DD HH:MM, 24-hour, in the time zone below. Leave empty with a start.gg link"), Ends (`ends`, 16; "Optional. Same format and time zone"), Time zone (`timezone`, a required single-choice String Select of 2.5's 21 zones; the stored zone selected, the region's on add), Description (`description`, 500, paragraph) |
| Major, Regional ("New major" / "New regional", "Edit …") | Event link (`event_url`, required, 200; "Its start.gg tournament, e.g. https://www.start.gg/tournament/frosty-faustings-xix-2027"), Description (`description`, 500, paragraph), Community link (`community_url`, 200) |

Noah, 2026-12-02: "for online standalone event, we'll change community link to a field for timezone
since that field is irrelevant for majors and regionals and community link is more relevant for
series."

### 3.4 What a form's id carries

A modal submit carries only custom_ids and what was entered. A new form's id carries the command's
choices and, last, the name; an edit form's id names the record. Field ids are the keys in 3.3.

| Form | `custom_id` | Longest |
|---|---|---|
| New series | `series-new|<region>|<game>|<name>` | 95 |
| New event | `event-new|<type>|<region>|<game>|<name>` | 96 |
| Edit series | `series-save|<owner_id>|<event_id>` | 54 |
| Edit event | `event-save|<owner_id>|<event_id>|<type>` | 55 |
| Edit details / Remove / Cancel buttons | `event-details|<ref>` / `event-remove|<ref>` / `event-cancel` | 56 / 55 / 12 |

- Codes: type `o`/`m`/`r`; region `0`–`4`; game `a`/`l`/`b`. The name is split off at the id's last
  expected separator, so it may contain `|`. Owner ids are checked to `d` + 17–20 digits, event ids
  to at most 20 lowercase letters and digits.
- **Checked again on submit**, as if typed: every code must be one character naming a choice (any
  other shape is a form from an older release or an edited one: the "form has expired" reply); the
  name is cleaned, capped at 80 and must not be blank; for an edit, the record must exist, be the
  caller's (or the caller an admin), satisfy the invariant, and still be of the kind and type the
  form was opened for.
- **The name's length in the id.** Discord stores custom_id as UTF-8 (staff comment on
  [discord-api-docs #6561](https://github.com/discord/discord-api-docs/issues/6561)), but how the 100
  is counted for non-ASCII text isn't documented. **Default (amendable):** an id over 100 UTF-16
  units is refused at the command (3.7). Any ASCII name up to 80 fits; a name of emoji alone fits up
  to 42.

**First live use** (not tested live): add an online event named with accents, Japanese and an
emoji, choose a Time zone other than the one it opens on, and check the record saves the name
exactly as typed and the dates in the chosen zone. If the name check fails, the fallback is a
short-lived draft record keyed under the caller, with only its id in the form; if the select
doesn't come back, the fallback is a text field accepting the zone names in 2.5.

### 3.5 Saving and the start.gg lookup

On Submit: layer 1; read the id (3.4); for an edit, layers 2–3 and the checks in 3.4; check every
field (3.7); clean a start.gg link; write (a new record only if its key is unused, an edit only if
the item still exists); reply. On a new record the organizer is the caller. On an edit, a changed
link clears the images, and on a Major or Regional also the dates, which belong to the old
tournament.

**Cleaning a start.gg link** (Noah, 2026-11-30: "if the `/details` is at the end, we can auto trim
that out silently"): a tournament link becomes `https://www.start.gg/tournament/<slug>`; a short
link (`start.gg/<name>`, with or without `/details`) becomes `https://www.start.gg/<name>`; other
start.gg pages are kept as typed and get no lookup.

**The lookup.** Noah, 2026-12-01: "anything with link should get that data ... there should be one
handling process for startgg link". Every save of a record with a start.gg tournament or short link
replies "Saving… checking start.gg." and hands the refresh (3.8) to the deferred worker, which edits
the reply into the result. The token lives in Secrets Manager (`teatime-startgg-api-token-prod`).

**Replies after a save.** `Saved: <name> (<region>, <type label>, <games>)`, then
`Organized by <organizer name>`, then frequency or dates as Discord timestamps (`<t:UNIX:f>`); for a
series with a current start, a line `Current edition on start.gg: <start>`; then notes, with an
**Edit details** button.

### 3.6 Removing

`/event-remove` asks "Remove <name>?" with Remove and Cancel; Remove deletes only if the item still
exists. Command deletion at Discord stays manual (section 6).

### 3.7 Replies for every bad path

Every reply is private. "Nothing opens" means no form appears. Wording is Noah's to approve on
sight; the behaviour is the default.

| When | What happens |
|---|---|
| Teatime's config is missing | "Teatime isn't set up yet…" |
| No organizer role, or a DM | the organizer-role refusal |
| `name` blank after cleaning | "The event name can't be blank, so I changed nothing."; nothing opens |
| A name too long for the form's id (3.4) | "That name is too long for Discord's form once its special characters are counted, so I changed nothing. Shorten it."; nothing opens |
| `type`, `game` or `region` not a choice (an edited request) | "Pick a <option> from the list, so I changed nothing."; nothing opens |
| A Time zone that isn't a choice, or none (an edited request) | "Pick a time zone from the list, so I changed nothing."; nothing saved |
| A record that's gone or not the caller's | "I couldn't find that event among the ones you can change…" |
| A record without the invariant (2.7), by any edit path | "That event was saved before series, games and organizers, so I can't edit it… Ask an admin to update it, or remove it with `/event-remove`."; nothing changes |
| `/event-edit` on a series, `/series-edit` on an event | points to the right command; nothing opens |
| An edit form whose record changed kind or type since it opened (a hand edit) | "That event changed while the form was open, so I saved nothing."; nothing saved |
| Malformed form id (an edited request, or a form from 1.1.8 left open over the release) | "That button or form has expired, so I changed nothing. Run the command again." |
| A required field missing or over its cap (an edited request) | "<Field> is required / is longer than N characters, so I saved nothing." |
| A link that breaks the link rule | saved without it; note naming the link and why |
| Major or Regional whose link isn't a start.gg tournament or short link (or was left out) | saved without dates; note "No dates: the event link isn't a start.gg tournament… It won't be listed until it has one; use Edit details to change the link." |
| Online event, no start.gg link, Starts empty | saved without dates; note "No dates: give a start.gg tournament link or a start time. It won't be listed until it has dates." |
| Starts not in the format, or at the calendar's edge (year 1 or 9999) | saved without dates; note naming the value and `YYYY-MM-DD HH:MM` |
| Ends not in the format, or at the calendar's edge | saved with `end_at` = `start_at`; note naming the value |
| Ends without Starts | Ends ignored; note |
| Ends before Starts | Ends dropped; note |
| Starts in the past | saved; note "That start time has passed, so pages that hide past events won't show it." |
| Dates typed and a start.gg link given | saved with typed dates; the lookup replaces them. The final reply notes "Dates come from start.gg for this link." only when start.gg's start or end differs from the ones saved |
| The lookup can't be queued | saved; note "I couldn't start the start.gg lookup. Use Edit details and save again to retry." |
| start.gg unreachable, no such tournament, link leads to none, no dates yet, token not set | nothing written by the lookup; reply shows dates kept and the reason |
| The record changed or was removed during the lookup | "That event was removed, or its link or type changed…"; nothing written |
| Remove pressed on a record already gone | "I couldn't find that event…" |
| A series saved with a start.gg link that gives it a current start | the reply adds "Current edition on start.gg: <start>" (start only) |
| A tournament with no dates (and, for an online record, no event for its game with a start) | a standalone event: a failed lookup, its dates kept; a series: its `current_start_at` removed, images and `synced_at` written |
| An online record whose tournament has no event for its game(s), or only ones with no start | the tournament's dates |
| An online record whose game's events have all started | the most recent one's start (a past date) |
| A tournament gives as many game events as asked for (50) | those are used, and the log says the answer may be cut short |
| A short link neither the API nor the website redirect resolves | nothing written; at save the reply says the link doesn't lead to a tournament; scheduled, counted `failed` |
| Scheduled refresh: a record changed or removed mid-run | nothing written to it; counted `changed`, logged by id |
| Scheduled refresh: start.gg down for the whole run, or the token missing | every due record counted `failed` and logged by id with the reason; nothing written |
| Scheduled refresh: an unexpected error on one record | counted `failed`, logged by id and error type; the run goes on |
| A command Teatime no longer has, such as `/event-list` while it stays registered at Discord (section 6) | "That command is no longer part of Teatime, so I did nothing. See `/help` for the commands it has." |

### 3.8 The start.gg refresh

Noah, 2026-12-02: "yes the scan of a startgg url should get the date of the current event at that
url, and we need an eventbridge scheduled job that updates that and timestamps when that update was
made. this will always be helpful for knowing a bit more about the current state of what's at the
short url".

**One function, two callers.** `refresh_event` (`jobs/deferred_worker/startgg_lookup.py`) finds the
tournament a record's `event_url` leads to, reads its `slug`, `shortSlug`, `startAt`, `endAt`,
`images { url type }` and its events for Teatime's games (`startAt` and `videogame { id }`) in one
query ([start.gg Tournament](https://developer.start.gg/reference/tournament.doc.html)), and makes
one write, only if the record still exists with the same `event_url`, `kind` and `type`:

- every record: each image the tournament has (removing each it lacks), and `synced_at`;
- a series: `current_start_at` (game-aware, below), removed when there is none; any old
  `current_end_at` removed (Appendix A.4); its link never changes;
- an Online event: `start_at` (game-aware) and `end_at` (below); a Major or Regional: the
  tournament's own `startAt` / `endAt`, unfiltered by game. A standalone event that would get no
  start is a failed lookup. A short link on a standalone event becomes the tournament's own link,
  as before.

**Game-aware dates** (Noah's rulings, 2.4), for an online record, a series or an Online event:

- **The games' start.gg ids:** `STARTGG_VIDEOGAME_IDS = {"aacc": 22407, "lumina": 36865}` in
  `jobs/deferred_worker/worker_startgg_api.py`, named as start.gg's ids (another platform would get
  its own map). start.gg's names for them, read by the caller on 2026-12-02: 22407 "Melty Blood
  Actress Again Current Code", 36865 "Melty Blood: Type Lumina". A test pins that every game code has
  an id.
- **The pick:** among the tournament's events whose videogame is one of the record's games, the one
  with the earliest `startAt` that is still ahead of now (the lookup's clock); with both games, the
  soonest across both. An event with no `startAt` is ignored. A start.gg event has a start and no
  end ([start.gg Event](https://developer.start.gg/reference/event.doc.html)).
- **No event for its game(s):** the tournament's dates (Noah's ruling).
- **Events for its game, all started — Default (amendable):** the most recent one's start, a past
  date, which readers already handle; not the tournament's start.
- **An Online event's end — Default (amendable):** the tournament's `endAt` when it is on or after
  the picked start, else the start. Only the start is game-aware; the invariant still wants
  `start_at` and `end_at` together, and the tournament's end is real information.
- **How many events:** the query asks only for Teatime's games' events
  (`events(limit: 50, filter: {videogameId: [22407, 36865]})`;
  [EventFilter](https://developer.start.gg/reference/eventfilter.doc.html)), so other games' events
  never count against the limit; at about two objects per event that stays far under start.gg's
  1000 objects a request ([Rate Limits](https://developer.start.gg/docs/rate-limits/)). **Default
  (amendable):** a tournament that gives 50 is read from those 50, and the log says the answer may
  be cut short. (On 2026-12-02, Frosty Faustings XIX's 43 events included one each for AACC and
  Type Lumina; Midweek Melting 50 has one of each; House Party one AACC event.)

A failed lookup writes nothing. **Default (amendable):** neither caller touches `updated_at`, which
is the last save by an organizer; `synced_at` is the last read of start.gg. (Before this, the
save-time lookup also set `updated_at`.) The save-time job (3.5) turns the result into the reply;
the scheduled job sends none.

**Resolving a short link.** First `tournament(slug: <short name>)` on start.gg's API, reading the
tournament's `shortSlug` too. Its answer counts only when that `shortSlug` is the short name,
ignoring case: the API may also match a different tournament's full slug, and a standalone event
would then keep that tournament's link for good. Otherwise (no tournament, or one with another or
no short slug) the website's redirect from `https://www.start.gg/<name>` to `/tournament/<slug>` is
read without following it. The log says which answered. An API failure (down, token missing) is a
failed lookup and doesn't fall through to the website.

Observed on 2026-12-02 (the caller's read-only queries): `ffxix` and `FFXIX` both return Frosty
Faustings XIX 2027 with `shortSlug` `FFXIX`, so the API ignores case and the bot's lowercased short
names are safe there; `MidweekMelty` returns Midweek Melting 50 with `shortSlug` `midweekmelty`;
`house-party-eight-crazy-fights` returns a tournament whose `shortSlug` is `house-party`, yet
`house-party` returns nothing (cause unknown; possibly a hidden tournament holding that full slug).
So the API doesn't resolve every short slug, and such links still go through the website. Not
verified: whether start.gg's Cloudflare lets the Lambda's website request through (no short-link
lookup has run in prod: the worker's CloudWatch logs, read by the caller on 2026-12-02), and whether
the website accepts a lowercased short name. Both are first-live checks (section 6).

**The scheduled job.** An EventBridge rule runs a second Lambda, `teatime-startgg-refresh-prod`, from
the deferred worker's zip and layer (no pipeline change), handler `startgg_refresh.handler`.

- **When:** weekly, Sundays at 10:00 UTC, `cron(0 10 ? * SUN *)`. Noah, 2026-12-02: "im thinking
  right now weekly sunday 4am CT job", then "Yes, weekly Sunday". A rule's cron is UTC only, so
  10:00 UTC is 4am Central in winter and 5am in summer (**Default (amendable)**: 09:00 UTC would be
  3am and 4am). Between runs a series' `current_start_at` can be up to a week behind its link; a save
  through `/series-edit` refreshes them at once. (AWS's
  [scheduled-rule cron format](https://docs.aws.amazon.com/eventbridge/latest/userguide/eb-scheduled-rule-pattern.html):
  six fields, UTC, `?` in day-of-month when day-of-week is given; its examples include
  `cron(0 18 ? * MON-FRI *)`.) A rule, not EventBridge Scheduler, which AWS now recommends:
  the policy the deploy role will get grants rule actions only.
- **What — Default (amendable):** it scans the `EVENT#` items and refreshes each that satisfies the
  invariant (2.7) and has a start.gg tournament or short link: every such series, and every such
  standalone event that hasn't ended (no dates, or `end_at` still ahead). Everything else is
  skipped.
- **Pace:** one record every 1.6 seconds. start.gg allows an average of 80 requests a minute
  ([Rate Limits](https://developer.start.gg/docs/rate-limits/)); a refresh makes at most two (the
  short name, then the redirect's slug), so at most 75 a minute.
- **One record never stops the run.** It logs one summary line — `refreshed` (something changed),
  `unchanged`, `failed`, `changed` (removed or edited mid-run), `skipped` — and a line per failed or
  changed record, by `event_id` only: no names, tokens or payloads.
- **`synced_at` on every success — Default (amendable):** written even when nothing else changed, so
  it says when the data was last confirmed. So every linked record gives one stream record a week
  (2.8), and a reader that rescans on any stream record rescans at least weekly.
- **Role:** its own, `LambdaExecutionRole-teatime-startgg-refresh-prod`: `dynamodb:Scan` and
  `dynamodb:UpdateItem` on the table, `secretsmanager:GetSecretValue` on the start.gg token, and the
  basic execution policy for its logs. Not the worker's role, which also consumes the queue and puts
  and deletes items, none of which this job needs; and with its own role the whole schedule sits in
  one Terraform file that a release can leave out.
- **Terraform:** `terraform/infra/startgg_refresh.tf`, in its own commit: the role and its policy,
  the Lambda (timeout 900 s), the rule, its target and an `aws_lambda_permission` for
  `events.amazonaws.com` scoped to the rule — the rule/target/permission pattern of Noah's
  `tf-module-eventbridge-scheduled-lambda`, without the module (it creates its own Lambda from a
  zip). **Added resource for Noah to see:** an `aws_lambda_function_event_invoke_config` with
  `maximum_retry_attempts = 0`. An EventBridge rule invokes the Lambda asynchronously, and Lambda
  retries a failed asynchronous invocation twice by default
  ([PutFunctionEventInvokeConfig](https://docs.aws.amazon.com/lambda/latest/api/API_PutFunctionEventInvokeConfig.html)),
  so a run that timed out with start.gg down would otherwise run three times; the next day's run is
  the retry. The deploy role can create it (`lambda:*`, `policy-lambda.tf`). Output:
  `startgg_refresh_function_name`.
- **Run it once by hand** after the migration (section 6, step 4), with Noah's AWS login; it prints
  the summary counts. `--cli-read-timeout 0` keeps the CLI waiting past its 60-second default for a
  long synchronous run ([AWS CLI options](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-options.html)):

  ```bash
  aws lambda invoke --cli-read-timeout 0 --region us-east-2 --function-name teatime-startgg-refresh-prod refresh-result.json && cat refresh-result.json
  ```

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
  organizer fields on every record; keys, `owner_id` and timestamps never leave. Cleaning is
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
  `dynamodb.tf`; the scheduled refresh in `startgg_refresh.tf`.
- **Pipeline:** a version tag runs tests, deploys prod and registers every command. Release 1 changes
  no workflow.
- **Secrets:** none in code, config, comments or tests. The bot token is used only by registration.
- **Logs** name users and servers by id only.

## 6. Build order

Each push + tag needs Noah's OK: a tag deploys prod and registers every command.

**What a release does at Discord.** `scripts/register_commands.py` POSTs each command in the command
map to `/applications/{id}/commands`, one by one. Discord treats that POST as an upsert by name
("Creating a command with the same name as an existing command for your application will overwrite
the old command", [Application Commands](https://docs.discord.com/developers/interactions/application-commands));
only a bulk `PUT` replaces the whole set, and the script doesn't use it. So release 1 overwrites
`/event-add`, `/event-edit`, `/event-remove` and `/help`, creates `/series-add` and `/series-edit`,
and **leaves `/event-list` registered**. Until Noah deletes it by hand (`DELETE
/applications/{id}/commands/{command id}`), `/event-list` shows in Discord and answers that it is
no longer part of Teatime.

**Before tagging: the deploy role.** The caller checked live AWS on 2026-12-02: the deploy role
`tf-apigw-ddb-lambda-sqs` has CloudWatchFullAccess, APIGatewayFullAccess, SecretsManagerFullAccess,
SQSFullAccess, DynamoDBFullAccess, TerraformBackendAccess and LambdaFullAccess, and no EventBridge
policy. The schedule's Terraform creates an EventBridge rule and target, which need
`events:PutRule`, `events:DescribeRule`, `events:PutTargets`, `events:ListTargetsByRule` and
`events:ListTagsForResource` (and `events:DeleteRule` / `events:RemoveTargets` to change or remove
them), all in `EventBridgeFullAccess` (`aws-tf-iam-roles/terraform/policy-eventbridge.tf`; which
actions the AWS provider calls is model knowledge). Nothing else is missing: the role, its inline
policy and `iam:PassRole` are covered by LambdaFullAccess's `LambdaExecutionRole-*` statements, and
the Lambda permission (`lambda:AddPermission`) by its `lambda:*` (`policy-lambda.tf`). So either:

1. attach `EventBridgeFullAccess` to `tf-apigw-ddb-lambda-sqs` in `aws-tf-iam-roles` (one
   `aws_iam_role_policy_attachment` in `role-lambda-apigw-ddb-sqs.tf`, like those in
   `role-eventbridge-lambda.tf`), apply it, then release; or
2. release without the schedule. Its Terraform is the branch's last commit, "Schedule the start.gg
   refresh: EventBridge rule, Lambda, role"; revert it before tagging:

   ```bash
   git revert --no-edit $(git log --format=%H -n 1 --grep="^Schedule the start.gg refresh")
   ```

   Expect `terraform/infra/startgg_refresh.tf` and its three tests in `tests/test_infra.py` gone,
   225 tests passing, no schedule resources in the plan, and nothing running on a schedule. The
   refresh code and the save-time refresh still ship; `startgg_refresh.py` stays in the worker's zip,
   harmless, since nothing invokes it. (Tagging the commit before it is equivalent.)

A release with the schedule and without the policy fails at `terraform apply`.

**Release steps, in order**, each after the one before it:

1. **Deploy:** push the release tag (Noah's OK). This also registers the commands.
2. **Delete `/event-list` at Discord** by hand (above).
3. **Migrate** the three live records (Appendix A.1). Until then the refresh skips them, because
   they don't satisfy the invariant.
4. **Run the refresh once by hand** (3.8) and read its summary line.
5. **First live saves:** the checks in 3.4, and, on a series with a short link the API doesn't
   resolve, that the website redirect answers from the Lambda for a lowercased short name (3.8).

### Release 1 — kinds, games, the split commands, the stream, the start.gg refresh (released as 1.2.0, 2026-12-02)

- **Code:** `kind`, `games`; the commands (3.2), forms (3.3), form ids (3.4), dates (2.5), saving
  (3.5), every reply in 3.7; the organizer as creator; an Online event's stored zone; the record
  invariant (2.7); the worker's guard
  on `kind` and `type`; owner and organizer ids checked to 17–20 digits; `/event-list` and the
  events-page line removed; new `/help`.
- **Dependency:** `tzdata`.
- **Terraform:** the stream and its output, and `prevent_destroy` (2.8); the scheduled refresh (3.8),
  in its own commit, after the deploy role has the policy above. **Needs Noah's sign-off.**
- **Tests:** every row of 3.7; each form, its fields and the Time zone select; date formats accepted
  and refused, region zones, a daylight-saving date, a re-save keeping the dates; `games` order for
  each choice; every longest id; names with `|`, accents, Japanese and emoji, and one too long;
  tampered and 1.1.8 form ids; organizer refresh by the owner and not by an admin; records without
  the invariant on every path; the record invariant after every test and after worker writes;
  Appendix A.1's commands, read from this doc and run against the live records as read, checked
  as migrated, re-run and reversed; the worker's guard; the stream
  settings, `prevent_destroy` and the output in `tests/test_infra.py`.
- **Command registration:** yes (above). **Command deletion:** `/event-list`, by hand.
- **After the deploy:** release steps 2–5 above.

### 1.2.1 — game-aware dates (built on `game-aware-dates`, not released)

- **Code:** the lookup reads the tournament's events for Teatime's games; online records take their
  game's soonest upcoming event (3.8); `current_end_at` removed from the model, the invariant and
  the worker's writes, which also remove a leftover one (Appendix A.4); a series' reply shows its
  current start only.
- **Tests:** the pick for AACC, Type Lumina and both on Midweek Melting 50's shape; majors and
  regionals untouched by games; no event for the game; all its events past; an event with no start;
  many events for other games; as many game events as asked for; an Online event's end both ways;
  the leftover `current_end_at` removed by the refresh and by `/series-edit`, kept by a failed
  lookup; a job queued without games; the scheduled job over a mix; the invariant after every
  worker write.
- **Infrastructure, pipeline, command registration:** none change (the release re-registers the
  same commands).
- **After the deploy:**
  1. Run the refresh once by hand (3.8): it writes game-aware dates and removes Midweek Melting's
     `current_end_at`. Its summary line should show no failures.
  2. Check Midweek Melting's record: `current_start_at` the start of Midweek Melting 50's soonest
     upcoming AACC or Type Lumina event, and no `current_end_at`.

### Release 2 — the read API: held (section 4)

## 7. Open for Noah

1. **Reply and `/help` wording:** approve on sight before release 1 goes out.
2. **`prevent_destroy` on the table (2.8):** keep (recommended: it turns an accidental replacement
   into a failed plan) or remove.
3. **Deleting `/event-list` at Discord** after release 1 (section 6).
4. **The deploy role's EventBridge policy (section 6):** attach it, or release without the schedule.
5. **An Online event's stored `timezone` (2.4, 2.5):** confirm. It adds one attribute to the schema
   already handed to readers. Without it, the edit form can only guess the zone the dates were typed
   in, and an organizer who corrects the dropdown would shift the times.

6. **1.2.1's defaults (3.8):** all of a game's events past gives the most recent one's start; an
   Online event's end is the tournament's end when later than the picked start; a tournament giving
   50 game events is read from those 50.

Closed by the 2026-12-02 rulings: whether an Online event's organizer could be cleared (the
organizer is now always the creator).

---

## Appendix A. Transition (one-time)

### A.1 Migration, and its reverse

The live table was read by the caller on 2026-12-02 (read-only scan): exactly three items, all
`PK = ORG#d221877940508557313`, no `PROFILE` items, no legacy attributes, none with `kind` or
`games`; the two offline ones have no organizer. `owner_id` (`d221877940508557313`), `event_id`,
`created_at` and `updated_at` were confirmed present on all three, so the migration doesn't set
them. No record is an
Online event, so none needs a `timezone`.

**When: right after release 1 deploys (Default (amendable)), as step 3 of the release steps
(section 6).** Release 1 never drops fields and
refuses to edit a record without the invariant (2.7), so the minutes between deploy and migration
lose nothing. Migrating before the deploy would leave the new fields under 1.1.8, whose edit replaces
the whole item from the fields it knows (`dynamodb_utils.put_existing_event`, `Event.to_dynamodb`):
an edit in that window would drop `kind` and `games`, and on the two offline events also the
organizer, which 1.1.8 never keeps on a major or regional. Run with Noah's AWS login; each command
is conditioned on the item's current link and type and on `kind` not yet being set, so a repeat or a
changed item changes nothing: running a command a second time fails with
`ConditionalCheckFailedException`, which is the expected, harmless outcome. The tests read these
commands from this file and run them, as written, against the three records as read: each result
satisfies the invariant (2.7), a second run fails that way, and the reverse restores the record.

```bash
aws dynamodb update-item --region us-east-2 --table-name teatime-data-prod \
  --key '{"PK":{"S":"ORG#d221877940508557313"},"SK":{"S":"EVENT#1kroo9"}}' \
  --update-expression "SET #kind = :kind, games = :games" \
  --condition-expression "event_url = :url AND #type = :type AND attribute_not_exists(#kind)" \
  --expression-attribute-names '{"#kind":"kind","#type":"type"}' \
  --expression-attribute-values '{":kind":{"S":"series"},":games":{"L":[{"S":"aacc"}]},":url":{"S":"https://www.start.gg/midweekmelty"},":type":{"S":"online"}}'

aws dynamodb update-item --region us-east-2 --table-name teatime-data-prod \
  --key '{"PK":{"S":"ORG#d221877940508557313"},"SK":{"S":"EVENT#36rlch"}}' \
  --update-expression "SET #kind = :kind, games = :games, organizer_discord_id = :oid, organizer_name = :oname" \
  --condition-expression "event_url = :url AND #type = :type AND attribute_not_exists(#kind)" \
  --expression-attribute-names '{"#kind":"kind","#type":"type"}' \
  --expression-attribute-values '{":kind":{"S":"standalone"},":games":{"L":[{"S":"aacc"}]},":oid":{"S":"221877940508557313"},":oname":{"S":"enpicie"},":url":{"S":"https://www.start.gg/tournament/frosty-faustings-xix-2027"},":type":{"S":"major"}}'

aws dynamodb update-item --region us-east-2 --table-name teatime-data-prod \
  --key '{"PK":{"S":"ORG#d221877940508557313"},"SK":{"S":"EVENT#1da07i"}}' \
  --update-expression "SET #kind = :kind, games = :games, organizer_discord_id = :oid, organizer_name = :oname" \
  --condition-expression "event_url = :url AND #type = :type AND attribute_not_exists(#kind)" \
  --expression-attribute-names '{"#kind":"kind","#type":"type"}' \
  --expression-attribute-values '{":kind":{"S":"standalone"},":games":{"L":[{"S":"aacc"}]},":oid":{"S":"221877940508557313"},":oname":{"S":"enpicie"},":url":{"S":"https://www.start.gg/tournament/house-party-eight-crazy-fights"},":type":{"S":"regional"}}'
```

Midweek Melting keeps its organizer (`221877940508557313`, `enpicie`). The first save Noah makes as
owner refreshes `organizer_name` to his display name in the organizer server.

**Reverse**, conditioned the same way (Midweek Melting keeps the organizer it had before):

```bash
aws dynamodb update-item --region us-east-2 --table-name teatime-data-prod \
  --key '{"PK":{"S":"ORG#d221877940508557313"},"SK":{"S":"EVENT#1kroo9"}}' \
  --update-expression "REMOVE #kind, games" \
  --condition-expression "event_url = :url AND #type = :type AND attribute_exists(#kind)" \
  --expression-attribute-names '{"#kind":"kind","#type":"type"}' \
  --expression-attribute-values '{":url":{"S":"https://www.start.gg/midweekmelty"},":type":{"S":"online"}}'

aws dynamodb update-item --region us-east-2 --table-name teatime-data-prod \
  --key '{"PK":{"S":"ORG#d221877940508557313"},"SK":{"S":"EVENT#36rlch"}}' \
  --update-expression "REMOVE #kind, games, organizer_discord_id, organizer_name" \
  --condition-expression "event_url = :url AND #type = :type AND attribute_exists(#kind)" \
  --expression-attribute-names '{"#kind":"kind","#type":"type"}' \
  --expression-attribute-values '{":url":{"S":"https://www.start.gg/tournament/frosty-faustings-xix-2027"},":type":{"S":"major"}}'

aws dynamodb update-item --region us-east-2 --table-name teatime-data-prod \
  --key '{"PK":{"S":"ORG#d221877940508557313"},"SK":{"S":"EVENT#1da07i"}}' \
  --update-expression "REMOVE #kind, games, organizer_discord_id, organizer_name" \
  --condition-expression "event_url = :url AND #type = :type AND attribute_exists(#kind)" \
  --expression-attribute-names '{"#kind":"kind","#type":"type"}' \
  --expression-attribute-values '{":url":{"S":"https://www.start.gg/tournament/house-party-eight-crazy-fights"},":type":{"S":"regional"}}'
```

### A.2 Rolling back release 1

Rolling back deploys 1.1.8 again, which re-registers 1.1.8's `/event-add`, `/event-edit`,
`/event-remove`, `/event-list` and `/help`, and leaves `/series-add` and `/series-edit` registered
(1.1.8 then answers them with the general error until they are deleted by hand). On 1.1.8 an edit replaces the whole
item from the fields it knows, and 1.1.8 has no Online event. Before rolling back, list every record
with its `kind`, `type`, `games` and `start_at` (`aws dynamodb scan`). Then:

- **An edit on 1.1.8 drops `kind` and `games`, and a major's or regional's organizer.** If temporary:
  make no edits; for one that can't wait, note it and, after rolling forward, re-run A.1 for it with
  the listed values (the condition applies only to items that lost them) — the listed `games`, not
  AACC, for a Type Lumina event.
- **Online events:** 1.1.8's edit form would demand a frequency and an organizer. Leave them
  untouched; if permanent, remove them or recreate them as series.
- **If permanent:** run the reverse for every item that has `kind`.

An edit on 1.1.8 also drops a series' `current_start_at` and `synced_at`; the first refresh after
rolling forward writes them again. Rolling back removes the scheduled refresh with its Terraform.
The stream and `prevent_destroy` are untouched by a code rollback.

### A.3 Sites that read the table today

A site that reads the table through its own cleaning rules, written before `kind` and `games`
existed, sees the new records as follows (from the current reader's rules, which drop unknown
fields and require `frequency` for `online` and `event_url` for majors and regionals):

| Record | Old reader |
|---|---|
| Online series | shown as before; `kind` and `games` ignored |
| Online event | left out (no `frequency`) |
| Organizer on a major or regional | dropped (the old rules keep it only on `online`) |
| Major or regional with dates and a link | shown |
| Major or regional whose typed link was refused (no `event_url`) | left out |
| Type Lumina–only event | shown, since the reader doesn't know `games` |

"Left out" only hides; the last row shows an event to an AACC-only audience. **Default
(amendable):** no Type Lumina–only event is added until every site that reads the table filters on
`games`. Noah populates events himself, so this is a rule for him, not code.

### A.4 The leftover `current_end_at` (1.2.1)

1.2.0 stored a series' `current_end_at`; 1.2.1 drops it. The caller's read on 2026-12-02 found one:
Midweek Melting (`current_start_at` 2026-12-03T01:30:00Z, `current_end_at` 2026-12-04T04:30:00Z).

**Decision: no hand fix; both writers remove it.** Every write the refresh makes to a series removes
`current_end_at` (a no-op once none is left), and the refresh's completeness check never looked at
it, so the record isn't skipped. The by-hand refresh after the deploy (section 6) clears it. If an
organizer saves the series through `/series-edit` first, the bot rewrites the whole item from its
model, which no longer has the field, so the save drops it too, keeps `current_start_at`, and the
lookup that follows sets it game-aware. A failed lookup leaves it until the next success. Nothing
can strand the record or write an unclean one; a hand fix would add a step that, if missed, leaves
the record failing the invariant until the next save or refresh anyway.

Rolling back to 1.2.0 is harmless: its refresh writes a series' `current_end_at` again, and its
model reads it.

---

## Appendix B. Not approved from the earlier sync proposal

Noah approved the series' current dates, the scheduled refresh and `synced_at` on 2026-12-02 (3.8).
The rest of the earlier proposal is **not approved and not built**: a `tournament_url` field; no
longer rewriting a standalone event's short link to its tournament's link; and restoring House
Party's short link by hand.
