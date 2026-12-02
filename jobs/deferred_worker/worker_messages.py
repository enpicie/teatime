# MIRROR: src/utils/bot_messages.py — keep in sync (independent Lambda packaging prevents imports)
GENERAL_ERROR = "Something went wrong! Please try again in a moment."

EVENT_CHANGED = (
    "That event was removed, or its link or type changed, while I was checking start.gg, "
    "so I changed nothing. Open it with /event-edit or /series-edit to see where it stands."
)
NO_DATES = (
    "No dates: {reason}. It won't be listed until it has them; "
    "use Edit details to check the link and save again."
)
NO_IMAGES = "I couldn't get its images from start.gg: {reason}. Save again to retry."
DATES_FROM_STARTGG = "Dates come from start.gg for this link."
CURRENT_EDITION = "Current edition on start.gg: {dates}"
DATES_KEPT = (
    "I couldn't check start.gg for changes: {reason}. "
    "I kept the dates it had; save again to retry."
)

STARTGG_UNAVAILABLE = "I couldn't get an answer from start.gg"
STARTGG_NOT_FOUND = "start.gg has no tournament at that link"
STARTGG_NOT_A_TOURNAMENT = "that start.gg link doesn't lead to a tournament"
STARTGG_NO_DATES = "the tournament on start.gg has no dates yet"
STARTGG_NOT_SET_UP = "the start.gg token isn't set up yet (ask Noah)"
