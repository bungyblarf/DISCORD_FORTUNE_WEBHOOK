#!/usr/bin/env python3
"""Daily Crate: per-person lootbox fortunes posted through a Discord webhook.

Env vars:
  DISCORD_WEBHOOK_URL  webhook to post to
  TEST_MODE=1          no pings, random rolls, state not saved
  DRY_RUN=1            print instead of calling Discord (state not saved)
  CRATE_TZ             timezone for the "day" (default America/New_York)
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
TZ = ZoneInfo(os.environ.get("CRATE_TZ", "America/New_York"))

TIERS = {
    "cursed": ("Cursed", "💀", 0x7A1F1F),
    "common": ("Common", "📦", 0x95A5A6),
    "rare": ("Rare", "💎", 0x3498DB),
    "epic": ("Epic", "🔮", 0x9B59B6),
    "legendary": ("Legendary", "👑", 0xF1C40F),
    "glitched": ("Glitched", "🌀", 0x2ECC71),
    "mythic": ("Mythic", "🌈", 0xFF2D95),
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
    """Luck is a pity meter. Streak counts crates in a row without a curse."""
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


def esc(text):
    for ch in "\\*_~`|>":
        text = text.replace(ch, "\\" + ch)
    return text


def call(method, url, payload):
    data = json.dumps(payload).encode()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "DailyCrate (github-actions, 1.0)",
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


def embed(desc, color, title=None, footer=None):
    e = {"description": desc, "color": color}
    if title:
        e["title"] = title
    if footer:
        e["footer"] = {"text": footer}
    return e


def open_crate(who, allowed, tier, text, footer):
    label, emoji, color = TIERS[tier]
    title = f"{emoji} {label} Crate"
    if TEST:
        title = "[TEST] " + title
    if DRY:
        print(f"{who}\n  {title}\n  {text}\n  {footer}\n")
        return
    base = WEBHOOK.split("?")[0]
    sep = "&" if "?" in WEBHOOK else "?"
    msg = call("POST", f"{WEBHOOK}{sep}wait=true", {
        "username": "Daily Crate",
        "content": f"{who}, your daily crate has arrived!",
        "allowed_mentions": allowed,
        "embeds": [embed("📦 *Opening your crate...*", 0x2B2D31)],
    })
    edit = f"{base}/messages/{msg['id']}"
    time.sleep(1.5)
    call("PATCH", edit, {"embeds": [embed("✨ *The crate is glowing...*", color)]})
    time.sleep(1.5)
    call("PATCH", edit, {"embeds": [embed(f"*{text}*", color, title, footer)]})


def main():
    if not (WEBHOOK or DRY):
        sys.exit("DISCORD_WEBHOOK_URL is not set")
    members = json.loads((HERE / "members.json").read_text("utf-8"))
    fortunes = json.loads((HERE / "fortunes.json").read_text("utf-8"))
    state_path = HERE / "state.json"
    state = json.loads(state_path.read_text("utf-8")) if state_path.exists() else {}
    today = datetime.now(TZ).date().isoformat()
    used = set()

    for m in members:
        key = m["name"].lower()
        s = state.setdefault(key, {"luck": 0, "streak": 0, "last_date": ""})
        if not TEST and s["last_date"] == today:
            print(f"skip {key}: already opened today")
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

        open_crate(who, allowed, tier, text, footer)

        if not (TEST or DRY):
            state_path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", "utf-8")
        time.sleep(1)


if __name__ == "__main__":
    main()
