import logging

logger = logging.getLogger("GEX_Platform.Charts")

class GEXChartPackager:
    def __init__(self):
        pass

    @staticmethod
    def package_gex_curve(gex_results: dict) -> dict:
        """Packages the Net GEX vs Spot Price sensitivity curve data."""
        curve_data = gex_results.get("gex_curve", {})
        return {
            "spot_prices": curve_data.get("spot_prices", []),
            "net_gex": curve_data.get("net_gex", []),
            "current_spot": gex_results.get("spot_price"),
            "gamma_flip_level": gex_results.get("gamma_flip_level"),
            "positive_gamma_wall": gex_results.get("positive_gamma_wall"),
            "negative_gamma_wall": gex_results.get("negative_gamma_wall")
        }

    @staticmethod
    def package_oi_profile(gex_results: dict) -> dict:
        """Packages Open Interest data across strikes for a Call/Put OI comparison chart."""
        strikes_data = gex_results.get("strikes_data", [])
        
        strikes = []
        call_oi = []
        put_oi = []
        call_vol = []
        put_vol = []
        
        for item in strikes_data:
            strikes.append(item["strike"])
            call_oi.append(item["ce"]["oi"])
            # Keep puts positive or make negative for inverted bar chart
            put_oi.append(item["pe"]["oi"])
            call_vol.append(item["ce"]["volume"])
            put_vol.append(item["pe"]["volume"])
            
        return {
            "strikes": strikes,
            "call_oi": call_oi,
            "put_oi": put_oi,
            "call_vol": call_vol,
            "put_vol": put_vol,
            "current_spot": gex_results.get("spot_price")
        }

    @staticmethod
    def package_historical_timeline(signal_history: list) -> dict:
        """Packages the historical ticks of spot, flip, and walls for trend visualization."""
        timestamps = []
        spot_prices = []
        flip_levels = []
        pos_walls = []
        neg_walls = []
        
        for tick in signal_history:
            timestamps.append(tick.get("timestamp", ""))
            spot_prices.append(tick.get("spot_price", 0.0))
            flip_levels.append(tick.get("gamma_flip_level", 0.0))
            pos_walls.append(tick.get("positive_gamma_wall", 0.0))
            neg_walls.append(tick.get("negative_gamma_wall", 0.0))
            
        return {
            "timestamps": timestamps,
            "spot_prices": spot_prices,
            "gamma_flip_levels": flip_levels,
            "positive_gamma_walls": pos_walls,
            "negative_gamma_walls": neg_walls
        }
