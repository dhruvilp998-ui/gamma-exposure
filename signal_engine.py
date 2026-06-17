import logging
import collections
from typing import Deque, Dict

import config

logger = logging.getLogger("GEX_Platform.SignalEngine")

# =============================================================================
# Signal Engine
# Generates BUY CE / BUY PE / NO TRADE signals from GEX + PCR + OI analytics.
# Produces confidence score, entry / SL / targets, and institutional commentary.
# =============================================================================


class SignalEngine:
    """
    Combines Gamma Exposure, Put-Call Ratio, and OI flow to generate
    directional trading signals with risk parameters.

    Signal Logic:
        BUY CE  → Spot > Gamma Flip  AND  Net GEX > 0  AND  PCR ≥ PCR_BULLISH
                   AND  Strong Put Support (bullish contrarian PCR)
                   AND  GEX trend rising/flat  AND  CE volume dominant

        BUY PE  → Spot < Gamma Flip  AND  Net GEX < 0  AND  PCR ≤ PCR_BEARISH
                   AND  Strong Call Resistance (bearish contrarian PCR)
                   AND  GEX trend falling/flat  AND  PE volume dominant

        NO TRADE → Any mixed / unclear condition
    """

    def __init__(self):
        # Rolling history per symbol (last 20 ticks) for trend analysis
        self.history: Dict[str, Deque] = {
            sym: collections.deque(maxlen=20)
            for sym in config.SUPPORTED_SYMBOLS
        }

    # ------------------------------------------------------------------
    # History Update
    # ------------------------------------------------------------------

    def update_history(self, symbol: str, gex_results: dict) -> None:
        """Append a GEX snapshot to the rolling history deque."""
        self.history[symbol].append({
            "spot_price":        gex_results["spot_price"],
            "net_gex":           gex_results["net_gex"],
            "total_call_gex":    gex_results["total_call_gex"],
            "total_put_gex":     gex_results["total_put_gex"],
            "gamma_flip_level":  gex_results["gamma_flip_level"],
            "positive_gamma_wall": gex_results["positive_gamma_wall"],
            "negative_gamma_wall": gex_results["negative_gamma_wall"],
            "pcr":               gex_results.get("pcr", 1.0),
            "max_pain":          gex_results.get("max_pain", 0.0),
            # Aggregate OI & volume for trend detection
            "total_ce_oi":  sum(s["ce"]["oi"]     for s in gex_results["strikes_data"]),
            "total_pe_oi":  sum(s["pe"]["oi"]     for s in gex_results["strikes_data"]),
            "total_ce_vol": sum(s["ce"]["volume"]  for s in gex_results["strikes_data"]),
            "total_pe_vol": sum(s["pe"]["volume"]  for s in gex_results["strikes_data"]),
        })

    # ------------------------------------------------------------------
    # Master Signal Generator
    # ------------------------------------------------------------------

    def generate_signal(self, symbol: str, gex_results: dict) -> dict:
        """
        Evaluate all indicators and return a complete signal package.

        Args:
            symbol:      'NIFTY' or 'BANKNIFTY'.
            gex_results: Dict returned by GammaEngine.process().

        Returns:
            dict with keys:
                symbol, signal, probability, entry, sl, target1, target2,
                risk_reward, ai_confidence, ai_explanation,
                pcr, max_pain, atm_strike, gamma_flip, regime
        """
        # 1. Update rolling history
        self.update_history(symbol, gex_results)

        hist = self.history[symbol]
        spot      = gex_results["spot_price"]
        flip      = gex_results["gamma_flip_level"]
        pos_wall  = gex_results["positive_gamma_wall"]
        neg_wall  = gex_results["negative_gamma_wall"]
        pcr       = gex_results.get("pcr", 1.0)
        net_gex   = gex_results["net_gex"]

        # 2. Compute Trend Indicators from History
        net_gex_trend   = "flat"
        oi_trend        = "stable"
        volume_surge    = False
        ce_vol_dominant = False
        pe_vol_dominant = False

        if len(hist) >= 2:
            prev = hist[-2]
            curr = hist[-1]

            # Net GEX directional trend
            gex_diff = curr["net_gex"] - prev["net_gex"]
            ref_gex  = abs(prev["net_gex"]) or 1.0
            if gex_diff > 0.02 * ref_gex:
                net_gex_trend = "rising"
            elif gex_diff < -0.02 * ref_gex:
                net_gex_trend = "falling"

            # OI build / unwind trend
            ce_oi_chg = curr["total_ce_oi"] - prev["total_ce_oi"]
            pe_oi_chg = curr["total_pe_oi"] - prev["total_pe_oi"]
            if ce_oi_chg > pe_oi_chg * 1.2:
                oi_trend = "call_building"
            elif pe_oi_chg > ce_oi_chg * 1.2:
                oi_trend = "put_building"
            elif ce_oi_chg < 0 and pe_oi_chg >= 0:
                oi_trend = "call_unwinding"
            elif pe_oi_chg < 0 and ce_oi_chg >= 0:
                oi_trend = "put_unwinding"

            # Volume surge: current tick > 15% above trailing average
            all_but_last = list(hist)[:-1]
            if all_but_last:
                avg_vol = sum(h["total_ce_vol"] + h["total_pe_vol"]
                              for h in all_but_last) / len(all_but_last)
                curr_vol    = curr["total_ce_vol"] + curr["total_pe_vol"]
                volume_surge = curr_vol > avg_vol * 1.15

            ce_vol_dominant = curr["total_ce_vol"] > curr["total_pe_vol"] * 1.2
            pe_vol_dominant = curr["total_pe_vol"] > curr["total_ce_vol"] * 1.2

        # 3. PCR Regime Classification
        pcr_bullish = pcr >= config.PCR_BULLISH_THRESHOLD   # contrarian bullish
        pcr_bearish = pcr <= config.PCR_BEARISH_THRESHOLD   # contrarian bearish
        pcr_neutral = not pcr_bullish and not pcr_bearish

        # 4. Core Signal Decision
        #    BUY CE: bullish regime — spot above flip, positive GEX, PCR bullish
        signal = "NO TRADE"

        buy_ce_conditions = (
            spot > flip                              # above gamma flip = positive regime
            and net_gex > 0                          # net dealer gamma positive
            and (pcr_bullish or pcr_neutral)         # PCR at least neutral
            and net_gex_trend in ("rising", "flat")  # GEX not deteriorating
            and (ce_vol_dominant or volume_surge)    # volume confirms direction
        )

        buy_pe_conditions = (
            spot < flip                              # below gamma flip = negative regime
            and net_gex < 0                          # net dealer gamma negative
            and (pcr_bearish or pcr_neutral)         # PCR at least neutral
            and net_gex_trend in ("falling", "flat") # GEX not recovering
            and (pe_vol_dominant or volume_surge)    # volume confirms direction
        )

        if buy_ce_conditions:
            signal = "BUY CE"
        elif buy_pe_conditions:
            signal = "BUY PE"

        # 5. Minimum volume gate — suppress noisy signals
        if signal != "NO TRADE":
            curr_total_vol = sum(
                s["ce"]["volume"] + s["pe"]["volume"]
                for s in gex_results["strikes_data"]
            )
            if curr_total_vol < config.MIN_VOLUME_CONFIRMATION:
                signal = "NO TRADE"

        # 6. Confidence Score (0–100)
        confidence = self._calculate_confidence(
            symbol, signal, gex_results, net_gex_trend, oi_trend,
            volume_surge, pcr_bullish, pcr_bearish
        )

        # 7. Trade Setup (Entry / SL / Targets)
        targets = self._calculate_targets_sl(symbol, signal, spot)

        # 8. Institutional AI Commentary
        explanation = self._generate_commentary(
            symbol, signal, confidence, spot, flip, pos_wall, neg_wall,
            net_gex_trend, oi_trend, volume_surge, pcr, gex_results
        )

        # 9. Regime flag
        regime = (
            "POSITIVE" if net_gex > 0 and spot > flip
            else "NEGATIVE" if net_gex < 0 and spot < flip
            else "NEUTRAL"
        )

        return {
            "symbol":       symbol,
            "signal":       signal,
            "probability":  confidence,
            "entry":        round(spot, 2),
            "sl":           round(targets["sl"], 2),
            "target1":      round(targets["target1"], 2),
            "target2":      round(targets["target2"], 2),
            "risk_reward":  round(targets["risk_reward"], 2),
            "ai_confidence":  confidence,
            "ai_explanation": explanation,
            # Market structure fields for dashboard
            "pcr":          pcr,
            "max_pain":     gex_results.get("max_pain", 0.0),
            "atm_strike":   gex_results.get("atm_strike", 0.0),
            "gamma_flip":   flip,
            "regime":       regime,
            "net_gex":      net_gex,
            "support":      gex_results.get("support", []),
            "resistance":   gex_results.get("resistance", []),
            "dealer_positioning": gex_results.get("dealer_positioning", {}),
        }

    # ------------------------------------------------------------------
    # Confidence Score
    # ------------------------------------------------------------------

    def _calculate_confidence(self, symbol: str, signal: str,
                               gex_results: dict, net_gex_trend: str,
                               oi_trend: str, volume_surge: bool,
                               pcr_bullish: bool, pcr_bearish: bool) -> int:
        """
        Score the signal from 0–100 based on factor weighting.

        Scoring table:
            Base (signal present)                   50 pts
            GEX distance from flip          up to   15 pts
            GEX trend confirmation          up to   10 pts
            OI build / unwind               up to   10 pts
            Volume surge                    up to   10 pts
            Wall proximity headroom         up to    5 pts
            PCR alignment                   up to   10 pts  (NEW)
            ─────────────────────────────────────────────────
            Maximum theoretical              =      110 → capped at 95
        """
        if signal == "NO TRADE":
            return 0

        score    = 50
        spot     = gex_results["spot_price"]
        flip     = gex_results["gamma_flip_level"]
        pos_wall = gex_results["positive_gamma_wall"]
        neg_wall = gex_results["negative_gamma_wall"]
        interval = config.SYMBOL_CONFIGS[symbol]["strike_interval"]

        # --- GEX distance from flip (up to 15 pts) ---
        dist_from_flip  = abs(spot - flip)
        gex_dist_score  = min(15, int((dist_from_flip / interval) * 15))
        score          += gex_dist_score

        # --- GEX trend alignment (up to 10 pts) ---
        if signal == "BUY CE" and net_gex_trend == "rising":
            score += 10
        elif signal == "BUY PE" and net_gex_trend == "falling":
            score += 10
        elif net_gex_trend == "flat":
            score += 3

        # --- OI alignment (up to 10 pts) ---
        if signal == "BUY CE" and oi_trend in ("call_building", "put_unwinding"):
            score += 10
        elif signal == "BUY PE" and oi_trend in ("put_building", "call_unwinding"):
            score += 10

        # --- Volume surge (up to 10 pts) ---
        if volume_surge:
            score += 10

        # --- Wall proximity headroom (up to 5 pts) ---
        if signal == "BUY CE":
            dist_to_wall = pos_wall - spot
            if dist_to_wall > interval or dist_to_wall < 0:
                score += 5
        elif signal == "BUY PE":
            dist_to_wall = spot - neg_wall
            if dist_to_wall > interval or dist_to_wall < 0:
                score += 5

        # --- PCR alignment (up to 10 pts) NEW ---
        if signal == "BUY CE" and pcr_bullish:
            score += 10
        elif signal == "BUY PE" and pcr_bearish:
            score += 10
        elif (signal == "BUY CE" and not pcr_bearish) or \
             (signal == "BUY PE" and not pcr_bullish):
            score += 4   # neutral PCR — partial credit

        return max(50, min(95, score))

    # ------------------------------------------------------------------
    # Risk Parameters
    # ------------------------------------------------------------------

    def _calculate_targets_sl(self, symbol: str,
                               signal: str, entry: float) -> dict:
        """
        Calculate Stop Loss, Target 1, and Target 2 based on configurable
        risk-reward ratios and symbol-specific risk units.

        Risk unit is defined in index points (one strike-interval equivalent):
            NIFTY      → 40 points  (≈ 80% of one strike interval)
            BANKNIFTY  → 100 points
        """
        risk = 40.0 if symbol == "NIFTY" else 100.0

        if signal == "BUY CE":
            sl = entry - risk
            t1 = entry + risk * config.RISK_REWARD_TARGET_1
            t2 = entry + risk * config.RISK_REWARD_TARGET_2
            rr = config.RISK_REWARD_TARGET_1
        elif signal == "BUY PE":
            sl = entry + risk
            t1 = entry - risk * config.RISK_REWARD_TARGET_1
            t2 = entry - risk * config.RISK_REWARD_TARGET_2
            rr = config.RISK_REWARD_TARGET_1
        else:
            sl = t1 = t2 = rr = 0.0

        return {"sl": sl, "target1": t1, "target2": t2, "risk_reward": rr}

    # ------------------------------------------------------------------
    # Institutional Commentary Generator
    # ------------------------------------------------------------------

    def _generate_commentary(self, symbol: str, signal: str, prob: int,
                              spot: float, flip: float, pos_wall: float,
                              neg_wall: float, gex_trend: str, oi_trend: str,
                              volume_surge: bool, pcr: float,
                              gex_results: dict) -> str:
        """
        Generate plain-English institutional-style commentary explaining the signal,
        incorporating GEX regime, PCR interpretation, dealer positioning,
        and key support/resistance levels.
        """
        dealer  = gex_results.get("dealer_positioning", {})
        max_pain = gex_results.get("max_pain", 0.0)
        pcr_regime = (
            f"PCR at {pcr:.2f} — above the bullish threshold of "
            f"{config.PCR_BULLISH_THRESHOLD}, indicating heavy put-writing and "
            "contrarian bullish institutional positioning."
            if pcr >= config.PCR_BULLISH_THRESHOLD
            else
            f"PCR at {pcr:.2f} — below the bearish threshold of "
            f"{config.PCR_BEARISH_THRESHOLD}, indicating call-heavy flow and "
            "contrarian bearish skew."
            if pcr <= config.PCR_BEARISH_THRESHOLD
            else
            f"PCR at {pcr:.2f} — balanced and neutral."
        )

        if signal == "NO TRADE":
            return (
                f"{symbol} is in a consolidated phase. Spot ({spot:,.2f}) is "
                f"hovering near the Gamma Flip Level ({flip:,.2f}). "
                f"Dealer positioning: {dealer.get('positioning', 'Neutral')}. "
                f"{pcr_regime} Max Pain is at {max_pain:,.0f}. "
                "No high-conviction directional bias — wait for clearer GEX divergence."
            )

        trend_desc = {
            "rising":  "rising, reflecting active call accumulation",
            "falling": "falling, confirming put-buying pressure",
            "flat":    "stable in the current zone",
        }.get(gex_trend, "stable")

        oi_desc = {
            "call_building":  "Call OI is building — participants are writing calls "
                              "above spot, reinforcing resistance ceilings.",
            "put_building":   "Put OI is building — participants are writing puts "
                              "below spot, creating synthetic support floors.",
            "call_unwinding": "Call OI is being unwound — short-sellers are covering, "
                              "reducing overhead pressure.",
            "put_unwinding":  "Put OI is being unwound — put-holders are covering, "
                              "reducing downside conviction.",
            "stable":         "OI profile is stable with no significant flow distortion.",
        }.get(oi_trend, "OI flow is moderate.")

        vol_desc = (
            "Accompanied by a notable volume surge in options contracts — "
            "institutional participation confirmed."
            if volume_surge
            else "Volume is at average levels — signal has moderate conviction."
        )

        if signal == "BUY CE":
            return (
                f"BUY CE signal for {symbol} | Confidence: {prob}%. "
                f"Spot ({spot:,.2f}) is trading ABOVE the Gamma Flip at {flip:,.2f}, "
                f"placing dealers in a net-long gamma regime ({dealer.get('positioning', 'Positive GEX')}). "
                f"Net GEX is {trend_desc}. {oi_desc} {vol_desc} "
                f"{pcr_regime} "
                f"Call Wall (resistance ceiling): {pos_wall:,.0f}. "
                f"Max Pain anchors at {max_pain:,.0f}. "
                "In positive gamma environments, dealers absorb selling pressure — "
                "dips are bought and upward momentum is self-sustaining."
            )
        else:  # BUY PE
            return (
                f"BUY PE signal for {symbol} | Confidence: {prob}%. "
                f"Spot ({spot:,.2f}) is trading BELOW the Gamma Flip at {flip:,.2f}, "
                f"placing dealers in a net-short gamma regime ({dealer.get('positioning', 'Negative GEX')}). "
                f"Net GEX is {trend_desc}. {oi_desc} {vol_desc} "
                f"{pcr_regime} "
                f"Put Wall (support floor): {neg_wall:,.0f}. "
                f"Max Pain anchors at {max_pain:,.0f}. "
                "In negative gamma regimes, dealer hedging amplifies directional moves — "
                "downside momentum can accelerate rapidly below key support."
            )
