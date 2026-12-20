# How Teatime works

Teatime owns the data for Melty Blood events: Actress Again Current Code (AACC) and Type Lumina.
Trusted organizers add, edit and remove events through a Discord bot; a start.gg lookup fills in
dates and images, and organizers can set images by hand; sites read the table directly. Teatime names and depends on no site that reads it.

Three parts, one AWS deployment (prod, us-east-2):

- **The table**, `teatime-data-prod` (DynamoDB, pay-per-request), with a stream of changes.
- **The bot**: a Lambda behind API Gateway that answers Discord's slash commands, forms and buttons.
- **The worker**: a Lambda fed by SQS that does the start.gg lookup after a save and stores
  uploaded images, and a second Lambda from the same package that runs the lookup over the whole
  table once a week.
- **Images**: a private S3 bucket of uploaded images behind a CloudFront distribution.

## 1. The data

### Records and keys

| PK | SK | Holds |
|---|---|---|
| `ORG#<owner_id>` | `EVENT#<event_id>` | one event |
| `CONFIG` | `CONFIG` | who may use the bot (the config item) |

`owner_id` is `d` + the Discord id of whoever added the event. Ownership comes from the key, never
from an attribute. Readers read only `EVENT#` items.

### The config item

```json
{ "PK": "CONFIG", "SK": "CONFIG",
  "organizer_role_id": "1577712795540004914",
  "admin_discord_ids": ["221877940508557313"] }
```

- `organizer_role_id`: a string, the organizer role's Discord id (17–20 digits).
- `admin_discord_ids`: the admins' Discord ids (17–20 digits each), at least one, as a list of
  strings or a string set.
- Other attributes are ignored. It is edited by hand (commands under "Operations"), never by the bot,
  the worker or the refresh, and isn't an event: nothing that lists events reads it.
- The bot reads it on every interaction that checks access (commands except `/help`, buttons, forms,
  pick lists), with a consistent read and no caching, so an edit applies to the next interaction.
  Nothing else holds these values.
- Missing, unreadable, or not exactly as above (a wrong type, an id that isn't 17–20 digits, an empty
  list, **one bad entry in the admin list**): every command, button and form answers "Teatime isn't
  set up yet…", pick lists are empty, nothing is written, and the log says which part is wrong.

### Kinds and types

| `kind` | `type` | Called in the bot |
|---|---|---|
| `series` | `online` | Online series |
| `standalone` | `online` | Online event |
| `standalone` | `major` | Major |
| `standalone` | `regional` | Regional |

No other pair is valid. "Online record" below means an Online series or an Online event.

### Games

`games` is a DynamoDB list of game codes, never empty, no repeats, in this order: `aacc` (Actress
Again Current Code), `lumina` (Type Lumina). "Both" is `["aacc", "lumina"]`. A new game gets a new
code; stored lists stay true.

### Fields

"Typed" means an organizer enters it in the bot; "start.gg" means only the lookup writes it.

| Field | Series | Online event | Major, Regional | Rule | Source |
|---|---|---|---|---|---|
| `event_id` | ✓ | ✓ | ✓ | 6 random lowercase letters and digits | bot |
| `owner_id` | ✓ | ✓ | ✓ | `d` + the creator's Discord id | bot |
| `kind`, `type` | `series`, `online` | `standalone`, `online` | `standalone`, `major`/`regional` | fixed at creation | command |
| `games` | ✓ | ✓ | ✓ | fixed at creation | command |
| `region` | ✓ | ✓ | ✓ | `north-america`, `latam-north`, `south-america`, `emea`, `asia`, `oce`; fixed at creation | command |
| `name` | ✓ | ✓ | ✓ | 1–80 characters; fixed at creation | command |
| `organizer_discord_id` | ✓ | ✓ | ✓ | the creator's Discord id (17–20 digits); never changes | bot |
| `organizer_name` | ✓ | ✓ | ✓ | the creator's display name, 1–80; refreshed when the owner saves | bot |
| `frequency` | required | never | never | free text up to 60 | form |
| `start_at`, `end_at` | never | together or neither | together or neither | UTC; `end_at` on or after `start_at` | Online event: start.gg when its link is a start.gg one, else typed. Major, Regional: start.gg only |
| `timezone` | never | required | never | the IANA zone its dates were typed in | form |
| `current_dates` | with a start.gg link | with a start.gg link | never | one entry per game (below) | start.gg |
| `description` | ✓ | ✓ | ✓ | optional, up to 500, newlines kept | form |
| `event_url` | optional | optional | required | link rule; a start.gg link is cleaned | form |
| `community_url` | optional | never | optional | link rule | form |
| `icon_url`, `banner_url` | ✓ | ✓ | ✓ | one image each; image rule (Images, below) | start.gg, or set by hand |
| `synced_at` | with a start.gg link | with a start.gg link | with a start.gg link | UTC time of the last successful start.gg lookup | start.gg |
| `created_at`, `updated_at` | ✓ | ✓ | ✓ | UTC; `updated_at` is the last change by an organizer (a save, or setting or removing an image), never a lookup | bot, worker |

- **Text rule.** Plain text, never HTML. Control characters are dropped; single-line fields have
  whitespace collapsed.
- **Link rule.** `https` only, on `start.gg`, `challonge.com`, `tonamel.com`, `discord.gg`,
  `discord.com`, `discordapp.com` or a subdomain; no spaces, backslash, login or port; at most 200
  characters. The list is `LINK_HOSTS` in `src/commands/event/event_helper.py`. A typed link that
  breaks the rule is left out with a note.
- **Image rule.** Either start.gg's: `https` on `images.start.gg` exactly, no login or port, at most
  2000 printable ASCII characters with no space or backslash; a query (start.gg's `?ehk=…`) is
  allowed. Or Teatime's: exactly
  `https://<images host>/events/<that record's event_id>/<icon|banner>-<16 hex>.<png|jpg|webp>`,
  the stored file's path and nothing else (no query, fragment, `.` or `..` segment, empty segment or
  percent-encoding). The bot, the worker and the tests' invariant check share this rule (mirrored
  between `src/commands/image/image_helper.py` and the worker).
- **A start.gg link is cleaned:** a tournament link becomes `https://www.start.gg/tournament/<slug>`,
  dropping any page after the slug; a short link (`start.gg/<name>`, with or without `/details`)
  becomes `https://www.start.gg/<name>`; other start.gg pages are kept as typed and get no lookup.

### Images

`icon_url` and `banner_url` each hold one image, from one of two places:

- **start.gg:** the tournament's first `profile` / `banner` image, on `images.start.gg`. Only the
  lookup writes these.
- **Set by hand:** an organizer's upload (`/set-icon`, `/set-banner`), stored by Teatime and served
  from its own image host, a CloudFront domain:

  ```
  https://<images host>/events/<event_id>/<icon|banner>-<16 hex>.<png|jpg|webp>
  https://d1a2b3c4d5e6f7.cloudfront.net/events/k7q2mz/icon-3f9c2a7d1e5b8c04.png
  ```

The host tells them apart; there is no other field. The host comes from the distribution Terraform
creates (output `images_base_url`) and reaches all three Lambdas as `IMAGES_HOST`; nothing has it
written in. A hand-set image is never written or removed by the lookup or the refresh. Every upload
gets a new name, so a URL never changes what it shows. An icon is square; a banner is any shape.
A stored image is a re-saved copy carrying no embedded metadata (no location, camera or dates);
only the pixels, transparency and the ICC colour profile are kept.

### `current_dates`

On an online record with a start.gg link: what the tournament its link leads to now holds for each
of the record's games.

```json
"current_dates": {
  "aacc":   { "start_at": "2026-12-03T01:30:00Z", "end_at": "2026-12-04T04:30:00Z" },
  "lumina": { "start_at": "2026-12-04T01:30:00Z", "end_at": "2026-12-04T04:30:00Z" }
}
```

- One entry per code in `games`, no other keys; each entry exactly `start_at` and `end_at`, UTC.
- `start_at`: the start of that game's soonest **upcoming** start.gg event at the tournament, among
  the events that count for the record's region (Region tags, in section 3). An event starting
  exactly now counts as upcoming; one already under way does not. When all of those events have
  started, the most recent one's start; when the tournament has no event for the game (or none with
  a start), the tournament's own start.
- `end_at`: the tournament's end; if it is missing or before the entry's start, the entry's start.
  (A start.gg event has a start and no end.)
- Removed whole when the link changes, when it stops being a start.gg link, or when a successful
  lookup finds the tournament has no dates. A failed lookup keeps it.
- An Online event with a start.gg link also has top-level `start_at` / `end_at`, its overall span:
  the earliest start among the tournament's events that count for its games and region (started or
  not, so it doesn't move while the event runs), else the tournament's start; the end the
  tournament's end when on or after that, else the start. An Online event with typed dates and no
  start.gg link has top-level dates only.
- A Major or Regional has the tournament's own `start_at` / `end_at` and never `current_dates`.

### Dates and time zones

Times are stored in UTC; Discord and sites show them in each reader's zone.

- Only an Online event takes typed dates: **Starts** and **Ends**, `YYYY-MM-DD HH:MM` (24-hour; a `T`
  in place of the space is accepted). A date alone means 00:00 for Starts and 23:59 for Ends. With no
  Ends, `end_at` is `start_at`.
- **Time zone** is a dropdown in the same form; the dates are read in it, and it is stored as
  `timezone`. On add it opens on the region's zone: North America `America/New_York`, LATAM North
  `America/Mexico_City`, South America `America/Sao_Paulo`, EMEA `Europe/Paris`, Asia `Asia/Tokyo`,
  OCE `Australia/Sydney`.
  On edit it opens on the stored zone and shows the dates as typed; changing it re-reads the shown
  times in the new zone. Converted with `zoneinfo` (`fold=0` in a daylight-saving gap or overlap),
  from the `tzdata` package.
- Choices: US Pacific, US Mountain, US Central, US Eastern, Mexico City, Bogotá, Lima, Santiago, São
  Paulo, Buenos Aires, UTC, UK, Central Europe, Eastern Europe, Gulf (Dubai), India, Singapore,
  China, Japan, Korea, Sydney.
- With a start.gg link, the lookup's dates replace typed ones; if it fails, typed dates stay.

### Example records

An Online series:

```json
{
  "PK": "ORG#d221877940508557313", "SK": "EVENT#1kroo9", "event_id": "1kroo9",
  "owner_id": "d221877940508557313",
  "kind": "series", "type": "online", "games": ["aacc", "lumina"], "region": "north-america",
  "name": "Midweek Melting",
  "organizer_discord_id": "221877940508557313", "organizer_name": "enpicie",
  "frequency": "Every Wednesday",
  "event_url": "https://www.start.gg/midweekmelty",
  "community_url": "https://discord.gg/example",
  "icon_url": "https://images.start.gg/images/tournament/1/image-a.png",
  "banner_url": "https://images.start.gg/images/tournament/1/image-b.png",
  "current_dates": {
    "aacc":   { "start_at": "2026-12-03T01:30:00Z", "end_at": "2026-12-04T04:30:00Z" },
    "lumina": { "start_at": "2026-12-04T01:30:00Z", "end_at": "2026-12-04T04:30:00Z" }
  },
  "synced_at": "2026-12-06T10:00:04Z",
  "created_at": "2026-12-01T21:18:13Z", "updated_at": "2026-12-01T23:55:00Z"
}
```

An Online event with typed dates (Starts `2027-01-15 19:00`, Ends `2027-01-15 23:00`, US Eastern):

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

A Major: `kind: standalone`, `type: major`, its tournament link, the tournament's `start_at` /
`end_at`, images and `synced_at` from start.gg, optional `community_url`, no `current_dates`.

### The record invariant

Every record the bot or the worker writes carries `event_id`, `owner_id`, one of the four
`kind`/`type` pairs, `games` (`["aacc"]`, `["lumina"]` or `["aacc", "lumina"]`), a known `region`, a
`name` (1–80), `organizer_discord_id` (17–20 digits, equal to `owner_id` without its `d`),
`organizer_name` (1–80), `created_at` and `updated_at` (UTC), and no empty or legacy attribute. In
addition:

- a series has `frequency` and no `start_at` / `end_at`;
- a standalone event has no `frequency`, and `start_at` / `end_at` together or neither, the end on or
  after the start;
- an Online event has `timezone` (one of the choices) and no `community_url`; no other record has
  `timezone`;
- only an online record has `current_dates`; its keys are exactly the record's `games`; each entry
  has exactly `start_at` and `end_at`, UTC, the end on or after the start; an Online event with
  `current_dates` also has top-level dates;
- `synced_at` is a UTC time; neither `current_dates` nor `synced_at` without a start.gg link;
- every link passes the link rule and every image the image rule;
- no record has `current_start_at`, `current_end_at` or `current`. **One exception:** a series
  written by 1.2.0 still carries `current_start_at` / `current_end_at` until its first successful
  lookup or save, which removes them.

`tests/record_invariant.py` holds it; the tests check every record the bot writes after every test,
and every record the worker writes.

A record without it (no `kind`, `games` or organizer, an unknown code, an Online event with no zone
it knows; only a hand edit can make one) is left out of the edit pick lists, refused by every edit
path, still listed by `/event-remove` and removable, and skipped by the weekly refresh. The legacy
`current_start_at` / `current_end_at` don't make a record fail this check.

### Reading the table: the contract for sites

- Scan, follow `LastEvaluatedKey`, and read only items whose `SK` begins with `EVENT#`. The owner is
  the `PK` after `ORG#`.
- Other items exist (the config item, `PK` = `SK` = `CONFIG`); they are not events.
- A valid record carries what the invariant guarantees. A record missing `kind`, `games`, `region`,
  `name` or an organizer, or with an invalid pair, isn't valid: leave it out; don't guess `kind` from
  `type` or `games` as AACC.
- Game codes: `aacc`, `lumina`; more may come. Drop codes you don't know; if none remain, leave the
  record out.
- Every attribute is a string except `games` (a list) and `current_dates` (a map of maps of
  strings). An absent attribute has no value. Times are UTC `YYYY-MM-DDTHH:MM:SSZ`.
- The organizer is the person who added the record.
- A series has `frequency` and never `start_at` / `end_at`; with a start.gg link it may have
  `current_dates`, one entry per game: that game's next start at the tournament and the tournament's
  end; possibly past.
- An Online event never has `community_url`. It may have no start.gg link and typed dates only; with
  a start.gg link it may also have `current_dates` (absent until a lookup succeeds), beside its
  top-level `start_at` / `end_at`, the event's overall span. `timezone` says which zone its dates
  were typed in; the times are still UTC.
- A Major's or Regional's dates are the tournament's own, only from start.gg. A standalone record
  without `start_at` has no dates yet.
- `synced_at` (any record with a start.gg link) is when start.gg was last read; it changes weekly.
- Images are on `images.start.gg` or on Teatime's image host, the Terraform output
  `images_base_url` (`https://<id>.cloudfront.net`); allow both hosts. Both are public over HTTPS and
  need no key. Teatime's images answer any origin (`Access-Control-Allow-Origin: *` on a request
  with an `Origin`), so a canvas or `fetch` can use them; a URL never changes what it shows.
- All text is plain text: render it as text, never HTML. Ignore attributes not listed here.

### The stream

The table has a DynamoDB stream with view type `KEYS_ONLY`: each stream record carries only the
changed item's `PK` and `SK`, so a reader rescans on any record
([DynamoDB Streams](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/Streams.html)).
Its ARN is the Terraform output `dynamodb_stream_arn`. Teatime creates no consumer; a reader creates
its own consumer and IAM. The weekly refresh writes `synced_at` on every linked record it checks, so
each gives one stream record a week. The hourly pass gives one only when a lookup changes a record
(a series moving on to its next session), never for an unchanged hour. Setting or removing an image gives one (two when a removal
brings start.gg's back). An edit to the config item gives one stream record like any other write. A view type can't be changed without replacing the stream (a
new ARN). The table has `lifecycle { prevent_destroy = true }`: a plan that would replace it, or
destroy it while its block is in the configuration, fails. It doesn't protect a resource whose
configuration is removed ([lifecycle](https://developer.hashicorp.com/terraform/language/meta-arguments/lifecycle)): a configuration without the table's block would
destroy it.

## 2. The bot

### Access

1. **The role.** Every command except `/help`, every button, every form and every pick list first
   reads the config item and checks the caller has its `organizer_role_id`. A DM has no roles and is
   refused.
2. **Ownership.** Edit, remove, **Edit details** and form submits act only on the caller's own
   records; each save checks again.
3. **Admin.** Ids in the config item's `admin_discord_ids` edit and remove every record and pass
   step 1 without the role.

While the config item is missing or malformed, everything but `/help` answers that Teatime isn't set
up. `/help` reads nothing. Every reply is private to the caller.

### Commands

| Command | Options (all required) | Opens |
|---|---|---|
| `/series-add` | `name` (1–80), `game`, `region` | the online series form |
| `/series-edit` | `series` (pick list) | the same, filled in |
| `/event-add` | `name` (1–80), `type` (Online, Major, Regional), `game`, `region` | the form for that type |
| `/event-edit` | `event` (pick list) | the same, filled in |
| `/event-remove` | `event` (pick list) | Remove / Cancel buttons |
| `/help` | none | the commands, briefly |
| `/set-icon` | `event` (pick list), `image` (file upload) | replaces the icon with the upload |
| `/set-banner` | `event` (pick list), `image` (file upload) | replaces the banner with the upload |
| `/remove-icon` | `event` (pick list) | Remove / Cancel buttons, for an icon set by hand |
| `/remove-banner` | `event` (pick list) | Remove / Cancel buttons, for a banner set by hand |

- `game`: Actress Again Current Code (`aacc`), Type Lumina (`lumina`), Both (`both`). `region`: the
  six regions.
- **Pick lists** (autocomplete): the caller's records (every record for an admin) whose name contains
  what was typed, up to 25, labelled `Name (Region, Type label, games)`. `/series-edit` lists series
  and `/event-edit` standalone events, both only records that satisfy the invariant; the four image
  commands list every record that satisfies it; `/event-remove` lists every record.
- A record's name, games, region, kind and type can't be edited: remove it and add it again.
- The organizer is the person who adds the record. When the owner saves an edit, `organizer_name` is
  refreshed from their display name; an admin's save leaves it.

Discord limits relied on: 25 options per command, option names 1–32, descriptions 1–100, choice names
and values up to 100
([Application Commands](https://docs.discord.com/developers/interactions/application-commands)).

### Forms

A modal holds 1–5 fields and can't be opened from a modal submit
([Receiving and Responding](https://docs.discord.com/developers/interactions/receiving-and-responding)).
Each field is a Label wrapping a text input or a String Select; a text input returns its `value`, a
String Select its `values` ([Component Reference](https://docs.discord.com/developers/components/reference)).

| Form | Fields (field id) |
|---|---|
| Online series | Frequency (`frequency`, required, 60), Event link (`event_url`, 200), Description (`description`, 500), Community link (`community_url`, 200) |
| Online event | Event link (`event_url`, 200), Starts (`starts`, 16), Ends (`ends`, 16), Time zone (`timezone`, a required String Select), Description (`description`, 500) |
| Major, Regional | Event link (`event_url`, required, 200), Description (`description`, 500), Community link (`community_url`, 200) |

### From command to form

A form's submit carries only custom_ids and what was entered, so a form's own id carries what the
command decided:

| Form or button | `custom_id` | Longest |
|---|---|---|
| New series | `series-new|<region>|<game>|<name>` | 95 |
| New event | `event-new|<type>|<region>|<game>|<name>` | 96 |
| Edit series | `series-save|<owner_id>|<event_id>` | 54 |
| Edit event | `event-save|<owner_id>|<event_id>|<type>` | 55 |
| Edit details / Remove / Cancel | `event-details|<ref>` / `event-remove|<ref>` / `event-cancel` | 56 / 55 / 12 |
| Remove an image | `image-remove|<icon or banner>|<ref>` | 48 |

Codes: type `o`/`m`/`r`, region `0`–`4`, game `a`/`l`/`b`. Everything is checked again on submit as
if typed; an id of any other shape gets the "form has expired" reply. Discord limits a custom_id to
100 characters but doesn't document how it counts non-ASCII text
([discord-api-docs #6561](https://github.com/discord/discord-api-docs/issues/6561)), so an id over
100 UTF-16 units is refused at the command: any ASCII name up to 80 fits; an emoji-only name up to 42.

### Saving

On submit: the role check, the id, for an edit the ownership and invariant checks and that the
record is still of the kind and type the form was opened for; every field's rules; the write (a new
record only if its key is unused; an edit only if the item still exists and its `icon_url` and
`banner_url` are still what the read, a consistent one, saw, absent included; otherwise "That event
changed while the form was open…" and nothing is saved). The image condition matters because an
image job can land between the read and the write, and writing the old image back could point the
record at a file that job deleted. A changed link clears
start.gg's images (a hand-set one stays), `current_dates` and `synced_at`, and on a Major or
Regional also the dates.

A record with a start.gg tournament or short link replies "Saving… checking start.gg." and hands the
lookup to the worker, which edits the reply into the result. Otherwise it replies at once:
`Saved: <name> (<region>, <type label>, <games>)`, `Organized by <name>`, the frequency or dates as
Discord timestamps (`<t:UNIX:f>`, shown in each reader's zone), notes, and an **Edit details** button.
When the lookup gives `current_dates`, the reply adds `Current edition on start.gg: AACC <start>,
Type Lumina <start>`.

### Setting and removing images

**Setting.** `/set-icon` and `/set-banner` always replace the image, whether it came from start.gg
or was set by hand. `image` is an ATTACHMENT option (type 11); Discord puts the upload in the
interaction's `resolved.attachments`, keyed by the option's value, as an attachment object with
`url`, `size`, `content_type`, `width`, `height`, `filename`
([Application Commands](https://docs.discord.com/developers/interactions/application-commands),
[Attachment Object](https://docs.discord.com/developers/resources/message)). The option offers
`.png`, `.jpg`, `.jpeg`, `.webp` through `file_types`, which "only matches against the file
extension": a convenience, never a check. Discord's copy expires (an attachment CDN URL is signed
with an expiry, [Signed Attachment CDN URLs](https://docs.discord.com/developers/reference)), so
Teatime keeps its own.

1. The bot checks the role, ownership and the invariant, that the upload is there, that its `url` is
   `https` on `cdn.discordapp.com` or `media.discordapp.net`, and Discord's declared `size` against
   the cap (2 MB icon, 5 MB banner). It replies "Saving… checking the image." and hands the rest to
   the worker.
2. The worker checks the host again and downloads with a 5-second connect and 20-second read
   timeout, no redirects, counting bytes as they arrive and stopping past the cap (the declared size
   isn't trusted).
3. Pillow reads the real format and size from the bytes: PNG, JPEG or WebP only (a multi-picture
   JPEG, as some phones save, counts as JPEG); at most 4096 pixels on each side (Pillow refuses more
   than 4096×4096 pixels before decoding, so a small file can't unpack into a huge image);
   `verify()`, then a full decode, which catches a cut-short file. An animation is decoded to its
   first frame only.
4. The image is turned upright by its EXIF orientation (`ImageOps.exif_transpose`), so a phone photo
   isn't stored sideways, and an icon must be square as it now stands.
5. It is re-saved in its own format, and that copy is what is stored, never the uploaded bytes:
   - **Kept:** the pixels, transparency (PNG, WebP; a palette PNG with a transparent colour becomes
     RGBA), and the ICC colour profile when there is one: it changes how colours look and carries
     nothing personal.
   - **Dropped:** everything else: EXIF (location, camera, dates, orientation once applied, embedded
     thumbnails), XMP, IPTC, PNG text chunks, comments, and every frame after the first.
   - **Settings:** PNG lossless with `optimize`; JPEG at quality 92 with full colour resolution
     (4:4:4); WebP at quality 90, or lossless when the upload's first image is lossless (its first
     image chunk is `VP8L`). A mode a format can't be written in is converted (to RGB, or RGBA where
     there is transparency); CMYK JPEG stays CMYK.
   - The stored file can be larger or smaller than the upload; the size cap applies to the upload.
   - If re-saving fails, nothing is stored or written: "I couldn't prepare that image for saving, so
     I changed nothing. Try exporting it again."
6. The copy is stored at `events/<event_id>/<icon|banner>-<random>.<ext>` with its `Content-Type`
   and `Cache-Control: public, max-age=31536000, immutable`.
7. The record is pointed at it (and `updated_at` set) only if the record still exists; if it doesn't,
   the new file is deleted again.
8. The image it replaced is deleted, if it was set by hand.
9. The reply becomes `Saved the icon of <name>: <url>`. Any failure leaves the record as it was.

**Removing.** Only an image set by hand can be removed; for one from start.gg, or none, the command
says so and changes nothing. Otherwise it asks, with Remove and Cancel (`/event-remove`'s Cancel).
Remove checks everything again, replies "Removing…", and the worker removes the attribute (only if
it still holds that image) and the file. On a record with a start.gg tournament or short link it
then runs the lookup, so start.gg's image comes back when the tournament has one; the reply says
which happened.

**With the event commands.** A changed link clears start.gg's images and keeps hand-set ones.
Removing a record hands the deletion of its stored files to the worker; if that can't be queued or
fails, the files are left as orphans with a log line, and the removal still succeeds.

### Replies for every bad path

Every reply is private; "nothing opens" means no form appears.

| When | What happens |
|---|---|
| The config item missing, unreadable or malformed | "Teatime isn't set up yet…" |
| No organizer role, or a DM | the organizer-role refusal |
| `name` blank after cleaning | "The event name can't be blank…"; nothing opens |
| A name too long for the form's id | "That name is too long for Discord's form…"; nothing opens |
| `type`, `game`, `region` or Time zone not a choice (an edited request) | "Pick a <option> from the list…"; nothing saved |
| A record that's gone or not the caller's | "I couldn't find that event among the ones you can change…" |
| A record without the invariant, by any edit path | "That event was saved before series, games and organizers… Ask an admin to update it, or remove it with `/event-remove`."; nothing changes |
| `/event-edit` on a series, `/series-edit` on an event | points to the right command |
| An edit form whose record changed kind or type since it opened | "That event changed while the form was open…"; nothing saved |
| A malformed or older release's form id | "That button or form has expired…" |
| A required field missing or over its cap (an edited request) | "<Field> is required / is longer than N characters…" |
| A link that breaks the link rule | saved without it; a note names it |
| A Major or Regional whose link isn't a start.gg tournament or short link | saved without dates; a note says it won't be listed until it has one |
| An Online event with no start.gg link and no Starts | saved without dates; a note says so |
| Starts not a date (or year 1 or 9999) | saved without dates; a note names the value and the format |
| Ends not a date, before Starts, or without Starts | Ends dropped (`end_at` = `start_at`) or ignored; a note says which |
| Starts in the past | saved; a note says pages that hide past events won't show it |
| Typed dates and a start.gg link | saved; the lookup replaces them; the reply notes "Dates come from start.gg for this link." when they differ |
| The lookup can't be queued | saved; a note says to save again to retry |
| start.gg unreachable, no such tournament, link leads to none, no dates, token missing | the lookup writes nothing; the reply shows the dates kept and the reason |
| The record changed or was removed during the lookup | "That event was removed, or its link or type changed…"; nothing written |
| A command Teatime no longer has (still registered at Discord) | "That command is no longer part of Teatime… See `/help`." |
| `/set-icon`, `/set-banner` with no file, or the file missing from `resolved` | "I couldn't find the file, so I changed nothing…" |
| The file's `url` not `https` on Discord's CDN | "That file didn't come from Discord, so I can't use it." |
| Declared size (or the download) over the cap | "That file is larger than 2 MB." / "…5 MB." |
| Not PNG, JPEG or WebP (GIF, SVG, a renamed text file) | "I can only use PNG, JPEG or WebP images." |
| A damaged or cut-short image | "I couldn't read that image; the file looks damaged or cut short." |
| Re-saving the image fails | "I couldn't prepare that image for saving, so I changed nothing. Try exporting it again."; nothing stored |
| More than 4096 pixels on a side, or a decompression bomb | "That image is too large: at most 4096 pixels on each side." |
| A non-square icon | "Icons must be square; yours is 600×400." |
| Discord's download fails (an error status, a redirect, a timeout) | "I couldn't download that file from Discord. Try again." |
| The file can't be stored | "I couldn't store that image. Try again in a moment." |
| The record removed while the image was saving | "That event was removed while the image was saving, so I kept nothing."; the new file is deleted |
| The image job can't be queued | "I couldn't start saving the image, so I changed nothing. Try again." |
| The worker can't load its image library (Pillow) | "Images can't be saved or removed right now, so I changed nothing. Try again later."; logged; start.gg lookups are unaffected |
| An image set or removed between an edit's read and its write | "That event changed while the form was open…"; nothing saved |
| No image host configured | "Images aren't set up yet. Ask an admin." |
| `/remove-icon`, `/remove-banner` with no image | "<name> has no icon, so there's nothing to remove." |
| …on an image from start.gg | "<name>'s icon comes from start.gg, so there's nothing of yours to remove. To use a different one, use `/set-icon`." |
| The image changed before Remove took effect | "That icon or its event changed before I could remove it, so nothing was removed." |
| The removal can't be queued | "I couldn't start the removal, so nothing was removed. Try again." |
| Removed; start.gg link: start.gg's image back / tournament has none / lookup failed | "Removed the icon of <name>. start.gg's icon is back." / "…Its tournament on start.gg has no icon." / "…I couldn't get start.gg's icon: <reason>. The weekly refresh will try again." |
| Removed; no start.gg link | "Removed the icon of <name>." |

## 3. The start.gg lookup and the weekly refresh

### One function, two callers

`refresh_event` (`jobs/deferred_worker/startgg_lookup.py`) finds the tournament a record's link leads
to and reads, in one query, its `slug`, `shortSlug`, `startAt`, `endAt`, `images { url type }` and
its events for Teatime's games (`name`, `startAt`, `videogame { id }`)
([start.gg Tournament](https://developer.start.gg/reference/tournament.doc.html)). Then it makes one
write, only if the record still exists with the same `event_url`, `kind` and `type`:

| Record | Writes from start.gg |
|---|---|
| Online series | `current_dates`; images; `synced_at`; removes `current_start_at` / `current_end_at` |
| Online event | `current_dates`; the overall `start_at` / `end_at`; images; `synced_at`; a short link becomes the tournament's own link |
| Major, Regional | the tournament's `start_at` / `end_at`; images; `synced_at`; a short link becomes the tournament's own link |

"Images" above means only images not set by hand: the caller names the record's hand-set images
(the save from the record it just wrote, the refresh from the item it scanned), they are left out of
the write, and each image written is conditioned on being absent or on `images.start.gg`. An image
set by hand in between fails the whole write (reported as changed) rather than being replaced. A
tournament without an image removes start.gg's old one, never a hand-set one.

A standalone event that would get no start is a failed lookup; an online record that would get no
`current_dates` has it removed. A failed lookup writes nothing. `updated_at` is never touched. A
save-time job queued by 1.2.0 carries no games: it leaves `current_dates` and the legacy attributes
as they are, and an Online event takes the tournament's own dates.

Every attribute in the update is named through an expression-attribute-name placeholder, because
`CURRENT` (among others) is a DynamoDB reserved word
([Reserved words](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/ReservedWords.html));
`current_dates` is set or removed whole, never by a nested path. Tests read the exact expressions
sent, since the local DynamoDB stand-in doesn't reject reserved words.

### Games and the pick

- **start.gg's ids for Teatime's games:** `STARTGG_VIDEOGAME_IDS = {"aacc": 22407, "lumina": 36865}`
  in `jobs/deferred_worker/worker_startgg_api.py` (start.gg's names: "Melty Blood Actress Again
  Current Code", "Melty Blood: Type Lumina"). Another platform would get its own map.
- **The query** asks only for those games' events, at most 50:
  `events(limit: 50, filter: {videogameId: [22407, 36865]})`
  ([EventFilter](https://developer.start.gg/reference/eventfilter.doc.html)). A tournament that
  returns 50 is read from those 50 and the log says the answer may be cut short. At about two objects
  an event this stays well under start.gg's 1000 objects a request
  ([Rate Limits](https://developer.start.gg/docs/rate-limits/)).
- The worker filters by game again, comparing ids as integers whether they arrive as strings or
  numbers, and ignores an event with no start.
- **The pick** per game, and each fallback, are in `current_dates` above, run over the events that
  count for the record's region (Region tags, below).

### Region tags

An organizer hosting more than one region can run them as one start.gg tournament behind one short
link, with an event per region for the same game (`Lumina NA`, `Lumina EU`), and add a Teatime
record for each region with that same link. Each record follows its own region's event, told apart
by a tag in the start.gg event's name. The short link stays each record's link, so every new
edition is picked up with no edit. Majors and Regionals take the tournament's own dates, not its
events', so tags don't apply to them.

| Region | Tags |
|---|---|
| North America | `NA`, `North America` |
| LATAM North | `LAN` |
| South America | `South America`, `BR`, `SUD` |
| EMEA | `EMEA`, `EU`, `Europe` |
| Asia | `Asia`, `JP`, `SEA`, `APAC` |
| OCE | `OCE`, `Oceania`, `AU`, `NZ` |

- **Where a tag counts in a name:** exactly as written above (case matters), either as a whole word,
  with the start or end of the name or whitespace on each side (`Lumina EU`, `EU Lumina`), or as
  the whole of a pair of parentheses or square brackets (`Lumina (EU)`, `Lumina(EU)`, `[EU] Lumina`).
  Whitespace is any kind: a space, several, a tab or a non-breaking space. Punctuation never bounds
  a tag: `Lumina-EU`, `Lumina EU:`, `(EU`, `[EU)`, `EUROPE`, `eu` and `Eu` carry no tag. A two-word
  tag follows the same rule as a whole, with any whitespace between its words (`North  America`).
- **`SA` and `LATAM` are not tags.** `SA` also stands for South Africa and Saudi Arabia, both EMEA;
  `LATAM` covers two of Teatime's regions.
- **Only the record's own region's tags are looked for.** An NA record looks for `NA` and
  `North America` and nothing else; an `EU` tag means nothing to it, and is never read as a sign
  that the tournament is split by region.
- **Which events count, per game on the record**, among the tournament's events for the game that
  have a start:
  1. One or more carries a tag for the record's region: only those count. An event with tags for
     two regions counts for both.
  2. None does: all of them count, as before tags existed. One region's brackets in one tournament
     (two midweeks of a month) need no tags.
- **So a split tournament needs a tag on every region's event that a record follows.** An NA record
  on a tournament with `Lumina` and `Lumina EU` finds no NA tag, counts both events, and may show the
  EU bracket's date; naming the first `Lumina NA` fixes it.
- **The series form says so** under Event link: "If supporting multiple regions in 1 tourney, tag
  region name in event name (e.g. NA, (NA), or [NA])" (`SERIES_LINK_HINT`).
- **Where it lives:** `REGION_TAGS` in `jobs/deferred_worker/startgg_lookup.py`; only the worker
  reads tags. Every caller of the lookup passes the record's `region`: the save-time job and the
  image-removal job (which puts start.gg's image back) from the job's details, the refresh from the
  item it scanned. A job queued by an earlier release carries no region: every event counts, and the
  next weekly refresh applies the tags.

### Resolving a short link

First `tournament(slug: <short name>)` on the API. Its answer counts only when the tournament's
`shortSlug` equals the short name, ignoring case (the API ignores case; it may also match a different
tournament's full slug). Otherwise the website's redirect from `https://www.start.gg/<name>` to
`/tournament/<slug>` is read without following it. An API failure is a failed lookup and doesn't fall
through to the website. The log says which path answered. The API doesn't resolve every short slug
(`house-party` returns nothing though a tournament's `shortSlug` is `house-party`), so the website
path is still needed; whether start.gg's Cloudflare lets the Lambda's website request through hasn't
been seen yet.

### The weekly refresh

- An EventBridge rule runs a second Lambda, `teatime-startgg-refresh-prod`, from the worker's zip
  (handler `startgg_refresh.handler`), Sundays at 10:00 UTC: `cron(0 10 ? * SUN *)`
  ([scheduled-rule cron format](https://docs.aws.amazon.com/eventbridge/latest/userguide/eb-scheduled-rule-pattern.html);
  UTC only).
- It scans the `EVENT#` items and refreshes each that satisfies the invariant and has a start.gg
  tournament or short link: every series, and every standalone event that hasn't ended (no dates, or
  `end_at` still ahead). Everything else is skipped.
- One record every 1.6 seconds: start.gg allows an average of 80 requests a minute and a refresh
  makes at most two.
- One record never stops the run. It logs one summary line (`refreshed`, `unchanged`, `failed`,
  `changed`, `skipped`) and a line per failed or changed record, by `event_id` only.
- `synced_at` is written on every successful check, changed or not.
- A failed run isn't retried (`maximum_retry_attempts = 0`; Lambda retries a failed asynchronous
  invocation twice by default,
  [PutFunctionEventInvokeConfig](https://docs.aws.amazon.com/lambda/latest/api/API_PutFunctionEventInvokeConfig.html));
  the next week's run is the retry.
- Its own role, `LambdaExecutionRole-teatime-startgg-refresh-prod`: `dynamodb:Scan` and
  `dynamodb:UpdateItem` on the table and `secretsmanager:GetSecretValue` on the start.gg token.

### The hourly pass

Teatime owns whether a series' data is current: a site shows what the table holds and corrects
nothing. A weekly refresh alone leaves a series pointing at a session that has passed until the next
Sunday: a series that runs twice a week never shows its second session, a short link moved to the
next edition after Sunday shows it a week late, and a tournament's second event of the same game and
region shows only after the refresh. The hourly pass moves a series on within the hour after each
session.

- The same Lambda, from a second EventBridge rule, every hour at minute 30: `cron(30 * * * ? *)`,
  with the input `{"pass": "hourly"}`. Minute 30 keeps it off the weekly run's start.
- It scans the `EVENT#` items and refreshes only the **due** ones: an online record that satisfies
  the invariant, has a start.gg tournament or short link, and either has no `current_dates` or has
  an entry whose `start_at` is now or past. An Online event that has ended isn't due. Everything
  else is skipped and costs no start.gg request.
- A record stays due, and is looked up each hour, until start.gg gives it an upcoming start: the
  next edition behind its short link, or its tournament's next event for its region.
- **It writes only when something changes.** When every value the lookup would write, apart from
  `synced_at`, equals what the scanned item holds, nothing is written, `synced_at` included, so an
  unchanged hour sends nothing down the table's stream to the sites. The weekly run still writes
  `synced_at` on every successful check. "Unchanged" compares strings exactly, image URLs included
  (start.gg's `?ehk=…` query too): if start.gg answered with a different image URL each time, every
  due record would be written each hour. After a release, the first quiet hours' summary lines
  (`done pass=hourly refreshed=…`) show whether it does.
- The same pacing (one record every 1.6 seconds), logging (a summary line with `refreshed`,
  `unchanged`, `failed`, `changed`, `skipped`, by `event_id` only) and no retry as the weekly run;
  the next hour is the retry. The summary says which pass ran.
- Same Lambda, role and permissions as the weekly run; the only new resources are the rule
  (`teatime-startgg-refresh-hourly-prod`), its target and the Lambda permission that lets that rule
  invoke the function.

## 4. Where it lives

- `src/`: the bot. Rules and replies in `src/commands/event/event_helper.py`, handlers in
  `event_commands.py`, the model in `src/database/models/event.py`, messages in
  `src/utils/bot_messages.py`. Discord signature verification is the first thing `lambda_handler`
  does.
- `jobs/deferred_worker/`: the worker and the scheduled refresh (weekly and hourly passes). It can't
  import `src/`; what both need is copied with `MIRROR` comments.
- `terraform/infra/`: the table and stream (`dynamodb.tf`), the bot and API Gateway (`main.tf`), the
  worker and queue (`deferred_worker.tf`), the start.gg token (`startgg.tf`), the scheduled refresh
  and its two rules (`startgg_refresh.tf`), images (`images.tf`).
- Images: `src/commands/image/` (the commands and the image rule) and
  `jobs/deferred_worker/event_images.py` (download, checks, storage). The worker imports
  `event_images`, and Pillow with it, only when an image job runs, so a missing or broken Pillow
  fails image jobs alone. The bucket
  `teatime-images-prod-<account id>` is private (all four Block Public Access settings, ACLs off, no
  website hosting, no versioning, `prevent_destroy`). The CloudFront distribution reads it through
  Origin Access Control, and the bucket policy lets only that distribution `s3:GetObject`
  ([Restrict access to an S3 origin](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-restricting-access-to-s3.html)).
  The distribution: the default `*.cloudfront.net` certificate, HTTP redirected to HTTPS, GET and
  HEAD only, AWS's managed CachingOptimized policy, a response headers policy (CORS for any origin,
  GET and HEAD, no credentials; `X-Content-Type-Options: nosniff`), `PriceClass_100`,
  `prevent_destroy`. Only the worker's role may write: `s3:PutObject` and `s3:DeleteObject` on
  `events/*`. The bot and the refresh have no S3 access; all three get `IMAGES_HOST`, the worker
  also `IMAGES_BUCKET`. Outputs: `images_bucket_name`, `images_base_url`. Pillow is in the worker's
  `requirements.txt`; the layer is built in AWS's Lambda Python image for arm64, where pip takes
  Pillow's `manylinux_2_28_aarch64` wheel.
- The deploy role, `tf-apigw-ddb-lambda-sqs` (managed in `aws-tf-iam-roles`), needs
  `EventBridgeFullAccess` for the refresh's two rules and targets and `S3FullAccess` and
  `CloudFrontFullAccess` for the images bucket and distribution, on top of its Lambda, API Gateway,
  SQS, DynamoDB, Secrets Manager and CloudWatch policies.
- Who may use the bot: the config item in the table, edited by hand (no release carries it); the
  bot's role reads it with the `dynamodb:GetItem` it already has. `config.env` holds only release
  settings. The start.gg token is the `STARTGG_API_KEY` repo
  secret, written to Secrets Manager (`teatime-startgg-api-token-prod`) on each release.
- Logs name users and servers by id only, never tokens or payloads.

## 5. Operations

- **Release:** push a version tag. The pipeline runs the tests, applies Terraform to prod, and
  registers every command.
- **Registration never deletes a command.** Each command is POSTed on its own, which Discord treats
  as an upsert by name
  ([Application Commands](https://docs.discord.com/developers/interactions/application-commands)). A
  removed command stays in Discord, answering that it is no longer part of Teatime, until deleted by
  hand: `DELETE /applications/{application id}/commands/{command id}` with the bot token.
- **Run the refresh by hand** (after a release that changes what the lookup writes), with an AWS
  login; it prints the summary counts:

  ```bash
  aws lambda invoke --cli-read-timeout 0 --region us-east-2 --function-name teatime-startgg-refresh-prod refresh-result.json && cat refresh-result.json
  ```

  `--cli-read-timeout 0` keeps the CLI waiting past its 60-second default
  ([AWS CLI options](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-options.html)).
  That runs the weekly pass. The hourly pass takes its input; AWS CLI v2 reads a payload as base64
  unless told otherwise, hence `--cli-binary-format`. Run it in Git Bash: Windows PowerShell strips
  the JSON's double quotes and Lambda gets invalid input.

  ```bash
  aws lambda invoke --cli-read-timeout 0 --region us-east-2 --function-name teatime-startgg-refresh-prod --cli-binary-format raw-in-base64-out --payload '{"pass":"hourly"}' refresh-result.json && cat refresh-result.json
  ```
- **Who may use the bot** is the config item, changed by hand with an AWS login; an edit applies
  to the next interaction. Neither attribute name is a reserved word; the commands name them
  through placeholders anyway. Discord ids are strings.
  The commands below are bash: run them in Git Bash. Windows PowerShell strips the double quotes
  from JSON passed to `aws`, so they fail there. The DynamoDB console's item editor works too
  (the item whose `PK` is `CONFIG`): keep every id a String, never a Number.

  Create it (once; fails if it exists):

  ```bash
  aws dynamodb put-item --region us-east-2 --table-name teatime-data-prod \
    --item '{"PK":{"S":"CONFIG"},"SK":{"S":"CONFIG"},"organizer_role_id":{"S":"<role id>"},"admin_discord_ids":{"L":[{"S":"<admin id>"}]}}' \
    --condition-expression 'attribute_not_exists(PK)'
  ```

  Change the organizer role:

  ```bash
  aws dynamodb update-item --region us-east-2 --table-name teatime-data-prod \
    --key '{"PK":{"S":"CONFIG"},"SK":{"S":"CONFIG"}}' \
    --update-expression 'SET #role = :role' --condition-expression 'attribute_exists(PK)' \
    --expression-attribute-names '{"#role":"organizer_role_id"}' \
    --expression-attribute-values '{":role":{"S":"<role id>"}}'
  ```

  Replace the admin list (every admin, in one list):

  ```bash
  aws dynamodb update-item --region us-east-2 --table-name teatime-data-prod \
    --key '{"PK":{"S":"CONFIG"},"SK":{"S":"CONFIG"}}' \
    --update-expression 'SET #admins = :admins' --condition-expression 'attribute_exists(PK)' \
    --expression-attribute-names '{"#admins":"admin_discord_ids"}' \
    --expression-attribute-values '{":admins":{"L":[{"S":"<admin id>"},{"S":"<another admin id>"}]}}'
  ```

  Read it back:

  ```bash
  aws dynamodb get-item --region us-east-2 --table-name teatime-data-prod --consistent-read \
    --key '{"PK":{"S":"CONFIG"},"SK":{"S":"CONFIG"}}'
  ```

- **Rolling back** to an older version: its bot reads newer attributes it doesn't know and ignores
  them, but its save rewrites the whole item from its own model, so an edit drops them (1.2.0 would
  drop `current_dates`, and its lookup writes `current_start_at` / `current_end_at` back). Run the
  refresh by hand after rolling forward again. Rolling back Terraform to a version without the
  weekly refresh removes it. Rolling back to 1.2.1 or earlier takes access from that tag's
  `config.env` again (organizer role `1577055175468654673`), not from the config item.
- **Never re-release a tag older than 1.3.0.** `prevent_destroy` guards only resources still in the
  configuration; it "doesn't prevent Terraform from destroying a resource if you remove its
  configuration" ([lifecycle](https://developer.hashicorp.com/terraform/language/meta-arguments/lifecycle)). An older tag has no `images.tf`, so its plan destroys
  the distribution, its origin access control and response headers policy, the bucket policy, public
  access block and ownership controls, the worker's S3 policy, and the bucket. With files in the bucket, deleting the bucket fails and leaves the apply half done, with
  every hand-set image broken; with the bucket empty, the bucket is deleted. The only safe way back
  is a new tag that reverts the code and keeps `images.tf`. Even then, code older than 1.3.0 doesn't
  know hand-set images: its lookup replaces or removes them with start.gg's, a changed link clears
  them, and a removed event's files stay; the files they lose stay in the bucket as orphans.
- **A half-failed first apply:** if Terraform marks a resource with `prevent_destroy` as tainted, the
  next plan is refused (replacing it means destroying it) until someone runs `terraform untaint` by
  hand, which the pipeline doesn't offer.
- **The images base URL** for a reader to allow, with an AWS login:

  ```bash
  aws lambda get-function-configuration --region us-east-2 --function-name teatime-prod --query Environment.Variables.IMAGES_HOST --output text
  ```

  The base URL is `https://` and that host (the Terraform output `images_base_url`).
- **An orphan file** (left when a cleanup failed): list a record's files and delete one that no
  record's `icon_url` / `banner_url` points at. The bucket is `teatime-images-prod-<account id>`
  (output `images_bucket_name`).

  ```bash
  aws s3 ls s3://<bucket>/events/<event_id>/
  aws s3 rm s3://<bucket>/events/<event_id>/<file>
  ```

- **Hand fixes** to the table are conditional `update-item`s, conditioned on the item's current
  `event_url` and `type`; any expression naming `current_dates` (or another reserved word's
  attribute) uses `--expression-attribute-names`.

## Choices that can be changed

- A date alone means 00:00 for Starts and 23:59 for Ends.
- The 21 time zone choices, and each region's default zone.
- An Online event stores its `timezone`, and its edit form shows the dates in it.
- Majors and Regionals take dates only from start.gg.
- A record's name, games, region, kind and type are fixed after creation.
- The organizer's name is refreshed when the owner saves, not when an admin does.
- A custom_id over 100 UTF-16 units is refused.
- A lookup never touches `updated_at`.
- When all of a game's events have started, its entry takes the most recent start.
- A `current_dates` entry ends at the tournament's end.
- An Online event's overall span starts at its games' earliest event, started or not.
- A tournament returning 50 game events is read from those 50.
- An online record follows only the events tagged for its own region, when any is; else all of the
  game's events.
- A record looks only for its own region's tags, never other regions'.
- The region tags, matched case-sensitively, as a whole word between any whitespace or inside
  parentheses or square brackets; punctuation never bounds a tag.
- `SA` and `LATAM` are not tags.
- A tournament with no dates removes `current_dates`; for a standalone event it is a failed lookup.
- A save-time job queued by 1.2.0 leaves `current_dates` alone.
- A standalone event's short link is rewritten to the tournament's own link.
- The refresh covers every linked series and every standalone event that hasn't ended.
- The refresh runs weekly, Sundays at 10:00 UTC.
- The hourly pass runs at minute 30 and looks up only online records whose current start has passed
  or that have none.
- `synced_at` is written on every successful check of the weekly run; the hourly pass writes only
  when something changed.
- A failed scheduled run isn't retried.
- A record without the invariant can be removed but not edited.
- The table has `prevent_destroy`.
- The config item is read on every interaction, never cached.
- The config item is the only source of access settings; there is no fallback.
- No bot command changes the config item.
- One bad entry in the admin list makes the whole config item invalid.
- Image size caps: 2 MB for an icon, 5 MB for a banner.
- Image formats: PNG, JPEG and WebP.
- An animated PNG or WebP is stored as its first frame.
- Re-save quality: JPEG 92 at 4:4:4, lossy WebP 90; PNG and lossless WebP stay lossless.
- The ICC colour profile is kept; all other embedded metadata is dropped.
- At most 4096 pixels on each side of an image.
- Setting or removing an image by hand sets `updated_at`.
- Stored images are cached for a year (`immutable`): every upload gets a new name.
- Uploads are read from `cdn.discordapp.com` and `media.discordapp.net` only.
- A square icon is a requirement, not a choice.
