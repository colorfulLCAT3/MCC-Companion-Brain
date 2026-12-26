"""Configuration loader for MCC Companion brain (reads env vars and optional local .env)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE file (ignores blank lines and # comments)."""
    result: dict[str, str] = {}
    if not path.is_file():
        return result
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            result[key] = val
    return result


@dataclass(frozen=True)
class BrainConfig:
    provider: str = "openai_compatible"  # openai_compatible | gemini | mock
    api_key: str = ""
    base_url: str = "https://api.deepseek.com/v1"
    model: str = "deepseek-chat"
    proxy: str = ""
    timeout_sec: float = 30.0
    temperature: float = 0.4
    max_tokens: int = 800
    max_tool_rounds: int = 6

    bot_name: str = "Companion"
    bot_aliases: tuple[str, ...] = field(default_factory=lambda: ("bot", "队友", "助手", "小搭档", "companion"))
    owner_players: tuple[str, ...] = field(default_factory=lambda: ())
    require_mention: bool = True
    respond_to_non_owners: bool = False

    memory_dir: Path = Path("data/local/brain")
    poll_interval_sec: float = 2.0

    @classmethod
    def load(
        cls,
        env_file: Path | None = None,
        overrides: dict[str, str] | None = None,
    ) -> "BrainConfig":
        file_vals = parse_env_file(env_file) if env_file is not None else {}

        def get(key: str, default: str = "") -> str:
            if overrides and key in overrides and overrides[key] != "":
                return overrides[key]
            val = os.environ.get(key)
            if val is not None and val != "":
                return val
            return file_vals.get(key, default)

        provider = get("LLM_PROVIDER", "openai_compatible").strip().lower()
        if provider in ("openai", "deepseek", "openai-compatible"):
            provider = "openai_compatible"

        default_base_url = (
            "https://generativelanguage.googleapis.com/v1beta"
            if provider == "gemini"
            else "https://api.deepseek.com/v1"
        )
        default_model = "gemini-2.5-flash" if provider == "gemini" else "deepseek-chat"

        api_key = get("LLM_API_KEY")
        if not api_key:
            if provider == "gemini":
                api_key = get("GEMINI_API_KEY") or get("GOOGLE_API_KEY")
            else:
                api_key = get("DEEPSEEK_API_KEY") or get("OPENAI_API_KEY")

        proxy = get("LLM_PROXY") or get("HTTPS_PROXY") or get("https_proxy") or get("HTTP_PROXY") or ""

        owners_raw = get("OWNER_PLAYERS", get("OWNER_PLAYER", ""))
        owners = tuple(x.strip() for x in owners_raw.split(",") if x.strip())

        aliases_raw = get("BOT_ALIASES", "bot,队友,助手,小搭档,companion")
        aliases = tuple(x.strip() for x in aliases_raw.split(",") if x.strip())

        return cls(
            provider=provider,
            api_key=api_key,
            base_url=get("LLM_BASE_URL", default_base_url).rstrip("/"),
            model=get("LLM_MODEL", default_model).strip(),
            proxy=proxy.strip(),
            timeout_sec=float(get("LLM_TIMEOUT_SEC", "30")),
            temperature=float(get("LLM_TEMPERATURE", "0.4")),
            max_tokens=int(get("LLM_MAX_TOKENS", "800")),
            max_tool_rounds=max(1, min(12, int(get("LLM_MAX_TOOL_ROUNDS", "6")))),
            bot_name=get("BOT_NAME", "Companion").strip(),
            bot_aliases=aliases,
            owner_players=owners,
            require_mention=get("REQUIRE_MENTION", "true").lower() not in ("0", "false", "no"),
            respond_to_non_owners=get("RESPOND_TO_NON_OWNERS", "false").lower() in ("1", "true", "yes"),
            memory_dir=Path(get("MEMORY_DIR", "data/local/brain")),
            poll_interval_sec=max(0.5, float(get("POLL_INTERVAL_SEC", "2.0"))),
        )
