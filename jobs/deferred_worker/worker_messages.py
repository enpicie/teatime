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
# Who to ask, by Discord handle. Inline code, so it reads as a handle and pings nobody.
# MIRROR: src/utils/bot_messages.py CONTACT — keep in sync.
CONTACT = "`@enpicie`"
STARTGG_NOT_SET_UP = f"the start.gg token isn't set up yet (ask {CONTACT})"

# Hand-set images (event_images.py). MIRROR: src/utils/bot_messages.py IMAGE_TOO_LARGE,
# ATTACHMENT_NOT_DISCORD, IMAGES_NOT_SET_UP — keep in sync.
IMAGE_SAVED = "Saved the {slot} of {name}: {url}"
IMAGE_TOO_LARGE = "That file is larger than {limit}."
ATTACHMENT_NOT_DISCORD = "That file didn't come from Discord, so I can't use it."
IMAGES_NOT_SET_UP = "Images aren't set up yet. Ask an admin."
IMAGE_FORMAT = "I can only use PNG, JPEG or WebP images."
IMAGES_UNAVAILABLE = "Images can't be saved or removed right now, so I changed nothing. Try again later."
IMAGE_DAMAGED = "I couldn't read that image; the file looks damaged or cut short."
IMAGE_RESAVE_FAILED = "I couldn't prepare that image for saving, so I changed nothing. Try exporting it again."
IMAGE_TOO_MANY_PIXELS = "That image is too large: at most {side} pixels on each side."
IMAGE_NOT_SQUARE = "Icons must be square; yours is {width}×{height}."
DOWNLOAD_FAILED = "I couldn't download that file from Discord. Try again."
IMAGE_STORE_FAILED = "I couldn't store that image. Try again in a moment."
IMAGE_EVENT_GONE = "That event was removed while the image was saving, so I kept nothing."
IMAGE_REMOVED = "Removed the {slot} of {name}."
IMAGE_REMOVED_STARTGG_BACK = "Removed the {slot} of {name}. start.gg's {slot} is back."
IMAGE_REMOVED_STARTGG_NONE = "Removed the {slot} of {name}. Its tournament on start.gg has no {slot}."
IMAGE_REMOVED_STARTGG_FAILED = (
    "Removed the {slot} of {name}. I couldn't get start.gg's {slot}: {reason}. "
    "The weekly refresh will try again."
)
IMAGE_REMOVE_CHANGED = "That {slot} or its event changed before I could remove it, so nothing was removed."
