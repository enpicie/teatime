# Central place to configure all the bot's static messages — where its
# "personality" shows. Keep user-facing copy here, not inline in commands.
# MIRROR: jobs/deferred_worker/worker_messages.py — keep in sync (GENERAL_ERROR)
# Wording is Noah's to approve on sight (docs/events-design.md, section 3.7).

#############################
# Error Messages           #
#############################
GENERAL_ERROR = "Something went wrong! Please try again in a moment."
NOT_SET_UP = "Teatime isn't set up yet. Ask Noah to finish setting it up."
REQUIRE_ORGANIZER_ROLE = (
    "Sorry! Teatime is for event organizers in the organizer server. "
    "Ask Noah for the organizer role."
)
UNKNOWN_OPTION = "I don't know that option, so I changed nothing."
STALE_INTERACTION = "That button or form has expired, so I changed nothing. Run the command again."
PICK_FROM_LIST = "Pick a {option} from the list, so I changed nothing."
PICK_ORGANIZER = "Pick the organizer from the list of server members."

#############################
# Event Messages           #
#############################
EVENT_NOT_FOUND = (
    "I couldn't find that event among the ones you can change, so I changed nothing. "
    "Pick one from the list as you type."
)
NO_EVENTS = "You have no events yet. Add one with `/event-add`."
SAVING = "Saving… checking start.gg."
LOOKUP_FAILED = "I couldn't start the start.gg lookup. Use Edit details and save again to retry."
REMOVE_CANCELLED = "Kept it. Nothing was removed."
NAME_BLANK = "The event name can't be blank, so I changed nothing."
NAME_TOO_LONG_FOR_FORM = (
    "That name is too long for Discord's form once its special characters are counted, "
    "so I changed nothing. Shorten it."
)
ORGANIZER_REQUIRED = (
    "Online series need an organizer, so I changed nothing. "
    "Run the command again with the `organizer` option set to whoever runs the series."
)
ORGANIZER_NOT_LISTED = "I left out the organizer: majors and regionals don't list one."
NEEDS_OPTION = "This event has no {field} I know, so I changed nothing. Run `/event-edit` with the `{option}` option."
TIMEZONE_UNUSED = "I didn't use the time zone: online series have no dates."

# Typed dates (docs/events-design.md, section 2.5).
NO_DATES = "No dates: give a start.gg tournament link or a start time. It won't be listed until it has dates."
BAD_START = "I couldn't read the start time `{value}`, so it has no dates; use YYYY-MM-DD HH:MM."
BAD_END = "I couldn't read the end time `{value}`, so it ends when it starts; use YYYY-MM-DD HH:MM."
END_WITHOUT_START = "I ignored the end time: there's no start time."
END_BEFORE_START = "I left out the end time: it's before the start, so it ends when it starts."
START_PASSED = "That start time has passed, so pages that hide past events won't show it."

#############################
# Help                     #
#############################
# Wording for Noah to approve on sight before release (docs/events-design.md, section 3.2).
HELP = (
    "**Teatime** keeps Melty Blood events (Actress Again Current Code and Type Lumina) for event pages.\n"
    "\n"
    "`/event-add name type game region [organizer] [timezone]` — Add an event. A form opens for the details. "
    "Online series need an organizer.\n"
    "`/event-edit event [name] [type] [game] [region] [organizer] [timezone]` — Change one of your events. "
    "Its form opens, filled in.\n"
    "`/event-remove event` — Remove one of your events.\n"
    "`/event-list` — List your events.\n"
    "\n"
    "Only you can see Teatime's replies."
)
