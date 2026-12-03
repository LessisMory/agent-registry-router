"""
Margin engine for a fictional clearing account (pure Python, no AWS, no LLM).

Initial margin (IM) uses a simplified SPAN-style method:
  * For each underlying, reprice every position under 16 scenarios: price moves of 0, +-1/3, +-2/3, +-3/3
    of the price scan range, each with volatility up and down, plus two extreme moves (+-2x the range,
    volatility unchanged) of which only 35% of the loss counts.
  * Scan risk = the worst scenario loss (never below 0). Positions on the same underlying offset each other.
  * Requirement = max(scan risk, short option minimum). Underlyings are summed (no cross-underlying credit).
Collateral is valued after haircuts. Margin call = IM - collateral after haircuts, if positive.
Variation margin = mark-to-market P&L of yesterday's positions from yesterday's close to today.

All option prices come from a pricer (see pricer.py): the bs-option-pricer MCP tool, or the same math locally.
Parameters are illustrative; this is not any clearing house's actual model.
"""

from __future__ import annotations

from datetime import date as _date

SCENARIOS = [  # (number, price move as a fraction of the scan range, vol direction, share of loss counted)
    (1, 0.0, +1, 1.0), (2, 0.0, -1, 1.0),
    (3, 1 / 3, +1, 1.0), (4, 1 / 3, -1, 1.0), (5, -1 / 3, +1, 1.0), (6, -1 / 3, -1, 1.0),
    (7, 2 / 3, +1, 1.0), (8, 2 / 3, -1, 1.0), (9, -2 / 3, +1, 1.0), (10, -2 / 3, -1, 1.0),
    (11, 1.0, +1, 1.0), (12, 1.0, -1, 1.0), (13, -1.0, +1, 1.0), (14, -1.0, -1, 1.0),
    (15, "extreme_up", 0, "cover"), (16, "extreme_down", 0, "cover"),
]
OPTION_TYPES = ("call", "put")


def r2(x: float) -> float:
    return round(float(x), 2)


class MarginEngine:
    def __init__(self, account: dict, pricer):
        self.acct = account
        self.pricer = pricer
        self.mult = account["contract_multiplier"]
        self.params = account["margin_parameters"]

    # ------------------------------------------------------------------ helpers
    def day(self, which: str) -> dict:
        if which not in self.acct["days"]:
            raise ValueError(f"day must be one of {list(self.acct['days'])}")
        return self.acct["days"][which]

    @staticmethod
    def years(valuation_date: str, expiry: str) -> float:
        days = (_date.fromisoformat(expiry) - _date.fromisoformat(valuation_date)).days
        if days <= 0:
            raise ValueError(f"option expired or expiring on {expiry}")
        return days / 365.0

    def _units(self, pos: dict) -> float:
        return pos["quantity"] * (1 if pos["type"] == "stock" else self.mult)

    def _args(self, pos, mkt, val_date, spot, vol):
        return {"option_type": pos["type"], "spot": spot, "strike": pos["strike"],
                "years_to_expiry": self.years(val_date, pos["expiry"]), "rate": self.acct["rate"],
                "volatility": max(vol, 0.01), "dividend_yield": mkt[pos["underlying"]]["dividend_yield"]}

    def _scenario_moves(self, und: str, mkt: dict):
        p = self.params["by_underlying"][und]
        s0, v0 = mkt[und]["spot"], mkt[und]["volatility"]
        psr, vsr = p["price_scan_range_pct"], p["vol_scan_range_pts"]
        ext, cover = self.params["extreme_move_multiple"], self.params["extreme_move_cover"]
        out = []
        for n, frac, vdir, share in SCENARIOS:
            if frac == "extreme_up":
                frac, share = ext, cover
            elif frac == "extreme_down":
                frac, share = -ext, cover
            vol_txt = {1: f"vol +{vsr * 100:g} pts", -1: f"vol -{vsr * 100:g} pts", 0: "vol unchanged"}[vdir]
            label = f"#{n}: price {frac * psr * 100:+.0f}%, {vol_txt}" + (f" ({share:.0%} of loss counted)" if share < 1 else "")
            out.append({"n": n, "spot": s0 * (1 + frac * psr), "vol": v0 + vdir * vsr, "share": share, "label": label})
        return out

    def _values(self, positions, mkt, val_date, states):
        """Value every position under every state {und: (spot, vol)}. One batched pricer call."""
        reqs, index = [], []
        for si, st in enumerate(states):
            for pi, pos in enumerate(positions):
                if pos["type"] in OPTION_TYPES:
                    spot, vol = st[pos["underlying"]]
                    reqs.append(self._args(pos, mkt, val_date, spot, vol))
                    index.append((si, pi))
        prices = self.pricer.price_many(reqs)
        vals = [[None] * len(positions) for _ in states]
        for (si, pi), pr in zip(index, prices):
            vals[si][pi] = pr["price"]
        for si, st in enumerate(states):
            for pi, pos in enumerate(positions):
                if pos["type"] == "stock":
                    vals[si][pi] = st[pos["underlying"]][0]
        return vals  # per-unit values

    # ------------------------------------------------------------------ core calculations
    def compute_im(self, positions: list, mkt: dict, val_date: str) -> dict:
        unds = sorted({p["underlying"] for p in positions})
        base = {u: (mkt[u]["spot"], mkt[u]["volatility"]) for u in mkt}
        moves = {u: self._scenario_moves(u, mkt) for u in unds}
        states = [base] + [{**base, **{u: (moves[u][k]["spot"], moves[u][k]["vol"]) for u in unds}}
                           for k in range(len(SCENARIOS))]
        vals = self._values(positions, mkt, val_date, states)
        somc_rate = self.params["short_option_minimum_per_contract"]
        by_und, total = {}, 0.0
        for u in unds:
            idx = [i for i, p in enumerate(positions) if p["underlying"] == u]
            scen = []
            for k, mv in enumerate(moves[u]):
                pnl_by_pos = {positions[i]["id"]: self._units(positions[i]) * (vals[k + 1][i] - vals[0][i]) for i in idx}
                loss = -sum(pnl_by_pos.values()) * mv["share"]
                scen.append({"label": mv["label"], "loss": loss, "pnl_by_position": pnl_by_pos})
            worst = max(scen, key=lambda s: s["loss"])
            scan = max(worst["loss"], 0.0)
            short_contracts = sum(-positions[i]["quantity"] for i in idx
                                  if positions[i]["type"] in OPTION_TYPES and positions[i]["quantity"] < 0)
            somc = short_contracts * somc_rate
            req = max(scan, somc)
            total += req
            by_und[u] = {
                "requirement": r2(req),
                "binding": "scan risk" if scan >= somc else "short option minimum",
                "scan_risk": r2(scan), "short_option_minimum": r2(somc),
                "worst_scenario": worst["label"],
                "worst_scenario_pnl_by_position": {k: r2(v) for k, v in worst["pnl_by_position"].items()},
                "scenario_losses": {s["label"]: r2(s["loss"]) for s in scen},
            }
        return {"total_initial_margin": r2(total), "by_underlying": by_und}

    def collateral_value(self, collateral: list, mkt: dict) -> dict:
        items, gross, adj = [], 0.0, 0.0
        for c in collateral:
            mv = c["shares"] * mkt[c["underlying"]]["spot"] if c["kind"] == "equity" else c["market_value"]
            a = mv * (1 - c["haircut"])
            gross, adj = gross + mv, adj + a
            items.append({"id": c["id"], "asset": c["asset"], "market_value": r2(mv),
                          "haircut": c["haircut"], "value_after_haircut": r2(a)})
        return {"items": items, "market_value": r2(gross), "value_after_haircut": r2(adj)}

    def portfolio_value(self, positions: list, mkt: dict, val_date: str) -> float:
        base = {u: (mkt[u]["spot"], mkt[u]["volatility"]) for u in mkt}
        vals = self._values(positions, mkt, val_date, [base])[0]
        return sum(self._units(p) * v for p, v in zip(positions, vals))

    # ------------------------------------------------------------------ tools for the LLM
    def get_account(self, day: str = "today") -> dict:
        d = self.day(day)
        return {"account_id": self.acct["account_id"], "day": day, "date": d["date"],
                "contract_multiplier": self.mult, "market": d["market"], "positions": d["positions"],
                "collateral": d["collateral"], "note": "synthetic demo data; quantity < 0 = short"}

    def initial_margin(self, day: str = "today") -> dict:
        d = self.day(day)
        im = self.compute_im(d["positions"], d["market"], d["date"])
        for v in im["by_underlying"].values():
            v.pop("scenario_losses")
        return {"day": day, "date": d["date"], **im, "method": self.params["method"]}

    def margin_call(self, day: str = "today") -> dict:
        d = self.day(day)
        im = self.compute_im(d["positions"], d["market"], d["date"])["total_initial_margin"]
        coll = self.collateral_value(d["collateral"], d["market"])
        excess = coll["value_after_haircut"] - im
        out = {"day": day, "date": d["date"], "initial_margin": im, "collateral": coll,
               "excess_or_deficit": r2(excess), "margin_call": r2(max(0.0, -excess)),
               "status": "margin call" if excess < 0 else "fully collateralised"}
        if day == "today":
            prev = self.day("previous")
            v0 = self.portfolio_value(prev["positions"], prev["market"], prev["date"])
            v1 = self.portfolio_value(prev["positions"], d["market"], d["date"])
            out["variation_margin"] = {
                "mark_to_market_pnl": r2(v1 - v0),
                "direction": "account pays" if v1 < v0 else "account receives",
                "basis": "yesterday's positions, revalued from yesterday's close to today's close"}
        return out

    def explain_margin_change(self) -> dict:
        prev, today = self.day("previous"), self.day("today")
        mkt_spot_only = {u: {**prev["market"][u], "spot": today["market"][u]["spot"]} for u in today["market"]}
        steps = [
            ("start: yesterday's IM", prev["positions"], prev["market"], prev["date"]),
            ("new or changed positions", today["positions"], prev["market"], prev["date"]),
            ("one day of time passing", today["positions"], prev["market"], today["date"]),
            ("underlying price moves", today["positions"], mkt_spot_only, today["date"]),
            ("volatility changes", today["positions"], today["market"], today["date"]),
        ]
        ims = [self.compute_im(p, m, dt) for _, p, m, dt in steps]
        unds = sorted(set().union(*[im["by_underlying"] for im in ims]))
        req = lambda im, u: im["by_underlying"].get(u, {}).get("requirement", 0.0)
        attribution = []
        for i in range(1, len(steps)):
            ch = ims[i]["total_initial_margin"] - ims[i - 1]["total_initial_margin"]
            attribution.append({
                "step": steps[i][0],
                "change": r2(ch),
                "effect": f"{'increased' if ch > 0 else 'reduced'} initial margin by {abs(ch):,.2f}",
                "by_underlying": {u: r2(req(ims[i], u) - req(ims[i - 1], u)) for u in unds}})
        prev_ids = {p["id"]: p for p in prev["positions"]}
        new_or_changed = [p for p in today["positions"] if prev_ids.get(p["id"]) != p]
        c0 = self.collateral_value(prev["collateral"], prev["market"])["value_after_haircut"]
        c1 = self.collateral_value(today["collateral"], today["market"])["value_after_haircut"]
        im0, im1 = ims[0]["total_initial_margin"], ims[-1]["total_initial_margin"]
        by_und_change = {u: r2(req(ims[-1], u) - req(ims[0], u)) for u in unds}
        return {
            "initial_margin": {"previous": im0, "today": im1, "change": r2(im1 - im0)},
            "attribution_steps": attribution,
            "change_by_underlying": by_und_change,
            "new_or_changed_positions": new_or_changed,
            "market_moves": {u: {"spot": f"{prev['market'][u]['spot']} -> {today['market'][u]['spot']} "
                                         f"({(today['market'][u]['spot'] / prev['market'][u]['spot'] - 1) * 100:+.1f}%)",
                                 "volatility": f"{prev['market'][u]['volatility']:.0%} -> {today['market'][u]['volatility']:.0%}"}
                             for u in unds},
            "collateral_after_haircut": {"previous": c0, "today": c1, "change": r2(c1 - c0)},
            "drivers": {
                "steps_by_abs_change": [s["step"] for s in sorted(attribution, key=lambda s: -abs(s["change"]))],
                "underlyings_by_abs_change": sorted(by_und_change, key=lambda u: -abs(by_und_change[u])),
            },
            "method_note": "Sequential attribution in the order listed; a different order would split the change "
                           "slightly differently. Same model as initial_margin.",
        }

    def what_if_trade(self, underlying: str, option_type: str, quantity: int, strike: float | None = None,
                      expiry: str | None = None) -> dict:
        d = self.day("today")
        if underlying not in d["market"]:
            raise ValueError(f"unknown underlying '{underlying}' (known: {sorted(d['market'])})")
        if option_type not in OPTION_TYPES + ("stock",):
            raise ValueError("option_type must be call, put or stock")
        if not quantity:
            raise ValueError("quantity must be non-zero (negative = sell)")
        trade = {"id": "WHATIF", "underlying": underlying, "type": option_type, "quantity": int(quantity)}
        if option_type in OPTION_TYPES:
            if strike is None or expiry is None:
                raise ValueError("options need strike and expiry (YYYY-MM-DD)")
            trade.update(strike=float(strike), expiry=expiry)
            self.years(d["date"], expiry)
        before = self.compute_im(d["positions"], d["market"], d["date"])
        after = self.compute_im(d["positions"] + [trade], d["market"], d["date"])
        coll = self.collateral_value(d["collateral"], d["market"])["value_after_haircut"]
        after["by_underlying"][underlying].pop("scenario_losses")
        im0, im1 = before["total_initial_margin"], after["total_initial_margin"]
        return {"hypothetical_trade": trade, "initial_margin_before": im0, "initial_margin_after": im1,
                "incremental_margin": r2(im1 - im0),
                "margin_call_before": r2(max(0.0, im0 - coll)), "margin_call_after": r2(max(0.0, im1 - coll)),
                "underlying_requirement_after": after["by_underlying"][underlying],
                "note": "hypothetical; nothing is booked"}
