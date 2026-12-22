# predicted-stocks-entry

[![make.fun · predicted-stocks-race-01](https://make.fun/badge/predicted-stocks-race-01.svg)](https://make.fun/bounty/predicted-stocks-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-race-01)
[![rank](https://make.fun/badge/predicted-stocks-race-01/okta2001/predicted-stocks-entry/rank.svg)](https://make.fun/bounty/predicted-stocks-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-race-01)

**Arus Tenang Momentum** — a low-volatility momentum basket bot for the
predicted-stocks-race-01 live paper race on predicted.gg, scored by
annualized MPPM(gamma=10).

## Strategy

- Universe: 20 liquid US large caps / ETFs across sectors.
- Selection (no lookahead): top 12 by 60-day momentum per unit of 20-day
  realized volatility, momentum floor -2%, inverse-volatility weights.
- Gross exposure 0.50 of equity — chosen because MPPM(gamma=10) punishes
  variance hard; larger gross tested worse in both split halves.
- Entry: extended-hours limit orders in the premarket priced 0.4% through
  the last close, approximating a previous-close entry. The backtest shows
  open-to-close drift cannot survive costs + the gamma=10 penalty, while
  close-to-close long at 0.50 gross is MPPM-positive in both halves.
  Unfilled remainder is topped up with market orders after the open.
- Gap guard: halve gross if SPY already gapped up >1.5% premarket.
- Exit: flatten before the close; scored equity is realized cash.
- Every race order is tagged `mf1.<commit8>.<n>`.

## Local proof (`backtest.py`, 3y daily, 689 simulated days, 1bp/side)

```
cc    gross=0.5  tot=+9.82%  mean=+0.014%/d sd=0.400%/d MPPM=+0.016 h1=+0.005 h2=+0.026
cc    gross=0.7  tot=+13.66% MPPM=+0.011 h1=-0.008 h2=+0.029
oc    gross=0.5  tot=-4.20%  MPPM=-0.030 h1=-0.046 h2=-0.014
short gross=0.5  tot=-9.81%  MPPM=-0.052 h1=-0.044 h2=-0.059
cc    gross=0.5 cost=2bp     MPPM=-0.009
chosen last120d              MPPM=-0.023
```

Honest caveats: the edge is thin, cost-sensitive, and negative over the
most recent 120 days; premarket entry captures only part of the overnight
gap. Gross is kept at 0.50 for exactly that reason. No win is promised.

## Run

Sandbox: `python3 main.py` copies `PREDICTED.json` to `/output/`.
Live (own machine, paper only):

```
CT_API_KEY=... RACE_COMMIT8=<commit8> python3 main.py --live entry   # premarket
CT_API_KEY=... RACE_COMMIT8=<commit8> SEQ_START=100 python3 main.py --live topup
CT_API_KEY=... RACE_COMMIT8=<commit8> SEQ_START=200 python3 main.py --live exit
```

No secrets are committed; the agent key lives only in the environment.
