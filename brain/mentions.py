import re
from typing import Any
from brain.config import BrainConfig


def is_bot_mentioned(message: str, bot_name: str, aliases: tuple[str, ...]) -> bool:
    """Return True if message contains @bot, @<bot_name>, or @<alias> (case-insensitive)."""
    msg = message.strip()
    if "@" not in msg:
        return False
    tokens = {t.strip().lower() for t in ("bot", bot_name, *aliases) if t and t.strip()}
    for tok in tokens:
        # Match @tok not preceded by ASCII word char and not followed by ASCII word char (so @bot works before Chinese/space/punct).
        pattern = r"(?<![A-Za-z0-9_])@" + re.escape(tok) + r"(?![A-Za-z0-9_])"
        if re.search(pattern, msg, flags=re.IGNORECASE):
            return True
    return False


def strip_bot_mentions(message: str, bot_name: str, aliases: tuple[str, ...]) -> str:
    """Remove @bot / @<alias> tags to inspect bare commands like emergency stop words."""
    out = message
    tokens = sorted({t.strip() for t in ("bot", bot_name, *aliases) if t and t.strip()}, key=len, reverse=True)
    for tok in tokens:
        pattern = r"(?<![A-Za-z0-9_])@" + re.escape(tok) + r"(?![A-Za-z0-9_])"
        out = re.sub(pattern, "", out, flags=re.IGNORECASE)
    return out.strip(" ,，:：!！?？")


def should_wake_on_chat(data: dict[str, Any], config: BrainConfig) -> bool:
    """Only player messages may wake the companion."""
    if data.get("kind") != "player" or data.get("is_self"):
        return False
    sender = str(data.get("sender") or "")
    message = str(data.get("message") or "").strip()
    if not sender or not message or sender.casefold() == config.bot_name.casefold():
        return False

    owner_set = {p.lower() for p in config.owner_players}
    is_owner = sender.lower() in owner_set
    if not is_owner and not config.respond_to_non_owners:
        return False

    if config.require_mention or not is_owner:
        return is_bot_mentioned(message, config.bot_name, config.bot_aliases)
    return True
