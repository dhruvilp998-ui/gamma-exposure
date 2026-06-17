import math
import logging
import random
import datetime
import time
import urllib.request
import json
import pandas as pd
import numpy as np
import config

logger = logging.getLogger("GEX_Platform.OptionChain")

# =============================================================================
# Black-Scholes Mathematical Helpers
# =============================================================================

def norm_cdf(x: float) -> float:
    """Cumulative distribution function for the standard normal distribution."""
    try:
        return (1.0 + math.erf(x / math.sqrt(2.0))) / 2.0
    except (ValueError, OverflowError):
        return 1.0 if x > 0 else 0.0


def norm_pdf(x: float) -> float:
    """Probability density function for the standard normal distribution."""
    try:
        return math.exp(-0.5 * x**2) / math.sqrt(2.0 * math.pi)
    except (ValueError, OverflowError):
        return 0.0


def black_scholes_price(S: float, K: float, t: float, r: float,
                        sigma: float, option_type: str = 'CE') -> float:
    """
    Calculate the theoretical Black-Scholes price of a European option.

    Args:
        S: Current spot price
        K: Strike price
        t: Time to expiry in years
        r: Risk-free interest rate (annualised)
        sigma: Implied volatility (annualised)
        option_type: 'CE' for Call, 'PE' for Put

    Returns:
        Theoretical option premium (≥ 0)
    """
    if t <= 0:
        return max(0.0, S - K) if option_type == 'CE' else max(0.0, K - S)
    if sigma <= 0:
        sigma = 0.01  # floor to avoid division-by-zero

    try:
        d1 = (math.log(S / K) + (r + 0.5 * sigma**2) * t) / (sigma * math.sqrt(t))
        d2 = d1 - sigma * math.sqrt(t)

        if option_type == 'CE':
            price = S * norm_cdf(d1) - K * math.exp(-r * t) * norm_cdf(d2)
        else:
            price = K * math.exp(-r * t) * norm_cdf(-d2) - S * norm_cdf(-d1)
        return max(0.0, price)
    except Exception as e:
        logger.error(f"Error in Black-Scholes price calculation: {e}")
        return 0.0


def calculate_gamma(S: float, K: float, t: float, r: float, sigma: float) -> float:
    """
    Calculate option Gamma (identical for Calls and Puts by put-call symmetry).

    Gamma = N'(d1) / (S * σ * √t)
    """
    if t <= 0 or sigma <= 0 or S <= 0:
        return 0.0
    try:
        d1 = (math.log(S / K) + (r + 0.5 * sigma**2) * t) / (sigma * math.sqrt(t))
        return norm_pdf(d1) / (S * sigma * math.sqrt(t))
    except Exception as e:
        logger.error(f"Error in Gamma calculation: {e}")
        return 0.0


def calculate_delta(S: float, K: float, t: float, r: float,
                    sigma: float, option_type: str = 'CE') -> float:
    """
    Calculate option Delta.

    Call Delta = N(d1)
    Put  Delta = N(d1) - 1
    """
    if t <= 0:
        if option_type == 'CE':
            return 1.0 if S >= K else 0.0
        else:
            return -1.0 if S < K else 0.0
    if sigma <= 0 or S <= 0:
        return 0.5 if option_type == 'CE' else -0.5

    try:
        d1 = (math.log(S / K) + (r + 0.5 * sigma**2) * t) / (sigma * math.sqrt(t))
        return norm_cdf(d1) if option_type == 'CE' else -norm_cdf(-d1)
    except Exception as e:
        logger.error(f"Error in Delta calculation: {e}")
        return 0.0


def solve_implied_volatility(price: float, S: float, K: float, t: float,
                              r: float, option_type: str = 'CE',
                              default_iv: float = 0.15) -> float:
    """
    Solve for Implied Volatility using the Bisection method.

    Iterates between iv_low=0.1% and iv_high=400% until |BS(iv) - price| < 1e-4.
    Falls back to default_iv if price is sub-intrinsic or time has expired.
    """
    if price <= 0 or t <= 0:
        return 0.0

    intrinsic = max(0.0, S - K) if option_type == 'CE' else max(0.0, K - S)
    if price <= intrinsic:
        return 0.01  # Minimum baseline IV for deep-ITM options

    low_iv, high_iv = 0.001, 4.0
    tol = 1e-4

    for _ in range(100):
        mid_iv = (low_iv + high_iv) / 2.0
        est_price = black_scholes_price(S, K, t, r, mid_iv, option_type)

        if abs(est_price - price) < tol:
            return mid_iv

        if est_price < price:
            low_iv = mid_iv
        else:
            high_iv = mid_iv

    return (low_iv + high_iv) / 2.0


# =============================================================================
# Option Chain Engine
# =============================================================================

class OptionChainEngine:
    """
    Manages fetching and constructing the option chain DataFrame.

    In LIVE mode  → downloads Angel One scrip master, queries getMarketData API.
    In SIMULATION → generates a realistic Black-Scholes synthetic chain.

    DataFrame schema:
        strike       | float  — strike price
        option_type  | str    — 'CE' or 'PE'
        ltp          | float  — last traded price
        oi           | int    — open interest (contracts)
        chg_oi       | int    — change in OI vs previous session
        volume       | int    — traded volume (contracts)
        iv           | float  — implied volatility (%)
        delta        | float  — option delta
        gamma        | float  — option gamma
        expiry       | str    — expiry date string
    """

    def __init__(self, auth_client=None):
        self.auth_client   = auth_client
        self.is_simulation = (
            config.IS_SIMULATION
            or (auth_client is None)
            or (not auth_client.is_connected)
        )
        self.instrument_list = None

        # Cached spot prices — updated every tick
        self.spot_prices = {
            "NIFTY":     config.SYMBOL_CONFIGS["NIFTY"]["default_spot"],
            "BANKNIFTY": config.SYMBOL_CONFIGS["BANKNIFTY"]["default_spot"],
        }

        # Simulated volatility surfaces (updated with small random drift each tick)
        self.simulated_atm_iv         = {"NIFTY": 0.13,  "BANKNIFTY": 0.16}
        self.simulated_days_to_expiry = {"NIFTY": 5.0,   "BANKNIFTY": 5.0}

        # Stable OI templates so changes accumulate realistically across ticks
        self.simulated_oi_templates: dict = {}

        if not self.is_simulation:
            self.load_scrip_master()

    # ------------------------------------------------------------------
    # Scrip Master (live mode only)
    # ------------------------------------------------------------------

    def load_scrip_master(self) -> None:
        """Download and parse the Angel One instrument master JSON file."""
        try:
            logger.info("Downloading Angel One Instrument Master File …")
            url = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as response:
                data = json.loads(response.read().decode())
                self.instrument_list = pd.DataFrame(data)
            logger.info(f"Scrip master loaded: {len(self.instrument_list)} instruments.")
        except Exception as e:
            logger.error(f"Failed to load Scrip Master: {e}. Falling back to Simulation mode.")
            self.is_simulation = True

    # ------------------------------------------------------------------
    # Spot Price Fetcher
    # ------------------------------------------------------------------

    def get_spot_price(self, symbol: str) -> float:
        """
        Return the current spot price of the underlying index.

        Live mode  → Angel One ltpData API (3 retries with back-off).
        Simulation → Gaussian random walk around last spot.
        """
        if self.is_simulation:
            drift = random.normalvariate(0, 5)
            self.spot_prices[symbol] = round(self.spot_prices[symbol] + drift, 2)
            return self.spot_prices[symbol]

        # Live mode with retry logic
        for attempt in range(3):
            if not self.auth_client.ensure_authenticated():
                logger.error(f"Auth failed for live spot of {symbol}. Switching to simulation.")
                self.is_simulation = True
                return self.get_spot_price(symbol)
            try:
                sc          = self.auth_client.get_session()
                symbol_info = config.SYMBOL_CONFIGS[symbol]
                ltp_data    = sc.ltpData(symbol_info["exchange"], symbol, symbol_info["token"])
                if ltp_data and ltp_data.get("status"):
                    self.spot_prices[symbol] = float(ltp_data["data"]["ltp"])
                    logger.info(f"Live spot [{symbol}]: {self.spot_prices[symbol]}")
                    return self.spot_prices[symbol]
            except Exception as e:
                logger.warning(f"Spot fetch error for {symbol} (attempt {attempt + 1}/3): {e}")
                time.sleep(1)

        logger.error(f"All retries exhausted for {symbol} spot. Using cached value.")
        return self.spot_prices[symbol]

    # ------------------------------------------------------------------
    # Public Entry Point
    # ------------------------------------------------------------------

    def fetch_option_chain(self, symbol: str) -> pd.DataFrame:
        """
        Return the complete option chain as a tidy DataFrame.

        Dispatches to simulated or live chain builder depending on mode.
        """
        spot     = self.get_spot_price(symbol)
        r        = config.RISK_FREE_RATE
        cfg      = config.SYMBOL_CONFIGS[symbol]
        lot_size = cfg["lot_size"]

        if self.is_simulation:
            return self._generate_simulated_chain(symbol, spot, r, lot_size)
        else:
            return self._fetch_live_chain(symbol, spot, r, lot_size)

    # ------------------------------------------------------------------
    # Simulation Chain Builder
    # ------------------------------------------------------------------

    def _generate_simulated_chain(self, symbol: str, spot: float,
                                   r: float, lot_size: int) -> pd.DataFrame:
        """
        Generate a high-fidelity synthetic option chain using Black-Scholes.

        Features:
          • Volatility smile / skew (IV increases with OTM distance)
          • Persistent OI templates that drift realistically tick-to-tick
          • Realistic bid-ask spread noise on LTP
        """
        strike_interval = config.SYMBOL_CONFIGS[symbol]["strike_interval"]
        atm_strike      = round(spot / strike_interval) * strike_interval

        # 15 strikes below and above ATM (31 total)
        strikes = [atm_strike + i * strike_interval for i in range(-15, 16)]

        t       = self.simulated_days_to_expiry[symbol] / 365.0
        atm_iv  = self.simulated_atm_iv[symbol]

        # Random IV expansion / compression event (5% probability per tick)
        if random.random() < 0.05:
            self.simulated_atm_iv[symbol] = max(
                0.08, min(0.35, atm_iv + random.normalvariate(0, 0.005))
            )

        # Build persistent OI template on first call for this symbol
        if symbol not in self.simulated_oi_templates:
            self.simulated_oi_templates[symbol] = {
                strike: {
                    # CE OI peaks slightly above ATM (dealers short calls)
                    "CE_base_oi": int(max(1000, 100000 * math.exp(
                        -((strike - (atm_strike + 150)) / 400) ** 2
                    ))),
                    # PE OI peaks slightly below ATM (dealers short puts)
                    "PE_base_oi": int(max(1000, 120000 * math.exp(
                        -((strike - (atm_strike - 150)) / 400) ** 2
                    ))),
                }
                for strike in strikes
            }

        data_rows = []
        expiry_str = (
            datetime.date.today()
            + datetime.timedelta(days=int(self.simulated_days_to_expiry[symbol]))
        ).strftime("%d-%b-%Y").upper()

        for strike in strikes:
            # ----- Volatility Smile -----
            dist_pct = (strike - spot) / spot
            strike_iv = atm_iv + 0.15 * dist_pct**2 - 0.05 * dist_pct
            strike_iv = max(0.05, strike_iv)

            # ----- OI with drift -----
            tmpl = self.simulated_oi_templates[symbol].get(
                strike, {"CE_base_oi": 5000, "PE_base_oi": 5000}
            )
            ce_oi = int(tmpl["CE_base_oi"] * (1 + random.normalvariate(0.001, 0.002)))
            pe_oi = int(tmpl["PE_base_oi"] * (1 + random.normalvariate(0.001, 0.002)))

            # Persist updated OI so changes accumulate across ticks
            self.simulated_oi_templates[symbol][strike] = {
                "CE_base_oi": ce_oi,
                "PE_base_oi": pe_oi,
            }

            ce_chg_oi = int(random.normalvariate(ce_oi * 0.05, ce_oi * 0.02))
            pe_chg_oi = int(random.normalvariate(pe_oi * 0.05, pe_oi * 0.02))
            ce_vol    = int(ce_oi * random.uniform(0.1, 0.3))
            pe_vol    = int(pe_oi * random.uniform(0.1, 0.3))

            # ----- LTP -----
            ce_price = round(max(0.05, black_scholes_price(
                spot, strike, t, r, strike_iv, 'CE') + random.uniform(-0.1, 0.1)), 2)
            pe_price = round(max(0.05, black_scholes_price(
                spot, strike, t, r, strike_iv, 'PE') + random.uniform(-0.1, 0.1)), 2)

            # ----- Greeks -----
            gamma    = calculate_gamma(spot, strike, t, r, strike_iv)
            ce_delta = calculate_delta(spot, strike, t, r, strike_iv, 'CE')
            pe_delta = calculate_delta(spot, strike, t, r, strike_iv, 'PE')

            data_rows.append({
                "strike": strike, "option_type": "CE",
                "ltp": ce_price, "oi": ce_oi, "chg_oi": ce_chg_oi,
                "volume": ce_vol, "iv": round(strike_iv * 100, 2),
                "delta": round(ce_delta, 4), "gamma": round(gamma, 6),
                "expiry": expiry_str,
            })
            data_rows.append({
                "strike": strike, "option_type": "PE",
                "ltp": pe_price, "oi": pe_oi, "chg_oi": pe_chg_oi,
                "volume": pe_vol, "iv": round(strike_iv * 100, 2),
                "delta": round(pe_delta, 4), "gamma": round(gamma, 6),
                "expiry": expiry_str,
            })

        return pd.DataFrame(data_rows)

    # ------------------------------------------------------------------
    # Live Chain Builder (Angel One getMarketData)
    # ------------------------------------------------------------------

    def _fetch_live_chain(self, symbol: str, spot: float,
                           r: float, lot_size: int) -> pd.DataFrame:
        """
        Fetch live option chain from Angel One using:
          1. Scrip Master  → resolve active option tokens for nearest expiry
          2. getMarketData → batch LTP + OI + Volume in chunks of 50
          3. Black-Scholes → compute IV, Delta, Gamma from LTP

        Falls back to simulation on any unrecoverable error.
        """
        try:
            df = self.instrument_list

            # Filter option instruments for the requested symbol
            symbol_df = df[
                (df["name"] == symbol) & (df["instrumenttype"] == "OPTIDX")
            ].copy()

            if symbol_df.empty:
                logger.warning(f"No option instruments for {symbol}. Falling back to simulation.")
                return self._generate_simulated_chain(symbol, spot, r, lot_size)

            # Resolve nearest expiry date
            symbol_df["expiry_dt"] = pd.to_datetime(symbol_df["expiry"], format="%d%b%Y")
            nearest_expiry_dt  = symbol_df["expiry_dt"].min()
            nearest_expiry_str = symbol_df[
                symbol_df["expiry_dt"] == nearest_expiry_dt
            ]["expiry"].iloc[0]

            # Keep strikes within ±10% of spot
            min_strike = spot * 0.90
            max_strike = spot * 1.10
            options_subset = symbol_df[
                symbol_df["expiry"] == nearest_expiry_str
            ].copy()
            options_subset["strike_val"] = options_subset["strike"].astype(float).apply(
                lambda x: x / 100.0 if x > 10000 else x
            )
            options_subset = options_subset[
                (options_subset["strike_val"] >= min_strike) &
                (options_subset["strike_val"] <= max_strike)
            ]

            # Time to expiry
            today       = datetime.datetime.now()
            days_to_exp = max(0.5, (nearest_expiry_dt - today).total_seconds() / 86400)
            t           = days_to_exp / 365.0

            sc           = self.auth_client.get_session()
            options_list = options_subset.to_dict("records")
            exch_seg     = options_list[0].get("exch_seg", "NFO") if options_list else "NFO"

            # ---- Batch fetch market data (max 50 tokens per call) ----
            feed_dict: dict = {}
            for k in range(0, len(options_list), 50):
                chunk  = options_list[k: k + 50]
                tokens = [str(c["token"]) for c in chunk]
                try:
                    res = sc.getMarketData("FULL", {exch_seg: tokens})
                    if res and res.get("status") and res["data"].get("fetched"):
                        for feed in res["data"]["fetched"]:
                            feed_dict[str(feed.get("symbolToken"))] = feed
                except Exception as e:
                    logger.error(f"Batch market data error (chunk {k // 50 + 1}): {e}")

            # ---- Build rows ----
            data_rows = []
            for contract in options_list:
                raw_strike = float(contract["strike"])
                strike     = raw_strike / 100.0 if raw_strike > 10000 else raw_strike

                token    = str(contract["token"])
                sym_name = contract["symbol"]
                opt_type = "CE" if sym_name.endswith("CE") else "PE"

                feed = feed_dict.get(token)
                if feed:
                    ltp    = float(feed.get("ltp",          0.05))
                    oi     = int(feed.get("opnInterest",    0))
                    chg_oi = int(feed.get("netChange",      0))
                    vol    = int(feed.get("tradeVolume",    0))
                else:
                    ltp, oi, chg_oi, vol = 0.05, 1000, 0, 100

                iv    = solve_implied_volatility(ltp, spot, strike, t, r, opt_type)
                gamma = calculate_gamma(spot, strike, t, r, iv)
                delta = calculate_delta(spot, strike, t, r, iv, opt_type)

                data_rows.append({
                    "strike": strike, "option_type": opt_type,
                    "ltp": ltp, "oi": oi, "chg_oi": chg_oi, "volume": vol,
                    "iv": round(iv * 100, 2),
                    "delta": round(delta, 4), "gamma": round(gamma, 6),
                    "expiry": nearest_expiry_str,
                })

            if not data_rows:
                logger.warning("Empty live data rows — falling back to simulation.")
                return self._generate_simulated_chain(symbol, spot, r, lot_size)

            return pd.DataFrame(data_rows)

        except Exception as e:
            logger.error(f"Live chain fetch failed: {e}. Falling back to simulation.")
            return self._generate_simulated_chain(symbol, spot, r, lot_size)
