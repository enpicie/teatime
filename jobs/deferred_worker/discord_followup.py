import logging

import requests

logger = logging.getLogger()

DISCORD_API_BASE = "https://discord.com/api/v10"
DISCORD_MESSAGE_LIMIT = 2000
_TRUNCATION_MARKER = "\n…(trimmed to fit Discord's limit)"


def _fit_to_discord_limit(content: str) -> str:
    """Trim content that Discord would reject outright, so the user still gets a reply."""
    if len(content) <= DISCORD_MESSAGE_LIMIT:
        return content
    return content[:DISCORD_MESSAGE_LIMIT - len(_TRUNCATION_MARKER)] + _TRUNCATION_MARKER


def edit_original(application_id: str, interaction_token: str, content: str, components: list = None) -> None:
    """Edit the interaction's original reply (the "Saving…" placeholder) into the result.

    Authenticated by the interaction token in the URL — no bot token needed.
    Discord accepts edits for 15 minutes after the original interaction. The
    reply stays private (it was sent ephemeral) and pings nobody.
    """
    url = f"{DISCORD_API_BASE}/webhooks/{application_id}/{interaction_token}/messages/@original"
    payload = {
        "content": _fit_to_discord_limit(content),
        "components": components or [],
        "allowed_mentions": {"parse": []},
    }
    resp = requests.patch(url, json=payload, timeout=10)
    if resp.ok:
        logger.info(f"[followup] edit sent OK status={resp.status_code}")
    else:
        # Body only — never log the URL, it embeds the interaction token.
        logger.error(f"[followup] edit failed status={resp.status_code} body={resp.text}")
