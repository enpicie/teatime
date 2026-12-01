# Central place to configure all the bot's static messages — where its
# "personality" shows. Keep user-facing copy here, not inline in commands.
# MIRROR: jobs/deferred_worker/worker_messages.py — keep in sync (GENERAL_ERROR)
# Wording is Noah's to approve on sight (events design, section 8).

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

#############################
# Event Messages           #
#############################
EVENT_NOT_FOUND = (
    "I couldn't find that event among the ones you can change, so I changed nothing. "
    "Pick one from the list as you type."
)
NO_EVENTS = "You have no events yet. Add one with `/event-add`."
SAVING = "Saving… getting the dates from start.gg."
DATES_LOOKUP_FAILED = "I couldn't start the start.gg date lookup. Use Edit details and save again to retry."
REMOVE_CANCELLED = "Kept it. Nothing was removed."
ORGANIZER_REQUIRED = (
    "Online events need an organizer, so I changed nothing. "
    "Run the command again with the `organizer` option set to whoever runs the event."
)
ORGANIZER_NOT_LISTED = "I left out the organizer: majors and regionals don't list one."

#############################
# Help                     #
#############################
# Noah approved this text on 2026-12-01; change it only with his OK.
HELP = (
    "**Teatime** puts your events on the meltysite events page.\n"
    "\n"
    "`/event-add type region [organizer]` — Add an event. A form opens for the name and details. "
    "Online events require an organizer.\n"
    "`/event-edit event [type] [region] [organizer]` — Change one of your events. Its form opens, filled in.\n"
    "`/event-remove event` — Remove one of your events.\n"
    "`/event-list` — List your events.\n"
    "\n"
    "Only you can see Teatime's replies."
)
