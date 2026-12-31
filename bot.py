import json, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, timezone

# ---- settings you can change ----
MOVE_1H = 5.0            # coin alert: % move in 1 hour
MIN_CAP, MIN_VOL = 500_000, 100_000
ALWAYS = {"the-open-network", "notcoin", "catizen", "dogs-2", "hamster-kombat"}
LEVELS = [(400, "🌕 5x+"), (200, "🔥 3x"), (100, "🚀 2x")]   # DEX, 24h
DEX_LIQ, DEX_VOL, DEX_TRADES, DEX_AGE_DAYS = 5_000, 25_000, 200, 1
TINY_POOL = 25_000
MAX_POSTS = 10           # per run
STATE = "state.json"

CG = "https://api.coingecko.com/api/v3"
GT = "https://api.geckoterminal.com/api/v2/networks/ton"
now = time.time()
posted = 0

def get(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "ton-radar", **(headers or {})})
    for attempt in (1, 2, 3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except Exception:
            if attempt == 3:
                raise
            time.sleep(10 * attempt)

def cg(path, **params):
    return get(f"{CG}{path}?{urllib.parse.urlencode(params)}",
               {"x-cg-demo-api-key": os.environ["CG_KEY"]})

def send(text):
    body = urllib.parse.urlencode({"chat_id": os.environ["CHANNEL"], "text": text,
                                   "disable_web_page_preview": "true"}).encode()
    try:
        urllib.request.urlopen(
            f"https://api.telegram.org/bot{os.environ['BOT_TOKEN']}/sendMessage",
            data=body, timeout=30)
    except urllib.error.HTTPError as e:
        # never print the URL: it contains the token
        raise RuntimeError(f"Telegram refused: {e.read().decode()}") from None

def post(text):
    global posted
    if posted >= MAX_POSTS:
        return False
    send(text)
    posted += 1
    time.sleep(1)
    return True

def ton_only_ids(state):
    """Coins that exist only on TON. Refreshed once a day."""
    if now - state.get("ids_time", 0) > 86400:
        coins = cg("/coins/list", include_platform="true")
        state["ids"] = [c["id"] for c in coins
                        if set(c.get("platforms") or {}) == {"the-open-network"}]
        state["ids_time"] = now
    return set(state["ids"]) | ALWAYS

def coin_alerts(state):
    allowed = ton_only_ids(state)
    rows = cg("/coins/markets", vs_currency="usd", category="ton-ecosystem",
              order="market_cap_desc", per_page=250, price_change_percentage="1h")
    sent = state.setdefault("coins", {})
    for c in rows:
        cid, name = c["id"], c["name"]
        change = c.get("price_change_percentage_1h_in_currency")
        price = c.get("current_price")
        if cid not in allowed or change is None or not price:
            continue
        if any(w in name.lower() for w in ("staked", "wrapped", "bridged", "usd")):
            continue
        if cid != "the-open-network" and ((c.get("market_cap") or 0) < MIN_CAP
                                          or (c.get("total_volume") or 0) < MIN_VOL):
            continue
        if abs(change) < MOVE_1H or now - sent.get(cid, 0) < 3600:
            continue
        head = "🟢 JUST IN" if change > 0 else "🔴 JUST IN"
        word = "up" if change > 0 else "down"
        if post(f"{head}: {name} ${c['symbol'].upper()} {word} {abs(change):.1f}% in 1 hour\n"
                                f"Price: ${f'{price:.10f}'.rstrip('0').rstrip('.')}\n\n"
                f"Verify: https://www.coingecko.com/en/coins/{cid}\n"
                f"Data: CoinGecko · Not financial advice"):
            sent[cid] = now

def second_check(address):
    """24h change from DEX Screener, or None if it has no answer."""
    try:
        data = get(f"https://api.dexscreener.com/latest/dex/pairs/ton/{address}")
        return float(data["pairs"][0]["priceChange"]["h24"])
    except Exception:
        return None

def dex_alerts(state):
    urls = [f"{GT}/pools?page={p}&sort=h24_volume_usd_desc" for p in range(1, 5)]
    urls.append(f"{GT}/trending_pools")
    pools = {}
    for url in urls:
        for p in get(url)["data"]:
            pools[p["attributes"]["address"]] = p
        time.sleep(3)
    sent = state.setdefault("dex", {})
    # forget alerts older than 24 hours
    for k in [k for k, v in sent.items() if now - v["time"] > 86400]:
        del sent[k]
    for address, p in pools.items():
        a = p["attributes"]
        change = float((a.get("price_change_percentage") or {}).get("h24") or 0)
        volume = float((a.get("volume_usd") or {}).get("h24") or 0)
        liquidity = float(a.get("reserve_in_usd") or 0)
        tx = (a.get("transactions") or {}).get("h24") or {}
        trades = (tx.get("buys") or 0) + (tx.get("sells") or 0)
        created = a.get("pool_created_at")
        if not created:
            continue
        age = now - datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp()
        level = next(((n, label) for n, label in LEVELS if change >= n), None)
        if (not level or liquidity < DEX_LIQ or volume < DEX_VOL
                or trades < DEX_TRADES or age < DEX_AGE_DAYS * 86400):
            continue
        token = p["relationships"]["base_token"]["data"]["id"]
        if sent.get(token, {}).get("level", 0) >= level[0]:
            continue
        other = second_check(address)
        if other is not None and other < 70:
            print("Sources disagree, skipped:", a["name"], change, other)
            continue
        warning = "⚠️ Tiny pool, very high risk" if liquidity < TINY_POOL else "⚠️ High risk"
        single = "\n(one source only)" if other is None else ""
        if post(f"{level[1]} DEX SPIKE: {a['name']} +{change:.0f}% in 24h\n"
                f"Volume: ${volume:,.0f} · Liquidity: ${liquidity:,.0f}{single}\n"
                f"{warning}\n\n"
                f"Verify: https://www.geckoterminal.com/ton/pools/{address}\n"
                f"Data: GeckoTerminal · Not financial advice"):
            sent[token] = {"level": level[0], "time": now}

def main():
    state = {}
    if os.path.exists(STATE):
        with open(STATE) as f:
            state = json.load(f)
    if os.environ.get("TEST") == "true":
        send(f"✅ Ton Radar test OK ({datetime.now(timezone.utc):%H:%M} UTC)")
    failed = False
    for job in (coin_alerts, dex_alerts):
        try:
            job(state)
        except Exception as e:
            print(f"{job.__name__} failed: {e}")
            failed = True
        with open(STATE, "w") as f:
            json.dump(state, f)
    print("Posted", posted, "alerts")
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()
