import os

# =============================================================================
# NIFTY GEX Options Platform — Configuration
# Angel One SmartAPI Integration
# =============================================================================

# --- Angel One SmartAPI Credentials ---
API_KEY        = os.environ.get("ANGEL_API_KEY",        "rKFR4ofK")
CLIENT_CODE    = os.environ.get("ANGEL_CLIENT_CODE",    "B60552639")
PASSWORD       = os.environ.get("ANGEL_PASSWORD",       "2233")
TOTP_SECRET    = os.environ.get("ANGEL_TOTP_SECRET",    "SDDMJOMMU64ENEDW54CJ5LF5HI")

# --- Telegram Bot Configurations ---
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID   = os.environ.get("TELEGRAM_CHAT_ID",   "")

# --- Market Configurations ---
RISK_FREE_RATE  = 0.07   # 7% standard RBI-linked risk-free rate for India
DIVIDEND_YIELD  = 0.00   # Nifty dividend yield assumption

# Supported underlying indices
SUPPORTED_SYMBOLS = ["NIFTY", "BANKNIFTY"]

SYMBOL_CONFIGS = {
    "NIFTY": {
        "lot_size":       75,
        "strike_interval": 50,
        "default_spot":   23500.0,
        "token":          "99926000",   # Angel One index token
        "exchange":       "NSE"
    },
    "BANKNIFTY": {
        "lot_size":       15,
        "strike_interval": 100,
        "default_spot":   51000.0,
        "token":          "99926009",
        "exchange":       "NSE"
    }
}

# --- Platform Engine Configurations ---
UPDATE_INTERVAL_SECONDS = 5    # Background thread refresh cadence (seconds)
GEX_GRID_STEPS          = 41   # Points in the GEX spot-sensitivity curve
GEX_RANGE_PCT           = 0.05 # Spot range for GEX profile (±5%)

# --- Trading Signal Configuration ---
MIN_VOLUME_CONFIRMATION  = 10000  # Minimum total contract volume for signal validity
MIN_OI_SUPPORT           = 5000   # Minimum OI contracts to qualify as S/R wall
RISK_REWARD_TARGET_1     = 1.5    # R:R ratio for Target 1
RISK_REWARD_TARGET_2     = 3.0    # R:R ratio for Target 2

# --- PCR (Put-Call Ratio) Thresholds ---
PCR_BULLISH_THRESHOLD = 1.2   # PCR above this → bullish sentiment (more puts written → dealer short puts)
PCR_BEARISH_THRESHOLD = 0.8   # PCR below this → bearish sentiment (more calls written → dealer short calls)

# --- Alert Trigger Configuration ---
# Minimum percentage OI change in a single tick to fire an OI-shift alert
ALERT_OI_SHIFT_PCT = 0.05     # 5% single-tick OI change triggers alert

# --- Signal CSV Logging ---
SIGNAL_CSV_FILE = "logs/signals.csv"   # Path relative to project root

# --- Logger Setup ---
LOG_FILE  = "gex_platform.log"
LOG_LEVEL = "INFO"

# --- Simulation / Dual Mode ---
# Auto-switches to simulation if any credential is missing
IS_SIMULATION = not all([API_KEY, CLIENT_CODE, PASSWORD, TOTP_SECRET])
