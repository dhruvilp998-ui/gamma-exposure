import logging
import pyotp
import config

logger = logging.getLogger("GEX_Platform.Auth")

class SmartAPIAuth:
    def __init__(self):
        self.smart_connect = None
        self.jwt_token = None
        self.refresh_token = None
        self.feed_token = None
        self.is_connected = False
        
        if config.IS_SIMULATION:
            logger.info("Initializing in SIMULATION mode. No SmartAPI connection will be attempted.")
        else:
            logger.info("Initializing in LIVE mode. Attempting to connect to SmartAPI.")
    
    def ensure_authenticated(self) -> bool:
        """Guarantee that a live SmartAPI session exists.
        If the client is not connected, it attempts a login.
        Returns True if a functional session is available, False otherwise.
        """
        if self.is_connected:
            return True
        # Attempt login; log outcome
        success = self.login()
        if success:
            logger.info("Successfully re‑authenticated with SmartAPI.")
        else:
            logger.error("Failed to authenticate with SmartAPI.")
        return success

    def login(self) -> bool:
        if config.IS_SIMULATION:
            self.is_connected = False
            return False
            
        try:
            from SmartApi import SmartConnect
            
            logger.info(f"Connecting to SmartAPI with Client Code: {config.CLIENT_CODE}")
            self.smart_connect = SmartConnect(api_key=config.API_KEY)
            
            # Generate TOTP
            totp = pyotp.TOTP(config.TOTP_SECRET).now()
            
            # Login
            session_data = self.smart_connect.generateSession(
                config.CLIENT_CODE, 
                config.PASSWORD, 
                totp
            )
            
            if session_data and session_data.get("status"):
                data = session_data.get("data", {})
                self.jwt_token = data.get("jwtToken")
                self.refresh_token = data.get("refreshToken")
                self.feed_token = self.smart_connect.getfeedToken()
                self.is_connected = True
                logger.info("Successfully authenticated with Angel One SmartAPI!")
                return True
            else:
                error_msg = session_data.get("message", "Unknown error") if session_data else "No response"
                logger.error(f"SmartAPI login failed: {error_msg}")
                self.is_connected = False
                return False
                
        except ImportError:
            logger.warning("smartapi-python or pyotp is not installed. Defaulting to Simulation mode.")
            self.is_connected = False
            return False
        except Exception as e:
            logger.error(f"Exception occurred during SmartAPI auth: {str(e)}")
            self.is_connected = False
            return False

    def get_session(self):
        if not self.is_connected:
            return None
        return self.smart_connect

    def get_feed_token(self):
        return self.feed_token
