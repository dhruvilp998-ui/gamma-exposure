import logging
import urllib.request
import urllib.parse
import json
import config

logger = logging.getLogger("GEX_Platform.TelegramAlerts")

class TelegramAlerts:
    def __init__(self):
        self.bot_token = config.TELEGRAM_BOT_TOKEN
        self.chat_id = config.TELEGRAM_CHAT_ID
        self.is_active = bool(self.bot_token and self.chat_id)
        
        if self.is_active:
            logger.info("Telegram Alert system initialized and ACTIVE.")
        else:
            logger.warning("Telegram Alert system initialized but INACTIVE (missing token/chat ID). Alerts will log to console.")

    def send_alert(self, message: str) -> bool:
        """Sends an HTML formatted alert to the designated Telegram chat."""
        if not self.is_active:
            # Clean up message for console printing (strip HTML tags and safely handle emojis)
            clean_message = message.replace("<b>", "").replace("</b>", "").replace("<i>", "").replace("</i>", "")
            # Encode/decode to ignore emojis that can break Windows console charmaps
            safe_text = clean_message.encode("ascii", "ignore").decode("ascii")
            logger.info(f"CONSOLE ALERT LOG:\n{safe_text.strip()}")
            return True
            
        try:
            url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
            payload = {
                "chat_id": self.chat_id,
                "text": message,
                "parse_mode": "HTML"
            }
            
            data = urllib.parse.urlencode(payload).encode("utf-8")
            req = urllib.request.Request(url, data=data, method="POST")
            
            with urllib.request.urlopen(req, timeout=5) as response:
                resp = json.loads(response.read().decode("utf-8"))
                if resp.get("ok"):
                    logger.info("Telegram alert dispatched successfully.")
                    return True
                else:
                    logger.error(f"Telegram API returned error status: {resp}")
                    return False
        except Exception as e:
            logger.error(f"Failed to transmit Telegram alert: {e}")
            return False

    def alert_signal(self, signal_data: dict):
        """Format and dispatch a trading signal alert."""
        symbol = signal_data["symbol"]
        signal = signal_data["signal"]
        prob = signal_data["probability"]
        entry = signal_data["entry"]
        sl = signal_data["sl"]
        t1 = signal_data["target1"]
        t2 = signal_data["target2"]
        explanation = signal_data["ai_explanation"]
        
        emoji = "🟢" if signal == "BUY CE" else "🔴" if signal == "BUY PE" else "🟡"
        
        msg = (
            f"<b>{emoji} GEX TRADING SIGNAL: {signal} ({symbol})</b>\n\n"
            f"🎯 <b>Probability:</b> {prob}%\n"
            f"💵 <b>Entry Price:</b> {entry}\n"
            f"🛑 <b>Stop Loss:</b> {sl}\n"
            f"🚀 <b>Target 1:</b> {t1}\n"
            f"🚀 <b>Target 2:</b> {t2}\n\n"
            f"🧠 <b>AI Rationale:</b> <i>{explanation}</i>"
        )
        self.send_alert(msg)

    def alert_level_change(self, symbol: str, level_name: str, old_val: float, new_val: float):
        """Dispatches an alert when key levels (like the Gamma Flip) change significantly."""
        emoji = "🔄"
        msg = (
            f"<b>{emoji} LEVEL CHANGE DETECTED ({symbol})</b>\n\n"
            f"⚠️ <b>Level:</b> {level_name}\n"
            f"📉 <b>Old Level:</b> {old_val}\n"
            f"📈 <b>New Level:</b> {new_val}"
        )
        self.send_alert(msg)
