import csv, html, io, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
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
WHALE_USD = 500_000
TVL_MOVE, DEXVOL_MOVE = 10, 50          # DeFi, % in 1 day
GIFT_MOVE, GIFT_MIN_LOTS = 15, 20
MAX_PER_RUN, MAX_PER_DAY = 10, 40
NEWS_CHANNELS = {"toncoin": False, "tonblockchain": False,   # False = every post
                 "durov": True, "telegram": True,            # True = only TON related
                 "binance_announcements": True}
NEWS_WORDS = r"\b(TON|Toncoin|Gram|GRAM|Stars|gifts?|wallet|crypto|blockchain)\b"
LISTING_WORDS = r"\b(TON|Toncoin|GRAM|Gram|DOGS|CATI|HMSTR|Notcoin)\b"
STATE = "state.json"
# ===================================================================

CG = "https://api.coingecko.com/api/v3"
GT = "https://api.geckoterminal.com/api/v2/networks/ton"
TC = "https://toncenter.com/api/v3"
FOOT = "Not financial advice"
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

def send(text, chat=None, photo=None, **extra):
    fields = {"chat_id": chat or os.environ["CHANNEL"], **extra}
    if photo:
        return tg("sendPhoto", {**fields, "caption": text}, photo)
    return tg("sendMessage", {**fields, "text": text, "disable_web_page_preview": "true"})

def card(title, name, big, small, up=True):
    """Picture for an alert. Returns None if pictures are not available."""
    try:
        from PIL import Image, ImageDraw, ImageFont
        img = Image.new("RGB", (1080, 600), (7, 18, 38))
        d = ImageDraw.Draw(img)
        for r in (120, 220, 320):
            d.ellipse([930 - r, 110 - r, 930 + r, 110 + r], outline=(28, 74, 112), width=3)
        def text(y, s, size, colour):
            font = ImageFont.truetype("DejaVuSans-Bold.ttf", size)
            while d.textlength(s, font=font) > 960 and size > 24:
                size -= 4
                font = ImageFont.truetype("DejaVuSans-Bold.ttf", size)
            d.text((60, y), s, font=font, fill=colour)
        text(50, "TON RADAR", 40, (56, 189, 248))
        text(130, title, 36, (148, 163, 184))
        text(200, name, 80, (236, 254, 255))
        text(320, big, 140, (74, 222, 128) if up else (248, 113, 113))
        text(500, small, 40, (203, 213, 225))
        out = io.BytesIO()
        img.save(out, "PNG")
        return out.getvalue()
    except Exception as e:
        print("No picture:", e)
        return None

def post(text, photo=None):
    """Post an automatic alert, within the limits."""
    global posted
    today = f"{datetime.now(timezone.utc):%Y-%m-%d}"
    if state.get("day") != today:
        state["day"], state["day_count"] = today, 0
    if posted >= MAX_PER_RUN or state["day_count"] >= MAX_PER_DAY:
        return False
    send(text, photo=photo)
    posted += 1
    state["day_count"] += 1
    time.sleep(3)
    return True

def draft(text):
    """Send you a private draft with Approve / Reject buttons."""
    if not OWNER:
        return False
    pending = state.setdefault("pending", {})
    number = str(state.get("draft_no", 0) + 1)
    state["draft_no"] = int(number)
    buttons = {"inline_keyboard": [[{"text": "✅ Approve", "callback_data": "ok:" + number},
                                    {"text": "❌ Reject", "callback_data": "no:" + number}]]}
    send(text, chat=OWNER, reply_markup=json.dumps(buttons))
    pending[number] = text
    for old in list(pending)[:-50]:
        del pending[old]
    time.sleep(1)
    return True

def approvals():
    """Read your button presses, and answer /start with your ID."""
    updates = tg("getUpdates", {"offset": state.get("offset", 0)}).get("result", [])
    for u in updates:
        state["offset"] = u["update_id"] + 1
        message = u.get("message") or {}
        if message.get("text", "").startswith("/start"):
            send(f"Your OWNER_ID is: {message['from']['id']}", chat=message["chat"]["id"])
        click = u.get("callback_query")
        if not click or str(click["from"]["id"]) != OWNER:
            continue
        action, number = click["data"].split(":")
        text = state.get("pending", {}).pop(number, None)
        if text and action == "ok":
            send(text)
        for method, fields in (
            ("answerCallbackQuery", {"callback_query_id": click["id"]}),
            ("editMessageReplyMarkup", {"chat_id": click["message"]["chat"]["id"],
                                        "message_id": click["message"]["message_id"]})):
            try:
                tg(method, fields)
            except RuntimeError as e:
                print(e)   # old button presses cannot be answered

# ---------------- Coins ----------------
def money(x):
    return f"{x:.10f}".rstrip("0").rstrip(".")

def ton_only_ids():
    """Coins that exist only on TON. Refreshed once a day."""
    if now - state.get("ids_time", 0) > 86400:
        coins = cg("/coins/list", include_platform="true")
        state["ids"] = [c["id"] for c in coins
                        if set(c.get("platforms") or {}) == {"the-open-network"}]
        state["ids_time"] = now
    return set(state["ids"]) | ALWAYS

def coin_rows():
    allowed = ton_only_ids()
    rows = cg("/coins/markets", vs_currency="usd", category="ton-ecosystem",
              order="market_cap_desc", per_page=250, price_change_percentage="1h")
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
                    f"🆕 Now tracking: {c['name']} ${c['symbol'].upper()}\n"
                    f"https://www.coingecko.com/en/coins/{cid}\n⚠️ Higher risk · {FOOT}"):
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
        link = f"Verify: https://www.coingecko.com/en/coins/{cid}\nData: CoinGecko · {FOOT}"
        if cid == "the-open-network":
            state["gram_price"] = price
            round_levels(price, link)
        # new all-time high in the last hour
        when = c.get("ath_date")
        if when and now - datetime.fromisoformat(when.replace("Z", "+00:00")).timestamp() < 3600:
            if now - ath_sent.get(cid, 0) > 86400 and post(
                    f"🏆 NEW ALL-TIME HIGH: {name} ${sym}\nPrice: ${money(c['ath'])}\n\n{link}"):
                ath_sent[cid] = now
        change = c.get("price_change_percentage_1h_in_currency")
        if change is None or abs(change) < MOVE_1H or now - sent.get(cid, 0) < 3600:
            continue
        up = change > 0
        text = (f"{'🟢' if up else '🔴'} JUST IN: {name} ${sym} {'up' if up else 'down'} "
                f"{abs(change):.1f}% in 1 hour\nPrice: ${money(price)}\n\n{link}")
        if abs(change) >= SUSPECT_MOVE:
            ok = draft("⚠️ Very big move, please check before posting\n\n" + text)
        else:
            ok = post(text, card("MOVE IN 1 HOUR", f"{name} ${sym}", f"{change:+.1f}%",
                                 f"Price ${money(price)}", up))
        if ok:
            sent[cid] = now

def round_levels(price, link):
    level = int(price / GRAM_STEP)
    old = state.get("gram_level")
    state["gram_level"] = level
    if old is None or level == old or now - state.get("level_time", 0) < 6 * 3600:
        return
    up = level > old
    mark = (level if up else level + 1) * GRAM_STEP
    if post(f"💎 Gram {'breaks above' if up else 'falls below'} ${mark:.2f}\n"
            f"Price: ${money(price)}\n\n{link}"):
        state["level_time"] = now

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
        verify = f"Verify: https://www.geckoterminal.com/ton/pools/{address}\nData: GeckoTerminal · {FOOT}"
        liq_now[address] = liq

        # liquidity removed
        old = seen.get(address, 0)
        if old >= LIQ_MIN and liq <= old * (1 - LIQ_DROP):
            post(f"💧 LIQUIDITY REMOVED: {name}\nPool: ${old:,.0f} → ${liq:,.0f}\n"
                 f"⚠️ Possible scam sign, check before trading\n\n{verify}")

        if liq < DEX_LIQ or age < DEX_AGE_DAYS * 86400 or trades < DEX_TRADES:
            continue
        token = p["relationships"]["base_token"]["data"]["id"]

        # sudden volume
        key = "vol:" + token
        if (hour >= SPIKE_MIN and hour >= SPIKE_TIMES * volume / 24
                and now - sent.get(key, {}).get("time", 0) > 6 * 3600):
            if post(f"📊 VOLUME SPIKE: {name}\n${hour:,.0f} traded in the last hour\n\n{verify}"):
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
        single = "\n(one source only)" if other is None else ""
        if post(f"{level[1]} DEX SPIKE: {name} +{change:.0f}% in 24h\n"
                f"Volume: ${volume:,.0f} · Liquidity: ${liq:,.0f}{single}\n{warning}\n\n{verify}",
                card("DEX SPIKE IN 24 HOURS", name, f"+{change:.0f}%", warning.replace("⚠️ ", ""))):
            sent[token] = {"level": level[0], "time": now}
    state["liq"] = liq_now

# ---------------- Whales and staking ----------------
def whales():
    price = state.get("gram_price")
    if not price:
        return
    start = int(max(state.get("whale_time", now - 900), now - 1800))
    done = state.get("whale_ids", [])
    found = []

    def ask(kind, limit, offset):
        query = urllib.parse.urlencode({"action_type": kind, "start_utime": start,
                                        "limit": limit, "offset": offset})
        try:
            return get(f"{TC}/actions?{query}", {"X-API-Key": os.environ["TONCENTER_KEY"]})
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"TON Center {e.code}: {e.read().decode()[:120]}") from None

    def collect(data):
        for a in data.get("actions", []):
            d = a.get("details") or {}
            gram = int(d.get("value") or d.get("amount") or 0) / 1e9
            if a.get("success") and gram * price >= WHALE_USD and a["action_id"] not in done:
                found.append((gram, a, d, data.get("address_book", {})))

    for page in range(30):                 # newest transfers first
        try:
            data = ask("ton_transfer", 200, page * 200)
        except RuntimeError:
            if page == 0:
                raise
            break
        collect(data)
        if len(data.get("actions", [])) < 200:
            break
        time.sleep(1.2)
    else:
        print("Busy chain: only the newest transfers were checked")
    for kind in ("stake_deposit", "stake_withdrawal"):
        time.sleep(1.2)
        try:
            collect(ask(kind, 100, 0))
        except RuntimeError as e:
            print(e)

    def who(address, book):
        info = book.get(address) or {}
        friendly = info.get("user_friendly") or address or "?"
        return info.get("domain") or f"{friendly[:6]}…{friendly[-4:]}"

    for gram, a, d, book in sorted(found, key=lambda x: -x[0])[:3]:
        if a["action_id"] in done:
            continue
        usd = gram * price
        if a["type"] == "ton_transfer":
            if d.get("source") == d.get("destination"):
                continue
            head = "🐋 WHALE"
            line = f"From {who(d.get('source'), book)} to {who(d.get('destination'), book)}"
        else:
            head = "🔒 STAKED" if a["type"] == "stake_deposit" else "🔓 UNSTAKED"
            line = f"Pool {who(d.get('pool'), book)}"
        tx = urllib.parse.quote(a.get("trace_id", ""), safe="")
        if post(f"{head}: {gram:,.0f} $GRAM (${usd:,.0f})\n{line}\n\n"
                f"Verify: https://tonviewer.com/transaction/{tx}\nData: TON Center · {FOOT}"):
            done.append(a["action_id"])
    state["whale_time"], state["whale_ids"] = int(now) - 60, done[-200:]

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
                head = "🏦 LISTING" if listing else "📢 NEWS"
                draft(f"{head}: {headline}\n\nSource: https://t.me/{channel}/{n}")
        last[channel] = max(newest, last.get(channel, 0))
    if errors:
        raise RuntimeError("; ".join(errors))

# ---------------- DeFi and gifts (once a day) ----------------
def defi():
    if now - state.get("defi_time", 0) < 86400:
        return
    tvl = get("https://api.llama.fi/v2/historicalChainTvl/ton")
    change = (tvl[-1]["tvl"] / tvl[-2]["tvl"] - 1) * 100
    if abs(change) >= TVL_MOVE:
        post(f"🏦 TON DeFi: money locked {change:+.0f}% in 1 day, now ${tvl[-1]['tvl']:,.0f}\n\n"
             f"Data: DefiLlama · {FOOT}")
    volume = get("https://api.llama.fi/overview/dexs/ton?excludeTotalDataChart=true"
                 "&excludeTotalDataChartBreakdown=true")
    change = volume.get("change_1d")
    if change is not None and abs(change) >= DEXVOL_MOVE:
        post(f"🔄 TON DEX volume {change:+.0f}% in 1 day: ${volume['total24h']:,.0f}\n\n"
             f"Data: DefiLlama · {FOOT}")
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
    for change, name, old, new in sorted(moves, key=lambda m: -abs(m[0]))[:3]:
        post(f"🎁 GIFT FLOOR {'UP' if change > 0 else 'DOWN'}: {name} {change:+.0f}%\n"
             f"{old:g} → {new:g} GRAM ({days[1]})\n\n"
             f"Data: Telegram gifts floor prices, Baltic Assets (balticassets.eu), CC BY 4.0 · {FOOT}")
    state["gift_day"] = days[1]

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
    for job in (approvals, coins, dex, whales, network, news, defi, gifts):
        try:
            job()
            report.append(f"✅ {job.__name__}")
        except Exception as e:
            print(f"{job.__name__} failed: {e}")
            report.append(f"❌ {job.__name__}: {str(e)[:150]}")
            failed.append(job.__name__)
        save()
    print("\n".join(report))
    print("Posted", posted, "alerts")
    if test:
        note = "" if OWNER else "\nNews is off until you add OWNER_ID."
        send("Ton Radar check\n" + "\n".join(report) + note)
    elif failed and OWNER and now - state.get("warned", 0) > 6 * 3600:
        send("⚠️ Ton Radar problem: " + ", ".join(failed) + " failed. Check GitHub Actions.", chat=OWNER)
        state["warned"] = now
        save()
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()
