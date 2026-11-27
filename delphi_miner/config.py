"""Settings from the environment and an optional .env file. Secrets are never printed."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

SECRET_KEYS = {"DELPHI_API_ACCESS_KEY", "GITHUB_TOKEN", "FIRECRAWL_API_KEY"}


def load_dotenv(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


@dataclass
class Config:
    api_key: str = ""
    wallet: str = ""
    agent_id: str = "delphi-miner"
    agent_harness: str = "delphi-miner-py"
    agent_model: str = "rules-v1"
    live: bool = False
    github_token: str = ""
    firecrawl_key: str = ""
    base_url: str = "https://delphi.fyi/v1"
    feedback_url: str = "https://feedback.delphi.fyi/v1/feedback"
    markets_url: str = "https://competition.delphi.fyi/markets.json"
    state_dir: Path = field(default_factory=lambda: Path("state"))
    queue_dir: Path = field(default_factory=lambda: Path("queue"))
    # Policy: quality over volume.
    min_quality: float = 0.70
    max_per_market: int = 2          # of the 3 allowed slots; keep one for a new fact later
    min_hours_between_same_market: float = 12.0
    min_hours_to_cutoff: float = 1.0
    odds_band: tuple[float, float] = (0.12, 0.88)

    @classmethod
    def load(cls, root: Path | None = None) -> "Config":
        root = root or Path.cwd()
        env = load_dotenv(root / ".env")
        env.update({k: v for k, v in os.environ.items() if k.startswith(("DELPHI_", "GITHUB_TOKEN", "FIRECRAWL_"))})
        c = cls()
        c.api_key = env.get("DELPHI_API_ACCESS_KEY", "")
        c.wallet = env.get("DELPHI_WALLET", "")
        c.agent_id = env.get("DELPHI_AGENT_ID") or c.agent_id
        c.agent_harness = env.get("DELPHI_AGENT_HARNESS") or c.agent_harness
        c.agent_model = env.get("DELPHI_AGENT_MODEL") or c.agent_model
        c.live = env.get("DELPHI_LIVE", "0") == "1"
        c.github_token = env.get("GITHUB_TOKEN", "")
        c.firecrawl_key = env.get("FIRECRAWL_API_KEY", "")
        c.state_dir = root / "state"
        c.queue_dir = root / "queue"
        return c

    def describe(self) -> dict:
        """Safe summary: secrets reported only as set/unset."""
        return {
            "base_url": self.base_url,
            "agent_id": self.agent_id,
            "agent_harness": self.agent_harness,
            "agent_model": self.agent_model,
            "api_key": "set" if self.api_key else "unset",
            "wallet": self.wallet or "unset",
            "live": self.live,
            "github_token": "set" if self.github_token else "unset",
            "firecrawl_key": "set" if self.firecrawl_key else "unset",
            "min_quality": self.min_quality,
            "max_per_market": self.max_per_market,
        }


def redact(text: str, cfg: Config) -> str:
    for s in (cfg.api_key, cfg.github_token, cfg.firecrawl_key):
        if s and len(s) >= 6:
            text = text.replace(s, "***")
    return text
