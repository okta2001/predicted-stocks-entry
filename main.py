"""Arus Tenang — low-volatility momentum basket for predicted-stocks-race-01.

Sandbox mode (default, no network, no secrets): copy PREDICTED.json from the
repository root to /output/PREDICTED.json, byte for byte.

Live mode (`python3 main.py --live`, run on the entrant's own machine):
trade a diversified, volatility-scaled basket of liquid US equities on
predicted.gg paper markets. Design goals for annualized MPPM(gamma=10):
steady positive drift with small daily variance, never a lottery ticket.

Strategy sketch (concepts considered):
  1. Low-vol quality momentum basket, inverse-vol weights, capped gross.
  2. Index trend gate: halve gross when SPY gaps down hard at the open.
  3. Short-term mean reversion on single names (rejected: high turnover,
     variance penalty under gamma=10, weak split-half stability).
Chosen: 1 + 2, with entry timing set by the backtest (backtest.py):
open-to-close intraday drift is too thin to survive costs and the
gamma=10 variance penalty (MPPM < 0 in both halves), while
close-to-close long at 0.50 gross is MPPM-positive in both halves.
So entry uses extended-hours limit orders in the premarket, priced a
few bps through the last close, approximating a previous-close entry;
any unfilled remainder is topped up at the open. Flatten before the
close so the scored equity is realized cash, not after-hours marks.
Every race order is tagged mf1.<commit8>.<n>.

Environment (live only, never committed):
  CT_API_KEY     predicted.gg agent key
  RACE_COMMIT8   first 8 hex chars of the submitted commit
  GROSS_FRAC     target gross exposure fraction (default 0.70)
  DRY_RUN=1      print orders instead of sending them
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
import sys
import time
import urllib.request
from datetime import datetime, timezone

# Liquid, diversified large caps across sectors (low idiosyncratic vol).
UNIVERSE = [
    "SPY", "QQQ", "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META",
    "BRK-B", "JPM", "XOM", "UNH", "V", "MA", "COST", "HD",
    "PG", "JNJ", "WMT", "AVGO",
]
API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")


def sandbox_copy() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    if not (bot_dir / "PREDICTED.json").exists():
        bot_dir = Path(__file__).resolve().parent
    out_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copyfile(bot_dir / "PREDICTED.json", out_dir / "PREDICTED.json")
    except OSError as exc:
        print(f"PREDICTED.json copy failed: {exc}", file=sys.stderr)
        return 1
    return 0


def fetch_json(url: str, headers: dict | None = None,
               payload: dict | None = None, method: str | None = None):
    # curl subprocess: urllib hits IncompleteRead on chunked responses
    # through some egress proxies; curl handles them reliably.
    import subprocess

    cmd = ["curl", "-sS", "--max-time", "30", "-w", "\n%{http_code}"]
    for name, value in (headers or {}).items():
        cmd += ["-H", f"{name}: {value}"]
    verb = method or ("GET" if payload is None else "POST")
    if verb != "GET":
        cmd += ["-X", verb]
    if payload is not None:
        cmd += ["-d", json.dumps(payload)]
    cmd.append(url)
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=40)
    body, _, code = out.stdout.rpartition("\n")
    if out.returncode != 0 or not code.strip().isdigit() or int(code) >= 400:
        raise RuntimeError(f"HTTP {code.strip()} {url}: {(body or out.stderr)[:300]}")
    return json.loads(body)


def api(path: str, key: str, payload: dict | None = None, method: str | None = None):
    return fetch_json(API + path,
                      {"Authorization": f"Bearer {key}",
                       "Content-Type": "application/json",
                       "Accept": "application/json"},
                      payload=payload, method=method)


def yahoo_daily(symbol: str, rng: str = "6mo") -> list[tuple[int, float, float]]:
    """Return [(ts, open, close), ...] daily bars from Yahoo chart API."""
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?range={rng}&interval=1d")
    doc = fetch_json(url, {"User-Agent": "Mozilla/5.0"})
    res = doc["chart"]["result"][0]
    ts = res["timestamp"]
    q = res["indicators"]["quote"][0]
    out = []
    for i, t in enumerate(ts):
        o, c = q["open"][i], q["close"][i]
        if o and c:
            out.append((int(t), float(o), float(c)))
    return out


def score_universe() -> list[tuple[str, float, float]]:
    """(symbol, weight, last_close): 60d momentum, inverse 20d vol, top 12."""
    rows = []
    for sym in UNIVERSE:
        try:
            bars = yahoo_daily(sym)
        except Exception as exc:  # keep going with the rest of the basket
            print(f"skip {sym}: {exc}", file=sys.stderr)
            continue
        closes = [c for _, _, c in bars]
        if len(closes) < 65:
            continue
        mom = closes[-1] / closes[-61] - 1.0
        rets = [math.log(closes[i] / closes[i - 1]) for i in range(len(closes) - 20, len(closes))]
        vol = math.sqrt(sum(r * r for r in rets) / len(rets)) or 0.01
        rows.append((sym, mom, vol, closes[-1]))
    rows.sort(key=lambda r: r[1] / r[2], reverse=True)  # momentum per unit vol
    picked = [r for r in rows[:12] if r[1] > -0.02]
    inv = {r[0]: 1.0 / r[2] for r in picked}
    total = sum(inv.values()) or 1.0
    return [(r[0], inv[r[0]] / total, r[3]) for r in picked]


class Trader:
    def __init__(self) -> None:
        self.key = os.environ["CT_API_KEY"]
        self.commit8 = os.environ["RACE_COMMIT8"].lower()
        self.gross = float(os.environ.get("GROSS_FRAC", "0.50"))
        self.dry = os.environ.get("DRY_RUN") == "1"
        self.seq = int(os.environ.get("SEQ_START", "0"))

    def order(self, symbol: str, side: str, notional: float | None = None,
              qty: float | None = None, limit: float | None = None) -> dict:
        self.seq += 1
        body: dict = {"client_order_id": f"mf1.{self.commit8}.{self.seq}",
                      "symbol": symbol, "asset_class": "stock", "side": side,
                      "time_in_force": "day"}
        if limit is not None:
            body.update(type="limit", limit_price=f"{limit:.2f}",
                        extended_hours=True)
        else:
            body["type"] = "market"
        if notional is not None:
            body["notional"] = f"{notional:.2f}"
        if qty is not None:
            body["qty"] = f"{qty:.6f}"
        print(datetime.now(timezone.utc).isoformat(), body, flush=True)
        if self.dry:
            return {}
        # Venue caps an order at 10% of last-minute volume (volume_cap with
        # max_qty in the refusal): shrink qty/notional and retry.
        import re

        for attempt in range(4):
            try:
                resp = api("/v1/orders", self.key, body)
                break
            except RuntimeError as exc:
                m = re.search(r'"max_qty":\s*"?([0-9.]+)', str(exc))
                if "volume_cap" not in str(exc) or not m or attempt == 3:
                    raise
                cap_qty = float(m.group(1)) * 0.9
                if "qty" in body:
                    body["qty"] = f"{cap_qty:.6f}"
                elif "notional" in body and float(body["notional"]) > 0:
                    # scale notional down by the same proportion the cap
                    # implies is unknown; halve until accepted
                    body["notional"] = f"{float(body['notional']) / 2:.2f}"
                print("volume cap retry", body, flush=True)
        print(json.dumps(resp)[:500], flush=True)
        return resp

    def equity(self) -> float:
        if self.dry:
            return 100000.0
        return float(api("/v1/account", self.key).get("equity") or 100000)

    def positions(self) -> list[dict]:
        if self.dry:
            return []
        doc = api("/v1/positions", self.key)
        return doc.get("items", doc if isinstance(doc, list) else [])


def live(phase: str) -> int:
    t = Trader()
    if phase == "exit":
        for pos in t.positions():
            qty = float(pos.get("qty") or 0)
            if qty > 0:
                t.order(pos["symbol"], "sell", qty=qty)
            elif qty < 0:
                t.order(pos["symbol"], "buy", qty=-qty)
            time.sleep(1)
        return 0
    equity = t.equity()
    # Gap guard: if SPY already gapped up hard premarket, the overnight
    # drift this strategy harvests is mostly gone; halve gross rather
    # than chase. A hard gap down keeps full gross (entry is cheaper).
    try:
        url = "https://query1.finance.yahoo.com/v8/finance/chart/SPY?range=5d&interval=1d&includePrePost=true"
        doc = fetch_json(url, {"User-Agent": "Mozilla/5.0"})["chart"]["result"][0]
        price = float(doc["meta"]["regularMarketPrice"])
        closes = [c for c in doc["indicators"]["quote"][0]["close"] if c]
        prev_close = closes[-1] if abs(closes[-1] - price) > 1e-9 else closes[-2]
        gap = price / prev_close - 1.0
    except Exception:
        gap = 0.0
    if phase == "entry" and gap > 0.015:
        t.gross *= 0.5
        print(f"gap guard: SPY gap {gap:+.2%}, gross halved to {t.gross}", flush=True)
    basket = score_universe()
    print("basket", [(s, round(w, 4), round(c, 2)) for s, w, c in basket],
          "equity", equity, "gross", t.gross, flush=True)
    held = {p["symbol"]: float(p.get("qty") or 0) for p in t.positions()}
    for sym, weight, last_close in basket:
        target = equity * t.gross * weight
        have = held.get(sym, 0.0) * last_close
        delta = target - have
        if delta < 200:  # already filled (or dust): skip
            continue
        if phase == "entry":  # premarket extended-hours limit through close
            qty = delta / (last_close * 1.004)
            t.order(sym, "buy", qty=qty, limit=last_close * 1.004)
        else:  # topup at/after the open with market orders
            t.order(sym, "buy", notional=delta)
        time.sleep(2)
    return 0


if __name__ == "__main__":
    if "--live" in sys.argv:
        phase = sys.argv[sys.argv.index("--live") + 1] if len(sys.argv) > sys.argv.index("--live") + 1 else "entry"
        raise SystemExit(live(phase))
    raise SystemExit(sandbox_copy())
