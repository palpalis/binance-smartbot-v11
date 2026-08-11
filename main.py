import time
import json
import os
import logging
import requests
import portalocker
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
import pandas as pd
import numpy as np
from binance_client import BinanceConnector
import config

LOG_DIR = "logs"
os.makedirs(LOG_DIR, exist_ok=True)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
formatter = logging.Formatter('%(asctime)s [%(levelname)s] %(message)s')

file_handler = RotatingFileHandler(os.path.join(LOG_DIR, "hybrid_bot.log"), maxBytes=10*1024*1024, backupCount=5)
file_handler.setFormatter(formatter)
logger.addHandler(file_handler)
console_handler = logging.StreamHandler()
console_handler.setFormatter(formatter)
logger.addHandler(console_handler)

STATE_FILE = "state.json"

class HybridBot:
    def __init__(self):
        self.connector = BinanceConnector()
        self.dca_positions = {}
        self.trading_positions = {}
        self.opp_buy_last = {}
        self.load_state()
        self.send_telegram("🤖 Hibrit Bot başlatıldı (DCA + Trading + Opportunistic Buy)")

    def send_telegram(self, message):
        if not config.TELEGRAM_ENABLED:
            return
        try:
            url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
            data = {"chat_id": config.TELEGRAM_CHAT_ID, "text": message, "parse_mode": "HTML"}
            requests.post(url, data=data, timeout=5)
        except Exception as e:
            logger.error(f"Telegram: {e}")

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
        with open(STATE_FILE, 'w') as f:
            portalocker.lock(f, portalocker.LOCK_EX)
            try:
                json.dump(state, f, indent=2)
            finally:
                portalocker.unlock(f)

    def load_state(self):
        try:
            state = self._locked_load_state()
            self.dca_positions = state.get("dca_positions", {})
            self.trading_positions = state.get("trading_positions", {})
            self.opp_buy_last = state.get("opp_buy_last", {})
            logger.info(f"Durum yüklendi: DCA={len(self.dca_positions)} coin, Trading={len(self.trading_positions)} pozisyon, OppBuy={len(self.opp_buy_last)} kayıt")
        except Exception as e:
            logger.error(f"State yüklenemedi: {e}")

    def save_state(self):
        state = {
            "dca_positions": self.dca_positions,
            "trading_positions": self.trading_positions,
            "opp_buy_last": self.opp_buy_last,
            "last_update": datetime.now().isoformat()
        }
        try:
            self._locked_save_state(state)
        except Exception as e:
            logger.error(f"State kaydedilemedi: {e}")

    # ------------------- DCA MODÜLÜ -------------------
    def execute_dca_buy(self):
        if not config.MODULES.get("dca", True):
            return
        dca_coins = config.DCA_COINS
        if not dca_coins:
            return
        for coin_cfg in dca_coins:
            symbol = coin_cfg['symbol']
            interval_days = coin_cfg['interval_days']
            investment_usdt = coin_cfg['investment_usdt']
            pos = self.dca_positions.get(symbol, {})
            last_buy_str = pos.get('last_buy_time')
            if last_buy_str:
                last_buy = datetime.fromisoformat(last_buy_str)
                if (datetime.now() - last_buy) < timedelta(days=interval_days):
                    continue
            usdt_balance = self.connector.get_account_balance('USDT')
            if usdt_balance < investment_usdt:
                logger.warning(f"DCA {symbol} için bakiye yetersiz: {usdt_balance:.2f} USDT")
                continue
            price = self.connector.get_current_price(symbol)
            if not price:
                continue
            qty = investment_usdt / price
            qty_rounded = self.connector.round_quantity(symbol, qty)
            if qty_rounded <= 0 or not self.connector.validate_notional(symbol, qty_rounded, price):
                continue
            order = self.connector.place_buy_order(symbol, qty_rounded)
            if order:
                real_price = self.connector.get_real_price_from_fills(order) or price
                spent = qty_rounded * real_price
                if symbol in self.dca_positions:
                    old = self.dca_positions[symbol]
                    new_total_qty = old['total_qty'] + qty_rounded
                    new_total_cost = old['total_cost'] + spent
                else:
                    new_total_qty = qty_rounded
                    new_total_cost = spent
                self.dca_positions[symbol] = {
                    'total_qty': new_total_qty,
                    'total_cost': new_total_cost,
                    'last_buy_time': datetime.now().isoformat()
                }
                self.save_state()
                avg_price = new_total_cost / new_total_qty if new_total_qty > 0 else 0
                self.send_telegram(f"🟢 DCA ALIM {symbol}\nMiktar: {qty_rounded}\nFiyat: ${real_price:.2f}\nOrt. maliyet: ${avg_price:.2f}")
                logger.info(f"DCA ALIM {symbol} {qty_rounded} @ {real_price}")
            time.sleep(1)

    # ------------------- YARDIMCI FONKSIYONLAR (Trading ve OppBuy için) -------------------
    def get_klines_df(self, symbol, interval, limit=200):
        klines = self.connector.get_klines(symbol, interval, limit)
        if not klines:
            return None
        df = pd.DataFrame(klines, columns=[
            'timestamp', 'open', 'high', 'low', 'close', 'volume',
            'close_time', 'quote_asset_vol', 'trades',
            'taker_buy_base', 'taker_buy_quote', 'ignore'
        ])
        df['close'] = df['close'].astype(float)
        df['high'] = df['high'].astype(float)
        df['low'] = df['low'].astype(float)
        df['volume'] = df['volume'].astype(float)
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        return df

    def compute_supertrend(self, df, period=10, multiplier=3.0):
        high = df['high']
        low = df['low']
        close = df['close']
        tr1 = high - low
        tr2 = (high - close.shift()).abs()
        tr3 = (low - close.shift()).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
        hl_avg = (high + low) / 2
        upper_band = hl_avg + multiplier * atr
        lower_band = hl_avg - multiplier * atr
        trend = pd.Series(1, index=df.index)
        for i in range(1, len(df)):
            if close.iloc[i] > upper_band.iloc[i-1]:
                trend.iloc[i] = 1
            elif close.iloc[i] < lower_band.iloc[i-1]:
                trend.iloc[i] = -1
            else:
                trend.iloc[i] = trend.iloc[i-1]
        return trend

    def get_trading_signal(self, symbol):
        strategy = config.TRADING_STRATEGY
        df = self.get_klines_df(symbol, '1d', 200)
        if df is None or len(df) < 100:
            return 0
        if strategy == "supertrend":
            trend = self.compute_supertrend(df, config.SUPERTREND_PARAMS.get('atr_period',10), config.SUPERTREND_PARAMS.get('multiplier',3.0))
            return 1 if trend.iloc[-1] == 1 else -1
        elif strategy == "triple_ma":
            short = config.TRIPLE_MA_PARAMS.get('short_period',9)
            mid = config.TRIPLE_MA_PARAMS.get('mid_period',21)
            long = config.TRIPLE_MA_PARAMS.get('long_period',50)
            short_ma = df['close'].rolling(short).mean().iloc[-1]
            mid_ma = df['close'].rolling(mid).mean().iloc[-1]
            long_ma = df['close'].rolling(long).mean().iloc[-1]
            if short_ma > mid_ma > long_ma:
                return 1
            elif short_ma < mid_ma < long_ma:
                return -1
            else:
                return 0
        else:
            return 0

    # ------------------- TRADING MODÜLÜ -------------------
    def run_trading_strategy(self):
        if not config.MODULES.get("trading", True):
            return
        for sym in list(self.trading_positions.keys()):
            signal = self.get_trading_signal(sym)
            if signal == -1:
                self.execute_trading_sell(sym, "trend_sell")
                continue
            pos = self.trading_positions[sym]
            current_price = self.connector.get_current_price(sym)
            if current_price:
                pnl_pct = (current_price - pos['buy_price']) / pos['buy_price'] * 100
                if current_price > pos.get('peak', pos['buy_price']):
                    pos['peak'] = current_price
                    self.trading_positions[sym] = pos
                    self.save_state()
                trailing_pct = config.TRADING_RISK.get('trailing_stop_pct', 8.0)
                if (pos['peak'] - current_price) / pos['peak'] * 100 >= trailing_pct:
                    self.execute_trading_sell(sym, "trailing_stop")
                    continue
                hard_stop = config.TRADING_RISK.get('hard_stop_pct', -8.0)
                if pnl_pct <= hard_stop:
                    self.execute_trading_sell(sym, "hard_stop")
                    continue
        if len(self.trading_positions) >= config.TRADING_RISK.get('max_open_positions',3):
            return
        for sym in config.TRADING_COINS:
            if sym in self.dca_positions or sym in self.trading_positions:
                continue
            signal = self.get_trading_signal(sym)
            if signal == 1:
                usdt_balance = self.connector.get_account_balance('USDT')
                trade_amount = usdt_balance * (config.TRADING_RISK.get('max_single_trade_pct',2)/100)
                if trade_amount <= 0:
                    continue
                price = self.connector.get_current_price(sym)
                if not price: continue
                qty = trade_amount / price
                qty_rounded = self.connector.round_quantity(sym, qty)
                if qty_rounded <= 0 or not self.connector.validate_notional(sym, qty_rounded, price):
                    continue
                order = self.connector.place_buy_order(sym, qty_rounded)
                if order:
                    real_price = self.connector.get_real_price_from_fills(order) or price
                    self.trading_positions[sym] = {
                        'qty': qty_rounded,
                        'buy_price': real_price,
                        'peak': real_price,
                        'entry_time': datetime.now().isoformat()
                    }
                    self.save_state()
                    self.send_telegram(f"🟢 TRADING ALIM {sym}\nMiktar: {qty_rounded}\nFiyat: ${real_price:.2f}")
                    logger.info(f"TRADING ALIM {sym} {qty_rounded} @ {real_price}")
                time.sleep(1)

    def execute_trading_sell(self, symbol, reason):
        if symbol not in self.trading_positions:
            return
        pos = self.trading_positions[symbol]
        order = self.connector.place_sell_order(symbol, pos['qty'])
        if order:
            sell_price = self.connector.get_real_price_from_fills(order) or self.connector.get_current_price(symbol)
            pnl_pct = (sell_price - pos['buy_price']) / pos['buy_price'] * 100
            del self.trading_positions[symbol]
            self.save_state()
            self.send_telegram(f"🔴 TRADING SATIŞ {symbol}\nSebep: {reason}\nSatış: ${sell_price:.2f}\nK/Z: %{pnl_pct:.2f}")
            logger.info(f"TRADING SATIŞ {symbol} @ {sell_price} ({reason}) PnL %{pnl_pct:.2f}")

    # ------------------- OPPORTUNISTIC BUY MODÜLÜ -------------------
    def check_opportunistic_buy_signal(self, symbol):
        cfg_opp = config.OPPORTUNISTIC_BUY
        signal_type = cfg_opp.get('signal_type', 'supertrend')
        df = self.get_klines_df(symbol, '1d', 100)
        if df is None or len(df) < 50:
            return False
        if signal_type == 'supertrend':
            period = config.SUPERTREND_PARAMS.get('atr_period', 10)
            mult = config.SUPERTREND_PARAMS.get('multiplier', 3.0)
            trend = self.compute_supertrend(df, period, mult)
            if len(trend) >= 2 and trend.iloc[-2] == -1 and trend.iloc[-1] == 1:
                return True
        elif signal_type == 'rsi_volume':
            rsi_period = cfg_opp.get('rsi_period', 14)
            rsi_oversold = cfg_opp.get('rsi_oversold', 35)
            vol_ratio = cfg_opp.get('volume_surge_ratio', 2.0)
            close = df['close']
            delta = close.diff()
            gain = delta.clip(lower=0)
            loss = -delta.clip(upper=0)
            avg_gain = gain.ewm(alpha=1/rsi_period, min_periods=rsi_period, adjust=False).mean()
            avg_loss = loss.ewm(alpha=1/rsi_period, min_periods=rsi_period, adjust=False).mean()
            rs = avg_gain / avg_loss
            rsi = 100 - (100/(1+rs))
            if rsi.iloc[-1] < rsi_oversold:
                vol_ma = df['volume'].rolling(20).mean().iloc[-1]
                if df['volume'].iloc[-1] > vol_ma * vol_ratio:
                    return True
        return False

    def run_opportunistic_buy(self):
        if False:  # opportunistic_buy modülü artık sadece kendi enabled ayarı ile kontrol ediliyor
            return
        cfg_opp = config.OPPORTUNISTIC_BUY
        if not cfg_opp.get('enabled', False):
            return
        max_single_pct = cfg_opp.get('max_single_buy_pct', 1)
        cooldown_hours = cfg_opp.get('cooldown_hours', 24)
        now = datetime.now()
        month_ago = now - timedelta(days=30)
        monthly_buy_count = sum(1 for t in self.opp_buy_last.values() if datetime.fromisoformat(t) > month_ago)
        max_monthly_pct = cfg_opp.get('max_monthly_buy_pct', 5)
        max_monthly_count = int((max_monthly_pct / max_single_pct))
        if monthly_buy_count >= max_monthly_count:
            logger.info("Aylık alım limitine ulaşıldı, opportunistic buy atlanıyor.")
            return
        for sym in config.TRADING_COINS:
            if sym in self.dca_positions:
                continue
            last = self.opp_buy_last.get(sym)
            if last and (now - datetime.fromisoformat(last)) < timedelta(hours=cooldown_hours):
                continue
            if self.check_opportunistic_buy_signal(sym):
                usdt_balance = self.connector.get_account_balance('USDT')
                amount = usdt_balance * (max_single_pct / 100)
                if amount <= 0:
                    continue
                price = self.connector.get_current_price(sym)
                if not price:
                    continue
                qty = amount / price
                qty_rounded = self.connector.round_quantity(sym, qty)
                if qty_rounded <= 0 or not self.connector.validate_notional(sym, qty_rounded, price):
                    continue
                order = self.connector.place_buy_order(sym, qty_rounded)
                if order:
                    real_price = self.connector.get_real_price_from_fills(order) or price
                    self.opp_buy_last[sym] = datetime.now().isoformat()
                    self.save_state()
                    self.send_telegram(f"🌟 OPPORTUNISTIC ALIM {sym}\nSinyal: {cfg_opp.get('signal_type','supertrend')}\nMiktar: {qty_rounded}\nFiyat: ${real_price:.2f}\nHarcanan: ${amount:.2f}")
                    logger.info(f"OPP BUY {sym} {qty_rounded} @ {real_price} (sinyal: {cfg_opp.get('signal_type','supertrend')})")
                time.sleep(1)

    # ------------------- BNB YAKIT -------------------
    def ensure_bnb_balance(self):
        if not config.AUTO_BNB_ENABLED:
            return
        today = datetime.now().strftime("%Y-%m-%d")
        try:
            state = self._locked_load_state()
        except:
            state = {}
        if state.get("last_bnb_buy_date") == today:
            return
        bnb_balance = self.connector.get_account_balance('BNB')
        if bnb_balance < config.AUTO_BNB_THRESHOLD:
            usdt_balance = self.connector.get_account_balance('USDT')
            if usdt_balance > config.AUTO_BNB_AMOUNT_USDT:
                bnb_price = self.connector.get_current_price('BNBUSDT')
                if bnb_price:
                    qty = config.AUTO_BNB_AMOUNT_USDT / bnb_price
                    qty = self.connector.round_quantity('BNBUSDT', qty)
                    if qty > 0 and self.connector.validate_notional('BNBUSDT', qty, bnb_price):
                        order = self.connector.place_buy_order('BNBUSDT', qty)
                        if order:
                            state["last_bnb_buy_date"] = today
                            self._locked_save_state(state)
                            self.send_telegram(f"🟡 BNB takviyesi: {qty} BNB @ ${bnb_price:.2f}")

    # ------------------- ANA DÖNGÜ -------------------
    def run(self):
        logger.info("Hibrit Bot başlatıldı (DCA + Trading + Opportunistic Buy)")
        consecutive_errors = 0
        while True:
            try:
                self.ensure_bnb_balance()
                if config.MODULES.get("dca", True):
                    self.execute_dca_buy()
                if config.MODULES.get("trading", True):
                    self.run_trading_strategy()
                if config.MODULES.get("opportunistic_buy", False):
                    self.run_opportunistic_buy()
                self.save_state()
                consecutive_errors = 0
                interval = config.BOT_SETTINGS.get('scan_interval_seconds', 3600)
                time.sleep(interval)
            except Exception as e:
                consecutive_errors += 1
                logger.error(f"Döngü hatası ({consecutive_errors}): {e}", exc_info=True)
                if consecutive_errors >= 5:
                    self.send_telegram("⚠️ KRİTİK HATA: Bot durduruluyor.")
                    break
                time.sleep(60)

if __name__ == "__main__":
    bot = HybridBot()
    bot.run()
