#!/usr/bin/env python3
"""Lootbox drops: ONE lootbox a day, rotating through everyone before repeating.

Run this every 30 minutes. Each day has one random drop time inside the drop
window. When that time passes, the next person in the rotation gets a lootbox.
Nobody gets a second one until everyone has had one; then a new shuffled round
starts. The fortune is hidden behind a spoiler tag inside a colored embed.

Env vars:
  DISCORD_WEBHOOK_URL  webhook to post to
  TEST_MODE=1          post one sample now (random person, no ping, state not saved)
  TEST_TIER            with TEST_MODE: force a rarity (cursed, common, rare, ...)
  HIDE_GLOW=1          keep the embed color neutral so rarity stays a surprise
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
TEST_TIER = os.environ.get("TEST_TIER", "").strip().lower()
HIDE_GLOW = os.environ.get("HIDE_GLOW") == "1"
DRY = os.environ.get("DRY_RUN") == "1"
TZ = ZoneInfo(os.environ.get("LOOTBOX_TZ", "America/New_York"))
DROP_START = int(os.environ.get("DROP_START_HOUR", "9"))
DROP_END = int(os.environ.get("DROP_END_HOUR", "22"))

TIERS = {
    "cursed": ("Cursed", "💀", 0x7A1F1F),
    "common": ("Common", "📦", 0x95A5A6),
    "rare": ("Rare", "💎", 0x3498DB),
    "epic": ("Epic", "🔮", 0x9B59B6),
    "legendary": ("Legendary", "👑", 0xF1C40F),
    "glitched": ("Glitched", "🌀", 0x2ECC71),
    "mythic": ("Mythic", "🌈", 0xFF2D95),
}
NEUTRAL = 0x2B2D31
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


def drop_minute(today):
    """Minute of the day (in LOOTBOX_TZ) when today's lootbox drops."""
    span = max(1, (DROP_END - DROP_START) * 60)
    return DROP_START * 60 + random.Random(f"{today}|drop").randrange(span)


def pick_next(q, keys):
    """Take the next person in the rotation. Starts a new shuffled round when
    everyone has had one. Mutates the queue state q."""
    live = set(keys)
    q["remaining"] = [k for k in q["remaining"] if k in live]
    q["done"] = [k for k in q["done"] if k in live]
    if q["round"] > 0:  # newcomers join the end of the round in progress
        for k in keys:
            if k not in q["remaining"] and k not in q["done"]:
                q["remaining"].append(k)
    if not q["remaining"]:  # everyone has had one: new round
        q["round"] += 1
        q["done"] = []
        order = sorted(keys)
        random.Random(f"round|{q['round']}").shuffle(order)
        if len(order) > 1 and order[0] == q["last"]:
            order[0], order[1] = order[1], order[0]
        q["remaining"] = order
    key = q["remaining"].pop(0)
    q["done"].append(key)
    q["last"] = key
    return key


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
    label, emoji, color = TIERS[tier]
    prefix = "[TEST] " if TEST else ""
    hidden = f"||{emoji} **{label} Lootbox**\n\n*{text}*\n\n{footer}||"
    payload = {
        "username": "Lootbox",
        "content": f"🎁 {who}, your lootbox has dropped!",
        "allowed_mentions": allowed,
        "embeds": [{
            "title": f"🎁 {prefix}A lootbox dropped!",
            "description": f"It's glowing... tap the black box to open it.\n\n{hidden}",
            "color": NEUTRAL if HIDE_GLOW else color,
        }],
    }
    if DRY:
        e = payload["embeds"][0]
        print(f"{payload['content']}\n{e['title']}  (color {e['color']:#08x})\n{e['description']}\n")
        return
    call("POST", WEBHOOK, payload)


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

    by_key = {m["name"].lower(): m for m in members}
    keys = list(by_key)
    if not keys:
        sys.exit("members.json is empty")

    default_q = {"round": 0, "remaining": [], "done": [], "last": "", "last_date": ""}
    q = {**default_q, **state.get("#queue", {})}

    if TEST:
        key = random.choice(keys)
    else:
        if q["last_date"] == today:
            print("Today's lootbox already dropped.")
            return
        if now_min < drop_minute(today):
            print("Not time for today's lootbox yet.")
            return
        key = pick_next(q, keys)

    m = by_key[key]
    s = dict(state.get(key) or {"luck": 0, "streak": 0, "last_date": ""})
    rng = random.Random() if TEST else random.Random(f"{key}|{today}")
    tier = TEST_TIER if (TEST and TEST_TIER in TIERS) else roll_tier(rng, s["luck"], s["streak"])
    text = rng.choice(fortunes[tier])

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

    if not (TEST or DRY):
        q["last_date"] = today
        state[key] = s
        state["#queue"] = q
        state_path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", "utf-8")


if __name__ == "__main__":
    main()
