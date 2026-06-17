import logging
import math
import numpy as np
import pandas as pd
import config
from gamma_engine import GammaEngine
from signal_engine import SignalEngine
from option_chain import OptionChainEngine

logger = logging.getLogger("GEX_Platform.Backtest")

class GEXBacktester:
    def __init__(self):
        self.gamma_engine = GammaEngine()
        self.signal_engine = SignalEngine()

    def generate_synthetic_history(self, symbol: str, num_days: int = 30, steps_per_day: int = 10) -> list:
        """
        Generate a historical time series of spot prices and option chains.
        This provides a rich dataset to backtest the GEX strategy.
        """
        logger.info(f"Generating {num_days} days of synthetic option data for {symbol}...")
        
        cfg = config.SYMBOL_CONFIGS[symbol]
        base_spot = cfg["default_spot"]
        strike_interval = cfg["strike_interval"]
        
        # Initialize an OptionChainEngine in simulation mode
        chain_engine = OptionChainEngine(auth_client=None)
        
        history_data = []
        current_spot = base_spot
        
        # Create a realistic multi-day path with trends, cycles, and noise
        np.random.seed(42) # For reproducible backtests
        total_steps = num_days * steps_per_day
        
        # Generate trend component (sine waves + random walks)
        t = np.linspace(0, 4 * np.pi, total_steps)
        trend = base_spot * 0.04 * np.sin(t)
        
        for step in range(total_steps):
            # Day and step indicators
            day_idx = step // steps_per_day
            step_idx = step % steps_per_day
            timestamp = f"Day {day_idx + 1} - Step {step_idx + 1}"
            
            # Spot price random step around trend
            random_shock = np.random.normal(0, base_spot * 0.003)
            current_spot = base_spot + trend[step] + random_shock
            current_spot = round(current_spot, 2)
            
            # Adjust simulated days to expiry (declines during the week, resets)
            # Say expiry resets every 5 steps (e.g. 5 steps per expiry cycle)
            days_to_expiry = 5.0 - (step % 5)
            if days_to_expiry <= 0:
                days_to_expiry = 0.5
            
            chain_engine.spot_prices[symbol] = current_spot
            chain_engine.simulated_days_to_expiry[symbol] = days_to_expiry
            
            # Generate option chain DataFrame
            df_chain = chain_engine.fetch_option_chain(symbol)
            
            history_data.append({
                "timestamp": timestamp,
                "spot_price": current_spot,
                "df_chain": df_chain
            })
            
        return history_data

    def run_backtest(self, symbol: str, initial_capital: float = 1000000.0, num_days: int = 30) -> dict:
        """
        Executes GEX backtesting on the generated historical dataset.
        Simulates:
        - Position Entry on BUY CE or BUY PE
        - Position Exit on Stop Loss, Target 1, Target 2, or Signal Change
        - Portfolio Capital Tracking
        """
        history = self.generate_synthetic_history(symbol, num_days=num_days)
        
        # Reset signal engine history
        self.signal_engine.history[symbol].clear()
        
        capital = initial_capital
        portfolio_value = [initial_capital]
        trades = []
        
        active_position = None  # None or dict: {"type": "CE"|"PE", "entry_price": float, "sl": float, "target1": float, "target2": float, "timestamp": str}
        
        for idx, step_data in enumerate(history):
            timestamp = step_data["timestamp"]
            spot = step_data["spot_price"]
            df_chain = step_data["df_chain"]
            
            # 1. Process chain through GEX engine
            gex_results = self.gamma_engine.process(df_chain, spot, symbol)
            
            # 2. Get trading signal
            signal_data = self.signal_engine.generate_signal(symbol, gex_results)
            signal = signal_data["signal"]
            
            # 3. Check exits if we have an active position
            if active_position is not None:
                p_type = active_position["type"]
                entry = active_position["entry_price"]
                sl = active_position["sl"]
                t1 = active_position["target1"]
                t2 = active_position["target2"]
                
                exit_trade = False
                exit_price = spot
                outcome = "Exit"
                
                # Evaluation for Long Call (CE)
                if p_type == "CE":
                    if spot <= sl:
                        exit_trade = True
                        exit_price = sl
                        outcome = "SL Hit"
                    elif spot >= t1:
                        exit_trade = True
                        exit_price = t1
                        outcome = "Target 1 Hit"
                    elif signal == "BUY PE": # Reversal
                        exit_trade = True
                        exit_price = spot
                        outcome = "Signal Flip"
                # Evaluation for Long Put (PE)
                elif p_type == "PE":
                    if spot >= sl:
                        exit_trade = True
                        exit_price = sl
                        outcome = "SL Hit"
                    elif spot <= t1:
                        exit_trade = True
                        exit_price = t1
                        outcome = "Target 1 Hit"
                    elif signal == "BUY CE": # Reversal
                        exit_trade = True
                        exit_price = spot
                        outcome = "Signal Flip"
                        
                # Time limit (optional, exit after 10 periods)
                if not exit_trade and (idx - active_position["entry_idx"]) >= 10:
                    exit_trade = True
                    exit_price = spot
                    outcome = "Time Out"
                    
                if exit_trade:
                    # Calculate PnL in points
                    pnl_points = (exit_price - entry) if p_type == "CE" else (entry - exit_price)
                    
                    # Risk size: 2% of capital risked on the SL distance
                    sl_dist = abs(entry - sl)
                    if sl_dist == 0:
                        sl_dist = 1.0
                    risk_amount = capital * 0.02
                    # Contract exposure based on risk amount
                    contracts = risk_amount / sl_dist
                    pnl_cash = pnl_points * contracts
                    
                    capital += pnl_cash
                    
                    trades.append({
                        "trade_id": len(trades) + 1,
                        "type": p_type,
                        "entry_time": active_position["entry_time"],
                        "exit_time": timestamp,
                        "entry_price": round(entry, 2),
                        "exit_price": round(exit_price, 2),
                        "pnl_points": round(pnl_points, 2),
                        "pnl_cash": round(pnl_cash, 2),
                        "outcome": outcome
                    })
                    active_position = None
                    
            # 4. Check entries if no active position
            if active_position is None and signal in ["BUY CE", "BUY PE"]:
                p_type = "CE" if signal == "BUY CE" else "PE"
                active_position = {
                    "type": p_type,
                    "entry_price": signal_data["entry"],
                    "sl": signal_data["sl"],
                    "target1": signal_data["target1"],
                    "target2": signal_data["target2"],
                    "entry_time": timestamp,
                    "entry_idx": idx
                }
                
            portfolio_value.append(capital)
            
        # If position remains open at end of backtest, close it
        if active_position is not None:
            p_type = active_position["type"]
            entry = active_position["entry_price"]
            exit_price = history[-1]["spot_price"]
            pnl_points = (exit_price - entry) if p_type == "CE" else (entry - exit_price)
            sl_dist = abs(entry - active_position["sl"])
            contracts = (capital * 0.02) / (sl_dist if sl_dist > 0 else 1.0)
            pnl_cash = pnl_points * contracts
            capital += pnl_cash
            trades.append({
                "trade_id": len(trades) + 1,
                "type": p_type,
                "entry_time": active_position["entry_time"],
                "exit_time": history[-1]["timestamp"],
                "entry_price": round(entry, 2),
                "exit_price": round(exit_price, 2),
                "pnl_points": round(pnl_points, 2),
                "pnl_cash": round(pnl_cash, 2),
                "outcome": "End of Test"
            })
            portfolio_value[-1] = capital

        # 5. Compute Metrics
        trade_df = pd.DataFrame(trades)
        
        win_rate = 0.0
        profit_factor = 0.0
        sharpe_ratio = 0.0
        max_drawdown = 0.0
        cagr = 0.0
        
        if not trade_df.empty:
            wins = trade_df[trade_df["pnl_cash"] > 0]
            losses = trade_df[trade_df["pnl_cash"] <= 0]
            
            win_rate = len(wins) / len(trade_df) * 100
            
            gross_profit = wins["pnl_cash"].sum()
            gross_loss = abs(losses["pnl_cash"].sum())
            profit_factor = gross_profit / gross_loss if gross_loss > 0 else gross_profit
            
            # Sharpe Ratio (assuming step returns)
            returns = pd.Series(portfolio_value).pct_change().dropna()
            if not returns.empty and returns.std() > 0:
                # Annualized (assuming steps correspond to trading hourly, say 252 * 7 steps per year)
                sharpe_ratio = (returns.mean() / returns.std()) * math.sqrt(252 * 10)
            else:
                sharpe_ratio = 0.0
                
            # Drawdown
            vals = np.array(portfolio_value)
            peaks = np.maximum.accumulate(vals)
            drawdowns = (vals - peaks) / peaks * 100
            max_drawdown = float(abs(drawdowns.min()))
            
            # CAGR (Assuming 30 days is 30/365 of a year)
            years = num_days / 365.0
            cagr = ((capital / initial_capital) ** (1.0 / years) - 1.0) * 100
            
        metrics = {
            "initial_capital": initial_capital,
            "final_capital": round(capital, 2),
            "total_trades": len(trades),
            "win_rate": round(win_rate, 2),
            "profit_factor": round(profit_factor, 2),
            "cagr": round(cagr, 2),
            "max_drawdown": round(max_drawdown, 2),
            "sharpe_ratio": round(sharpe_ratio, 2),
            "trade_log": trades
        }
        
        return metrics
