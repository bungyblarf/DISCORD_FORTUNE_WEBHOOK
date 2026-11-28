#!/usr/bin/env python3
"""Lootbox drops: per-person fortunes posted at random times via a Discord webhook.

Run this every 30 minutes. Each person gets their own random drop time each day
inside the drop window. A run posts the lootbox for anyone whose time has passed
and who hasn't received today's yet. The result is hidden behind a spoiler tag.

Env vars:
  DISCORD_WEBHOOK_URL  webhook to post to
  TEST_MODE=1          post everyone now, no pings, random rolls, state not saved
  DRY_RUN=1            print instead of calling Discord (state not saved)
  LOOTBOX_TZ           timezone for the "day" (default America/New_York)
  DROP_START_HOUR      first hour a lootbox can drop (default 9)
  DROP_END_HOUR        hour drops stop (default 22)
"""
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).parent
WEBHOOK = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
TEST = os.environ.get("TEST_MODE") == "1"
DRY = os.environ.get("DRY_RUN") == "1"
TZ = ZoneInfo(os.environ.get("LOOTBOX_TZ", "America/New_York"))
DROP_START = int(os.environ.get("DROP_START_HOUR", "9"))
DROP_END = int(os.environ.get("DROP_END_HOUR", "22"))

TIERS = {
    "cursed": ("Cursed", "💀"),
    "common": ("Common", "📦"),
    "rare": ("Rare", "💎"),
    "epic": ("Epic", "🔮"),
    "legendary": ("Legendary", "👑"),
    "glitched": ("Glitched", "🌀"),
    "mythic": ("Mythic", "🌈"),
}
BASE = {"cursed": 7, "common": 48, "rare": 27, "epic": 12, "legendary": 6}
MYTHIC_CHANCE = 0.01
GLITCH_CHANCE = 0.08


def roll_tier(rng, luck, streak):
    if rng.random() < MYTHIC_CHANCE:
        return "mythic"
    if rng.random() < GLITCH_CHANCE:
        return "glitched"
    b = min(luck, 30) + min(streak, 14)
    w = dict(BASE)
    w["cursed"] = max(2, w["cursed"] - 0.1 * b)
    w["common"] = max(10, w["common"] - 0.6 * b)
    w["rare"] += 0.25 * b
    w["epic"] += 0.3 * b
    w["legendary"] += 0.15 * b
    return rng.choices(list(w), weights=list(w.values()))[0]


def apply_result(s, tier):
    """Luck is a pity meter. Streak counts lootboxes in a row without a curse."""
    if tier == "cursed":
        s["streak"] = 0
        s["luck"] += 3
    elif tier == "common":
        s["streak"] += 1
        s["luck"] += 2
    elif tier == "rare":
        s["streak"] += 1
        s["luck"] += 1
    elif tier == "epic":
        s["streak"] += 1
        s["luck"] = max(0, s["luck"] - 8)
    elif tier in ("legendary", "mythic"):
        s["streak"] += 1
        s["luck"] = 0
    # glitched: nothing changes


def drop_minute(key, today):
    """Minute of the day (in LOOTBOX_TZ) when this person's lootbox drops."""
    span = max(1, (DROP_END - DROP_START) * 60)
    r = random.Random(f"{key}|{today}|drop")
    return DROP_START * 60 + r.randrange(span)


def esc(text):
    for ch in "\\*_~`|>":
        text = text.replace(ch, "\\" + ch)
    return text


def call(method, url, payload):
    data = json.dumps(payload).encode()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Lootbox (github-actions, 1.0)",
    }
    for _ in range(5):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                body = r.read()
                return json.loads(body) if body else {}
        except urllib.error.HTTPError as e:
            raw = e.read()
            if e.code == 429:
                try:
                    wait = float(json.loads(raw).get("retry_after", 2))
                except Exception:
                    wait = 2.0
                time.sleep(wait + 0.5)
                continue
            raise RuntimeError(f"Discord returned {e.code}: {raw[:200]!r}") from e
    raise RuntimeError("Rate limited too many times")


def post_lootbox(who, allowed, tier, text, footer):
    label, emoji = TIERS[tier]
    prefix = "[TEST] " if TEST else ""
    hidden = f"||{emoji} **{label} Lootbox**\n*{text}*\n{footer}||"
    content = f"🎁 {prefix}{who}, a lootbox just dropped for you! Tap the black box to open it:\n{hidden}"
    if DRY:
        print(content + "\n")
        return
    call("POST", WEBHOOK, {
        "username": "Lootbox",
        "content": content,
        "allowed_mentions": allowed,
    })


def main():
    if not (WEBHOOK or DRY):
        sys.exit("DISCORD_WEBHOOK_URL is not set")
    members = json.loads((HERE / "members.json").read_text("utf-8"))
    fortunes = json.loads((HERE / "fortunes.json").read_text("utf-8"))
    state_path = HERE / "state.json"
    state = json.loads(state_path.read_text("utf-8")) if state_path.exists() else {}

    now = datetime.now(TZ)
    today = now.date().isoformat()
    now_min = now.hour * 60 + now.minute

    meta = state.get("#meta", {})
    if meta.get("date") != today:
        meta = {"date": today, "used": []}
    used = set(meta["used"])
    posted = 0

    for m in members:
        key = m["name"].lower()
        s = dict(state.get(key) or {"luck": 0, "streak": 0, "last_date": ""})
        if not TEST:
            if s["last_date"] == today:
                continue
            if now_min < drop_minute(key, today):
                continue

        rng = random.Random() if TEST else random.Random(f"{key}|{today}")
        tier = roll_tier(rng, s["luck"], s["streak"])
        pool = fortunes[tier]
        text = rng.choice(pool)
        for _ in range(10):
            if text not in used:
                break
            text = rng.choice(pool)
        used.add(text)

        old_streak = s["streak"]
        apply_result(s, tier)
        s["last_date"] = today
        footer = f"🍀 Luck {s['luck']}  •  🔥 Streak {s['streak']}"
        if tier == "cursed" and old_streak > 0:
            footer += f"  (streak of {old_streak} snapped)"

        uid = str(m.get("id", "")).strip()
        if uid and not TEST:
            who, allowed = f"<@{uid}>", {"users": [uid]}
        else:
            who, allowed = f"**{esc(m['name'])}**", {"parse": []}

        post_lootbox(who, allowed, tier, text, footer)
        posted += 1

        if not (TEST or DRY):
            state[key] = s
            meta["used"] = sorted(used)
            state["#meta"] = meta
            state_path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", "utf-8")
        time.sleep(1)

    if not posted:
        print("Nothing due right now.")


if __name__ == "__main__":
    main()
