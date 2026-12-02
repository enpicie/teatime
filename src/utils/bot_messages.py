# Central place to configure all the bot's static messages — where its
# "personality" shows. Keep user-facing copy here, not inline in commands.
# MIRROR: jobs/deferred_worker/worker_messages.py — keep in sync (GENERAL_ERROR)
# Wording is Noah's to approve on sight (docs/events-design.md, "Replies for every bad path").

#############################
# Error Messages           #
#############################
# Who to ask, by Discord handle. Inline code, so it reads as a handle and pings nobody.
# MIRROR: jobs/deferred_worker/worker_messages.py CONTACT — keep in sync.
CONTACT = "`@enpicie`"

GENERAL_ERROR = "Something went wrong! Please try again in a moment."
NOT_SET_UP = f"Teatime isn't set up yet. Ask {CONTACT} to finish setting it up."
REQUIRE_ORGANIZER_ROLE = (
    "Sorry! Teatime is for event organizers in the organizer server. "
    f"Ask {CONTACT} for the organizer role."
)
UNKNOWN_OPTION = "I don't know that option, so I changed nothing."
UNKNOWN_COMMAND = "That command is no longer part of Teatime, so I did nothing. See `/help` for the commands it has."
STALE_INTERACTION = "That button or form has expired, so I changed nothing. Run the command again."
PICK_FROM_LIST = "Pick a {option} from the list, so I changed nothing."

#############################
# Event Messages           #
#############################
EVENT_NOT_FOUND = (
    "I couldn't find that event among the ones you can change, so I changed nothing. "
    "Pick one from the list as you type."
)
SAVING = "Saving… checking start.gg."
LOOKUP_FAILED = "I couldn't start the start.gg lookup. Use Edit details and save again to retry."
REMOVE_CANCELLED = "Kept it. Nothing was removed."
NAME_BLANK = "The event name can't be blank, so I changed nothing."
NAME_TOO_LONG_FOR_FORM = (
    "That name is too long for Discord's form once its special characters are counted, "
    "so I changed nothing. Shorten it."
)
NOT_MIGRATED = (
    "That event was saved before series, games and organizers, so I can't edit it, and I changed nothing. "
    "Ask an admin to update it, or remove it with `/event-remove`."
)
USE_SERIES_EDIT = "That's an online series, so I changed nothing. Edit it with `/series-edit`."
USE_EVENT_EDIT = "That's an event, not a series, so I changed nothing. Edit it with `/event-edit`."
FORM_OUT_OF_DATE = "That event changed while the form was open, so I saved nothing. Run the command again."

# Images (docs/events-design.md, "Images"). MIRROR: jobs/deferred_worker/worker_messages.py
# IMAGE_TOO_LARGE, ATTACHMENT_NOT_DISCORD, IMAGES_NOT_SET_UP — keep in sync.
IMAGE_SAVING = "Saving… checking the image."
IMAGE_DISPATCH_FAILED = "I couldn't start saving the image, so I changed nothing. Try again."
IMAGES_NOT_SET_UP = "Images aren't set up yet. Ask an admin."
ATTACHMENT_MISSING = "I couldn't find the file, so I changed nothing. Attach an image to the `image` option."
ATTACHMENT_NOT_DISCORD = "That file didn't come from Discord, so I can't use it."
IMAGE_TOO_LARGE = "That file is larger than {limit}."
IMAGE_NONE = "{name} has no {slot}, so there's nothing to remove."
IMAGE_FROM_STARTGG = (
    "{name}'s {slot} comes from start.gg, so there's nothing of yours to remove. "
    "To use a different one, use `/set-{slot}`."
)
REMOVE_IMAGE_QUESTION = "Remove the {slot} of {name}?"
REMOVING_IMAGE = "Removing…"
REMOVE_IMAGE_DISPATCH_FAILED = "I couldn't start the removal, so nothing was removed. Try again."

# Dates (docs/events-design.md, "Dates and time zones").
NO_STARTGG_DATES = (
    "No dates: the event link isn't a start.gg tournament, so I can't get its dates. "
    "It won't be listed until it has one; use Edit details to change the link."
)
NO_DATES = "No dates: give a start.gg tournament link or a start time. It won't be listed until it has dates."
BAD_START = "I couldn't read the start time `{value}`, so it has no dates; use YYYY-MM-DD HH:MM."
BAD_END = "I couldn't read the end time `{value}`, so it ends when it starts; use YYYY-MM-DD HH:MM."
END_WITHOUT_START = "I ignored the end time: there's no start time."
END_BEFORE_START = "I left out the end time: it's before the start, so it ends when it starts."
START_PASSED = "That start time has passed, so pages that hide past events won't show it."

#############################
# Help                     #
#############################
# Wording for Noah to approve on sight before release (docs/events-design.md, "Commands").
HELP = (
    "**Teatime** keeps Melty Blood events (Actress Again Current Code and Type Lumina) for event pages.\n"
    "\n"
    "`/series-add name game region` — Add an online series. A form opens for the details.\n"
    "`/series-edit series` — Change one of your series. Its form opens, filled in.\n"
    "`/event-add name type game region` — Add an online event, major or regional. "
    "A form opens for the details.\n"
    "`/event-edit event` — Change one of your events. Its form opens, filled in.\n"
    "`/event-remove event` — Remove one of your series or events.\n"
    "\n"
    "A name, game, region or type can't be changed: remove it and add it again.\n"
    "Only you can see Teatime's replies."
)
