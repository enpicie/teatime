# MIRROR: src/utils/bot_messages.py — keep in sync (independent Lambda packaging prevents imports)
GENERAL_ERROR = "Something went wrong! Please try again in a moment."

EVENT_CHANGED = (
    "That event was removed, or its link changed, while I was getting the dates, "
    "so I changed nothing. Use /event-list to see where it stands."
)
NO_DATES = (
    "No dates: {reason}. It won't show on the events page until it has them; "
    "use Edit details to check the link and save again."
)
DATES_KEPT = (
    "I couldn't check start.gg for changes: {reason}. "
    "I kept the dates it had; save again to retry."
)

STARTGG_UNAVAILABLE = "I couldn't get an answer from start.gg"
STARTGG_NOT_FOUND = "start.gg has no tournament at that link"
STARTGG_NOT_A_TOURNAMENT = "that start.gg link doesn't lead to a tournament"
STARTGG_NO_DATES = "the tournament on start.gg has no dates yet"
STARTGG_NOT_SET_UP = "the start.gg token isn't set up yet (ask Noah)"
