"""Local proof for Arus Tenang: split-half MPPM(gamma=10) backtest.

Fetches 3y daily bars (Yahoo chart API) for the 20-name universe, then
simulates, with no lookahead (basket chosen from bars before day t):
  - long close-to-close (extended-hours entry approximating prev close)
  - long open-to-close (market entry at the open)
  - short open-to-close
at several gross levels and 1bp/side costs. Basket: top 12 by
60d momentum per unit 20d vol, inverse-vol weights, mom > -2%.

MPPM(gamma=10), 252d/yr: -(252/9) * ln(mean((1+r)^-9)).
"""
import json, math, statistics, urllib.request

UNIVERSE = ["SPY", "QQQ", "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META",
            "BRK-B", "JPM", "XOM", "UNH", "V", "MA", "COST", "HD",
            "PG", "JNJ", "WMT", "AVGO"]


def fetch(sym):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=3y&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    doc = json.loads(urllib.request.urlopen(req, timeout=30).read())
    res = doc["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    return {t: (q["open"][i], q["close"][i])
            for i, t in enumerate(res["timestamp"])
            if q["open"][i] and q["close"][i]}


def mppm(rets):
    return -(252 / 9) * math.log(sum((1 + r) ** -9 for r in rets) / len(rets))


def report(name, rets):
    h = len(rets) // 2
    eq = math.prod(1 + r for r in rets) - 1
    print(f"{name:34s} n={len(rets)} tot={eq:+.2%} mean={statistics.mean(rets)*100:+.3f}%/d "
          f"sd={statistics.pstdev(rets)*100:.3f}%/d MPPM={mppm(rets):+.3f} "
          f"h1={mppm(rets[:h]):+.3f} h2={mppm(rets[h:]):+.3f} "
          f"win={sum(r > 0 for r in rets)/len(rets):.1%}")


def simulate(data, dates, gross, mode, cost_bps=1.0):
    rets = []
    for idx in range(62, len(dates)):
        t, prev = dates[idx], dates[idx - 1]
        rows = []
        for s in UNIVERSE:
            closes = [data[s][dates[j]][1] for j in range(idx - 61, idx)]
            mom = closes[-1] / closes[0] - 1
            lr = [math.log(closes[i] / closes[i - 1])
                  for i in range(len(closes) - 20, len(closes))]
            vol = math.sqrt(sum(x * x for x in lr) / len(lr)) or 0.01
            rows.append((s, mom, vol))
        rows.sort(key=lambda r: r[1] / r[2], reverse=True)
        picked = [r for r in rows[:12] if r[1] > -0.02]
        inv = {r[0]: 1 / r[2] for r in picked}
        tot = sum(inv.values())
        r = 0.0
        for s, _, _ in picked:
            o, c = data[s][t]
            pc = data[s][prev][1]
            rr = {"cc": c / pc - 1, "oc": c / o - 1, "short": -(c / o - 1)}[mode]
            r += inv[s] / tot * rr
        rets.append(gross * r - 2 * cost_bps / 10000 * gross)
    return rets


if __name__ == "__main__":
    data = {s: fetch(s) for s in UNIVERSE}
    dates = sorted(set.intersection(*[set(v) for v in data.values()]))
    print("trading days:", len(dates))
    for mode in ("cc", "oc", "short"):
        for gross in (0.3, 0.5, 0.7, 1.0):
            report(f"{mode} gross={gross} cost=1bp",
                   simulate(data, dates, gross, mode))
    report("cc gross=0.5 cost=2bp", simulate(data, dates, 0.5, "cc", 2.0))
    chosen = simulate(data, dates, 0.5, "cc")
    report("chosen cc g=0.5 last120d", chosen[-120:])
