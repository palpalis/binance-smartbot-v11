from binance.client import Client
from binance.exceptions import BinanceAPIException
import config
import math
import time
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

class BinanceConnector:
    def __init__(self):
        self.env = config.ENV
        self.client = Client(config.API_KEY, config.API_SECRET, tld='com')
        if self.env != "production":
            self.client.API_URL = config.BASE_URL

        # Bağlantıyı dene, başarısız olursa exit YOK, sadece uyar ve retry mekanizmasına güven
        self._ensure_connection()
        
        self.symbol_filters = {}
        self._load_symbol_filters()

    @retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=2, max=30),
           retry=retry_if_exception_type(BinanceAPIException))
    def _ensure_connection(self):
        try:
            self.client.get_server_time()
            print(f"✅ {'Canlı' if self.env == 'production' else 'Testnet'} Binance bağlantısı başarılı.")
        except BinanceAPIException as e:
            print(f"⚠️ API Hatası (bağlantı): {e} - yeniden deneniyor...")
            raise

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=10))
    def _load_symbol_filters(self):
        try:
            info = self.client.get_exchange_info()
            for s in info['symbols']:
                filters = {}
                for f in s['filters']:
                    filters[f['filterType']] = f
                self.symbol_filters[s['symbol']] = filters
        except Exception as e:
            print(f"⚠️ Sembol filtreleri alınamadı: {e} - yeniden deneniyor...")
            raise

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=5))
    def get_current_price(self, symbol):
        try:
            ticker = self.client.get_symbol_ticker(symbol=symbol)
            return float(ticker['price'])
        except Exception as e:
            print(f"⚠️ {symbol} fiyat alınamadı: {e}")
            raise

    @retry(stop=stop_after_attempt(2), wait=wait_exponential(multiplier=1, min=1, max=5))
    def get_klines(self, symbol, interval, limit=100):
        try:
            return self.client.get_klines(symbol=symbol, interval=interval, limit=limit)
        except Exception as e:
            print(f"⚠️ {symbol} klines alınamadı: {e}")
            raise

    def get_account_balance(self, asset='USDT'):
        try:
            account = self.client.get_account()
            for bal in account['balances']:
                if bal['asset'] == asset:
                    return float(bal['free'])
        except Exception as e:
            print(f"⚠️ Bakiye alınamadı: {e}")
        return 0.0

    def round_quantity(self, symbol, qty):
        filters = self.symbol_filters.get(symbol, {})
        step_size = float(filters.get('LOT_SIZE', {}).get('stepSize', 0.00001))
        precision = int(round(-math.log(step_size, 10), 0))
        rounded = round(qty - (qty % step_size), precision)
        if rounded <= 0:
            rounded = step_size
        return rounded

    def validate_notional(self, symbol, qty, price):
        filters = self.symbol_filters.get(symbol, {})
        min_notional = float(filters.get('NOTIONAL', {}).get('minNotional', 10.0))
        return (qty * price) >= min_notional

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
    def place_market_order(self, symbol, side, quantity):
        try:
            if side == "BUY":
                order = self.client.order_market_buy(symbol=symbol, quantity=quantity)
            else:
                order = self.client.order_market_sell(symbol=symbol, quantity=quantity)
            print(f"✅ {side}: {symbol} x {quantity} - Sipariş ID: {order['orderId']}")
            return order
        except Exception as e:
            print(f"❌ {side} hatası ({symbol}): {e}")
            raise

    def place_buy_order(self, symbol, quantity):
        return self.place_market_order(symbol, "BUY", quantity)

    def place_sell_order(self, symbol, quantity):
        return self.place_market_order(symbol, "SELL", quantity)

    def get_real_price_from_fills(self, order):
        try:
            fills = order.get('fills', [])
            if not fills:
                return None
            total_qty = sum(float(f['qty']) for f in fills)
            total_cost = sum(float(f['qty']) * float(f['price']) for f in fills)
            return total_cost / total_qty if total_qty else None
        except:
            return None
