import base64, csv, html, io, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

# ================= SETTINGS (you can change these) =================
MOVE_1H = 5.0              # coin alert: % move in 1 hour
SUSPECT_MOVE = 30.0        # bigger than this: ask you before posting
MIN_CAP, MIN_VOL = 500_000, 100_000
ALWAYS = {"the-open-network", "notcoin", "catizen", "dogs-2", "hamster-kombat"}
ADD_DAYS, DROP_DAYS = 3, 7 # new coin joins after 3 good days, leaves after 7 bad
GRAM_STEP = 0.25           # round price levels for Gram
LEVELS = [(400, "🌕 5x+"), (200, "🔥 3x"), (100, "🚀 2x")]   # DEX, 24h
DEX_LIQ, DEX_VOL, DEX_TRADES, DEX_AGE_DAYS = 5_000, 25_000, 200, 1
TINY_POOL = 25_000
SPIKE_TIMES, SPIKE_MIN = 5, 20_000      # 1h volume vs average hour
LIQ_DROP, LIQ_MIN = 0.5, 20_000         # half the pool removed
LIQ_ADD = 0.75                          # pool money up by 75%
JETTON_WHALE_USD = 50_000               # big transfer of a tracked coin
WHALE_USD = 500_000
TVL_MOVE, DEXVOL_MOVE = 10, 50          # DeFi, % in 1 day
GIFT_MOVE, GIFT_MIN_LOTS = 15, 20
MAX_PER_RUN, MAX_PER_DAY = 10, 40
NEW_LIQ, NEW_PER_DAY = 10_000, 3        # new pool radar
NFT_MOVE, NFT_MAX = 15, 20              # NFT floor % in 1 day, collections checked
# TON projects come first. False = every post, True = only TON related
NEWS_CHANNELS = {"toncoin": False, "tonblockchain": False,
                 "dedust": False, "stonfidex": False, "getgems": False, "tonfish_tg": False,
                 "getgems_io": False, "fragment": False,
                 "durov": True, "telegram": True, "binance_announcements": True}
PROJECTS = {"toncoin": "Gram / TON", "tonblockchain": "TON Blockchain", "dedust": "DeDust",
            "stonfidex": "STON.fi", "getgems": "Getgems", "tonfish_tg": "TON FISH",
            "getgems_io": "Getgems", "fragment": "Fragment"}
NEWS_WORDS = r"\b(TON|Toncoin|Gram|GRAM|Stars|gifts?|stickers?|NFTs?|wallet|crypto|blockchain)\b"
LISTING_WORDS = r"\b(TON|Toncoin|GRAM|Gram|DOGS|CATI|HMSTR|Notcoin)\b"
STATE = "state.json"
MOVERS_MIN = 5             # daily top movers: smallest 24h % to include (0 posts = none moved)
RELEASE_REPOS = ["ton-blockchain/ton", "ton-org/blueprint"]
MEDIA_FEEDS = {"Cointelegraph": "https://cointelegraph.com/rss",
               "CoinDesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
               "Decrypt": "https://decrypt.co/feed",
               "The Block": "https://www.theblock.co/rss.xml"}
MEDIA_WORDS = r"\b(Toncoin|TON|Gram|Telegram|The Open Network)\b"
SALE_USD = 1_000            # username sale alert from this price
# Telegram usernames collection, from Tonkeeper's TON Assets list
USERNAMES = "0:80d78a35f955a14b679faa887ff4cd5bfc0f43b4a4eea2a7e6927f3701b273c2"
WORLD_PER_DAY = 3          # big world events, at most this many drafts a day
WORLD_FEEDS = {"BBC World": "https://feeds.bbci.co.uk/news/world/rss.xml",
               "BBC Business": "https://feeds.bbci.co.uk/news/business/rss.xml",
               "US Federal Reserve": "https://www.federalreserve.gov/feeds/press_monetary.xml"}
# only events that often move markets
WORLD_WORDS = (r"\b(war|invasion|invades?|ceasefire|sanctions|tariffs|interest rates?|rate (cut|hike)s?|"
               r"FOMC|inflation|recession|market crash|stocks (plunge|crash|surge)|bank collapse|"
               r"crypto|bitcoin|stablecoins?)\b")
ASSETS_URL = "https://raw.githubusercontent.com/tonkeeper/ton-assets/main/jettons.json"
# ===================================================================

CG = "https://api.coingecko.com/api/v3"
GT = "https://api.geckoterminal.com/api/v2/networks/ton"
TC = "https://toncenter.com/api/v3"
VIA = {"cg": ("CoinGecko", "https://www.coingecko.com"),
       "gt": ("GeckoTerminal", "https://www.geckoterminal.com"),
       "tc": ("TON Center", "https://toncenter.com"),
       "dl": ("DefiLlama", "https://defillama.com"),
       "fg": ("Alternative.me", "https://alternative.me/crypto/fear-and-greed-index/"),
       "gf": ("Baltic Assets (CC BY 4.0)", "https://balticassets.eu")}
now = time.time()
posted = 0
state = {}
OWNER = os.environ.get("OWNER_ID", "").strip()

def fetch(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 ton-radar", **(headers or {})})
    for attempt in (1, 2, 3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except Exception as e:
            if attempt == 3:
                raise
            time.sleep(60 if getattr(e, "code", None) == 429 else 10 * attempt)

def get(url, headers=None):
    return json.loads(fetch(url, headers))

def cg(path, **params):
    return get(f"{CG}{path}?{urllib.parse.urlencode(params)}",
               {"x-cg-demo-api-key": os.environ["CG_KEY"]})

# ---------------- Telegram ----------------
def tg(method, fields, photo=None):
    url = f"https://api.telegram.org/bot{os.environ['BOT_TOKEN']}/{method}"
    headers = {}
    if photo:
        edge = "tonradarboundary"
        body = b"".join(f'--{edge}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                        for k, v in fields.items())
        body += (f'--{edge}\r\nContent-Disposition: form-data; name="photo"; filename="card.png"\r\n'
                 'Content-Type: image/png\r\n\r\n').encode() + photo + f"\r\n--{edge}--\r\n".encode()
        headers["Content-Type"] = f"multipart/form-data; boundary={edge}"
    else:
        body = urllib.parse.urlencode(fields).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=30) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        # never print the URL: it contains the token
        raise RuntimeError(f"Telegram refused: {e.read().decode()}") from None

def esc(value):
    return html.escape(str(value), quote=False)

def via(key, link=None):
    name, url = VIA[key]
    url = link or url
    return f'<i>via <a href="{url}">{name}</a></i>'

def message(title, *lines, source=None, link=None):
    """One clean layout for every post: headline, boxed facts, notes, footer."""
    facts, extra, notes, foot, check, also = [], [], [], [], "", ""
    for line in (l for l in lines if l):
        if line.startswith("#"):
            foot.append(line)
        elif line.startswith("🔎"):
            also = f"<blockquote>{line}</blockquote>"
        elif line.startswith("🛡"):
            check = f"<blockquote expandable>{line}</blockquote>"
        elif line.startswith(("Contract:", "Tx hash:")):
            extra.append(line)
        elif line.startswith("ℹ️"):
            notes.append(f"<i>{line}</i>")
        elif line.startswith("⚠️"):
            notes.append(f"<b>{line}</b>")
        else:
            facts.append(line)
    parts = [f"<b>{title}</b>",
             "<blockquote>" + "\n".join(facts) + "</blockquote>" if facts else "",
             also, "\n".join(notes), check, "\n".join(extra)]
    text = "\n".join(p for p in parts if p)
    end = " · ".join(([via(source, link)] if source else []) + foot)
    return text + ("\n\n" + end if end else "")

def tags(*words):
    """Tappable hashtags, so members can see every alert about one coin."""
    clean = [re.sub(r"\W", "", str(w)) for w in words]
    return " ".join("#" + w for w in clean if w and not w.isdigit())

def keyboard(buttons):
    """Two buttons in each row."""
    keys = [{"text": label, "url": url} for label, url in buttons]
    return {"inline_keyboard": [keys[i:i + 2] for i in range(0, len(keys), 2)]}

def add_share(result, buttons, text):
    """Adds a button that shares this post's words, with a link to the post."""
    channel = os.environ["CHANNEL"]
    mid = (result or {}).get("result", {}).get("message_id")
    if not mid or not channel.startswith("@"):
        return
    plain = html.unescape(re.sub(r"<[^>]+>", "", text))
    words = [l for l in plain.split("\n") if l and not l.startswith(("Contract:", "Tx hash:", "\U0001f552", "via "))]
    short_text = "\n".join(words)
    if len(short_text) > 300:
        short_text = short_text[:299].rsplit("\n", 1)[0] + "\u2026"
    link = "https://t.me/share/url?" + urllib.parse.urlencode(
        {"url": f"https://t.me/{channel[1:]}/{mid}", "text": short_text}, quote_via=urllib.parse.quote)
    news = re.search(r"Official channel|Media report|World news|announcement|Official GitHub", plain)
    label = "\U0001f4e4 Share this news" if news else "\U0001f680 Share this alert"
    rows_ = keyboard(buttons or [])
    rows_["inline_keyboard"].append([{"text": label, "url": link}])     # its own full-width row
    try:
        tg("editMessageReplyMarkup", {"chat_id": channel, "message_id": mid,
                                      "reply_markup": json.dumps(rows_)})
    except RuntimeError as e:
        print("Share button not added:", e)

def too_long(text):
    """Telegram allows only 1024 characters under a picture."""
    plain = html.unescape(re.sub(r"<[^>]+>", "", text))
    return len(plain.encode("utf-16-le")) // 2 > 1024

def send(text, chat=None, photo=None, buttons=None, **extra):
    fields = {"chat_id": chat or os.environ["CHANNEL"], "parse_mode": "HTML", **extra}
    if buttons:
        fields["reply_markup"] = json.dumps(keyboard(buttons))
    if photo and not too_long(text):
        result = tg("sendPhoto", {**fields, "caption": text}, photo)
    else:
        result = tg("sendMessage", {**fields, "text": text, "disable_web_page_preview": "true"})
    if chat is None:
        add_share(result, buttons, text)
    return result

def mood(change):
    size = abs(change)
    if change > 0:
        return "🤯🚀" if size >= 20 else "🚀" if size >= 10 else "🟢"
    return "😱📉" if size >= 20 else "📉" if size >= 10 else "🔴"

def news_mood(text):
    for emoji, words in (("⚠️", r"scam|hack|exploit|outage|phishing|warning|halt"),
                         ("🪂", r"airdrop"),
                         ("🎉", r"launch|partner|list(s|ed|ing)?\b|introduc|now live")):
        if re.search(words, text, re.I):
            return emoji
    return "📢"

# ---------------- Pictures (white and grey theme) ----------------
PAGE, PANEL, LINE = (236, 238, 242), (255, 255, 255), (222, 226, 232)
INK, MUTED, TILE = (17, 24, 39), (107, 114, 128), (244, 246, 248)
GREEN, RED, BLUE = (22, 163, 74), (220, 38, 38), (0, 136, 204)
W, H = 1200, 800

def clean(value):
    """Remove emoji and letters that the picture font cannot draw."""
    text = "".join(ch for ch in str(value) if ord(ch) < 0x2500).strip()
    return " ".join(text.split()) or "Token"

def canvas(label, H=800):
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (W, H), PAGE)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([32, 32, W - 32, H - 32], 36, fill=PANEL, outline=LINE, width=2)

    def font(size, bold=True):
        try:
            return ImageFont.truetype("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", size)
        except OSError:
            return ImageFont.load_default(size)

    def text(x, y, value, size, colour=INK, bold=True, width=W - 160, right=False):
        value = clean(value)
        while d.textlength(value, font=font(size, bold)) > width and size > 20:
            size -= 2
        while d.textlength(value, font=font(size, bold)) > width and len(value) > 4:
            value = value[:-2] + "…"
        if right:
            x -= d.textlength(value, font=font(size, bold))
        d.text((x, y), value, font=font(size, bold), fill=colour)

    # logo: a small radar
    d.ellipse([80, 74, 136, 130], outline=BLUE, width=4)
    d.ellipse([95, 89, 121, 115], outline=BLUE, width=3)
    d.line([108, 102, 128, 82], fill=BLUE, width=4)
    d.ellipse([102, 96, 114, 108], fill=BLUE)
    text(156, 82, "TON RADAR", 34, width=400)
    wide = d.textlength(clean(label), font=font(24))
    d.rounded_rectangle([W - 128 - wide, 78, W - 80, 126], 24, fill=TILE, outline=LINE, width=2)
    text(W - 104, 88, label, 24, MUTED, right=True)
    d.line([80, 160, W - 80, 160], fill=LINE, width=2)
    text(80, H - 92, f"{datetime.now(timezone.utc):%d %b %Y · %H:%M} UTC", 24, MUTED, False)
    channel = os.environ.get("CHANNEL", "")
    if channel.startswith("@"):
        text(W - 80, H - 92, channel, 24, BLUE, right=True)
    return img, d, text

def png(img):
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()

def chart_line(img, d, series, box):
    """Price line with a soft fill under it."""
    from PIL import Image, ImageDraw
    x0, y0, x1, y1 = box
    low, high = min(series), max(series)
    span = (high - low) or 1
    pts = [(x0 + i * (x1 - x0) / (len(series) - 1), y1 - (v - low) / span * (y1 - y0))
           for i, v in enumerate(series)]
    colour = GREEN if series[-1] >= series[0] else RED
    for k in range(3):
        y = y0 + k * (y1 - y0) / 2
        d.line([x0, y, x1, y], fill=LINE, width=1)
    shade = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(shade).polygon(pts + [(x1, y1), (x0, y1)], fill=colour + (28,))
    img.paste(Image.alpha_composite(img.convert("RGBA"), shade).convert("RGB"))
    d.line(pts, fill=colour, width=5, joint="curve")
    d.ellipse([pts[-1][0] - 8, pts[-1][1] - 8, pts[-1][0] + 8, pts[-1][1] + 8], fill=colour)

def card(label, name, big, caption="", up=None, stats=(), series=None, period=""):
    """Picture for one alert. Returns None if pictures are not available."""
    try:
        stats = [s for s in stats if s[1]][:3]
        series = [float(v) for v in (series or []) if v]
        chart = len(series) > 5
        height = 940 if chart else 710 if stats else 560
        img, d, text = canvas(label, height)
        colour = INK if up is None else GREEN if up else RED
        text(80, 192, name, 52, width=W - 160)
        text(80, 264, big, 112, colour)
        if caption:
            text(80, 396, caption, 30, MUTED, False)
        tile_top = height - 250 if stats else height - 120
        if chart:
            chart_line(img, d, series, (80, 452, W - 80, tile_top - 28))
            if period:
                text(W - 80, 408, period, 22, MUTED, False, right=True)
        if stats:
            width = (W - 160 - 20 * (len(stats) - 1)) / len(stats)
            for i, (title, value) in enumerate(stats):
                x = 80 + i * (width + 20)
                d.rounded_rectangle([x, tile_top, x + width, tile_top + 124], 20, fill=TILE)
                text(x + 24, tile_top + 20, title, 22, MUTED, False, width=width - 48)
                text(x + 24, tile_top + 60, value, 38, width=width - 48)
        return png(img)
    except Exception as e:
        print("No picture:", e)
        return None

def list_card(label, heading, rows):
    """A clean table: rows are (name, value, up)."""
    try:
        rows = rows[:6]
        img, d, text = canvas(label, 390 + 70 * len(rows))
        text(80, 188, heading, 44)
        for i, (name, value, up) in enumerate(rows):
            y = 266 + i * 70
            d.rounded_rectangle([80, y, W - 80, y + 60], 14, fill=TILE if i % 2 == 0 else PANEL)
            text(104, y + 12, name, 30, width=700)
            text(W - 104, y + 12, value, 30, GREEN if up else RED, right=True)
        return png(img)
    except Exception as e:
        print("No picture:", e)
        return None

def short(value):
    """1234567 -> $1.23M"""
    if not value:
        return ""
    for size, letter in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if value >= size:
            return f"${value / size:.3g}{letter}"
    return f"${value:,.0f}"

def dex_history(address):
    """Hourly prices of one pool, oldest first. Empty if not available."""
    try:
        time.sleep(3)
        data = get(f"{GT}/pools/{address}/ohlcv/hour?limit=48")
        return [row[4] for row in reversed(data["data"]["attributes"]["ohlcv_list"])]
    except Exception as e:
        print("No price history:", e)
        return []

def post(text, photo=None, buttons=None, quiet=False):
    """Post an automatic alert, within the limits."""
    global posted
    today = f"{datetime.now(timezone.utc):%Y-%m-%d}"
    if state.get("day") != today:
        state["day"], state["day_count"] = today, 0
    if posted >= MAX_PER_RUN or state["day_count"] >= MAX_PER_DAY:
        return False
    extra = {"disable_notification": "true"} if quiet else {}
    stamp = f"\n<i>🕒 {datetime.now(timezone.utc):%d %b · %H:%M} UTC</i>"
    send(text + stamp, photo=photo, buttons=buttons, **extra)
    posted += 1
    state["day_count"] += 1
    time.sleep(3)
    return True

def draft(text, links=None):
    """Send you a private draft with Approve / Reject buttons."""
    if not OWNER:
        return False
    pending = state.setdefault("pending", {})
    number = str(state.get("draft_no", 0) + 1)
    state["draft_no"] = int(number)
    buttons = {"inline_keyboard": [[{"text": "✅ Approve", "callback_data": "ok:" + number},
                                    {"text": "❌ Reject", "callback_data": "no:" + number}]]}
    if links:
        buttons["inline_keyboard"] += keyboard(links)["inline_keyboard"]
    send(text, chat=OWNER, reply_markup=json.dumps(buttons))
    pending[number] = {"text": text, "links": links}
    for old in list(pending)[:-50]:
        del pending[old]
    time.sleep(1)
    return True

def delete_post(link, reply_to):
    """/delete https://t.me/yourchannel/12 removes a wrong post."""
    found = re.fullmatch(r"https://t\.me/(\w+)/(\d+)", link)
    channel = os.environ["CHANNEL"]
    if not found or "@" + found.group(1).lower() != channel.lower():
        send(esc(f"Send it like this: /delete https://t.me/{channel.lstrip('@')}/12"), chat=reply_to)
        return
    try:
        tg("deleteMessage", {"chat_id": channel, "message_id": found.group(2)})
        send("🗑 Deleted", chat=reply_to)
    except RuntimeError as e:
        send(esc(f"Could not delete: {e}"[:300]), chat=reply_to)

def welcome(reply_to):
    """/welcome posts the channel introduction and pins it."""
    text = message("👋 Welcome to Ton Radar",
                   "🚀 Coin moves and DEX spikes", "🐋 Big transfers",
                   "🎨 Gifts, NFTs and DeFi", "📰 TON and world news",
                   "ℹ️ Alerts are automatic and can be late. Tap #tags to see past alerts.",
                   "⚠️ We never ask for your wallet phrase or money.")
    picture = card("WELCOME", "TON market alerts", "All in one",
                   "Gram · Jettons · DEX · Whales · NFTs · News")
    sent = send(text, photo=picture)
    try:
        tg("pinChatMessage", {"chat_id": os.environ["CHANNEL"],
                              "message_id": sent["result"]["message_id"],
                              "disable_notification": "true"})
        send("📌 Welcome posted and pinned", chat=reply_to)
    except (RuntimeError, KeyError) as e:
        print("Pin failed:", e)
        send("Welcome posted. Please pin it yourself.", chat=reply_to)

def approvals():
    """Read your button presses, and answer /start with your ID."""
    updates = tg("getUpdates", {"offset": state.get("offset", 0)}).get("result", [])
    for u in updates:
        state["offset"] = u["update_id"] + 1
        message = u.get("message") or {}
        if message.get("text", "").startswith("/start"):
            send(f"Your OWNER_ID is: {message['from']['id']}", chat=message["chat"]["id"])
        words = message.get("text", "").split()
        if words[:1] == ["/delete"] and str(message["from"]["id"]) == OWNER:
            delete_post(words[1] if len(words) > 1 else "", message["chat"]["id"])
        if words[:1] == ["/welcome"] and str(message["from"]["id"]) == OWNER:
            welcome(message["chat"]["id"])
        if words[:1] in (["/add"], ["/remove"]) and str(message["from"]["id"]) == OWNER:
            watch_command(words, message["chat"]["id"])
        click = u.get("callback_query")
        if not click or str(click["from"]["id"]) != OWNER:
            continue
        action, number = click["data"].split(":")
        item = state.get("pending", {}).pop(number, None)
        if item and action == "ok":
            if isinstance(item, str):               # draft made by the older version
                item = {"text": esc(item), "links": None}
            send(item["text"], buttons=item["links"])
            if item["links"]:
                plain = html.unescape(re.sub(r"<[^>]+>", "", item["text"]))
                remember("approved", {"title": plain, "url": item["links"][0][1]})
        for method, fields in (
            ("answerCallbackQuery", {"callback_query_id": click["id"]}),
            ("editMessageReplyMarkup", {"chat_id": click["message"]["chat"]["id"],
                                        "message_id": click["message"]["message_id"]})):
            try:
                tg(method, fields)
            except RuntimeError as e:
                print(e)   # old button presses cannot be answered

# ---------------- What else happened ----------------
def remember(key, item, hours=24):
    """Keep short-lived facts for later alerts."""
    rows_ = [r for r in state.get(key, []) if now - r["time"] < hours * 3600 and r.get("id") != item.get("id")]
    state[key] = (rows_ + [{**item, "time": now}])[-100:]

def what_else(symbol, name=""):
    """Other things we saw for this coin. Empty if there is nothing to add."""
    sym = symbol.upper()
    found = []
    busy = state.get("busy", {}).get(sym)
    if busy and now - busy[1] < 3600:
        found.append(f"📊 DEX volume last hour: {busy[0]:.1f}x its 24h average")
    moved = [r for r in state.get("jmoves", []) if r["sym"] == sym and now - r["time"] < 3 * 3600]
    if moved:
        found.append(f"🐋 Big transfers, last 3h: {len(moved)} (largest {short(max(r['usd'] for r in moved))})")
    words = [sym] + ([name] if len(name) > 2 else [])
    if sym in ("GRAM", "TON"):
        words = ["Gram", "GRAM", "Toncoin"]
    pattern = r"(?<!\w)\$?(" + "|".join(re.escape(w) for w in words) + r")(?!\w)"
    for r in reversed(state.get("approved", [])):
        # short tickers must be written exactly, so that normal words do not match
        if now - r["time"] < 86400 and re.search(pattern, r["title"], 0 if len(sym) < 5 else re.I):
            found.append(f'📰 <a href="{html.escape(r["url"])}">Related news</a>')
            break
    return "🔎 <b>What else happened</b>\n" + "\n".join(found) if found else ""

# ---------------- Second wave ----------------
def earlier_alert(token, price):
    """Lines about our first alert for this coin in the last 7 days."""
    first = state.get("waves", {}).get(token)
    if not first or now - first["time"] > 7 * 86400:
        return []
    hours = (now - first["time"]) / 3600
    ago = f"{hours / 24:.0f} days ago" if hours >= 48 else f"{max(hours, 1):.0f} hours ago"
    lines = [f"🔁 First alert: +{first['change']:.0f}% · {ago}"]
    if price and first.get("price"):
        lines.append(f"Price since that alert: {(price / first['price'] - 1) * 100:+.0f}%")
    return lines

def keep_first(token, change, price):
    waves = state.setdefault("waves", {})
    for old in [k for k, v in waves.items() if now - v["time"] > 7 * 86400]:
        del waves[old]
    waves.setdefault(token, {"change": change, "price": price, "time": now})

# ---------------- Coins ----------------
def money(x):
    return f"{x:.10f}".rstrip("0").rstrip(".")

def ton_only_ids():
    """Coins that exist only on TON. Refreshed once a day."""
    if now - state.get("ids_time", 0) > 86400 or "addr" not in state:
        coins = cg("/coins/list", include_platform="true")
        state["ids"] = [c["id"] for c in coins
                        if set(c.get("platforms") or {}) == {"the-open-network"}]
        state["addr"] = {c["id"]: c["platforms"]["the-open-network"] for c in coins
                         if (c.get("platforms") or {}).get("the-open-network")
                         and (c["id"] in ALWAYS or c["id"] in state["ids"])}
        state["ids_time"] = now
    return set(state["ids"]) | ALWAYS

def coin_rows():
    allowed = ton_only_ids()
    rows = cg("/coins/markets", vs_currency="usd", category="ton-ecosystem",
              order="market_cap_desc", per_page=250, price_change_percentage="1h",
              sparkline="true")
    bad = ("staked", "wrapped", "bridged", "usd")
    return [c for c in rows if c["id"] in allowed and c.get("current_price")
            and not any(w in c["name"].lower() for w in bad)]

def is_tracked(c, track, first_run):
    cid = c["id"]
    good = (c.get("market_cap") or 0) >= MIN_CAP and (c.get("total_volume") or 0) >= MIN_VOL
    if cid == "the-open-network":
        return True
    info = track.get(cid)
    if good:
        info = track.setdefault(cid, {"days": [], "on": first_run or cid in ALWAYS, "last": 0})
        info["last"] = now
        today = f"{datetime.now(timezone.utc):%Y-%m-%d}"
        if not info["on"] and today not in info["days"]:
            info["days"] = (info["days"] + [today])[-ADD_DAYS:]
            if len(info["days"]) >= ADD_DAYS and post(
                    message(f"🆕 Now tracking ${esc(c['symbol'].upper())}", esc(c['name']),
                            "⚠️ Higher risk", source="cg"),
                    buttons=[("📈 Chart", f"https://www.coingecko.com/en/coins/{cid}")]):
                info["on"] = True
    elif info and now - info["last"] > DROP_DAYS * 86400:
        del track[cid]
        return False
    return bool(info and info["on"])

def coins():
    first_run = "track" not in state
    track = state.setdefault("track", {})
    sent = state.setdefault("coins", {})
    ath_sent = state.setdefault("ath", {})
    for c in coin_rows():
        if not is_tracked(c, track, first_run):
            continue
        cid, name, sym, price = c["id"], c["name"], c["symbol"].upper(), c["current_price"]
        page = f"https://www.coingecko.com/en/coins/{cid}"
        chart = [("📈 Chart", page)]
        contract = state.get("addr", {}).get(cid)
        if contract:
            chart.append(("🔍 Token", f"https://tonviewer.com/{contract}"))
        if contract and cid != "the-open-network":
            state.setdefault("jettons", {})[cid] = {"sym": sym, "price": price, "addr": contract,
                                                    "cap": c.get("market_cap") or 0, "seen": now}
        if cid == "the-open-network":
            state["gram_price"] = price
            state["gram"] = {"rank": c.get("market_cap_rank"), "change": c.get("price_change_percentage_24h")}
            round_levels(price, chart)
        day_change = c.get("price_change_percentage_24h")
        if day_change is not None and cid != "the-open-network":
            state.setdefault("moves", {})[sym] = [day_change, now, page]
        # new all-time high in the last hour
        when = c.get("ath_date")
        if when and now - datetime.fromisoformat(when.replace("Z", "+00:00")).timestamp() < 3600:
            if now - ath_sent.get(cid, 0) > 86400 and post(
                    message(f"🏆 ${esc(sym)} new all-time high", f"{esc(name)} · ${money(c['ath'])}",
                            source="cg"),
                    card("ALL-TIME HIGH", f"{name}  ${sym}", f"${money(c['ath'])}", "Highest price so far",
                         True, series=(c.get("sparkline_in_7d") or {}).get("price"), period="Last 7 days"),
                    chart):
                ath_sent[cid] = now
        change = c.get("price_change_percentage_1h_in_currency")
        if change is None or abs(change) < MOVE_1H or now - sent.get(cid, 0) < 3600:
            continue
        up = change > 0
        cap, vol = c.get("market_cap"), c.get("total_volume")
        text = message(f"{mood(change)} ${esc(sym)} {change:+.1f}% · 1h",
                       f"{esc(name)} · ${money(price)}",
                       f"Market cap: ${cap:,.0f}" if cap else "",
                       f"24h volume: ${vol:,.0f}" if vol else "",
                       f"Contract: <code>{esc(contract)}</code>" if contract else "",
                       what_else(sym, name), tags(sym), source="cg", link=page)
        if abs(change) >= SUSPECT_MOVE:
            ok = draft("⚠️ Very big move, please check before posting\n\n" + text, chart)
        else:
            ok = post(text, card("1 HOUR MOVE", f"{name}  ${sym}", f"{change:+.1f}%",
                                 "Change in the last hour", up,
                                 (("Price", f"${money(price)}"), ("Market cap", short(cap)),
                                  ("24h volume", short(vol))),
                                 (c.get("sparkline_in_7d") or {}).get("price"), "Last 7 days"), chart)
        if ok:
            sent[cid] = now

def round_levels(price, chart):
    level = int(price / GRAM_STEP)
    old = state.get("gram_level")
    state["gram_level"] = level
    if old is None or level == old or now - state.get("level_time", 0) < 6 * 3600:
        return
    up = level > old
    mark = (level if up else level + 1) * GRAM_STEP
    if post(message(f"{'💎🚀' if up else '💎📉'} Gram {'breaks above' if up else 'falls below'} ${mark:.2f}",
                    f"Now ${money(price)}", source="cg"),
            card("PRICE LEVEL", "Gram", f"${mark:.2f}", "Broke above" if up else "Fell below", up,
                 (("Price now", f"${money(price)}"),)), chart):
        state["level_time"] = now

# ---------------- Token safety check ----------------
def raw_address(address):
    """EQ... style address to the 0:abc... style."""
    if ":" in address:
        return address.lower()
    data = base64.urlsafe_b64decode(address + "=" * (-len(address) % 4))
    chain = int.from_bytes(data[1:2], "big", signed=True)
    return f"{chain}:{data[2:34].hex()}"

listed_cache = []

def listed(contract):
    try:
        if not listed_cache:
            listed_cache.append({a["address"].lower() for a in get(ASSETS_URL)})
        yes = raw_address(contract) in listed_cache[0]
        return "In Tonkeeper's TON Assets list: " + ("Yes ✅" if yes else "No ⚠️")
    except Exception as e:
        print("Asset list failed:", e)
        return ""

def safety(contract):
    """Facts from the blockchain. It cannot prove that a coin is safe."""
    try:
        key = {"X-API-Key": os.environ["TONCENTER_KEY"]}
        time.sleep(1.1)
        master = get(f"{TC}/jetton/masters?" + urllib.parse.urlencode({"address": contract}), key)
        master = master["jetton_masters"][0]
        supply = int(master["total_supply"])
        time.sleep(1.1)
        query = urllib.parse.urlencode({"jetton_address": contract, "sort": "desc", "limit": 1000,
                                        "exclude_zero_balance": "true"})
        wallets = get(f"{TC}/jetton/wallets?{query}", key)["jetton_wallets"]
        top = sum(int(w["balance"]) for w in wallets[:10]) / supply * 100
        holders = "1,000+" if len(wallets) >= 1000 else f"{len(wallets):,}"
        mint = "Yes ⚠️" if master["mintable"] else "No ✅"
        share = f"{top:.0f}%" + (" ⚠️" if top >= 50 else "")
        return ("🛡 <b>Token check</b>\n"
                f"Holders: {holders}\n"
                f"Can more coins be created: {mint}\n"
                f"Top 10 holders own: {share} (may include DEX pools)"
                + ("\n" + extra if (extra := listed(contract)) else ""))
    except Exception as e:
        print("Token check failed:", e)
        return "🛡 Token check not available"

# ---------------- Follow-up after 24 hours ----------------
def follow_up():
    waiting, sent_now = [], 0
    for item in state.get("follow", []):
        age = now - item["time"]
        if age < 86400 or sent_now >= 2:
            waiting.append(item)
            continue
        try:
            page = f"{GT}/pools/{item['address']}"
            price = float(get(page)["data"]["attributes"]["base_token_price_usd"])
            change = (price / item["price"] - 1) * 100
            link = f"https://www.geckoterminal.com/ton/pools/{item['address']}"
            if post(message(f"🔁 24h later: ${esc(item['symbol'])} {change:+.0f}%",
                            "Price change since our alert",
                            f"Then ${money(item['price'])} · Now ${money(price)}",
                            tags(item["symbol"], "followup"), source="gt", link=link),
                    card("24H FOLLOW-UP", f"${item['symbol']}", f"{change:+.0f}%",
                         "Change since our alert", change >= 0,
                         (("Then", f"${money(item['price'])}"), ("Now", f"${money(price)}")),
                         dex_history(item["address"]), "Last 48 hours"),
                    [("📈 Chart", link)]):
                sent_now += 1
                continue
        except Exception as e:
            print("Follow-up failed:", e)
        if age < 2 * 86400:
            waiting.append(item)
    state["follow"] = waiting[-100:]

# ---------------- DEX ----------------
def number(d, *keys):
    for k in keys:
        d = (d or {}).get(k)
    return float(d or 0)

def second_check(address):
    try:
        data = get(f"https://api.dexscreener.com/latest/dex/pairs/ton/{address}")
        return float(data["pairs"][0]["priceChange"]["h24"])
    except Exception:
        return None

def dex():
    urls = [f"{GT}/pools?page={p}&sort=h24_volume_usd_desc" for p in range(1, 4)]
    urls += [f"{GT}/trending_pools", f"{GT}/new_pools"]
    pools = {}
    for i, url in enumerate(urls):
        if i:
            time.sleep(12)        # the free service allows only a few calls a minute
        try:
            for p in get(url)["data"]:
                pools[p["attributes"]["address"]] = p
        except Exception as e:
            print("DEX page skipped:", e)
    if not pools:
        raise RuntimeError("GeckoTerminal gave no data")
    sent = state.setdefault("dex", {})
    for k in [k for k, v in sent.items() if now - v["time"] > 86400]:
        del sent[k]
    seen = state.get("liq", {})
    liq_now = {}
    for address, p in pools.items():
        a = p["attributes"]
        name = a["name"]
        change = number(a, "price_change_percentage", "h24")
        volume, hour = number(a, "volume_usd", "h24"), number(a, "volume_usd", "h1")
        liq = number(a, "reserve_in_usd")
        trades = number(a, "transactions", "h24", "buys") + number(a, "transactions", "h24", "sells")
        created = a.get("pool_created_at")
        age = now - datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp() if created else 0
        base_id = p["relationships"]["base_token"]["data"]["id"]
        symbol = esc(name.split(" / ")[0])
        pool_page = f"https://www.geckoterminal.com/ton/pools/{address}"
        contract = base_id.split("_", 1)[-1]
        exchange = ((p["relationships"].get("dex") or {}).get("data") or {}).get("id", "")
        price_now = number(a, "base_token_price_usd")
        moves = a.get("price_change_percentage") or {}
        buys, sells = number(a, "transactions", "h24", "buys"), number(a, "transactions", "h24", "sells")
        activity = []
        if moves.get("h1") is not None and moves.get("h6") is not None:
            activity.append(f"Change 1h: {float(moves['h1']):+.0f}% · 6h: {float(moves['h6']):+.0f}%")
        if buys or sells:
            activity.append(f"Buys / sells 24h: {buys:,.0f} / {sells:,.0f}")
        details = [*activity, f"DEX: {esc(exchange)}" if exchange else "",
                   f"Price: ${money(price_now)}" if price_now else "",
                   f"Contract: <code>{esc(contract)}</code>"]
        links = [("📈 Chart", pool_page),
                 ("🔍 Token", f"https://tonviewer.com/{base_id.split('_', 1)[-1]}")]
        liq_now[address] = liq

        # liquidity removed
        old = seen.get(address, 0)
        if old >= LIQ_MIN and liq <= old * (1 - LIQ_DROP):
            post(message(f"💧🚨 ${symbol} liquidity removed", f"Pool ${old:,.0f} → ${liq:,.0f}",
                         "ℹ️ Money was taken out or the price fell hard. Selling may get hard.",
                         "⚠️ Possible scam sign", *details, source="gt", link=pool_page),
                 card("LIQUIDITY ALERT", name, f"-{(1 - liq / old) * 100:.0f}%", "Pool money went down",
                      False, (("Before", short(old)), ("Now", short(liq) or "$0"))), links)

        if old >= LIQ_MIN and liq >= old * (1 + LIQ_ADD):
            post(message(f"💧➕ ${symbol} pool money up", f"Pool ${old:,.0f} → ${liq:,.0f}",
                         "ℹ️ Money was added or the price rose. This is not a safety guarantee.",
                         *details, tags(name.split(" / ")[0], "liquidity"), source="gt", link=pool_page),
                 card("POOL UPDATE", name, f"+{(liq / old - 1) * 100:.0f}%", "Pool money went up",
                      True, (("Before", short(old)), ("Now", short(liq)))), links, quiet=True)

        token_id = p["relationships"]["base_token"]["data"]["id"]
        today = f"{datetime.now(timezone.utc):%Y-%m-%d}"
        radar = state.setdefault("radar", {"day": today, "count": 0, "seen": []})
        if radar["day"] != today:
            radar["day"], radar["count"] = today, 0
        if (created and age < 86400 and liq >= NEW_LIQ and volume >= DEX_VOL
                and trades >= DEX_TRADES and radar["count"] < NEW_PER_DAY
                and token_id not in radar["seen"]
                and name.split(" / ")[0].upper() not in ("TON", "GRAM", "USD₮", "USDT")):
            if post(message(f"🆕 New pool: ${symbol}", f"Age: {age / 3600:.0f} hours",
                            f"Traded: ${volume:,.0f} · Pool money: ${liq:,.0f}",
                            "⚠️ Very high risk. New coins often crash.", *details,
                            safety(contract), tags(name.split(" / ")[0], "newpool"),
                            source="gt", link=pool_page),
                    card("NEW POOL", name, f"{age / 3600:.0f}h old", "Very high risk", None,
                         (("Traded 24h", short(volume)), ("Pool money", short(liq)))), links):
                radar["count"] += 1
                radar["seen"] = (radar["seen"] + [token_id])[-200:]

        if liq < DEX_LIQ or age < DEX_AGE_DAYS * 86400 or trades < DEX_TRADES:
            continue
        token = p["relationships"]["base_token"]["data"]["id"]
        ticker = name.split(" / ")[0].upper()
        if volume and hour >= SPIKE_MIN and hour >= 2 * volume / 24:
            state.setdefault("busy", {})[ticker] = [hour / (volume / 24), now]

        # sudden volume
        key = "vol:" + token
        if (hour >= SPIKE_MIN and hour >= SPIKE_TIMES * volume / 24
                and now - sent.get(key, {}).get("time", 0) > 6 * 3600):
            if post(message(f"📊🔥 ${symbol} volume spike", f"${hour:,.0f} traded in 1 hour",
                            "ℹ️ Much busier than usual. It can mean buying or selling.",
                            *details, tags(name.split(" / ")[0], "volume"),
                            source="gt", link=pool_page),
                    card("VOLUME SPIKE", name, short(hour), "Traded in 1 hour", None,
                         (("Traded 24h", short(volume)), ("Pool money", short(liq)))), links, quiet=True):
                sent[key] = {"time": now}

        # 2x / 3x / 5x
        level = next(((n, label) for n, label in LEVELS if change >= n), None)
        if not level or volume < DEX_VOL or sent.get(token, {}).get("level", 0) >= level[0]:
            continue
        other = second_check(address)
        if other is not None and other < 70:
            print("Sources disagree, skipped:", name, change, other)
            continue
        warning = "⚠️ Tiny pool, very high risk" if liq < TINY_POOL else "⚠️ High risk"
        single = "One data source only" if other is None else ""
        again = earlier_alert(token, price_now)
        heading = f"🔁 ${symbol} spiking again" if again else f"{level[1]} ${symbol}"
        if post(message(f"{heading} +{change:.0f}% · 24h", *again,
                        f"Traded: ${volume:,.0f} · Pool money: ${liq:,.0f}",
                        "ℹ️ Price rose fast. It can fall just as fast.", warning, single,
                        what_else(ticker), *details, safety(contract),
                        tags(name.split(" / ")[0], "spike", "secondwave" if again else ""),
                        source="gt", link=pool_page),
                card("DEX SPIKE · 24H", name, f"+{change:.0f}%", warning.replace("⚠️ ", ""), True,
                     (("Traded 24h", short(volume)), ("Pool money", short(liq)),
                      ("Price", f"${money(price_now)}" if price_now else "")),
                     dex_history(address), "Last 48 hours"),
                links):
            sent[token] = {"level": level[0], "time": now}
            keep_first(token, change, price_now)
            if price_now:
                state.setdefault("follow", []).append(
                    {"address": address, "symbol": name.split(" / ")[0],
                     "price": price_now, "time": now})
    state["liq"] = liq_now

# ---------------- Whales ----------------
def whales():
    price = state.get("gram_price")
    if not price:
        return
    start = int(max(state.get("whale_time", now - 900), now - 1800))
    done = state.get("whale_ids", [])
    found, book = {}, {}
    limit = 500
    for page in range(20):                 # newest transfers first
        query = urllib.parse.urlencode({"start_utime": start, "exclude_externals": "true",
                                        "limit": limit, "offset": page * limit, "sort": "desc"})
        try:
            data = get(f"{TC}/messages?{query}", {"X-API-Key": os.environ["TONCENTER_KEY"]})
        except urllib.error.HTTPError as e:
            if page == 0:
                raise RuntimeError(f"TON Center {e.code}: {e.read().decode()[:120]}") from None
            break
        book.update(data.get("address_book", {}))
        for m in data.get("messages", []):
            gram = int(m.get("value") or 0) / 1e9
            if (gram * price >= WHALE_USD and not m.get("bounced") and m["hash"] not in done
                    and m.get("source") != m.get("destination")
                    and not str(m.get("source")).startswith("-1:")
                    and not str(m.get("destination")).startswith("-1:")):
                found[m["hash"]] = (gram, m)
        if len(data.get("messages", [])) < limit:
            break
        time.sleep(1.2)
    else:
        print("Busy chain: only the newest transfers were checked")

    def who(address):
        info = book.get(address) or {}
        friendly = info.get("user_friendly") or address or "?"
        label = info.get("domain") or f"{friendly[:6]}…{friendly[-6:]}"
        return f'<a href="https://tonviewer.com/{esc(friendly)}">{esc(label)}</a>'

    amounts = set()
    for gram, m in sorted(found.values(), key=lambda x: -x[0]):
        if len(amounts) >= 3:
            break
        if round(gram, -2) in amounts:     # same money passing to the next wallet
            done.append(m["hash"])
            continue
        amounts.add(round(gram, -2))
        raw = m.get("in_msg_tx_hash") or m.get("out_msg_tx_hash") or ""
        tx = base64.b64decode(raw).hex()
        if post(message(f"🐋 Big transfer: {gram:,.0f} GRAM",
                        f"Worth about ${gram * price:,.0f}",
                        f"From: {who(m.get('source'))}",
                        f"To: {who(m.get('destination'))}",
                        "ℹ️ Money moved between wallets. This alone does not mean buying or selling.",
                        "⛓ Seen on the blockchain", f"Tx hash: <code>{tx}</code>", tags("whale")),
                card("WHALE TRANSFER", "Gram (TON)", f"{gram:,.0f}", "GRAM moved between wallets", None,
                     (("Worth about", short(gram * price)),)),
                [("🔍 View transaction", f"https://tonviewer.com/transaction/{tx}")]):
            done.append(m["hash"])
    state["whale_time"], state["whale_ids"] = int(now) - 60, done[-200:]

def coin_whales():
    """Big transfers of the coins we track."""
    start = int(max(state.get("jw_time", now - 900), now - 1800))
    done = state.get("jw_ids", [])
    found, failures = [], []
    coins_ = [c for c in state.get("jettons", {}).values() if now - c["seen"] < 86400]
    for coin in coins_[:25]:
        time.sleep(1.1)
        query = urllib.parse.urlencode({"jetton_master": coin["addr"], "start_utime": start,
                                        "limit": 1000, "sort": "desc"})
        try:
            data = get(f"{TC}/jetton/transfers?{query}", {"X-API-Key": os.environ["TONCENTER_KEY"]})
        except Exception as e:
            failures.append(f"{coin['sym']}: {e}")
            continue
        decimals = 9                       # the TON token standard's default
        for info in data.get("metadata", {}).values():
            for token in info.get("token_info", []):
                if token.get("type") == "jetton_masters":
                    decimals = int((token.get("extra") or {}).get("decimals", 9))
        for t in data.get("jetton_transfers", []):
            amount = int(t["amount"]) / 10 ** decimals
            usd = amount * coin["price"]
            if (usd >= JETTON_WHALE_USD and not t.get("transaction_aborted")
                    and not (coin["cap"] and usd > coin["cap"])    # impossible size: bad data
                    and t.get("source") != t.get("destination")
                    and t["transaction_hash"] not in done):
                found.append((usd, amount, coin, t, data.get("address_book", {})))
                remember("jmoves", {"id": t["transaction_hash"], "sym": coin["sym"], "usd": usd}, hours=3)

    def who(address, book):
        info = book.get(address) or {}
        friendly = info.get("user_friendly") or address or "?"
        label = info.get("domain") or f"{friendly[:6]}…{friendly[-6:]}"
        return f'<a href="https://tonviewer.com/{esc(friendly)}">{esc(label)}</a>'

    amounts = set()
    for usd, amount, coin, t, book in sorted(found, key=lambda x: -x[0]):
        if len(amounts) >= 2:
            break
        key = (coin["sym"], round(amount))
        if key in amounts:
            done.append(t["transaction_hash"])
            continue
        amounts.add(key)
        tx = base64.b64decode(t["transaction_hash"]).hex()
        if post(message(f"🐳 Big transfer: {amount:,.0f} ${esc(coin['sym'])}",
                        f"Worth about ${usd:,.0f}",
                        f"From: {who(t.get('source'), book)}",
                        f"To: {who(t.get('destination'), book)}",
                        "ℹ️ Coins moved between wallets. This alone does not mean buying or selling.",
                        "⛓ Seen on the blockchain", f"Tx hash: <code>{tx}</code>",
                        tags(coin["sym"], "whale")),
                card("WHALE TRANSFER", f"${coin['sym']}", f"{amount:,.0f}", "Coins moved between wallets",
                     None, (("Worth about", short(usd)),)),
                [("🔍 View transaction", f"https://tonviewer.com/transaction/{tx}")]):
            done.append(t["transaction_hash"])
    state["jw_time"], state["jw_ids"] = int(now) - 60, done[-200:]
    if failures and len(failures) == len(coins_[:25]):
        raise RuntimeError(failures[0])
    return f"{len(coins_[:25])} coins checked"

def network():
    data = get(f"{TC}/masterchainInfo", {"X-API-Key": os.environ["TONCENTER_KEY"]})
    lag = now - int(data["last"]["gen_utime"])
    if lag > 180 and now - state.get("lag_time", 0) > 3600:
        if draft(f"⛓ TON network may be delayed: last block is {lag / 60:.0f} minutes old.\n"
                 "Please check before posting."):
            state["lag_time"] = now

# ---------------- News (needs your approval) ----------------
def news():
    if not OWNER:
        return
    last = state.setdefault("news", {})
    errors = []
    for channel, only_matching in NEWS_CHANNELS.items():
        try:
            page = fetch(f"https://t.me/s/{channel}").decode("utf-8", "replace")
        except Exception as e:
            errors.append(f"{channel}: {e}")
            continue
        posts = []
        for block in re.split(r'data-post="', page)[1:]:
            number_ = re.match(r'[^/]+/(\d+)"', block)
            body = re.search(r'tgme_widget_message_text[^>]*>(.*?)</div>', block, re.S)
            if number_ and body:
                plain = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "\n", body.group(1))))
                posts.append((int(number_.group(1)), plain.strip()))
        if not posts:
            continue
        newest = max(n for n, _ in posts)
        if channel in last:
            for n, plain in sorted(posts):
                if n <= last[channel] or not plain:
                    continue
                listing = channel == "binance_announcements"
                if listing and not (re.search(LISTING_WORDS, plain) and re.search("list", plain, re.I)):
                    continue
                if only_matching and not listing and not re.search(NEWS_WORDS, plain):
                    continue
                headline = plain.split("\n")[0][:200]
                head = "🏦🎉 Listing" if listing else f"{news_mood(plain)} {PROJECTS.get(channel, 'News')}"
                official = "🗞 Exchange announcement" if listing else "✅ Official channel"
                draft(message(head, esc(headline), official),
                      [("📰 Read source", f"https://t.me/{channel}/{n}")])
        last[channel] = max(newest, last.get(channel, 0))
    if errors:
        raise RuntimeError("; ".join(errors))

# ---------------- Media and developer news (needs your approval) ----------------
def feed_items(url):
    """Newest (id, title, link) entries of an RSS or Atom feed."""
    root = ET.fromstring(fetch(url))
    atom = "{http://www.w3.org/2005/Atom}"
    items = []
    for item in root.iter("item"):
        link = (item.findtext("link") or "").strip()
        title = (item.findtext("title") or "").strip()
        items.append((link, title, link))
    for entry in root.iter(atom + "entry"):
        tag = entry.find(atom + "link")
        link = tag.get("href") if tag is not None else ""
        items.append((entry.findtext(atom + "id") or link, (entry.findtext(atom + "title") or "").strip(), link))
    return [i for i in items if i[1] and i[2].startswith("https://")]

def watch_feeds(key, feeds, wanted, build):
    """Draft new entries. The first visit only remembers what is already there."""
    seen = state.setdefault(key, {})
    down, drafts = [], 0
    for name, url in feeds.items():
        try:
            items = feed_items(url)
        except Exception as e:
            print(name, "feed failed:", e)
            down.append(name)
            continue
        first = name not in seen
        old = seen.get(name, [])
        for ident, title, link in items[:20]:
            if not first and ident not in old and wanted(title):
                if drafts >= 3:
                    continue              # keep it for the next run
                draft(build(name, title), [("📰 Read source", link)])
                drafts += 1
            if ident not in old:
                old = old + [ident]
        seen[name] = old[-100:]
    return f"unreachable: {', '.join(down)}" if down else None

def media():
    if not OWNER:
        return
    return watch_feeds("media", MEDIA_FEEDS, lambda t: re.search(MEDIA_WORDS, t),
                       lambda name, title: message(f"{news_mood(title)} {name}", esc(title[:200]),
                                                   "🗞 Media report, not official"))

def world():
    """A few big world events that may affect crypto. You approve each one."""
    if not OWNER:
        return
    today = f"{datetime.now(timezone.utc):%Y-%m-%d}"
    count = state.get("world_count", {})
    if count.get("day") != today:
        count = state["world_count"] = {"day": today, "n": 0}

    def wanted(title):
        return count["n"] < WORLD_PER_DAY and re.search(WORLD_WORDS, title, re.I)

    def build(name, title):
        count["n"] += 1
        return message(f"🌍 World news · {name}", esc(title[:200]), "⚠️ May affect crypto markets")

    return watch_feeds("world", WORLD_FEEDS, wanted, build)

def releases():
    if not OWNER:
        return
    feeds = {repo: f"https://github.com/{repo}/releases.atom" for repo in RELEASE_REPOS}
    return watch_feeds("releases", feeds, lambda t: True,
                       lambda repo, title: message("🛠 New TON software release",
                                                   esc(f"{repo}: {title[:150]}"), "✅ Official GitHub"))

def movers():
    """Once a day: the biggest 24h gainers and losers among tracked coins."""
    if now - state.get("movers_time", 0) < 86400:
        return
    fresh = [(v[0], sym, v[2]) for sym, v in state.get("moves", {}).items() if now - v[1] < 3600]
    if not fresh:
        return
    up = sorted([m for m in fresh if m[0] >= MOVERS_MIN], reverse=True)[:3]
    down = sorted([m for m in fresh if m[0] <= -MOVERS_MIN])[:3]
    rows_ = [f'{mood(c)} <a href="{link}">${esc(sym)}</a> <b>{c:+.1f}%</b>' for c, sym, link in up + down]
    picture = list_card("DAILY RECAP", "Top movers in 24 hours",
                        [(f"${sym}", f"{c:+.1f}%", c > 0) for c, sym, _ in up + down]) if rows_ else None
    if rows_ and not post(message("🏁 Top movers · 24h", *rows_, tags("movers"), source="cg"),
                          picture, quiet=True):
        return
    state["movers_time"] = now

# ---------------- DeFi and gifts (once a day) ----------------
def defi():
    if now - state.get("defi_time", 0) < 86400:
        return
    tvl = get("https://api.llama.fi/v2/historicalChainTvl/ton")
    change = (tvl[-1]["tvl"] / tvl[-2]["tvl"] - 1) * 100
    if abs(change) >= TVL_MOVE:
        post(message(f"{mood(change)} TON DeFi locked value {change:+.0f}% · 1d",
                     f"Now ${tvl[-1]['tvl']:,.0f}",
                     "ℹ️ Total money deposited in TON finance apps.", tags("DeFi"), source="dl"),
             quiet=True, buttons=[("📊 Details", "https://defillama.com/chain/ton")])
    volume = get("https://api.llama.fi/overview/dexs/ton?excludeTotalDataChart=true"
                 "&excludeTotalDataChartBreakdown=true")
    change = volume.get("change_1d")
    if change is not None and abs(change) >= DEXVOL_MOVE:
        post(message(f"{mood(change)} TON DEX volume {change:+.0f}% · 1d",
                     f"${volume['total24h']:,.0f} traded", tags("DeFi"), source="dl"),
             quiet=True, buttons=[("📊 Details", "https://defillama.com/chain/ton")])
    state["defi_time"] = now

def gifts():
    if now - state.get("gift_check", 0) < 6 * 3600:
        return
    raw = fetch("https://raw.githubusercontent.com/Atlannn/telegram-gifts-floor-price/"
                "main/data/floor_prices.csv").decode()
    rows = list(csv.DictReader(io.StringIO(raw)))
    days = sorted({r["date"] for r in rows})[-2:]
    state["gift_check"] = now
    if len(days) < 2 or state.get("gift_day") == days[1]:
        return
    table = {(r["date"], r["collection"]): r for r in rows if r["date"] in days}
    moves = []
    for (day, name), r in table.items():
        before = table.get((days[0], name))
        if day != days[1] or not before or int(r["lots_seen"] or 0) < GIFT_MIN_LOTS:
            continue
        old, new = float(before["floor_gram"] or 0), float(r["floor_gram"] or 0)
        if old and abs(new / old - 1) * 100 >= GIFT_MOVE:
            moves.append(((new / old - 1) * 100, name, old, new))
    top = sorted(moves, key=lambda m: -abs(m[0]))[:5]
    if top:
        rows_ = [f'{mood(c)} <a href="https://fragment.com/gifts/{esc(n)}">{esc(n)}</a> '
                 f'<b>{c:+.0f}%</b> · {o:g} → {w:g} GRAM' for c, n, o, w in top]
        post(message("🎁 Gift floor movers · 1d", *rows_,
                     "ℹ️ Floor = cheapest listed price.", tags("gifts"), source="gf"),
             list_card("TELEGRAM GIFTS", "Floor price movers in 1 day",
                       [(n, f"{c:+.0f}%", c > 0) for c, n, o, w in top]), quiet=True)
    state["gift_day"] = days[1]

def nfts():
    """NFT collection floors from CoinGecko, once a day."""
    if now - state.get("nft_time", 0) < 86400:
        return
    ids = [c["id"] for c in cg("/nfts/list", per_page=250, page=1)
           if c.get("asset_platform_id") == "the-open-network"]
    page = 2
    while not ids and page <= 20:
        time.sleep(3)
        batch = cg("/nfts/list", per_page=250, page=page)
        ids = [c["id"] for c in batch if c.get("asset_platform_id") == "the-open-network"]
        if len(batch) < 250:
            break
        page += 1
    state["nft_time"] = now
    if not ids:
        return "no TON collections found on CoinGecko"
    moves = []
    for nft_id in ids[:NFT_MAX]:
        time.sleep(3)
        d = cg(f"/nfts/{nft_id}")
        change = d.get("floor_price_in_native_currency_24h_percentage_change")
        floor = (d.get("floor_price") or {}).get("native_currency")
        if change is not None and floor and abs(change) >= NFT_MOVE:
            moves.append((change, d["name"], floor))
    top = sorted(moves, key=lambda m: -abs(m[0]))[:5]
    if top:
        rows_ = [f"{mood(c)} {esc(n)} <b>{c:+.0f}%</b> · floor {f:g} GRAM" for c, n, f in top]
        post(message("🖼 NFT floor movers · 1d", *rows_,
                     "ℹ️ Floor = cheapest listed price.", tags("NFT"), source="cg"),
             list_card("TON NFTS", "Floor price movers in 1 day",
                       [(n, f"{c:+.0f}%", c > 0) for c, n, f in top]), quiet=True)
    return f"{len(ids[:NFT_MAX])} TON collections checked"

# ---------------- Your own coin list (FishPad and others) ----------------
def watch_command(words, reply_to):
    """/add EQ... watches a coin, /remove EQ... stops."""
    watch = state.setdefault("watch", [])
    try:
        address = words[1]
        if not re.fullmatch(r"[A-Za-z0-9_-]{48}", address):
            raise ValueError
        raw = raw_address(address)
    except (IndexError, ValueError):
        send("Send it like this: /add CONTRACT_ADDRESS (or /remove CONTRACT_ADDRESS)", chat=reply_to)
        return
    watch[:] = [a for a in watch if raw_address(a) != raw]
    if words[0] == "/add":
        if len(watch) >= 20:
            send("The list is full (20 coins). Remove one first.", chat=reply_to)
            return
        watch.append(address)
    send(f"Watch list: {len(watch)} coins", chat=reply_to)

def watch_coins():
    """Alert when a coin on your list moves fast."""
    watch = state.get("watch", [])
    if not watch:
        return
    wanted = {raw_address(a) for a in watch}
    best = {}
    for pair in get("https://api.dexscreener.com/tokens/v1/ton/" + ",".join(watch)):
        key = raw_address(pair["baseToken"]["address"])
        size = (pair.get("liquidity") or {}).get("usd") or 0
        if key in wanted and pair.get("priceUsd") and size >= best.get(key, (-1,))[0]:
            best[key] = (size, pair)
    sent = state.setdefault("watch_sent", {})
    for key, (size, pair) in best.items():
        moves = pair.get("priceChange") or {}
        change = float(moves.get("h1") or 0)
        if abs(change) < MOVE_1H or size < DEX_LIQ or now - sent.get(key, 0) < 3 * 3600:
            continue
        symbol = pair["baseToken"]["symbol"][:12]
        trades = (pair.get("txns") or {}).get("h1") or {}
        link = f"https://dexscreener.com/ton/{pair['pairAddress']}"
        price = float(pair["priceUsd"])
        if post(message(f"{mood(change)} ${esc(symbol)} {change:+.1f}% · 1h",
                        f"Price: ${money(price)}",
                        f"Buys / sells 1h: {trades.get('buys', 0)} / {trades.get('sells', 0)}",
                        f"Pool money: {short(size)}",
                        "⚠️ High risk",
                        f"Contract: <code>{esc(pair['baseToken']['address'])}</code>",
                        tags(symbol), link=link),
                card("WATCHED COIN", f"${symbol}", f"{change:+.1f}%", "Change in the last hour", change > 0,
                     (("Price", f"${money(price)}"), ("Pool money", short(size)))),
                [("📈 Chart", link)]):
            sent[key] = now

# ---------------- Big username sales ----------------
def gram_sale(event):
    """(amount, action) of a purchase paid in GRAM/TON, else None."""
    for action in event.get("actions", []):
        deal = action.get("NftPurchase")
        if action.get("type") != "NftPurchase" or action.get("status") != "ok" or not deal:
            continue
        amount = deal.get("amount") or {}
        if str(amount.get("token_name", "")).upper() in ("TON", "GRAM"):
            return int(amount["value"]) / 1e9, deal

def username_sales():
    price = state.get("gram_price")
    if not price:
        return
    start = int(max(state.get("sale_time", now - 900), now - 1800))
    query = urllib.parse.urlencode({"collection_address": USERNAMES, "start_utime": start,
                                    "limit": 100, "sort": "desc"})
    data = get(f"{TC}/nft/transfers?{query}", {"X-API-Key": os.environ["TONCENTER_KEY"]})
    key = os.environ.get("TONAPI_KEY", "").strip()
    headers = {"Authorization": f"Bearer {key}"} if key else None
    done = state.get("sale_ids", [])
    sales, errors, checked = [], [], 0
    for t in data.get("nft_transfers", []):
        if checked >= 10 or len(errors) >= 2:
            break
        if t.get("transaction_aborted") or t["transaction_hash"] in done:
            continue
        tx = base64.b64decode(t["transaction_hash"]).hex()
        time.sleep(1.1 if key else 4)
        checked += 1
        try:
            found = gram_sale(get(f"https://tonapi.io/v2/events/{tx}", headers))
        except Exception as e:
            errors.append(str(e))
            continue
        done.append(t["transaction_hash"])
        if found and found[0] * price >= SALE_USD:
            sales.append((found[0], found[1], tx))
    for gram, deal, tx in sorted(sales, key=lambda x: -x[0])[:2]:
        nft = deal.get("nft") or {}
        name = (nft.get("metadata") or {}).get("name") or nft.get("dns") or "Telegram username"
        link = f"https://tonviewer.com/transaction/{tx}"
        post(message(f"💎 Username sold: {esc(name[:40])}",
                     f"Price: {gram:,.0f} GRAM", f"Worth about ${gram * price:,.0f}",
                     "⛓ Seen on the blockchain", f"Tx hash: <code>{tx}</code>", tags("username", "sale")),
             card("USERNAME SALE", name, f"{gram:,.0f}", "GRAM", None,
                  (("Worth about", short(gram * price)),)),
             [("🔍 View transaction", link)])
    state["sale_time"], state["sale_ids"] = int(now) - 60, done[-200:]
    if errors:
        raise RuntimeError("TonAPI: " + errors[0])
    return f"{checked} transfers checked"

def remove_board():
    """Deletes the old price board once."""
    old = state.pop("board", None)
    if old:
        try:
            tg("deleteMessage", {"chat_id": old["channel"], "message_id": old["id"]})
        except RuntimeError as e:
            print("Delete the old board yourself:", e)

# ---------------- Fear and Greed (once a day) ----------------
def fear_greed():
    today = f"{datetime.now(timezone.utc):%Y-%m-%d}"
    if state.get("fng_day") == today:
        return
    data = get("https://api.alternative.me/fng/?limit=2")["data"]
    if now - int(data[0]["timestamp"]) > 2 * 86400:
        return "no fresh number"
    value, before = int(data[0]["value"]), int(data[1]["value"])
    word = data[0]["value_classification"]
    face = "😱" if value < 25 else "😨" if value < 45 else "😐" if value <= 55 else "😊" if value <= 75 else "🤑"
    picture = card("MARKET MOOD", "Fear and Greed", f"{value} / 100", word,
                   None if 45 <= value <= 55 else value > 55, (("Day before", str(before)),))
    if post(message(f"{face} Crypto Fear and Greed: {value} · {esc(word)}",
                    f"Day before: {before}",
                    "ℹ️ 0 = extreme fear, 100 = extreme greed. Whole crypto market, not only TON.",
                    tags("mood"), source="fg"), picture, quiet=True):
        state["fng_day"] = today

# ---------------- Trending on TON (once a day) ----------------
def trending():
    today = f"{datetime.now(timezone.utc):%Y-%m-%d}"
    if state.get("trend_day") == today:
        return
    time.sleep(12)
    found = {}
    for p in get(f"{GT}/trending_pools")["data"]:
        a = p["attributes"]
        symbol = a["name"].split(" / ")[0]
        if (symbol.upper() in ("TON", "GRAM", "USD₮", "USDT") or symbol in found
                or number(a, "reserve_in_usd") < DEX_LIQ or number(a, "volume_usd", "h24") < DEX_VOL):
            continue
        found[symbol] = (number(a, "price_change_percentage", "h24"), number(a, "volume_usd", "h24"),
                         a["address"])
    top = list(found.items())[:5]
    if top:
        rows_ = [f'{mood(c)} <a href="https://www.geckoterminal.com/ton/pools/{address}">${esc(sym)}</a> '
                 f'<b>{c:+.0f}%</b> · traded {short(volume)}' for sym, (c, volume, address) in top]
        picture = list_card("TRENDING", "Trending on TON DEXs",
                            [(f"${sym}", f"{c:+.0f}%", c > 0) for sym, (c, _, _) in top])
        if not post(message("🔥 Trending on TON today", *rows_,
                            "⚠️ Trending does not mean safe.", tags("trending"), source="gt"),
                    picture, quiet=True):
            return
    state["trend_day"] = today

# ---------------- Main ----------------
def save():
    with open(STATE, "w") as f:
        json.dump(state, f)

def main():
    if os.path.exists(STATE):
        with open(STATE) as f:
            state.update(json.load(f))
    test = os.environ.get("TEST") == "true"
    report, failed = [], []
    for job in (approvals, coins, dex, whales, coin_whales, network, news, media, world, releases, movers, defi, gifts, nfts, follow_up, fear_greed, trending,
                watch_coins, username_sales, remove_board):
        try:
            note_ = job()
            report.append(f"✅ {job.__name__}" + (f" ({note_})" if note_ else ""))
        except Exception as e:
            print(f"{job.__name__} failed: {e}")
            report.append(f"❌ {job.__name__}: {esc(str(e)[:150])}")
            failed.append(job.__name__)
        save()
    state["runs"] = state.get("runs", 0) + 1
    state["alerts"] = state.get("alerts", 0) + posted
    state["errors"] = state.get("errors", 0) + bool(failed)
    if OWNER and now - state.get("heartbeat", 0) >= 86400:
        try:
            send(message("💓 Ton Radar is alive",
                         f"Runs since last report: {state['runs']}",
                         f"Alerts posted: {state['alerts']}",
                         f"Runs with errors: {state['errors']}"), chat=OWNER)
            state.update(heartbeat=now, runs=0, alerts=0, errors=0)
        except Exception as e:
            print("Heartbeat failed:", e)
    save()
    print("\n".join(report))
    print("Posted", posted, "alerts")
    if test:
        note = "" if OWNER else "\nNews is off until you add OWNER_ID."
        target = OWNER or None
        send("Ton Radar check\n" + "\n".join(report) + note, chat=target)
        sample = card("SAMPLE", "Design preview", "+12.4%", "Sample numbers, not real market data", True,
                      (("Price", "$1.23"), ("Market cap", "$45M"), ("24h volume", "$2.1M")),
                      [1, 1.02, 0.99, 1.05, 1.04, 1.1, 1.08, 1.15, 1.13, 1.23], "Sample")
        if sample:
            send("🎨 Design preview (sample only)", chat=target, photo=sample)
    elif failed and OWNER and now - state.get("warned", 0) > 6 * 3600:
        send("⚠️ Ton Radar problem: " + ", ".join(failed) + " failed. Check GitHub Actions.", chat=OWNER)
        state["warned"] = now
        save()
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()
