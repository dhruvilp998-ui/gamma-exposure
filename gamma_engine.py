import logging
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

import config
from option_chain import calculate_gamma, black_scholes_price

logger = logging.getLogger("GEX_Platform.GammaEngine")

# =============================================================================
# Gamma Exposure Engine
# Computes: GEX per strike, Gamma Walls, Gamma Flip, Max Pain,
#           PCR, Support/Resistance, Dealer Positioning, ATM Strike
# =============================================================================


class GammaEngine:
    """
    Core analytics engine.

    All public methods operate on a tidy option-chain DataFrame produced by
    OptionChainEngine.fetch_option_chain().  The main entry point is process()
    which returns a single comprehensive dict consumed by the API layer.
    """

    def __init__(self):
        pass

    # ------------------------------------------------------------------
    # 1. Per-Strike GEX Calculation
    # ------------------------------------------------------------------

    def calculate_strike_gex(self, df: pd.DataFrame,
                              spot_price: float, lot_size: int) -> pd.DataFrame:
        """
        Attach a 'gex' column to the chain DataFrame.

        Formula:
            Call GEX =  Gamma × OI × LotSize × Spot² × 0.01
            Put  GEX = -Gamma × OI × LotSize × Spot² × 0.01

        The 0.01 factor converts to a 1% spot-move exposure in INR.
        Puts carry negative GEX because dealers are net-short puts and
        must buy futures when spot falls (amplifying moves).

        Args:
            df:          Option chain DataFrame (must contain gamma, oi, option_type).
            spot_price:  Current index spot price.
            lot_size:    Contract lot size for the underlying.

        Returns:
            DataFrame with an additional 'gex' column (INR).
        """
        df = df.copy()
        exposure_factor = lot_size * (spot_price ** 2) * 0.01

        call_mask = df["option_type"] == "CE"
        put_mask  = df["option_type"] == "PE"

        df["gex"] = 0.0
        df.loc[call_mask, "gex"] = (
            df.loc[call_mask, "gamma"] * df.loc[call_mask, "oi"] * exposure_factor
        )
        df.loc[put_mask, "gex"] = (
            -df.loc[put_mask, "gamma"] * df.loc[put_mask, "oi"] * exposure_factor
        )
        return df

    # ------------------------------------------------------------------
    # 2. Aggregate GEX Totals
    # ------------------------------------------------------------------

    def calculate_total_gex(self, df_with_gex: pd.DataFrame) -> dict:
        """
        Aggregate total Call GEX, Put GEX, and Net GEX from the chain.

        Returns:
            dict with keys: total_call_gex, total_put_gex, net_gex
        """
        call_gex = df_with_gex[df_with_gex["option_type"] == "CE"]["gex"].sum()
        put_gex  = df_with_gex[df_with_gex["option_type"] == "PE"]["gex"].sum()
        net_gex  = call_gex + put_gex
        return {
            "total_call_gex": float(call_gex),
            "total_put_gex":  float(put_gex),
            "net_gex":        float(net_gex),
        }

    # ------------------------------------------------------------------
    # 3. Gamma Walls (Call Wall / Put Wall)
    # ------------------------------------------------------------------

    def find_gamma_walls(self, df_with_gex: pd.DataFrame) -> dict:
        """
        Identify the primary Gamma Walls.

        • Positive Gamma Wall (Call Wall) — strike with maximum Call GEX.
          Dealers are most short gamma here; spot tends to be pinned or repelled.
        • Negative Gamma Wall (Put Wall)  — strike with most negative Put GEX.
          Heavy put-writing here creates a synthetic support floor.

        Returns:
            dict with positive/negative wall strikes and their GEX magnitudes.
        """
        ce_df = df_with_gex[df_with_gex["option_type"] == "CE"]
        pe_df = df_with_gex[df_with_gex["option_type"] == "PE"]

        pos_wall_strike = pos_wall_val = 0.0
        neg_wall_strike = neg_wall_val = 0.0

        if not ce_df.empty:
            idx = ce_df["gex"].idxmax()
            pos_wall_strike = float(ce_df.loc[idx, "strike"])
            pos_wall_val    = float(ce_df.loc[idx, "gex"])

        if not pe_df.empty:
            idx = pe_df["gex"].idxmin()    # most negative = strongest put wall
            neg_wall_strike = float(pe_df.loc[idx, "strike"])
            neg_wall_val    = float(pe_df.loc[idx, "gex"])

        return {
            "positive_gamma_wall":       pos_wall_strike,
            "positive_gamma_wall_value": pos_wall_val,
            "negative_gamma_wall":       neg_wall_strike,
            "negative_gamma_wall_value": neg_wall_val,
        }

    # ------------------------------------------------------------------
    # 4. Gamma Profile & Flip Level
    # ------------------------------------------------------------------

    def simulate_net_gex_at_spot(self, df: pd.DataFrame,
                                  spot_price: float, lot_size: int,
                                  r: float) -> float:
        """
        Recompute Net GEX for an arbitrary hypothetical spot price.

        Used by calculate_gamma_profile() to sweep a grid of spot values.
        """
        total_gex       = 0.0
        exposure_factor = lot_size * (spot_price ** 2) * 0.01

        for _, row in df.iterrows():
            strike   = row["strike"]
            iv       = row["iv"] / 100.0
            oi       = row["oi"]
            opt_type = row["option_type"]

            # Parse days-to-expiry from the expiry column if available
            t = 5.0 / 365.0  # sensible default
            if "expiry" in row and isinstance(row["expiry"], str):
                try:
                    expiry_dt = pd.to_datetime(row["expiry"], format="%d-%b-%Y")
                    today     = pd.Timestamp.now().normalize()
                    days      = max(0.5, (expiry_dt - today).days)
                    t         = days / 365.0
                except Exception:
                    pass

            gamma = calculate_gamma(spot_price, strike, t, r, iv)
            if opt_type == "CE":
                total_gex += gamma * oi * exposure_factor
            else:
                total_gex -= gamma * oi * exposure_factor

        return total_gex

    def calculate_gamma_profile(self, df: pd.DataFrame,
                                 spot_price: float, lot_size: int) -> dict:
        """
        Generate Net GEX values across a ±5% spot-price grid and identify
        the Gamma Flip Level (where Net GEX crosses zero).

        The Gamma Flip Level separates:
          • Positive GEX (above flip) → dealers are net-long gamma → they
            sell rallies and buy dips → spot-stabilising / mean-reverting.
          • Negative GEX (below flip) → dealers are net-short gamma → they
            buy rallies and sell dips → trending / high-volatility regime.

        Returns:
            dict with spot_grid, gex_profile, gamma_flip_level
        """
        r          = config.RISK_FREE_RATE
        range_pct  = config.GEX_RANGE_PCT
        steps      = config.GEX_GRID_STEPS

        spot_grid   = np.linspace(spot_price * (1 - range_pct),
                                  spot_price * (1 + range_pct), steps)
        gex_profile = []

        for s in spot_grid:
            gex_val = self.simulate_net_gex_at_spot(df, float(s), lot_size, r)
            gex_profile.append((float(s), float(gex_val)))

        # Locate the zero-crossing via linear interpolation
        gamma_flip = spot_price  # default = current spot if no crossing found
        for i in range(len(gex_profile) - 1):
            s1, g1 = gex_profile[i]
            s2, g2 = gex_profile[i + 1]
            if g1 * g2 <= 0 and (g2 - g1) != 0:
                gamma_flip = s1 - g1 * (s2 - s1) / (g2 - g1)
                break

        return {
            "spot_grid":         [p[0] for p in gex_profile],
            "gex_profile":       [p[1] for p in gex_profile],
            "gamma_flip_level":  round(float(gamma_flip), 2),
        }

    # ------------------------------------------------------------------
    # 5. Max Pain
    # ------------------------------------------------------------------

    def calculate_max_pain(self, df: pd.DataFrame) -> float:
        """
        Calculate the Max Pain strike price.

        Max Pain = strike at which the total dollar value of expiring
        ITM options (calls + puts) is minimised — i.e., where option
        sellers (typically market makers) suffer the least loss.

        Algorithm:
            For each candidate strike K:
                pain = Σ max(K - strike_i, 0) × CE_OI_i   (put-holders lose)
                     + Σ max(strike_i - K, 0) × PE_OI_i   (call-holders lose)
            Return K with the minimum total pain.

        Returns:
            Max Pain strike (float).
        """
        ce_df = df[df["option_type"] == "CE"][["strike", "oi"]].rename(
            columns={"oi": "ce_oi"}
        )
        pe_df = df[df["option_type"] == "PE"][["strike", "oi"]].rename(
            columns={"oi": "pe_oi"}
        )

        if ce_df.empty or pe_df.empty:
            return 0.0

        merged = pd.merge(ce_df, pe_df, on="strike", how="outer").fillna(0)
        strikes = sorted(merged["strike"].unique())

        min_pain   = float("inf")
        max_pain_k = strikes[len(strikes) // 2]   # fallback = ATM

        for K in strikes:
            # Loss to call holders: calls ITM above K
            call_pain = (
                merged.loc[merged["strike"] > K, "ce_oi"] *
                (merged.loc[merged["strike"] > K, "strike"] - K)
            ).sum()
            # Loss to put holders: puts ITM below K
            put_pain = (
                merged.loc[merged["strike"] < K, "pe_oi"] *
                (K - merged.loc[merged["strike"] < K, "strike"])
            ).sum()

            total_pain = call_pain + put_pain
            if total_pain < min_pain:
                min_pain   = total_pain
                max_pain_k = K

        return float(max_pain_k)

    # ------------------------------------------------------------------
    # 6. Put-Call Ratio (PCR)
    # ------------------------------------------------------------------

    def calculate_pcr(self, df: pd.DataFrame) -> float:
        """
        Compute Put-Call Ratio by total Open Interest.

        PCR = Total PE OI / Total CE OI

        Interpretation:
          PCR > 1.2  → Bearish hedging dominates → contrarian BULLISH signal
          PCR < 0.8  → Call buying / optimism    → contrarian BEARISH signal
          0.8–1.2    → Neutral / balanced market

        Returns:
            PCR value (float). Returns 1.0 on empty data.
        """
        ce_oi = df[df["option_type"] == "CE"]["oi"].sum()
        pe_oi = df[df["option_type"] == "PE"]["oi"].sum()

        if ce_oi == 0:
            return 1.0   # neutral default
        return round(float(pe_oi) / float(ce_oi), 4)

    # ------------------------------------------------------------------
    # 7. ATM Strike Identification
    # ------------------------------------------------------------------

    def identify_atm_strike(self, spot_price: float, symbol: str) -> float:
        """
        Return the At-The-Money strike closest to the current spot price.

        Uses the configured strike interval to snap to the nearest valid strike.
        """
        interval = config.SYMBOL_CONFIGS[symbol]["strike_interval"]
        return float(round(spot_price / interval) * interval)

    # ------------------------------------------------------------------
    # 8. Support & Resistance from OI
    # ------------------------------------------------------------------

    def find_support_resistance(self, df: pd.DataFrame,
                                 spot_price: float,
                                 n: int = 3) -> dict:
        """
        Derive support and resistance levels from Open Interest concentration.

        Logic:
          • Resistance → top-N CE OI strikes above spot  (heavy call writing = cap)
          • Support    → top-N PE OI strikes below spot  (heavy put writing = floor)

        Returns:
            dict with 'resistance' and 'support' lists of dicts
            [{strike, oi, strength}], ordered by OI descending.
        """
        ce_above = (
            df[(df["option_type"] == "CE") & (df["strike"] > spot_price)]
            .groupby("strike")["oi"].sum()
            .reset_index()
            .sort_values("oi", ascending=False)
            .head(n)
        )
        pe_below = (
            df[(df["option_type"] == "PE") & (df["strike"] < spot_price)]
            .groupby("strike")["oi"].sum()
            .reset_index()
            .sort_values("oi", ascending=False)
            .head(n)
        )

        max_ce_oi = ce_above["oi"].max() if not ce_above.empty else 1
        max_pe_oi = pe_below["oi"].max() if not pe_below.empty else 1

        resistance = [
            {
                "strike":   float(row["strike"]),
                "oi":       int(row["oi"]),
                "strength": round(float(row["oi"]) / max_ce_oi * 100, 1),
            }
            for _, row in ce_above.iterrows()
        ]
        support = [
            {
                "strike":   float(row["strike"]),
                "oi":       int(row["oi"]),
                "strength": round(float(row["oi"]) / max_pe_oi * 100, 1),
            }
            for _, row in pe_below.iterrows()
        ]

        return {"resistance": resistance, "support": support}

    # ------------------------------------------------------------------
    # 9. Dealer Positioning Estimate
    # ------------------------------------------------------------------

    def estimate_dealer_positioning(self, net_gex: float) -> dict:
        """
        Estimate aggregate dealer (market-maker) gamma positioning.

        Dealers are the counterparty to retail/institutional option buyers.
        When retail buys calls → dealers are short calls → SHORT GAMMA.
        When retail buys puts  → dealers are short puts  → LONG GAMMA on dip.

        Net GEX > 0 → Market makers net-long gamma → mean-reverting regime.
        Net GEX < 0 → Market makers net-short gamma → trending / volatile regime.

        Returns:
            dict with positioning label, description, and regime.
        """
        if net_gex > 0:
            return {
                "positioning":  "Net Long Gamma",
                "regime":       "POSITIVE",
                "description":  (
                    "Dealers are net-long gamma. They sell strength and buy "
                    "weakness, acting as shock absorbers. Expect lower realised "
                    "volatility and mean-reverting price action."
                ),
                "icon":         "shield",
            }
        elif net_gex < 0:
            return {
                "positioning":  "Net Short Gamma",
                "regime":       "NEGATIVE",
                "description":  (
                    "Dealers are net-short gamma. They buy strength and sell "
                    "weakness, amplifying directional moves. Expect higher "
                    "realised volatility and trending price action."
                ),
                "icon":         "bolt",
            }
        else:
            return {
                "positioning":  "Gamma Neutral",
                "regime":       "NEUTRAL",
                "description":  "Dealers are approximately gamma-neutral near this level.",
                "icon":         "minus",
            }

    # ------------------------------------------------------------------
    # 10. Master Process Method
    # ------------------------------------------------------------------

    def process(self, df: pd.DataFrame, spot_price: float, symbol: str) -> dict:
        """
        Run all GEX calculations and return a single comprehensive results dict.

        Steps:
            1. Per-strike GEX
            2. Aggregate GEX totals (call / put / net)
            3. Gamma Walls (call wall / put wall)
            4. Gamma profile + Flip Level
            5. Max Pain
            6. PCR
            7. ATM Strike
            8. Support & Resistance
            9. Dealer Positioning
            10. Strike summary for UI table

        Args:
            df:          Tidy option chain DataFrame.
            spot_price:  Current underlying spot price.
            symbol:      'NIFTY' or 'BANKNIFTY'.

        Returns:
            Comprehensive analytics dict for the API and signal engine.
        """
        cfg      = config.SYMBOL_CONFIGS[symbol]
        lot_size = cfg["lot_size"]

        # Step 1: GEX per strike
        df_gex = self.calculate_strike_gex(df, spot_price, lot_size)

        # Step 2: Aggregate GEX
        totals = self.calculate_total_gex(df_gex)

        # Step 3: Walls
        walls = self.find_gamma_walls(df_gex)

        # Step 4: Profile & Flip Level
        profile = self.calculate_gamma_profile(df, spot_price, lot_size)

        # Step 5: Max Pain
        max_pain = self.calculate_max_pain(df)

        # Step 6: PCR
        pcr = self.calculate_pcr(df)

        # Step 7: ATM Strike
        atm_strike = self.identify_atm_strike(spot_price, symbol)

        # Step 8: Support & Resistance
        sr_levels = self.find_support_resistance(df, spot_price, n=3)

        # Step 9: Dealer Positioning
        dealer_pos = self.estimate_dealer_positioning(totals["net_gex"])

        # Assemble complete results dict
        return {
            "symbol":      symbol,
            "spot_price":  spot_price,

            # GEX totals
            "net_gex":          totals["net_gex"],
            "total_call_gex":   totals["total_call_gex"],
            "total_put_gex":    totals["total_put_gex"],

            # Gamma Walls
            "positive_gamma_wall":       walls["positive_gamma_wall"],
            "positive_gamma_wall_value": walls["positive_gamma_wall_value"],
            "negative_gamma_wall":       walls["negative_gamma_wall"],
            "negative_gamma_wall_value": walls["negative_gamma_wall_value"],

            # Gamma Profile & Flip
            "gamma_flip_level": profile["gamma_flip_level"],
            "gex_curve": {
                "spot_prices": profile["spot_grid"],
                "net_gex":     profile["gex_profile"],
            },

            # Market Structure
            "max_pain":         max_pain,
            "pcr":              pcr,
            "atm_strike":       atm_strike,
            "support":          sr_levels["support"],
            "resistance":       sr_levels["resistance"],
            "dealer_positioning": dealer_pos,

            # Strike-level data for option chain table
            "strikes_data": self._get_strikes_summary(df_gex),
        }

    # ------------------------------------------------------------------
    # Helper: Strike Summary for UI Table
    # ------------------------------------------------------------------

    def _get_strikes_summary(self, df_gex: pd.DataFrame) -> List[dict]:
        """
        Group the GEX DataFrame by strike into a list of dicts, one per strike,
        each containing sub-dicts for CE and PE sides.

        Used by the frontend option chain table renderer.
        """
        summary  = []
        strikes  = sorted(df_gex["strike"].unique())

        _empty = {
            "ltp": 0, "oi": 0, "chg_oi": 0, "volume": 0,
            "iv": 0, "delta": 0, "gamma": 0, "gex": 0,
        }

        for strike in strikes:
            strike_rows = df_gex[df_gex["strike"] == strike]
            ce_row      = strike_rows[strike_rows["option_type"] == "CE"]
            pe_row      = strike_rows[strike_rows["option_type"] == "PE"]

            def extract(row: pd.DataFrame) -> dict:
                if row.empty:
                    return _empty.copy()
                r = row.iloc[0]
                return {
                    "ltp":     float(r["ltp"]),
                    "oi":      int(r["oi"]),
                    "chg_oi":  int(r["chg_oi"]),
                    "volume":  int(r["volume"]),
                    "iv":      float(r["iv"]),
                    "delta":   float(r["delta"]),
                    "gamma":   float(r["gamma"]),
                    "gex":     float(r["gex"]),
                }

            summary.append({
                "strike": float(strike),
                "ce":     extract(ce_row),
                "pe":     extract(pe_row),
            })

        return summary
