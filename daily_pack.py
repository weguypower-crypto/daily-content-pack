#!/usr/bin/env python3
"""
Daily trending content pack for Abhijith.

Runs free on GitHub Actions (public repo, scheduled). No API keys, no paid
services, no server.

Each morning it:
  1. pulls live sources: Google Trends India, Google News for each niche,
     Hacker News front page;
  2. scores what it finds against his niches and picks an angle per niche;
  3. writes ready-to-post drafts: 3 hook options, the pick, per-platform copy,
     hashtags, a listing title, a reel shot script, a WhatsApp status line;
  4. renders one hook card PNG per niche in his red + yellow style;
  5. scans the collab sources for open offers and flags anything that changed;
  6. writes docs/index.html (today), an archive copy, latest.json, summary.txt.

Nothing is published anywhere. The pack is a draft for his GO.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent
DOCS = ROOT / "docs"
CARDS = DOCS / "cards"
STATE = DOCS / "state"
CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
IST = timezone(timedelta(hours=5, minutes=30))
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0 Safari/537.36"
)

RUN_LOG: list[str] = []


def log(msg: str) -> None:
    RUN_LOG.append(msg)
    print(msg, flush=True)


# --------------------------------------------------------------------------
# network
# --------------------------------------------------------------------------

def fetch(url: str, timeout: int = 25, tries: int = 2) -> tuple[str | None, str]:
    """Return (body, status). status is '200' or an error string."""
    last = "no attempt"
    for _ in range(tries):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": UA,
                    "Accept-Encoding": "identity",
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "en-IN,en;q=0.9",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", "replace"), str(resp.status)
        except urllib.error.HTTPError as exc:
            location = exc.headers.get("Location") if exc.headers else None
            if exc.code in (301, 302, 303, 307, 308) and location:
                url = urllib.parse.urljoin(url, location)
                last = f"HTTP {exc.code} -> {url}"
                continue
            last = f"HTTP {exc.code}"
        except Exception as exc:  # noqa: BLE001 - network errors vary
            last = f"{type(exc).__name__}: {str(exc)[:100]}"
        time.sleep(1.2)
    return None, last


def parse_rss(text: str, source: str) -> list[dict]:
    items: list[dict] = []
    try:
        root = ET.fromstring(text)
    except Exception:  # noqa: BLE001
        return items
    for node in root.iter("item"):
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        pub = (node.findtext("pubDate") or "").strip()
        traffic = ""
        for child in node:
            if child.tag.endswith("approx_traffic"):
                traffic = (child.text or "").strip()
        when = None
        if pub:
            try:
                when = parsedate_to_datetime(pub)
            except Exception:  # noqa: BLE001
                when = None
        if title:
            items.append(
                {
                    "title": html.unescape(title),
                    "link": link,
                    "date": when,
                    "traffic": traffic,
                    "source": source,
                }
            )
    return items


def google_news(query: str) -> list[dict]:
    url = (
        "https://news.google.com/rss/search?q="
        + urllib.parse.quote_plus(query)
        + "&hl=en-IN&gl=IN&ceid=IN:en"
    )
    body, status = fetch(url, tries=1)
    if not body:
        log(f"news FAIL {query!r} ({status})")
        return []
    items = parse_rss(body, "Google News")
    log(f"news ok {query!r} -> {len(items)}")
    return items


def google_trends_india() -> list[dict]:
    body, status = fetch("https://trends.google.com/trending/rss?geo=IN", tries=1)
    if not body:
        log(f"trends FAIL ({status})")
        return []
    items = parse_rss(body, "Google Trends India")
    log(f"trends ok -> {len(items)}")
    return items


def hacker_news(limit: int = 20) -> list[dict]:
    body, status = fetch("https://hacker-news.firebaseio.com/v0/topstories.json", tries=1)
    if not body:
        log(f"hackernews FAIL ({status})")
        return []
    try:
        ids = json.loads(body)[:limit]
    except Exception:  # noqa: BLE001
        return []
    items = []
    for sid in ids:
        item_body, _ = fetch(
            f"https://hacker-news.firebaseio.com/v0/item/{sid}.json", timeout=10, tries=1
        )
        if not item_body:
            continue
        try:
            item = json.loads(item_body)
        except Exception:  # noqa: BLE001
            continue
        if not item.get("title"):
            continue
        items.append(
            {
                "title": html.unescape(item["title"]),
                "link": item.get("url") or f"https://news.ycombinator.com/item?id={sid}",
                "date": datetime.fromtimestamp(item.get("time", 0), IST) if item.get("time") else None,
                "traffic": f"{item.get('score', 0)} points",
                "source": "Hacker News",
            }
        )
    log(f"hackernews ok -> {len(items)}")
    return items


# --------------------------------------------------------------------------
# trend selection
# --------------------------------------------------------------------------

def score(item: dict, keywords: list[str]) -> int:
    title = item["title"].lower()
    total = 0
    for kw in keywords:
        if kw in title:
            total += 2 if len(kw) > 5 else 1
    return total


def pick_trends(niche: str, items: list[dict], today: datetime, limit: int = 2) -> list[dict]:
    cfg = CFG[niche]
    max_age = timedelta(days=CFG["run"]["news_max_age_days"])
    scored = []
    seen = set()
    for item in items:
        key = re.sub(r"[^a-z0-9 ]", "", item["title"].lower())[:60]
        if key in seen:
            continue
        if item["date"] and (today - item["date"].astimezone(IST)) > max_age:
            continue
        s = score(item, cfg["keywords"])
        if s <= 0:
            continue
        seen.add(key)
        scored.append((s, item))
    scored.sort(key=lambda pair: (-pair[0], -(pair[1]["date"].timestamp() if pair[1]["date"] else 0)))
    return [dict(item, score=s) for s, item in scored[:limit]]


# --------------------------------------------------------------------------
# copy helpers
# --------------------------------------------------------------------------

def hashtags(niche: str, count: int, day_index: int) -> str:
    pool = CFG[niche]["hashtags"]
    if not count:
        return ""
    start = day_index % len(pool)
    picked = [pool[(start + i) % len(pool)] for i in range(min(count, len(pool)))]
    return " ".join(picked)


def pick_hook(options: list[str]) -> tuple[str, list[dict]]:
    """Score hooks the way his rule says: short, one clear idea, a number helps."""
    ranked = []
    for text in options:
        s = 0
        if 35 <= len(text) <= 110:
            s += 2
        if re.search(r"\d", text):
            s += 2
        if text.rstrip().endswith("?"):
            s += 1
        if "!" in text:
            s -= 1
        ranked.append({"text": text, "score": s})
    ranked.sort(key=lambda r: -r["score"])
    return ranked[0]["text"], ranked


def trim(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    if "\n" in cut:
        cut = cut[: cut.rfind("\n")]
    return cut.rstrip() + "…"


def wa_cta(extra: str = "") -> str:
    brand = CFG["brand"]
    line = f"WhatsApp {brand['whatsapp_display']} with your requirement"
    if extra:
        line = f"{line} ({extra})"
    return line + "."


LANG_TEMPLATES = {
    "Malayalam": (
        "ഇന്നത്തെ വില 📋\n{prices}\n\n"
        "🚚 ഇന്ത്യയിലെല്ലാം കൊറിയർ\n"
        "📱 WhatsApp {num} — ചെടിയുടെ പേരും പിൻകോഡും അയക്കുക."
    ),
    "Hindi": (
        "आज का रेट 📋\n{prices}\n\n"
        "🚚 पूरे भारत में कूरियर\n"
        "📱 WhatsApp {num} — पौधे का नाम और पिनकोड भेजें।"
    ),
}


def localized_price_block(lang: str, count: int = 3) -> dict | None:
    template = LANG_TEMPLATES.get(lang)
    if not template:
        return None
    cat = CFG["plants"]["catalogue"][:count]
    prices = "\n".join(f"{c['name']} {c['price']}" for c in cat)
    return {
        "label": f"{lang} version (plant listing rotation)",
        "text": template.format(prices=prices, num=CFG["brand"]["whatsapp_display"]),
    }


def reel_script(beat_one: str, beat_two: str, beat_three: str, cta: str) -> list[dict]:
    return [
        {"time": "0-3s", "shot": "Face to camera or product in hand, tight crop", "onscreen": beat_one, "voice": beat_one},
        {"time": "3-8s", "shot": "Cut to product close-up, slow push in", "onscreen": beat_two, "voice": beat_two},
        {"time": "8-15s", "shot": "Cut to wider shot, hand demonstrating", "onscreen": beat_three, "voice": beat_three},
        {"time": "15-20s", "shot": "End card: WhatsApp number on red, yellow outline", "onscreen": CFG["brand"]["whatsapp_display"], "voice": cta},
    ]


def platform_copy(niche: str, hook: str, lines: list[str], cta: str, day_index: int) -> dict:
    out = {}
    for name, rule in CFG["platforms"].items():
        tags = hashtags(niche, rule["hashtags"], day_index)
        if name == "x":
            body = hook + "\n" + f"WhatsApp {CFG['brand']['whatsapp_display']}"
            if tags:
                body += "\n" + tags
        elif name == "status":
            body = hook
        elif name == "telegram":
            body = "\n\n".join([hook] + lines[:2] + [cta])
            if tags:
                body += "\n\n" + tags
        else:
            body = "\n\n".join([hook] + lines + [cta])
            if tags:
                body += "\n\n" + tags
        out[name] = {"label": rule["label"], "text": trim(body, rule["limit"])}
    return out


# --------------------------------------------------------------------------
# niche drafts
# --------------------------------------------------------------------------

def plants_draft(day_index: int, trends: list[dict], lang: str) -> dict:
    cfg = CFG["plants"]
    cat = cfg["catalogue"]
    pick = cat[day_index % len(cat)]
    pick2 = cat[(day_index + 2) % len(cat)]
    tip = cfg["care_tips"][day_index % len(cfg["care_tips"])]
    angles = cfg["angles"]
    angle = angles[day_index % len(angles)]
    trend = trends[0] if trends else None
    price_list = " | ".join(f"{c['name']} {c['price']}" for c in cat[:3])

    if angle == "price_list":
        hooks = [
            f"{pick['name']} {pick['price']}, {pick2['name']} {pick2['price']}. Which one for your home?",
            "Today's plant price list, straight from the nursery shelf.",
            f"Plants under {cat[2]['price']} that still look expensive.",
        ]
        lines = [price_list, f"{pick['name']}: {pick['note']}.", CFG["brand"]["delivery_note"] + "."]
        cta = wa_cta("plant name + pincode")
    elif angle == "care_tip":
        hooks = [
            "Stop watering your plants every day. Do this instead.",
            "One habit that keeps indoor plants alive through Kerala humidity.",
            f"Why your {pick['name'].split(' (')[0]} leaves turn yellow.",
        ]
        lines = [tip, f"Want a plant that suits your room? {pick['name']} is {pick['price']}."]
        cta = wa_cta("send a photo of your plant")
    elif angle == "new_arrival":
        hooks = [
            f"New on the shelf: {pick['name']} at {pick['price']}.",
            f"{pick['name']} just came in. {pick['note']}.",
            f"One plant, one shelf spot: {pick['name']} {pick['price']}.",
        ]
        lines = [f"{pick['name']} - {pick['price']}. {pick['note']}.", CFG["brand"]["delivery_note"] + "."]
        cta = wa_cta("ask for photos and video")
    elif angle == "combo_offer":
        hooks = [
            f"{pick['name']} plus {pick2['name']} for one corner of the room.",
            "Two plants, one corner, one WhatsApp message.",
            f"{pick['name']} {pick['price']} and {pick2['name']} {pick2['price']} - ask for the combo price.",
        ]
        lines = [
            f"{pick['name']} {pick['price']} ({pick['note']}).",
            f"{pick2['name']} {pick2['price']} ({pick2['note']}).",
            "Ask for the combo price on WhatsApp. " + CFG["brand"]["delivery_note"] + ".",
        ]
        cta = wa_cta("combo")
    elif angle == "trend_jack" and trend:
        hooks = [
            f"In the news today: {trend['title'][:70]}. Here is the plant version.",
            f"Everyone is reading about {trend['title'][:50]}. Our shelf has the real thing.",
            f"{trend['title'][:60]} - and the plants that fit that story.",
        ]
        lines = [
            f"Trend source: {trend['title'][:100]} ({trend['source']}).",
            price_list,
            CFG["brand"]["delivery_note"] + ".",
        ]
        cta = wa_cta("plant name + pincode")
    else:  # myth_buster
        hooks = [
            "Myth: indoor plants need daily watering. They do not.",
            "Your plant is not dying of thirst. Check the light first.",
            "Three plant myths that cost people money in Kerala.",
        ]
        lines = [
            tip,
            f"Start with {pick['name']} at {pick['price']} - {pick['note']}.",
        ]
        cta = wa_cta("plant name + pincode")

    hook, ranked = pick_hook(hooks)
    title = f"{pick['name']} {pick['price']} | {CFG['brand']['place']} | {CFG['brand']['whatsapp_display']}"
    return {
        "niche": "plants",
        "label": cfg["label"],
        "icon": cfg["icon"],
        "angle": angle,
        "trend": trend,
        "hooks": ranked,
        "hook": hook,
        "lines": lines,
        "cta": cta,
        "title": title,
        "lang": lang,
        "platforms": platform_copy("plants", hook, lines, cta, day_index),
        "reel": reel_script(
            hook,
            f"{pick['name']} at {pick['price']}",
            f"{pick['note'].capitalize()}",
            f"WhatsApp {CFG['brand']['whatsapp_display']}",
        ),
        "card": {"kicker": f"{cfg['label'].upper()} · {lang.upper()} DAY", "headline": hook, "price": f"{pick['name']} {pick['price']}"},
        "extra": localized_price_block(lang),
    }


def apps_draft(day_index: int, trends: list[dict], lang: str) -> dict:
    cfg = CFG["apps"]
    product = cfg["products"][day_index % len(cfg["products"])]
    angle = cfg["angles"][day_index % len(cfg["angles"])]
    trend = trends[0] if trends else None

    if angle == "problem_solution":
        hooks = [
            "Your customer asks for the price on WhatsApp and you reply at midnight.",
            "Small business owners lose orders because nobody answers fast enough.",
            f"{product['name']}: the boring reply work, automated.",
        ]
        lines = [
            f"{product['name']} - {product['note']}.",
            "Catalogue, order form and WhatsApp orders in one place.",
            "Built for phones, runs on a normal Android phone.",
        ]
        cta = wa_cta("website or app for your business")
    elif angle == "feature_spot":
        hooks = [
            f"{product['name']}: {product['note']}.",
            f"What {product['name']} actually does, in one line.",
            "It runs on a 4 GB Android phone, not a laptop.",
        ]
        lines = [
            f"{product['name']} - {product['note']}.",
            "Open it on your phone and try it before you decide anything.",
        ]
        cta = wa_cta("link")
    elif angle == "behind_build":
        hooks = [
            "This app was built without a laptop, on a phone, in free tools.",
            "What it takes to ship a small app in Kerala with zero budget.",
            "One more feature shipped today. Here is what changed.",
        ]
        lines = [
            f"{product['name']} - {product['note']}.",
            "Free tools only: no paid API, no subscription.",
        ]
        cta = wa_cta("want the same for your business")
    else:  # who_its_for
        hooks = [
            "If you sell plants, tuition, food or clothes from your phone, this is for you.",
            "Three kinds of business that need a website today, not next month.",
            f"{product['name']} is for shops that take orders on WhatsApp.",
        ]
        lines = [
            f"{product['name']} - {product['note']}.",
            "You get the catalogue, the order form and the WhatsApp button.",
        ]
        cta = wa_cta("your business type")

    hook, ranked = pick_hook(hooks)
    title = f"{product['name']} | {CFG['brand']['place']}"
    return {
        "niche": "apps",
        "label": cfg["label"],
        "icon": cfg["icon"],
        "angle": angle,
        "trend": trend,
        "hooks": ranked,
        "hook": hook,
        "lines": lines,
        "cta": cta,
        "title": title,
        "lang": lang,
        "platforms": platform_copy("apps", hook, lines, cta, day_index),
        "reel": reel_script(
            hook,
            f"{product['name']} - {product['note']}",
            "Screen recording of the app on a phone",
            f"WhatsApp {CFG['brand']['whatsapp_display']}",
        ),
        "card": {"kicker": f"{cfg['label'].upper()}", "headline": hook, "price": product["price"]},
    }


def hiring_draft(day_index: int, trends: list[dict], lang: str) -> dict:
    cfg = CFG["hiring"]
    role = cfg["roles"][day_index % len(cfg["roles"])]
    angle = cfg["angles"][day_index % len(cfg["angles"])]
    trend = trends[0] if trends else None

    if angle == "role_spotlight":
        hooks = [
            f"Hiring: {role['name']}. {role['where']}.",
            f"We need a {role['name']}. Work from home.",
            f"{role['name']} - {role['pay']}.",
        ]
        lines = [
            f"Role: {role['name']}.",
            f"Pay: {role['pay']}.",
            f"Where: {role['where']}.",
            "Send your details on WhatsApp and we will call you.",
        ]
        cta = wa_cta("role name + your city")
    elif angle == "earnings_math":
        hooks = [
            "22% commission, explained with real numbers.",
            f"Sell one ₹500 plant at 22% and you keep ₹110.",
            "Commission only sounds risky until you see the maths.",
        ]
        lines = [
            "Example: a ₹500 plant sale pays ₹110 to the Sales Consultant.",
            "Five such sales a day is ₹550, from home, on your phone.",
            "No joining fee. No deposit. Commission only.",
        ]
        cta = wa_cta("HIRE")
    elif angle == "who_we_want":
        hooks = [
            "We want people who can talk to customers, not people who forward messages.",
            "Tamil Nadu and Haryana people welcome. English or Hindi needed.",
            "Work from home, 4-day week, real commission.",
        ]
        lines = [
            f"Open roles: {', '.join(r['name'] for r in cfg['roles'][:3])}.",
            "Laptop needed only for the social media role.",
            "Screening happens on WhatsApp first, then a short video call.",
        ]
        cta = wa_cta("HIRE")
    else:  # how_it_works
        hooks = [
            "How our hiring works: WhatsApp questions, then a video call, then a paid task.",
            "No resume black hole. Here is the actual hiring flow.",
            "Apply, get a WhatsApp reply the same week.",
        ]
        lines = [
            "Step 1: send your name, city and role on WhatsApp.",
            "Step 2: short WhatsApp screening questions.",
            "Step 3: video call, then a small paid task.",
        ]
        cta = wa_cta("HIRE")

    hook, ranked = pick_hook(hooks)
    title = f"Hiring {role['name']} | {CFG['brand']['place']} | {CFG['brand']['whatsapp_display']}"
    return {
        "niche": "hiring",
        "label": cfg["label"],
        "icon": cfg["icon"],
        "angle": angle,
        "trend": trend,
        "hooks": ranked,
        "hook": hook,
        "lines": lines,
        "cta": cta,
        "title": title,
        "lang": lang,
        "platforms": platform_copy("hiring", hook, lines, cta, day_index),
        "reel": reel_script(
            hook,
            f"{role['name']} - {role['pay']}",
            f"{role['where']}",
            f"WhatsApp {CFG['brand']['whatsapp_display']}",
        ),
        "card": {"kicker": "HIRING", "headline": hook, "price": role["name"]},
    }


def cyravo_draft(day_index: int, trends: list[dict], lang: str) -> dict:
    cfg = CFG["cyravo"]
    product = cfg["product"]
    angle = cfg["angles"][day_index % len(cfg["angles"])]
    trend = trends[0] if trends else None

    if angle == "what_it_does":
        hooks = [
            "An AI scanner that reads your app code and flags security holes.",
            "Before you ship, run one scan. That is the whole idea.",
            f"{product['name']}: {product['price']}.",
        ]
        lines = [
            f"{product['name']} - {product['note']}",
            "Planner and security scanner work today. Other modules are scaffolded, and the listing says so.",
        ]
        cta = wa_cta("CYRAVO demo")
    elif angle == "for_sale_pitch":
        hooks = [
            f"For sale: {product['name']}, {product['price']}.",
            "Buying a small SaaS beats building one from zero.",
            f"{product['price']} for the code, brand, design assets and one week handover.",
        ]
        lines = [
            f"{product['name']} - {product['note']}",
            "Sale includes source, brand, design assets and one week of handover.",
            "Listed on SideProjectors, DealMyApp and Buy-Startups.",
        ]
        cta = wa_cta("CYRAVO")
    else:  # build_story
        hooks = [
            "I built a security scanner with no laptop and free tools.",
            "What building CYRAVO taught me about shipping small.",
            "One year, one app, zero paid infrastructure.",
        ]
        lines = [
            f"{product['name']} - {product['note']}",
            "Honest status: the scanner works, the rest is scaffolded and listed as such.",
        ]
        cta = wa_cta("CYRAVO")

    hook, ranked = pick_hook(hooks)
    title = f"{product['name']} | AI app security scanner | {product['price']}"
    return {
        "niche": "cyravo",
        "label": cfg["label"],
        "icon": cfg["icon"],
        "angle": angle,
        "trend": trend,
        "hooks": ranked,
        "hook": hook,
        "lines": lines,
        "cta": cta,
        "title": title,
        "lang": lang,
        "platforms": platform_copy("cyravo", hook, lines, cta, day_index),
        "reel": reel_script(
            hook,
            "Screen recording of a scan running",
            "Report with the findings list",
            f"WhatsApp {CFG['brand']['whatsapp_display']}",
        ),
        "card": {"kicker": "CYRAVO", "headline": hook, "price": product["price"]},
    }


# --------------------------------------------------------------------------
# hook card image
# --------------------------------------------------------------------------

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
]


def make_card(path: Path, kicker: str, headline: str, price: str) -> bool:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception as exc:  # noqa: BLE001
        log(f"card skipped, Pillow missing ({exc})")
        return False

    font_path = next((p for p in FONT_CANDIDATES if Path(p).exists()), None)
    if font_path is None:
        log("card skipped, no font found")
        return False

    W, H = 1080, 1350
    RED = (200, 16, 46)
    YELLOW = (255, 212, 0)
    BLACK = (12, 12, 12)
    WHITE = (255, 255, 255)

    img = Image.new("RGB", (W, H), RED)
    draw = ImageDraw.Draw(img)

    def font(size: int):
        return ImageFont.truetype(font_path, size)

    def wrap(text: str, fnt, max_w: int) -> list[str]:
        words = text.split()
        lines, cur = [], ""
        for word in words:
            trial = (cur + " " + word).strip()
            if draw.textlength(trial, font=fnt) <= max_w:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                cur = word
        if cur:
            lines.append(cur)
        return lines

    def outlined(pos, text, fnt, fill=WHITE, outline=BLACK, width=6):
        x, y = pos
        for dx in range(-width, width + 1, 2):
            for dy in range(-width, width + 1, 2):
                draw.text((x + dx, y + dy), text, font=fnt, fill=outline)
        draw.text((x, y), text, font=fnt, fill=fill)

    # top yellow strip with the kicker
    draw.rectangle([0, 0, W, 150], fill=YELLOW)
    kicker_font = font(44)
    draw.text((60, 52), kicker[:40], font=kicker_font, fill=BLACK)

    # headline block
    head_font = font(92)
    lines = wrap(headline, head_font, W - 140)[:6]
    total_h = len(lines) * 112
    y = 240 + max(0, (700 - total_h) // 2)
    for line in lines:
        draw.rectangle([40, y + 8, W - 40, y + 104], fill=YELLOW)
        outlined((64, y), line, head_font, fill=WHITE, outline=BLACK, width=5)
        y += 112

    # price chip
    chip_font = font(56)
    chip_w = draw.textlength(price, font=chip_font)
    draw.rectangle([60, y + 40, 60 + chip_w + 60, y + 150], fill=BLACK)
    draw.text((90, y + 62), price, font=chip_font, fill=YELLOW)

    # bottom bar
    draw.rectangle([0, H - 210, W, H], fill=BLACK)
    num_font = font(58)
    draw.text((60, H - 175), CFG["brand"]["whatsapp_display"], font=num_font, fill=YELLOW)
    draw.text((60, H - 100), "WhatsApp to order", font=font(38), fill=WHITE)
    draw.text((W - 60, H - 100), "Like · Share · Comment · Follow", font=font(28), fill=YELLOW, anchor="ra")

    img.save(path)
    log(f"card ok {path.name}")
    return True


# --------------------------------------------------------------------------
# collab scan
# --------------------------------------------------------------------------

def strip_html(text: str) -> str:
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


OFFER_RE = re.compile(r"(no followers? criteria|minimum\s*[\d.,]+\s*k?\s*followers?)", re.I)
PAY_RE = re.compile(r"(?:paid\s*)?(?:upto\s*)?₹\s*[\d.,]+(?:\s*\+\s*₹?\s*[\d.,]+[^\n]{0,40})?", re.I)


def render_page(url: str):
    """Render a page in a real browser (Playwright) and return its visible text."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        return None, f"playwright missing ({type(exc).__name__})"
    last = "unknown"
    for _ in range(2):
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
                page = browser.new_page(user_agent=UA, viewport={"width": 412, "height": 915})
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                try:
                    page.wait_for_function(
                        "() => /no followers?\\s*criteria|minimum\\s*[\\d.,]+\\s*k?\\s*followers?/i"
                        ".test(document.body ? document.body.innerText : '')",
                        timeout=60000,
                    )
                except Exception:  # noqa: BLE001
                    last = "cards did not appear"
                for _ in range(6):
                    page.mouse.wheel(0, 1600)
                    page.wait_for_timeout(800)
                page.wait_for_timeout(2000)
                text = page.inner_text("body")
                browser.close()
            if text and re.search(r"no followers?\s*criteria|minimum\s*[\d.,]+\s*k?\s*followers?", text, re.I):
                return text, "rendered"
            last = last if last != "unknown" else "rendered but no cards"
        except Exception as exc:  # noqa: BLE001
            last = f"render failed ({type(exc).__name__}: {str(exc)[:80]})"
    return None, last


def parse_offers(text: str):
    """Pull the offer cards out of a rendered collab board."""
    lines = [" ".join(raw.split()) for raw in text.split("\n")]
    lines = [line for line in lines if line]
    title_re = re.compile(r"(collaboration|official form|pr package|creator program|casting|barter campaign)\b", re.I)
    offers = []
    for idx, line in enumerate(lines):
        if len(line) < 10 or len(line) > 140 or not title_re.search(line):
            continue
        if re.fullmatch(r"(paid|barter)\s+collaborations?", line, re.I):
            continue
        block = lines[idx + 1: idx + 8]
        brand = ""
        kind = ""
        pays = ""
        rule = "not stated"
        badge = ""
        for item in block:
            if title_re.search(item):
                break
            if not brand and not re.fullmatch(r"(paid|barter|ugc|new)", item, re.I) and not re.search(r"\u20b9|followers?", item, re.I):
                brand = item
                continue
            if re.fullmatch(r"(paid|barter|ugc)", item, re.I) and not kind:
                kind = item.title()
            elif re.search(r"followers?", item, re.I) and rule == "not stated":
                rule = item
            elif re.search(r"\u20b9|worth|upto|rs\.?\s*\d", item, re.I) and not pays:
                pays = item
            elif re.search(r"early access|pro members|^new$", item, re.I) and not badge:
                badge = item
        if not kind:
            kind = "Barter" if re.search(r"barter", line, re.I) else ("Paid" if re.search(r"paid", line, re.I) else "Unclear")
        pro_only = bool(re.search(r"early access|pro members", badge, re.I))
        if pro_only:
            rule = (rule + " \u00b7 Pro early access (paid tier)").strip(" \u00b7")
        offers.append({
            "brand": brand or line[:60],
            "title": line[:160],
            "kind": kind,
            "pays": pays,
            "follower_rule": rule,
            "no_minimum": bool(re.search(r"no followers?", rule, re.I)),
            "pro_only": pro_only,
            "line": line[:220],
        })
    seen, unique = set(), []
    for offer in offers:
        key = (offer["brand"].lower(), offer["follower_rule"].lower())
        if key in seen:
            continue
        seen.add(key)
        unique.append(offer)
    return unique


def scan_collabs(today: datetime, news_items: list[dict]) -> dict:
    cfg = CFG["collabs"]
    STATE.mkdir(parents=True, exist_ok=True)
    state_file = STATE / "collab.json"
    previous = {}
    if state_file.exists():
        try:
            previous = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            previous = {}

    rows = []
    current = {}
    all_offers = []
    for src in cfg["sources"]:
        body, status = None, "skipped"
        if src.get("kind") == "cards":
            text, how = render_page(src["url"])
            log(f"collab render {src['brand']} -> {how}")
            if text:
                body, status = text, "200"
        if body is None:
            body, status = fetch(src["url"], tries=1)
        if not body:
            rows.append(
                {
                    "brand": src["brand"],
                    "url": src["url"],
                    "status": f"unreachable ({status})",
                    "changed": False,
                    "found": [],
                    "blocked": [],
                    "note": src.get("note", ""),
                }
            )
            log(f"collab FAIL {src['brand']} ({status})")
            continue
        text = body if src.get("kind") == "cards" else strip_html(body)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        current[src["url"]] = digest
        changed = previous.get(src["url"]) not in (None, digest)
        lowered = text.lower()
        found = [w for w in cfg["keep_words"] if w in lowered]
        blocked = [w for w in cfg["exclude_words"] if w in lowered]
        if src.get("kind") == "cards":
            parsed_here = parse_offers(text)
            if not parsed_here:
                (STATE / "collab-render-debug.txt").write_text(text[:20000], encoding="utf-8")
            for offer in parsed_here:
                offer["source"] = src["brand"]
                offer["url"] = src["url"]
                all_offers.append(offer)
        rows.append(
            {
                "brand": src["brand"],
                "url": src["url"],
                "status": "read ok",
                "changed": changed,
                "found": found[:6],
                "blocked": blocked[:4],
                "note": src.get("note", ""),
            }
        )
        log(f"collab ok {src['brand']} ({len(text)} chars, changed={changed})")

    state_file.write_text(json.dumps(current, indent=2), encoding="utf-8")

    offers_file = STATE / "offers.json"
    previous_offers = set()
    if offers_file.exists():
        try:
            previous_offers = set(json.loads(offers_file.read_text(encoding="utf-8")))
        except Exception:
            previous_offers = set()
    seen_now = []
    for offer in all_offers:
        key = hashlib.sha1((offer["brand"] + "|" + offer["line"]).encode("utf-8")).hexdigest()[:12]
        offer["key"] = key
        offer["new"] = key not in previous_offers
        seen_now.append(key)
    offers_file.write_text(json.dumps(sorted(set(seen_now) | previous_offers), indent=2), encoding="utf-8")
    kept = [o for o in all_offers if o["no_minimum"] or o["follower_rule"] == "not stated"]
    log(f"collab offers: {len(all_offers)} parsed, {len(kept)} pass the follower filter")

    leads = []
    for item in news_items:
        leads.append(
            {
                "title": item["title"],
                "link": item["link"],
                "source": item["source"],
                "date": item["date"].strftime("%d %b %Y") if item["date"] else "",
            }
        )

    return {"rows": rows, "leads": leads[:12], "rules": cfg["rules"], "offers": kept[:20]}


# --------------------------------------------------------------------------
# html
# --------------------------------------------------------------------------

def esc(text: str) -> str:
    return html.escape(text, quote=False)


def build_html(today: datetime, drafts: list[dict], collabs: dict, sources: list[dict], day_index: int) -> str:
    brand = CFG["brand"]
    slot = CFG["posting_slots"][day_index % len(CFG["posting_slots"])]
    parts: list[str] = []
    parts.append(
        f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Daily content pack · {today.strftime('%d %b %Y')}</title>
<style>
:root {{ --red:#c8102e; --yellow:#ffd400; --ink:#121212; --paper:#fffdf6; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif; background:#f4f1ea; color:var(--ink); line-height:1.5; }}
header {{ background:var(--red); color:#fff; padding:22px 18px 26px; }}
header h1 {{ margin:0 0 6px; font-size:24px; }}
header p {{ margin:4px 0; font-size:14px; color:#ffe9ec; }}
.badge {{ display:inline-block; background:var(--yellow); color:var(--ink); font-weight:700; padding:3px 10px; border-radius:999px; font-size:12px; margin-top:10px; }}
main {{ padding:16px; max-width:760px; margin:0 auto; }}
section {{ background:var(--paper); border:2px solid #e6e0d2; border-radius:14px; padding:16px; margin:0 0 18px; }}
section h2 {{ margin:0 0 4px; font-size:19px; }}
.meta {{ font-size:12.5px; color:#6b6459; margin:0 0 10px; }}
.angle {{ display:inline-block; background:#eee7d3; border-radius:6px; padding:2px 8px; font-size:12px; margin-right:6px; }}
img.card {{ width:100%; height:auto; border-radius:12px; border:2px solid var(--ink); margin:10px 0; }}
h3 {{ font-size:15px; margin:16px 0 6px; }}
pre {{ background:#fff; border:1.5px solid #ddd6c6; border-radius:10px; padding:10px; white-space:pre-wrap; word-break:break-word; font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:13px; margin:0 0 6px; }}
button.copy {{ background:var(--yellow); border:2px solid var(--ink); border-radius:8px; padding:4px 12px; font-weight:700; font-size:12px; cursor:pointer; }}
ul.hooks {{ padding-left:18px; margin:6px 0; }}
ul.hooks li {{ margin:2px 0; font-size:14px; }}
.pick {{ font-weight:700; }}
table {{ width:100%; border-collapse:collapse; font-size:13px; }}
td, th {{ border-bottom:1px solid #e2dbc9; padding:6px 4px; text-align:left; vertical-align:top; }}
.tag {{ font-size:11px; background:#ffe9ec; color:#8a0b1f; padding:1px 6px; border-radius:4px; margin-right:4px; }}
.ok {{ color:#1b6b3a; font-weight:700; }}
.bad {{ color:#a11111; font-weight:700; }}
footer {{ font-size:12px; color:#6b6459; padding:0 16px 40px; max-width:760px; margin:0 auto; }}
a {{ color:#a11111; }}
</style></head><body>
<header>
  <h1>Daily content pack · {today.strftime('%A %d %B %Y')}</h1>
  <p>Drafts only. Nothing here is posted anywhere. Answer with a number and it gets posted or scheduled.</p>
  <p>Suggested slot today: <strong>{slot['slot']}</strong> ({slot['why']}) · language rotation today: <strong>{CFG['language_rotation'][day_index % 3]}</strong></p>
  <span class="badge">built {today.strftime('%d %b %Y %H:%M')} IST</span>
</header>
<main>
"""
    )

    for number, draft in enumerate(drafts, start=1):
        hooks_html = "".join(
            f"<li class=\"{'pick' if h['text'] == draft['hook'] else ''}\">{esc(h['text'])}{' ✅' if h['text'] == draft['hook'] else ''}</li>"
            for h in draft["hooks"]
        )
        trend_html = ""
        if draft.get("trend"):
            t = draft["trend"]
            when = t["date"].strftime("%d %b") if t["date"] else ""
            trend_html = (
                f"<p class='meta'>Trend source: <a href='{esc(t['link'])}'>{esc(t['title'][:110])}</a>"
                f" · {esc(t['source'])} {when}</p>"
            )
        platforms_html = ""
        for name, block in draft["platforms"].items():
            platforms_html += (
                f"<h3>{esc(block['label'])} <button class='copy' data-copy='{name}-{draft['niche']}'>copy</button></h3>"
                f"<pre id='{name}-{draft['niche']}'>{esc(block['text'])}</pre>"
            )
        reel_html = "".join(
            f"<tr><td>{esc(shot['time'])}</td><td>{esc(shot['shot'])}</td><td>{esc(shot['onscreen'])}</td></tr>"
            for shot in draft["reel"]
        )
        extra_html = ""
        if draft.get("extra"):
            extra = draft["extra"]
            extra_html = (
                f"<h3>{esc(extra['label'])} <button class='copy' data-copy='extra-{draft['niche']}'>copy</button></h3>"
                f"<pre id='extra-{draft['niche']}'>{esc(extra['text'])}</pre>"
            )
        parts.append(
            f"""<section>
<h2>{number}. {draft['icon']} {esc(draft['label'])} <span class="meta">— reply "{number}" to use this</span></h2>
<p class="meta"><span class="angle">angle: {esc(draft['angle'])}</span><span class="angle">language: {esc(draft['lang'])}</span></p>
{trend_html}
<img class="card" src="cards/{draft['niche']}.png" alt="{esc(draft['label'])} hook card">
<h3>Hook options (pick marked)</h3>
<ul class="hooks">{hooks_html}</ul>
<h3>Listing / post title</h3>
<pre id="title-{draft['niche']}">{esc(draft['title'])}</pre>
{platforms_html}
{extra_html}
<h3>Reel shot script</h3>
<table><tr><th>Time</th><th>Shot</th><th>On-screen text</th></tr>{reel_html}</table>
</section>"""
        )

    rows_html = ""
    for row in collabs["rows"]:
        flags = "".join(f"<span class='tag'>{esc(w)}</span>" for w in row["found"])
        blocks = "".join(f"<span class='tag'>{esc(w)}</span>" for w in row["blocked"])
        state = "<span class='bad'>CHANGED</span>" if row["changed"] else "same as last run"
        status = row["status"]
        rows_html += (
            f"<tr><td><strong>{esc(row['brand'])}</strong><br><a href='{esc(row['url'])}'>{esc(row['url'][:42])}</a>"
            f"<br><span class='meta'>{esc(row['note'])}</span></td>"
            f"<td>{esc(status)}<br>{state}<br>{flags}{blocks}</td></tr>"
        )
    leads_html = "".join(
        f"<tr><td><a href='{esc(l['link'])}'>{esc(l['title'][:110])}</a></td><td>{esc(l['source'])} {esc(l['date'])}</td></tr>"
        for l in collabs["leads"]
    )
    offers_html = ""
    for offer in collabs.get("offers", []):
        chip = "<span class='bad'>NEW</span>" if offer.get("new") else "<span class='meta'>seen before</span>"
        offers_html += (
            f"<tr><td><strong>{esc(offer['brand'])}</strong><br>{chip}"
            f"<br><span class='meta'>{esc(offer['source'])}</span></td>"
            f"<td>{esc(offer['kind'])}<br>{esc(offer['pays'] or '-')}"
            f"<br><span class='tag'>{esc(offer['follower_rule'])}</span></td></tr>"
        )
    if not offers_html:
        offers_html = "<tr><td colspan='2'>No offers parsed from the boards this run.</td></tr>"
    rules_html = "".join(f"<li>{esc(r)}</li>" for r in collabs["rules"])
    parts.append(
        f"""<section>
<h2>🤝 Brand collabs, no follower criteria</h2>
<p class="meta">Fetched every run. "CHANGED" means the page content moved since yesterday, so it is worth a look.</p>
<h3>Offers on the board today</h3>
<table><tr><th>Brand</th><th>Deal</th></tr>{offers_html}</table>
<h3>Sources checked</h3>
<table><tr><th>Source</th><th>State</th></tr>{rows_html}</table>
<h3>Filter applied</h3>
<ul class="hooks">{rules_html}</ul>
<h3>Collab news, last 12 days</h3>
<table><tr><th>Headline</th><th>Source</th></tr>{leads_html}</table>
<p class="meta">The live offer forms sit behind a login or on Google Forms, so this section flags candidates. Opening the form to confirm eligibility is still a human step.</p>
</section>"""
    )

    src_rows = "".join(
        f"<tr><td>{esc(s['name'])}</td><td class=\"{'ok' if s['ok'] else 'bad'}\">{esc(s['detail'])}</td></tr>"
        for s in sources
    )
    parts.append(
        f"""<section>
<h2>⚙️ Run log</h2>
<table><tr><th>Source</th><th>Result</th></tr>{src_rows}</table>
<p class="meta">Config lives in <code>config.json</code> in the repo. Prices, roles, hashtags and collab sources are edited there.</p>
</section>
</main>
<footer>
<p>Built by the daily pack workflow on GitHub Actions (free, no API keys). Drafts only, nothing posted.</p>
<p><a href="index.html">Today</a></p>
</footer>
<script>
document.querySelectorAll('button.copy').forEach(function(b){{
  b.addEventListener('click', function(){{
    var el = document.getElementById(b.dataset.copy);
    if (!el) return;
    navigator.clipboard.writeText(el.innerText).then(function(){{
      var old = b.innerText; b.innerText = 'copied'; setTimeout(function(){{ b.innerText = old; }}, 1200);
    }});
  }});
}});
</script>
</body></html>"""
    )
    return "".join(parts)


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main() -> int:
    now = datetime.now(IST)
    day_index = now.toordinal()
    DOCS.mkdir(parents=True, exist_ok=True)
    CARDS.mkdir(parents=True, exist_ok=True)
    lang = CFG["language_rotation"][day_index % len(CFG["language_rotation"])]

    trends = google_trends_india()
    hn = hacker_news(15)
    news: list[dict] = []
    for niche in ("plants", "apps", "hiring", "cyravo"):
        for query in CFG[niche]["news_queries"]:
            news.extend(google_news(query))
    collab_news = []
    for query in CFG["collabs"]["news_queries"]:
        collab_news.extend(google_news(query))

    sources = [
        {"name": "Google Trends India", "ok": bool(trends), "detail": f"{len(trends)} items"},
        {"name": "Google News (niches)", "ok": bool(news), "detail": f"{len(news)} items"},
        {"name": "Hacker News", "ok": bool(hn), "detail": f"{len(hn)} items"},
        {"name": "Google News (collabs)", "ok": bool(collab_news), "detail": f"{len(collab_news)} items"},
    ]

    all_items = trends + news + hn
    drafts = []
    for niche, builder in (
        ("plants", plants_draft),
        ("apps", apps_draft),
        ("hiring", hiring_draft),
        ("cyravo", cyravo_draft),
    ):
        picked = pick_trends(niche, all_items, now)
        log(f"{niche}: {len(picked)} trend matches")
        draft = builder(day_index, picked, lang)
        card = draft["card"]
        make_card(CARDS / f"{niche}.png", card["kicker"], card["headline"], card["price"])
        drafts.append(draft)

    collabs = scan_collabs(now, collab_news)

    page = build_html(now, drafts, collabs, sources, day_index)
    (DOCS / "index.html").write_text(page, encoding="utf-8")
    (DOCS / f"pack-{now.strftime('%Y-%m-%d')}.html").write_text(page, encoding="utf-8")

    summary_lines = [f"Daily content pack {now.strftime('%d %b %Y')} ({lang} day)"]
    for draft in drafts:
        summary_lines.append(f"- {draft['label']}: {draft['hook']}")
    summary_lines.append(
        f"- Collabs: {sum(1 for r in collabs['rows'] if r['changed'])} source(s) changed, "
        f"{len(collabs['leads'])} news leads"
    )
    (DOCS / "summary.txt").write_text("\n".join(summary_lines) + "\n", encoding="utf-8")

    payload = {
        "date": now.strftime("%Y-%m-%d"),
        "generated_at": now.isoformat(),
        "language": lang,
        "drafts": [
            {
                "niche": d["niche"],
                "label": d["label"],
                "angle": d["angle"],
                "hook": d["hook"],
                "hooks": d["hooks"],
                "title": d["title"],
                "trend": (
                    {"title": d["trend"]["title"], "link": d["trend"]["link"], "source": d["trend"]["source"]}
                    if d.get("trend")
                    else None
                ),
                "platforms": d["platforms"],
                "extra": d.get("extra"),
                "reel": d["reel"],
            }
            for d in drafts
        ],
        "collabs": collabs,
        "sources": sources,
        "log": RUN_LOG,
    }
    (DOCS / "latest.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    # keep the archive tidy
    keep = CFG["run"]["archive_keep_days"]
    cutoff = now - timedelta(days=keep)
    for path in DOCS.glob("pack-*.html"):
        try:
            stamp = datetime.strptime(path.stem.replace("pack-", ""), "%Y-%m-%d").replace(tzinfo=IST)
        except ValueError:
            continue
        if stamp < cutoff:
            path.unlink()

    log(f"wrote {DOCS / 'index.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
