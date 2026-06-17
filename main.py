import logging
import threading
import time
import datetime
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import config
from auth import SmartAPIAuth
from option_chain import OptionChainEngine
from gamma_engine import GammaEngine
from signal_engine import SignalEngine
from backtest import GEXBacktester
from charts import GEXChartPackager
from telegram_alerts import TelegramAlerts

# --- Setup Logging ---
logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL),
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    handlers=[
        logging.FileHandler(config.LOG_FILE),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger("GEX_Platform.Main")

# --- Initialize Core Components ---
logger.info("Initializing Gamma Exposure Trading Platform...")
auth_client = SmartAPIAuth()

# Attempt login to Angel One
auth_client.login()

chain_engine = OptionChainEngine(auth_client)
gamma_engine = GammaEngine()
signal_engine = SignalEngine()
alerts = TelegramAlerts()
backtester = GEXBacktester()

# --- Memory Caches for Real-time Data ---
cache_lock = threading.Lock()
latest_data_cache = {}
full_day_cache = {}
historical_timeline_cache = {
    "NIFTY": [],
    "BANKNIFTY": []
}

# Track states to avoid repetitive Telegram alerts
last_alerted_signal = {"NIFTY": "NO TRADE", "BANKNIFTY": "NO TRADE"}
last_alerted_flip = {"NIFTY": 0.0, "BANKNIFTY": 0.0}

def market_data_update_loop():
    """Background thread that runs calculation loops for options chains, GEX, and signals."""
    logger.info("Starting background calculation loop...")
    
    global last_alerted_signal, last_alerted_flip
    
    while True:
        try:
            for symbol in config.SUPPORTED_SYMBOLS:
                # 1. Fetch Option Chain (calculates prices, Greeks, IVs)
                df_chain = chain_engine.fetch_option_chain(symbol)
                spot_price = chain_engine.spot_prices[symbol]
                
                # 2. Process GEX calculations
                gex_results = gamma_engine.process(df_chain, spot_price, symbol)
                
                # 3. Process Signals
                signal_results = signal_engine.generate_signal(symbol, gex_results)
                
                # 4. Save to Cache
                with cache_lock:
                    latest_data_cache[symbol] = {
                        "gex_summary": gex_results,
                        "signal_summary": signal_results,
                        "timestamp": datetime.datetime.now().isoformat(),
                        "is_simulation": chain_engine.is_simulation
                    }
                    # Store first snapshot of the day for comparison if not already stored
                    if symbol not in full_day_cache:
                        full_day_cache[symbol] = latest_data_cache[symbol].copy()
                    
                    # Store history for timeline charts (keep max 50 ticks)
                    history_tick = {
                        "timestamp": datetime.datetime.now().strftime("%H:%M:%S"),
                        "spot_price": spot_price,
                        "gamma_flip_level": gex_results["gamma_flip_level"],
                        "positive_gamma_wall": gex_results["positive_gamma_wall"],
                        "negative_gamma_wall": gex_results["negative_gamma_wall"]
                    }
                    historical_timeline_cache[symbol].append(history_tick)
                    if len(historical_timeline_cache[symbol]) > 50:
                        historical_timeline_cache[symbol].pop(0)
                
                # 5. Check & Dispatch Telegram Alerts
                current_signal = signal_results["signal"]
                if current_signal != last_alerted_signal[symbol]:
                    logger.info(f"Signal changed for {symbol}: {last_alerted_signal[symbol]} -> {current_signal}")
                    alerts.alert_signal(signal_results)
                    last_alerted_signal[symbol] = current_signal
                    
                current_flip = gex_results["gamma_flip_level"]
                prev_flip = last_alerted_flip[symbol]
                
                # Alert flip changes if they differ by more than 0.25%
                if prev_flip > 0 and abs(current_flip - prev_flip) / prev_flip > 0.0025:
                    logger.info(f"Gamma Flip changed for {symbol}: {prev_flip} -> {current_flip}")
                    alerts.alert_level_change(symbol, "Gamma Flip Level", prev_flip, current_flip)
                    last_alerted_flip[symbol] = current_flip
                elif prev_flip == 0:
                    last_alerted_flip[symbol] = current_flip
                    
            # Wait for configured interval before next calculation pass
            time.sleep(config.UPDATE_INTERVAL_SECONDS)
            
        except Exception as e:
            logger.error(f"Error in background data update loop: {e}", exc_info=True)
            time.sleep(5)  # Backoff if errors occur

# --- FastAPI Application ---
app = FastAPI(
    title="Gamma Exposure (GEX) Trading Platform",
    description="Professional institutional options flow analytics dashboard."
)

@app.on_event("startup")
def startup_event():
    # Start data update daemon thread only when the server worker starts
    update_thread = threading.Thread(target=market_data_update_loop, daemon=True)
    update_thread.start()


# Mount static files directory
app.mount("/static", StaticFiles(directory="static"), name="static")

# Expose main dashboard UI
@app.get("/")
def get_dashboard():
    return FileResponse("templates/index.html")

# Rest API: Fetch live dashboard status
@app.get("/api/data")
def get_data(symbol: str = "NIFTY"):
    if symbol not in config.SUPPORTED_SYMBOLS:
        return JSONResponse(status_code=400, content={"status": "error", "message": "Unsupported symbol"})
        
    with cache_lock:
        data = latest_data_cache.get(symbol)
        
    if not data:
        return JSONResponse(status_code=503, content={"status": "error", "message": "Data cache empty. Initializing..."})
        
    return data

# New endpoint to provide both live and full‑day snapshot for side‑by‑side comparison
@app.get("/api/data_compare")
def get_data_compare(symbol: str = "NIFTY"):
    if symbol not in config.SUPPORTED_SYMBOLS:
        return JSONResponse(status_code=400, content={"status": "error", "message": "Unsupported symbol"})
    with cache_lock:
        live = latest_data_cache.get(symbol)
        historic = full_day_cache.get(symbol)
    if not live or not historic:
        return JSONResponse(status_code=503, content={"status": "error", "message": "Insufficient data for comparison"})
    return {"live": live, "full_day": historic}

# Rest API: Fetch Plotly data structures
@app.get("/api/chart_data")
def get_chart_data(symbol: str = "NIFTY"):
    if symbol not in config.SUPPORTED_SYMBOLS:
        return JSONResponse(status_code=400, content={"status": "error", "message": "Unsupported symbol"})
        
    with cache_lock:
        data = latest_data_cache.get(symbol)
        timeline_history = list(historical_timeline_cache.get(symbol, []))
        
    if not data:
        return JSONResponse(status_code=503, content={"status": "error", "message": "Data cache empty."})
        
    gex_results = data["gex_summary"]
    
    # Package data
    gex_curve = GEXChartPackager.package_gex_curve(gex_results)
    oi_profile = GEXChartPackager.package_oi_profile(gex_results)
    timeline = GEXChartPackager.package_historical_timeline(timeline_history)
    
    return {
        "gex_curve": gex_curve,
        "oi_profile": oi_profile,
        "timeline": timeline
    }

# Pydantic schema for Backtest POST request
class BacktestRequest(BaseModel):
    symbol: str
    capital: float
    days: int

# Rest API: Trigger Backtester
@app.post("/api/backtest")
def trigger_backtest(req: BacktestRequest):
    if req.symbol not in config.SUPPORTED_SYMBOLS:
        return JSONResponse(status_code=400, content={"status": "error", "message": "Unsupported symbol"})
        
    try:
        metrics = backtester.run_backtest(
            symbol=req.symbol,
            initial_capital=req.capital,
            num_days=req.days
        )
        return metrics
    except Exception as e:
        logger.error(f"Failed to execute backtest: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"status": "error", "message": f"Backtest failed: {str(e)}"})


if __name__ == "__main__":
    logger.info("Starting GEX Platform web server at http://127.0.0.1:8000")
    # Launch uvicorn programmatically
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=False)
