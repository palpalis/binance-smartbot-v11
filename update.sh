#!/bin/bash
# Tüm bot dosyalarını güncelleyen otomatik script
# Kullanım: bash update.sh

set -e

echo "🔧 Dosyalar güncelleniyor..."

# 1. config.json
cat > config.json << 'EOF'
{
    "symbols": [
        "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "ADAUSDT",
        "LTCUSDT", "DOTUSDT", "LINKUSDT", "AVAXUSDT", "UNIUSDT"
    ],
    "strategy": {
        "rsi_period": 14,
        "rsi_oversold_threshold": 25,
        "rsi_overbought_threshold": 70,
        "volume_surge_ratio": 1.5,
        "macd_fast": 12,
        "macd_slow": 26,
        "macd_signal": 9,
        "trend_ma_period": 200,
        "conservative_allocation_pct": 70,
        "opportunistic_allocation_pct": 30,
        "max_single_trade_pct": 2,
        "consecutive_loss_limit": 3,
        "atr_period": 14,
        "atr_stop_multiplier": 2.0,
        "hard_stop_conservative": -12.0,
        "hard_stop_opportunistic": -5.0,
        "commission_rate": 0.00075
    },
    "bot_settings": {
        "scan_interval_seconds": 60,
        "mode": "hybrid"
    }
}
EOF

# 2. requirements.txt
cat > requirements.txt << 'EOF'
python-binance==1.0.19
python-dotenv==1.0.0
pandas==2.0.3
numpy==1.24.3
requests==2.31.0
portalocker==2.7.0
EOF

# 3. docker-compose.yml
cat > docker-compose.yml << 'EOF'
services:
  bot:
    build: .
    container_name: trading_bot
    restart: unless-stopped
    volumes:
      - ./logs:/app/logs
      - ./.env:/app/.env
      - ./config.json:/app/config.json
      - ./state.json:/app/state.json
EOF

# 4. binance_client.py
cat > binance_client.py << 'EOF'
from binance.client import Client
from binance.exceptions import BinanceAPIException
import config

class BinanceConnector:
    def __init__(self):
        self.live_client = Client(config.LIVE_API_KEY, config.LIVE_API_SECRET, tld='com')
        self.testnet_client = Client(config.TESTNET_API_KEY, config.TESTNET_API_SECRET, tld='com')
        self.testnet_client.API_URL = config.TESTNET_BASE_URL

        try:
            self.live_client.get_server_time()
            print("✅ Canlı Binance veri bağlantısı başarılı.")
        except BinanceAPIException as e:
            print(f"❌ Canlı API Hatası: {e}")
            exit(1)

        try:
            self.testnet_client.get_server_time()
            print("✅ Testnet emir bağlantısı başarılı.")
        except BinanceAPIException as e:
            print(f"❌ Testnet API Hatası: {e}")
            exit(1)

    def get_current_price(self, symbol):
        try:
            ticker = self.live_client.get_symbol_ticker(symbol=symbol)
            return float(ticker['price'])
        except Exception as e:
            print(f"⚠️  {symbol} fiyat alınamadı: {e}")
            return None

    def get_klines(self, symbol, interval, limit=100):
        try:
            return self.live_client.get_klines(symbol=symbol, interval=interval, limit=limit)
        except Exception as e:
            print(f"⚠️  {symbol} mum verisi alınamadı: {e}")
            return []

    def get_account_balance(self, asset='USDT'):
        try:
            account = self.testnet_client.get_account()
            for bal in account['balances']:
                if bal['asset'] == asset:
                    return float(bal['free'])
        except Exception as e:
            print(f"⚠️  Bakiye alınamadı: {e}")
        return 0.0

    def place_buy_order(self, symbol, quantity):
        try:
            order = self.testnet_client.order_market_buy(symbol=symbol, quantity=quantity)
            print(f"✅ ALIM: {symbol} x {quantity} - Sipariş ID: {order['orderId']}")
            return order
        except Exception as e:
            print(f"❌ Alım hatası ({symbol}): {e}")
            return None

    def place_sell_order(self, symbol, quantity):
        try:
            order = self.testnet_client.order_market_sell(symbol=symbol, quantity=quantity)
            print(f"✅ SATIŞ: {symbol} x {quantity} - Sipariş ID: {order['orderId']}")
            return order
        except Exception as e:
            print(f"❌ Satış hatası ({symbol}): {e}")
            return None

    def get_real_price_from_fills(self, order):
        try:
            fills = order.get('fills', [])
            if not fills:
                return None
            total_qty = 0.0
            total_cost = 0.0
            for fill in fills:
                qty = float(fill['qty'])
                price = float(fill['price'])
                total_qty += qty
                total_cost += qty * price
            if total_qty == 0:
                return None
            return total_cost / total_qty
        except Exception:
            return None
EOF

# 5. terminal.py
cat > terminal.py << 'EOF'
import argparse
import os
import json
import sys
import portalocker
from binance.client import Client
from binance.exceptions import BinanceAPIException
import config

def get_testnet_client():
    client = Client(config.TESTNET_API_KEY, config.TESTNET_API_SECRET, tld='com')
    client.API_URL = config.TESTNET_BASE_URL
    return client

def locked_read_state():
    state_file = os.path.join(os.path.dirname(__file__), "state.json")
    if not os.path.exists(state_file):
        return {}
    with open(state_file, 'r') as f:
        portalocker.lock(f, portalocker.LOCK_SH)
        try:
            return json.load(f)
        finally:
            portalocker.unlock(f)

def locked_write_state(state):
    state_file = os.path.join(os.path.dirname(__file__), "state.json")
    tmp_file = state_file + ".tmp"
    with open(tmp_file, 'w') as f:
        portalocker.lock(f, portalocker.LOCK_EX)
        try:
            json.dump(state, f, indent=2)
        finally:
            portalocker.unlock(f)
    os.replace(tmp_file, state_file)

def do_buy(symbol, amount):
    client = get_testnet_client()
    try:
        order = client.order_market_buy(symbol=symbol, quantity=amount)
        print(f"✅ ALIM BAŞARILI: {symbol} x {amount}")
        print(f"   Sipariş ID: {order['orderId']}")
    except BinanceAPIException as e:
        print(f"❌ Alım hatası: {e}")

def do_sell(symbol, amount):
    client = get_testnet_client()
    try:
        order = client.order_market_sell(symbol=symbol, quantity=amount)
        print(f"✅ SATIŞ BAŞARILI: {symbol} x {amount}")
        print(f"   Sipariş ID: {order['orderId']}")
    except BinanceAPIException as e:
        print(f"❌ Satış hatası: {e}")

def show_balance():
    client = get_testnet_client()
    try:
        account = client.get_account()
        print("\n📊 TESTNET BAKİYESİ:")
        for bal in account['balances']:
            free = float(bal['free'])
            locked = float(bal['locked'])
            if free > 0 or locked > 0:
                print(f"   {bal['asset']}: Serbest={free:.4f}, Kilitli={locked:.4f}")
    except BinanceAPIException as e:
        print(f"❌ Bakiye alınamadı: {e}")

def show_status():
    client = get_testnet_client()
    try:
        server_time = client.get_server_time()
        print("✅ Testnet bağlantısı aktif.")
        print(f"   Sunucu zamanı: {server_time}")
    except BinanceAPIException as e:
        print(f"❌ Bağlantı hatası: {e}")

def stop_bot():
    state = locked_read_state()
    state["running"] = False
    locked_write_state(state)
    print("🛑 Bot durdurma sinyali gönderildi.")

def show_price(symbol):
    from binance_client import BinanceConnector
    conn = BinanceConnector()
    price = conn.get_current_price(symbol)
    if price:
        print(f"💹 {symbol} canlı fiyat: ${price:.2f}")

def set_param(param, value):
    config_path = os.path.join(os.path.dirname(__file__), "config.json")
    try:
        with open(config_path, 'r') as f:
            cfg = json.load(f)
        keys = param.split('.')
        d = cfg
        for key in keys[:-1]:
            d = d.setdefault(key, {})
        d[keys[-1]] = value
        with open(config_path, 'w') as f:
            json.dump(cfg, f, indent=4)
        print(f"✅ '{param}' = {value} olarak güncellendi.")
    except Exception as e:
        print(f"❌ Güncelleme başarısız: {e}")

def add_coin(symbol):
    config_path = os.path.join(os.path.dirname(__file__), "config.json")
    try:
        with open(config_path, 'r') as f:
            cfg = json.load(f)
        symbols = cfg.setdefault("symbols", [])
        if symbol not in symbols:
            symbols.append(symbol)
            with open(config_path, 'w') as f:
                json.dump(cfg, f, indent=4)
            print(f"✅ '{symbol}' sepete eklendi.")
        else:
            print(f"⚠️ '{symbol}' zaten sepette.")
    except Exception as e:
        print(f"❌ Ekleme başarısız: {e}")

def remove_coin(symbol):
    config_path = os.path.join(os.path.dirname(__file__), "config.json")
    try:
        with open(config_path, 'r') as f:
            cfg = json.load(f)
        symbols = cfg.get("symbols", [])
        if symbol in symbols:
            symbols.remove(symbol)
            with open(config_path, 'w') as f:
                json.dump(cfg, f, indent=4)
            print(f"✅ '{symbol}' sepetten çıkarıldı.")
        else:
            print(f"⚠️ '{symbol}' sepette bulunamadı.")
    except Exception as e:
        print(f"❌ Çıkarma başarısız: {e}")

def list_coins():
    config_path = os.path.join(os.path.dirname(__file__), "config.json")
    try:
        with open(config_path, 'r') as f:
            cfg = json.load(f)
        symbols = cfg.get("symbols", [])
        print("\n📋 MEVCUT COİN SEPETİ:")
        for i, sym in enumerate(symbols, 1):
            print(f"   {i}. {sym}")
    except Exception as e:
        print(f"❌ Liste alınamadı: {e}")

def list_params():
    config_path = os.path.join(os.path.dirname(__file__), "config.json")
    try:
        with open(config_path, 'r') as f:
            cfg = json.load(f)
        print("\n⚙️ STRATEJİ PARAMETRELERİ:")
        for key, value in cfg.get("strategy", {}).items():
            print(f"   strategy.{key} = {value}")
        for key, value in cfg.get("bot_settings", {}).items():
            print(f"   bot_settings.{key} = {value}")
    except Exception as e:
        print(f"❌ Parametreler okunamadı: {e}")

def interactive_menu():
    while True:
        print("\n" + "="*50)
        print("🤖 TRADING BOT KONTROL PANELİ")
        print("="*50)
        print("1. Bakiye sorgula")
        print("2. Canlı fiyat sorgula")
        print("3. Manuel alım yap")
        print("4. Manuel satış yap")
        print("5. Botu durdur")
        print("6. Coin sepetini yönet")
        print("7. Strateji parametrelerini güncelle")
        print("8. Bot durumunu kontrol et")
        print("0. Çıkış")
        print("-"*50)

        choice = input("Seçiminiz (0-8): ").strip()

        if choice == "1":
            show_balance()
        elif choice == "2":
            symbol = input("Sembol girin (örn: BTCUSDT): ").strip().upper()
            if symbol:
                show_price(symbol)
        elif choice == "3":
            symbol = input("Sembol girin (örn: BTCUSDT): ").strip().upper()
            try:
                amount = float(input("Miktar girin: ").strip())
                if symbol and amount > 0:
                    do_buy(symbol, amount)
            except ValueError:
                print("❌ Geçersiz miktar.")
        elif choice == "4":
            symbol = input("Sembol girin (örn: BTCUSDT): ").strip().upper()
            try:
                amount = float(input("Miktar girin: ").strip())
                if symbol and amount > 0:
                    do_sell(symbol, amount)
            except ValueError:
                print("❌ Geçersiz miktar.")
        elif choice == "5":
            onay = input("Botu durdurmak istediğinize emin misiniz? (e/h): ").strip().lower()
            if onay == "e":
                stop_bot()
        elif choice == "6":
            while True:
                print("\n--- Coin Sepeti Yönetimi ---")
                print("1. Sepeti listele")
                print("2. Coin ekle")
                print("3. Coin çıkar")
                print("0. Ana menüye dön")
                sub = input("Seçiminiz: ").strip()
                if sub == "1":
                    list_coins()
                elif sub == "2":
                    sym = input("Eklenecek sembol: ").strip().upper()
                    if sym:
                        add_coin(sym)
                elif sub == "3":
                    sym = input("Çıkarılacak sembol: ").strip().upper()
                    if sym:
                        remove_coin(sym)
                elif sub == "0":
                    break
        elif choice == "7":
            while True:
                print("\n--- Parametre Güncelleme ---")
                print("1. Parametreleri listele")
                print("2. Parametre güncelle")
                print("0. Ana menüye dön")
                sub = input("Seçiminiz: ").strip()
                if sub == "1":
                    list_params()
                elif sub == "2":
                    param = input("Parametre adı (örn: strategy.rsi_oversold_threshold): ").strip()
                    try:
                        value = float(input("Yeni değer: ").strip())
                        if param:
                            set_param(param, value)
                    except ValueError:
                        print("❌ Geçersiz değer.")
                elif sub == "0":
                    break
        elif choice == "8":
            show_status()
        elif choice == "0":
            print("👋 Çıkış yapılıyor...")
            break
        else:
            print("❌ Geçersiz seçim.")

def main():
    if len(sys.argv) == 1:
        interactive_menu()
        return

    parser = argparse.ArgumentParser(description="Trading Bot Manuel Kontrol Terminali")
    subparsers = parser.add_subparsers(dest="command")

    buy_parser = subparsers.add_parser("buy")
    buy_parser.add_argument("--symbol", required=True)
    buy_parser.add_argument("--amount", type=float, required=True)
    sell_parser = subparsers.add_parser("sell")
    sell_parser.add_argument("--symbol", required=True)
    sell_parser.add_argument("--amount", type=float, required=True)
    subparsers.add_parser("balance")
    subparsers.add_parser("status")
    subparsers.add_parser("stop")
    price_parser = subparsers.add_parser("price")
    price_parser.add_argument("--symbol", required=True)

    config_parser = subparsers.add_parser("config")
    config_sub = config_parser.add_subparsers(dest="config_command")
    set_param_parser = config_sub.add_parser("set-param")
    set_param_parser.add_argument("--param", required=True)
    set_param_parser.add_argument("--value", type=float, required=True)
    add_coin_parser = config_sub.add_parser("add-coin")
    add_coin_parser.add_argument("--symbol", required=True)
    rem_coin_parser = config_sub.add_parser("remove-coin")
    rem_coin_parser.add_argument("--symbol", required=True)

    args = parser.parse_args()

    if args.command == "buy":
        do_buy(args.symbol, args.amount)
    elif args.command == "sell":
        do_sell(args.symbol, args.amount)
    elif args.command == "balance":
        show_balance()
    elif args.command == "status":
        show_status()
    elif args.command == "stop":
        stop_bot()
    elif args.command == "price":
        show_price(args.symbol)
    elif args.command == "config":
        if args.config_command == "set-param":
            set_param(args.param, args.value)
        elif args.config_command == "add-coin":
            add_coin(args.symbol)
        elif args.config_command == "remove-coin":
            remove_coin(args.symbol)
        else:
            config_parser.print_help()
    else:
        parser.print_help()

if __name__ == "__main__":
    main()
EOF

# 6. main.py (EN ÖNEMLİ DOSYA - tüm yeni özellikler içinde)
cat > main.py << 'EOF'
import time
import json
import os
import logging
import requests
import portalocker
from datetime import datetime
import pandas as pd
import numpy as np
from binance_client import BinanceConnector
import config

LOG_DIR = "logs"
os.makedirs(LOG_DIR, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler(os.path.join(LOG_DIR, "bot.log")),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

STATE_FILE = "state.json"

class TradingBot:
    def __init__(self):
        self.connector = BinanceConnector()
        self.opportunistic_positions = {}
        self.conservative_positions = {}
        self.load_state()
        self.send_telegram("🤖 Bot başlatıldı (Hibrit Strateji v3 - Testnet).")

    def send_telegram(self, message):
        if not config.TELEGRAM_ENABLED:
            return
        try:
            url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
            data = {"chat_id": config.TELEGRAM_CHAT_ID, "text": message, "parse_mode": "HTML"}
            requests.post(url, data=data, timeout=5)
        except Exception as e:
            logger.error(f"Telegram mesajı gönderilemedi: {e}")

    def _locked_load_state(self):
        if not os.path.exists(STATE_FILE):
            return {}
        with open(STATE_FILE, 'r') as f:
            portalocker.lock(f, portalocker.LOCK_SH)
            try:
                return json.load(f)
            finally:
                portalocker.unlock(f)

    def _locked_save_state(self, state):
        tmp_file = STATE_FILE + ".tmp"
        with open(tmp_file, 'w') as f:
            portalocker.lock(f, portalocker.LOCK_EX)
            try:
                json.dump(state, f, indent=2)
            finally:
                portalocker.unlock(f)
        os.replace(tmp_file, STATE_FILE)

    def load_state(self):
        try:
            state = self._locked_load_state()
            self.opportunistic_positions = state.get("opportunistic_positions", {})
            self.conservative_positions = state.get("conservative_positions", {})
            logger.info(f"Hafıza yüklendi: {len(self.opportunistic_positions)} fırsatçı, {len(self.conservative_positions)} muhafazakar pozisyon.")
        except Exception as e:
            logger.error(f"Hafıza yüklenemedi: {e}")

    def save_state(self, running=True):
        state = {
            "running": running,
            "opportunistic_positions": self.opportunistic_positions,
            "conservative_positions": self.conservative_positions,
            "last_update": datetime.now().isoformat()
        }
        try:
            # Mevcut state'teki diğer alanları koru (örneğin last_bnb_buy_date)
            old_state = self._locked_load_state()
            for key in old_state:
                if key not in state:
                    state[key] = old_state[key]
            self._locked_save_state(state)
        except Exception as e:
            logger.error(f"Hafıza kaydedilemedi: {e}")

    def compute_rsi(self, df, period=14):
        delta = df['close'].diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
        rs = avg_gain / avg_loss
        rsi = 100 - (100 / (1 + rs))
        rsi[avg_loss == 0] = 100.0
        rsi[avg_gain == 0] = 0.0
        return rsi

    def compute_atr(self, df, period=14):
        high = df['high'].astype(float)
        low = df['low'].astype(float)
        close_prev = df['close'].astype(float).shift(1)
        tr1 = high - low
        tr2 = (high - close_prev).abs()
        tr3 = (low - close_prev).abs()
        true_range = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = true_range.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
        return atr

    def compute_macd(self, df, fast=12, slow=26, signal=9):
        ema_fast = df['close'].ewm(span=fast, adjust=False).mean()
        ema_slow = df['close'].ewm(span=slow, adjust=False).mean()
        macd_line = ema_fast - ema_slow
        signal_line = macd_line.ewm(span=signal, adjust=False).mean()
        return macd_line, signal_line

    def analyze_coin_opportunistic(self, symbol):
        klines = self.connector.get_klines(symbol, '4h', limit=100)
        if not klines or len(klines) < config.RSI_PERIOD + 1:
            return None
        df = pd.DataFrame(klines, columns=[
            'timestamp', 'open', 'high', 'low', 'close', 'volume',
            'close_time', 'quote_asset_vol', 'trades',
            'taker_buy_base', 'taker_buy_quote', 'ignore'
        ])
        df['close'] = df['close'].astype(float)
        df['volume'] = df['volume'].astype(float)
        rsi_series = self.compute_rsi(df, config.RSI_PERIOD)
        current_rsi = rsi_series.iloc[-2] if len(rsi_series) >= 2 else rsi_series.iloc[-1]
        current_price = float(df['close'].iloc[-2]) if len(df) >= 2 else float(df['close'].iloc[-1])
        avg_vol_10 = df['volume'].iloc[-12:-2].mean() if len(df) >= 12 else df['volume'].iloc[:-1].mean()
        current_vol = df['volume'].iloc[-2] if len(df) >= 2 else df['volume'].iloc[-1]
        vol_surge = current_vol > (avg_vol_10 * config.STRATEGY.get('volume_surge_ratio', 1.5))
        return {
            'symbol': symbol,
            'price': current_price,
            'rsi': round(current_rsi, 2),
            'vol_surge': vol_surge
        }

    def analyze_coin_conservative(self, symbol):
        klines = self.connector.get_klines(symbol, '4h', limit=250)
        if not klines or len(klines) < config.STRATEGY.get('trend_ma_period', 200):
            return None
        df = pd.DataFrame(klines, columns=[
            'timestamp', 'open', 'high', 'low', 'close', 'volume',
            'close_time', 'quote_asset_vol', 'trades',
            'taker_buy_base', 'taker_buy_quote', 'ignore'
        ])
        df['close'] = df['close'].astype(float)
        df['high'] = df['high'].astype(float)
        df['low'] = df['low'].astype(float)

        ma_period = config.STRATEGY.get('trend_ma_period', 200)
        ma = df['close'].rolling(ma_period).mean()
        macd_line, signal_line = self.compute_macd(df,
                                    fast=config.STRATEGY.get('macd_fast', 12),
                                    slow=config.STRATEGY.get('macd_slow', 26),
                                    signal=config.STRATEGY.get('macd_signal', 9))
        idx = -2 if len(df) >= 2 else -1
        current_ma = ma.iloc[idx]
        current_macd = macd_line.iloc[idx]
        current_signal = signal_line.iloc[idx]
        current_price = float(df['close'].iloc[idx])
        current_atr = self.compute_atr(df, config.STRATEGY.get('atr_period', 14)).iloc[idx]

        if current_price > current_ma and current_macd > current_signal:
            trend = "UP"
        elif current_price < current_ma and current_macd < current_signal:
            trend = "DOWN"
        else:
            trend = "NEUTRAL"

        return {
            'symbol': symbol,
            'price': current_price,
            'trend': trend,
            'ma': current_ma,
            'macd': round(current_macd, 2),
            'signal': round(current_signal, 2),
            'atr': current_atr
        }

    def execute_trade(self, symbol, side, quantity, position_type="opportunistic"):
        if side == "BUY":
            order = self.connector.place_buy_order(symbol, quantity)
            if order:
                real_price = self.connector.get_real_price_from_fills(order)
                if real_price is None:
                    real_price = self.connector.get_current_price(symbol)
                if position_type == "opportunistic":
                    self.opportunistic_positions[symbol] = {'qty': quantity, 'buy_price': real_price}
                else:
                    self.conservative_positions[symbol] = {'qty': quantity, 'buy_price': real_price}
                self.save_state()
                self.send_telegram(
                    f"🟢 <b>ALIM ({position_type})</b>\n"
                    f"Sembol: {symbol}\nMiktar: {quantity}\nGerçek Fiyat: ${real_price:.2f}"
                )
        else:
            order = self.connector.place_sell_order(symbol, quantity)
            if order:
                if position_type == "opportunistic":
                    buy_info = self.opportunistic_positions.pop(symbol, None)
                else:
                    buy_info = self.conservative_positions.pop(symbol, None)
                if buy_info:
                    real_price = self.connector.get_real_price_from_fills(order)
                    if real_price is None:
                        real_price = self.connector.get_current_price(symbol)
                    pnl_pct = ((real_price - buy_info['buy_price']) / buy_info['buy_price']) * 100
                    self.save_state()
                    reason = "KAR AL" if pnl_pct > 0 else "ZARAR DURDUR"
                    self.send_telegram(
                        f"🔴 <b>SATIŞ ({position_type})</b>\n"
                        f"Sembol: {symbol}\nSebep: {reason}\n% Kar/Zarar: %{pnl_pct:.2f}"
                    )

    def manage_opportunistic_positions(self):
        for sym in list(self.opportunistic_positions.keys()):
            data = self.analyze_coin_opportunistic(sym)
            if data is None:
                continue
            buy_price = self.opportunistic_positions[sym]['buy_price']
            current_price = data['price']
            rsi = data['rsi']
            pnl_pct = ((current_price - buy_price) / buy_price) * 100

            # ATR tabanlı dinamik stop-loss
            conservative_data = self.analyze_coin_conservative(sym)
            if conservative_data:
                atr = conservative_data.get('atr', 0)
                stop_mult = config.STRATEGY.get('atr_stop_multiplier', 2.0)
                stop_loss_price = buy_price - (atr * stop_mult)
                if current_price <= stop_loss_price:
                    logger.warning(f"ATR STOP LOSS: {sym} fiyat={current_price:.2f} stop={stop_loss_price:.2f}")
                    self.execute_trade(sym, "SELL", self.opportunistic_positions[sym]['qty'], "opportunistic")
                    continue

            # Hard stop (yedek)
            hard_stop = config.STRATEGY.get('hard_stop_opportunistic', -5.0)
            if pnl_pct <= hard_stop:
                logger.warning(f"HARD STOP (fırsatçı): {sym} %{pnl_pct:.2f}")
                self.execute_trade(sym, "SELL", self.opportunistic_positions[sym]['qty'], "opportunistic")
                continue

            if rsi > config.RSI_OVERBOUGHT_THRESHOLD:
                logger.info(f"KAR AL (opportunistic): {sym} RSI={rsi:.2f}")
                self.execute_trade(sym, "SELL", self.opportunistic_positions[sym]['qty'], "opportunistic")

    def manage_conservative_positions(self):
        for sym in list(self.conservative_positions.keys()):
            data = self.analyze_coin_conservative(sym)
            if data is None:
                continue
            buy_price = self.conservative_positions[sym]['buy_price']
            current_price = data['price']
            pnl_pct = ((current_price - buy_price) / buy_price) * 100

            # Hard stop
            hard_stop = config.STRATEGY.get('hard_stop_conservative', -12.0)
            if pnl_pct <= hard_stop:
                logger.warning(f"HARD STOP (muhafazakar): {sym} %{pnl_pct:.2f}")
                self.execute_trade(sym, "SELL", self.conservative_positions[sym]['qty'], "conservative")
                continue

            if data['trend'] == "DOWN":
                logger.info(f"Trend düşüşe döndü, satış: {sym}")
                self.execute_trade(sym, "SELL", self.conservative_positions[sym]['qty'], "conservative")

    def run_conservative_strategy(self):
        self.manage_conservative_positions()

        uptrend_coins = []
        for sym in config.SYMBOLS:
            if sym in self.conservative_positions:
                continue
            data = self.analyze_coin_conservative(sym)
            if data and data['trend'] == "UP":
                uptrend_coins.append((sym, data['price']))

        if not uptrend_coins:
            return

        usdt_balance = self.connector.get_account_balance('USDT')
        conservative_budget = usdt_balance * (config.STRATEGY.get('conservative_allocation_pct', 70) / 100)
        amount_per_coin = conservative_budget / len(uptrend_coins)

        logger.info(f"Muhafazakar alım: {len(uptrend_coins)} coin, bütçe ${conservative_budget:.2f}")
        for sym, price in uptrend_coins:
            qty = amount_per_coin / price
            self.execute_trade(sym, "BUY", round(qty, 5), "conservative")

    def run_opportunistic_strategy(self):
        self.manage_opportunistic_positions()

        if self.opportunistic_positions:
            return

        opportunities = []
        for sym in config.SYMBOLS:
            if sym in self.conservative_positions or sym in self.opportunistic_positions:
                continue
            data = self.analyze_coin_opportunistic(sym)
            if data and data['rsi'] < config.RSI_OVERSOLD_THRESHOLD and data['vol_surge']:
                opportunities.append(data)

        if opportunities:
            best = opportunities[0]
            logger.info(f"Fırsat: {best['symbol']} RSI={best['rsi']}")
            self.send_telegram(f"🔥 <b>FIRSAT SİNYALİ</b>\nSembol: {best['symbol']}\nRSI: {best['rsi']}\nFiyat: ${best['price']:.2f}")
            usdt_balance = self.connector.get_account_balance('USDT')
            trade_amount = usdt_balance * (config.STRATEGY.get('max_single_trade_pct', 2) / 100)
            qty = trade_amount / best['price']
            self.execute_trade(best['symbol'], "BUY", round(qty, 5), "opportunistic")

    def ensure_bnb_balance(self):
        """Cüzdanda BNB yoksa veya azsa otomatik alır (günde 1 kez)."""
        today = datetime.now().strftime("%Y-%m-%d")
        try:
            state = self._locked_load_state()
        except:
            state = {}
        if state.get("last_bnb_buy_date") == today:
            return

        bnb_balance = self.connector.get_account_balance('BNB')
        if bnb_balance is None:
            bnb_balance = 0.0
        if bnb_balance < 0.1:
            usdt_balance = self.connector.get_account_balance('USDT')
            if usdt_balance > 50.0:
                bnb_price = self.connector.get_current_price('BNBUSDT')
                if bnb_price and bnb_price > 0:
                    qty = round(50.0 / bnb_price, 5)
                    logger.info(f"BNB bakiyesi düşük, 50 USDT ile {qty} BNB alınıyor...")
                    order = self.connector.place_buy_order('BNBUSDT', qty)
                    if order:
                        state["last_bnb_buy_date"] = today
                        self._locked_save_state(state)
                        self.send_telegram(f"🟡 Oto BNB Alımı: {qty} BNB @ ${bnb_price:.2f}")

    def check_stop_signal(self):
        try:
            state = self._locked_load_state()
            if not state.get("running", True):
                logger.info("Durdurma sinyali alındı.")
                return True
        except:
            pass
        return False

    def run(self):
        logger.info("Bot başlatıldı (Hibrit Strateji v3 - Testnet).")
        while True:
            if self.check_stop_signal():
                self.save_state(running=False)
                self.send_telegram("🛑 Bot durduruldu.")
                break

            self.ensure_bnb_balance()
            self.run_conservative_strategy()
            self.run_opportunistic_strategy()

            self.save_state(running=True)
            interval = config.BOT_SETTINGS.get('scan_interval_seconds', 60)
            time.sleep(interval)

        logger.info("Bot durduruldu.")

if __name__ == "__main__":
    bot = TradingBot()
    bot.run()
EOF

echo "✅ Tüm dosyalar başarıyla güncellendi!"
echo "Şimdi sırasıyla şu komutları çalıştır:"
echo "  touch state.json"
echo "  docker-compose down"
echo "  docker-compose build --no-cache"
echo "  docker-compose up -d"
echo "  docker-compose logs -f"
