import os
import json
from dotenv import load_dotenv

load_dotenv()

ENV = os.getenv("BINANCE_ENV", "testnet").lower()
if ENV in ("production", "live"):
    API_KEY = os.getenv("BINANCE_LIVE_API_KEY")
    API_SECRET = os.getenv("BINANCE_LIVE_SECRET_KEY")
    BASE_URL = os.getenv("BINANCE_LIVE_URL", "https://api.binance.com/api")
    print(f"🔧 Ortam: CANLI ({BASE_URL})")
else:
    API_KEY = os.getenv("BINANCE_TESTNET_API_KEY")
    API_SECRET = os.getenv("BINANCE_TESTNET_SECRET_KEY")
    BASE_URL = os.getenv("BINANCE_TESTNET_URL", "https://testnet.binance.vision/api")
    print(f"🔧 Ortam: TESTNET ({BASE_URL})")

if not API_KEY or not API_SECRET:
    raise ValueError("API anahtarları .env'de bulunamadı.")

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
TELEGRAM_ENABLED = bool(TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID)

def load_config(config_path="config.json"):
    with open(config_path, 'r') as f:
        return json.load(f)

_config = load_config()
MODULES = _config.get("modules", {"dca": True, "trading": True, "opportunistic_buy": False})
DCA_COINS = _config.get("dca_coins", [])
TRADING_COINS = _config.get("trading_coins", [])
TRADING_STRATEGY = _config.get("trading_strategy", "supertrend")
SUPERTREND_PARAMS = _config.get("supertrend_params", {"atr_period": 10, "multiplier": 3.0})
TRIPLE_MA_PARAMS = _config.get("triple_ma_params", {"short_period": 9, "mid_period": 21, "long_period": 50})
ICHIMOKU_PARAMS = _config.get("ichimoku_params", {"tenkan": 9, "kijun": 26, "senkou_b": 52})
DCA_ICHIMOKU_FILTER = _config.get("dca_ichimoku_filter", False)
TRADING_RISK = _config.get("trading_risk", {"max_single_trade_pct":2,"max_open_positions":3,"trailing_stop_pct":8.0,"hard_stop_pct":-8.0})
OPPORTUNISTIC_BUY = _config.get("opportunistic_buy", {"enabled": False})
BOT_SETTINGS = _config.get("bot_settings", {})
AUTO_BNB_ENABLED = BOT_SETTINGS.get("auto_bnb_enabled", False)
AUTO_BNB_THRESHOLD = BOT_SETTINGS.get("auto_bnb_threshold", 0.05)
AUTO_BNB_AMOUNT_USDT = BOT_SETTINGS.get("auto_bnb_amount_usdt", 20)
