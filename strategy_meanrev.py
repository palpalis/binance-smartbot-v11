#!/usr/bin/env python3
"""
strategy_meanrev.py — Katman 4.3: Mean Reversion Strateji Modülü
RSI + Bollinger Bands + Volume surge + Funding rate filtresi
Sadece SIDEWAYS rejimlerde aktif
"""

from __future__ import annotations
import logging
from datetime import datetime, timedelta
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────
# KONFİGÜRASYON
# ──────────────────────────────────────────────────────────────

@dataclass
class MeanRevConfig:
    symbol: str
    
    # RSI
    rsi_period: int = 14
    rsi_oversold: int = 30
    rsi_overbought: int = 70
    rsi_exit: int = 55  # Orta seviyeye dönünce çık
    
    # Bollinger Bands
    bb_period: int = 20
    bb_std: float = 2.0
    bb_exit_at_mid: bool = True  # Orta banda dokununca çık
    
    # Volume
    vol_lookback: int = 20
    vol_surge_ratio: float = 1.5  # Hacim ortalamanın 1.5x'i
    
    # Funding Rate (kısa vadeli dip sinyali)
    use_funding: bool = True
    funding_threshold: float = 0.0  # Negatif funding = long tarafı avantajlı
    
    # Giriş koşulları
    require_rsi_oversold: bool = True
    require_bb_lower: bool = True
    require_vol_surge: bool = False  # Opsiyonel
    require_funding_neg: bool = False  # Opsiyonel
    
    # Çıkış
    exit_rsi: int = 55
    exit_bb_mid: bool = True
    time_stop_days: int = 10
    hard_stop_pct: float = 3.0  # Mean rev için dar stop
    trailing_stop_pct: float = 2.0
    
    # Risk
    max_position_pct: float = 0.015  # Sermayenin %1.5'i (daha küçük)
    kelly_fraction: float = 0.25
    
    # Filtreler
    min_volume_ratio: float = 0.5
    max_spread_pct: float = 0.1


@dataclass
class MeanRevPosition:
    symbol: str
    qty: float = 0.0
    entry_price: float = 0.0
    entry_time: Optional[datetime] = None
    hard_stop: float = 0.0
    trailing_stop: float = 0.0
    peak_price: float = 0.0
    is_active: bool = False
    strategy: str = "meanrev"
    unrealized_pnl_pct: float = 0.0
    entry_rsi: float = 0.0
    entry_bb_pos: float = 0.0


# ──────────────────────────────────────────────────────────────
# İNDİKATÖRLER
# ──────────────────────────────────────────────────────────────

class MeanRevIndicators:
    @staticmethod
    def rsi(close: pd.Series, period: int = 14) -> pd.Series:
        delta = close.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
        rs = avg_gain / avg_loss.replace(0, np.nan)
        return (100 - (100 / (1 + rs))).fillna(50)
    
    @staticmethod
    def bollinger_bands(close: pd.Series, period: int = 20, std: float = 2.0) -> pd.DataFrame:
        mid = close.rolling(period).mean()
        std_dev = close.rolling(period).std()
        upper = mid + std * std_dev
        lower = mid - std * std_dev
        
        result = pd.DataFrame(index=close.index)
        result['bb_mid'] = mid
        result['bb_upper'] = upper
        result['bb_lower'] = lower
        result['bb_width'] = (upper - lower) / mid * 100
        result['bb_position'] = (close - lower) / (upper - lower)  # 0=alt, 0.5=orta, 1=üst
        result['bb_squeeze'] = result['bb_width'] < result['bb_width'].rolling(50).quantile(0.2)
        return result
    
    @staticmethod
    def volume_analysis(df: pd.DataFrame, lookback: int = 20) -> pd.DataFrame:
        volume = df['volume'].astype(float)
        close = df['close'].astype(float)
        
        result = pd.DataFrame(index=df.index)
        result['vol_ma'] = volume.rolling(lookback).mean()
        result['vol_ratio'] = volume / result['vol_ma']
        result['vol_surge'] = volume > result['vol_ma'] * 1.5
        
        # CVD
        typical = (df['high'] + df['low'] + close) / 3
        price_change = typical.diff()
        buy_vol = volume.where(price_change > 0, 0)
        sell_vol = volume.where(price_change < 0, 0)
        result['cvd'] = (buy_vol - sell_vol).cumsum()
        result['cvd_slope'] = (result['cvd'] / result['cvd'].shift(10) - 1) * 100
        
        return result
    
    @staticmethod
    def compute_all(df: pd.DataFrame, config: MeanRevConfig) -> pd.DataFrame:
        close = df['close'].astype(float)
        result = pd.DataFrame(index=df.index)
        
        # RSI
        result['rsi'] = MeanRevIndicators.rsi(close, config.rsi_period)
        
        # Bollinger Bands
        bb = MeanRevIndicators.bollinger_bands(close, config.bb_period, config.bb_std)
        for col in bb.columns:
            result[f'bb_{col}'] = bb[col]
        
        # Volume
        vol = MeanRevIndicators.volume_analysis(df, config.vol_lookback)
        for col in vol.columns:
            result[f'vol_{col}'] = vol[col]
        
        # Funding (placeholder)
        result['funding_rate'] = 0.0
        
        # Fiyat
        result['close'] = close
        result['high'] = df['high'].astype(float)
        result['low'] = df['low'].astype(float)
        
        return result


# ──────────────────────────────────────────────────────────────
# MEAN REVERSION STRATEJİ
# ──────────────────────────────────────────────────────────────

class MeanRevStrategy:
    """
    Mean Reversion: RSI oversold + BB alt band + Volume surge
    Sadece SIDEWAYS_LOW_VOL / SIDEWAYS_HIGH_VOL rejimlerinde aktif
    Hızlı giriş - hızlı çıkış (scalping tarzı)
    """
    
    def __init__(self, config: MeanRevConfig, binance_connector, risk_engine):
        self.config = config
        self.connector = binance_connector
        self.risk = risk_engine
        self.position = MeanRevPosition(symbol=config.symbol)
        self.indicators = MeanRevIndicators()
        self.state_file = f"meanrev_state_{config.symbol}.json"
    
    def load_state(self):
        import json, os, portalocker
        if not os.path.exists(self.state_file):
            return
        try:
            with open(self.state_file, 'r') as f:
                portalocker.lock(f, portalocker.LOCK_SH)
                try:
                    data = json.load(f)
                finally:
                    portalocker.unlock(f)
            
            self.position.qty = data.get('qty', 0)
            self.position.entry_price = data.get('entry_price', 0)
            self.position.entry_time = datetime.fromisoformat(data['entry_time']) if data.get('entry_time') else None
            self.position.hard_stop = data.get('hard_stop', 0)
            self.position.trailing_stop = data.get('trailing_stop', 0)
            self.position.peak_price = data.get('peak_price', 0)
            self.position.is_active = data.get('is_active', False)
            self.position.unrealized_pnl_pct = data.get('unrealized_pnl_pct', 0)
            self.position.entry_rsi = data.get('entry_rsi', 0)
            self.position.entry_bb_pos = data.get('entry_bb_pos', 0)
        except Exception as e:
            logger.error(f"MeanRev state yükleme hatası: {e}")
    
    def save_state(self):
        import json, portalocker
        data = {
            'symbol': self.config.symbol,
            'qty': self.position.qty,
            'entry_price': self.position.entry_price,
            'entry_time': self.position.entry_time.isoformat() if self.position.entry_time else None,
            'hard_stop': self.position.hard_stop,
            'trailing_stop': self.position.trailing_stop,
            'peak_price': self.position.peak_price,
            'is_active': self.position.is_active,
            'unrealized_pnl_pct': self.position.unrealized_pnl_pct,
            'entry_rsi': self.position.entry_rsi,
            'entry_bb_pos': self.position.entry_bb_pos,
            'updated_at': datetime.now().isoformat(),
        }
        try:
            with open(self.state_file, 'w') as f:
                portalocker.lock(f, portalocker.LOCK_EX)
                try:
                    json.dump(data, f, indent=2)
                finally:
                    portalocker.unlock(f)
        except Exception as e:
            logger.error(f"MeanRev state kaydetme hatası: {e}")
    
    def analyze(self, df: pd.DataFrame) -> Dict:
        if len(df) < max(self.config.bb_period, self.config.rsi_period) + 20:
            return {"signal": "none", "reason": "Yetersiz veri"}
        
        ind = self.indicators.compute_all(df, self.config)
        last = ind.iloc[-1]
        prev = ind.iloc[-2]
        
        close = last['close']
        
        # ─── GİRİŞ KOŞULLARI ───
        entry_conditions = []
        
        # 1. RSI oversold
        rsi_oversold = last['rsi'] < self.config.rsi_oversold
        if self.config.require_rsi_oversold:
            entry_conditions.append(("RSI Oversold", rsi_oversold))
        entry_conditions.append(("RSI Level", last['rsi']))
        
        # 2. BB alt band
        bb_at_lower = last['bb_bb_position'] < 0.1  # Alt bandın çok yakınında
        if self.config.require_bb_lower:
            entry_conditions.append(("BB Lower Band", bb_at_lower))
        entry_conditions.append(("BB Position", last['bb_bb_position']))
        
        # 3. Volume surge
        vol_surge = last['vol_vol_surge'] if 'vol_vol_surge' in last else False
        vol_ratio = last.get('vol_vol_ratio', 1)
        if self.config.require_vol_surge:
            entry_conditions.append(("Volume Surge", vol_surge))
        entry_conditions.append(("Vol Ratio", vol_ratio))
        
        # 4. Funding negatif
        funding_neg = last.get('funding_rate', 0) < self.config.funding_threshold
        if self.config.require_funding_neg:
            entry_conditions.append(("Funding Negative", funding_neg))
        entry_conditions.append(("Funding", last.get('funding_rate', 0)))
        
        # 5. BB squeeze (volatilite daralması - patlama öncesi)
        bb_squeeze = last.get('bb_bb_squeeze', False)
        entry_conditions.append(("BB Squeeze", bb_squeeze))
        
        # 6. CVD slope pozitif (akumulasyon)
        cvd_slope = last.get('vol_cvd_slope', 0)
        entry_conditions.append(("CVD Slope", cvd_slope))
        
        all_entry = all(v for _, v in entry_conditions if isinstance(v, bool))
        
        # ─── ÇIKIŞ KOŞULLARI ───
        exit_conditions = []
        exit_reasons = []
        
        if self.position.is_active:
            # RSI çıkış seviyesine ulaştı
            if last['rsi'] > self.config.exit_rsi:
                exit_conditions.append(True)
                exit_reasons.append(f"RSI Exit: {last['rsi']:.1f} > {self.config.exit_rsi}")
            
            # BB orta banda dokundu
            if self.config.exit_bb_mid and last['bb_bb_position'] > 0.45:
                exit_conditions.append(True)
                exit_reasons.append(f"BB Mid Touch: pos={last['bb_bb_position']:.2f}")
            
            # Hard stop
            if close <= self.position.hard_stop:
                exit_conditions.append(True)
                exit_reasons.append(f"Hard Stop: ${self.position.hard_stop:.2f}")
            
            # Trailing stop (kârda ise)
            if close > self.position.entry_price and close <= self.position.trailing_stop:
                exit_conditions.append(True)
                exit_reasons.append(f"Trailing Stop: ${self.position.trailing_stop:.2f}")
            
            # Time stop
            if self.position.entry_time:
                hold_days = (datetime.now() - self.position.entry_time).days
                if hold_days > self.config.time_stop_days:
                    exit_conditions.append(True)
                    exit_reasons.append(f"Time Stop: {hold_days} gün")
            
            # BB genişlemesi (volatilite patlaması - risk)
            if last.get('bb_bb_width', 0) > last.get('bb_bb_width', 0).rolling(20).mean() * 2:
                exit_conditions.append(True)
                exit_reasons.append("BB Expansion - Volatility spike")
        
        should_exit = any(exit_conditions) if self.position.is_active else False
        
        # ─── STOP HESAPLAMA ───
        # Mean rev için ATR yerine BB width kullan
        bb_width_pct = last.get('bb_bb_width', 2.0)
        atr_pct_est = bb_width_pct / 4  # Yaklaşık
        
        hard_stop_price = close * (1 - self.config.hard_stop_pct / 100)
        trailing_stop_price = close * (1 - self.config.trailing_stop_pct / 100)
        
        return {
            "signal": "buy" if all_entry and not self.position.is_active else 
                      "exit" if should_exit else 
                      "hold",
            "entry_conditions": entry_conditions,
            "exit_reasons": exit_reasons,
            "stops": {
                "hard_stop": hard_stop_price,
                "trailing_stop": trailing_stop_price,
                "atr_pct": atr_pct_est,
            },
            "indicators": {
                "close": close,
                "rsi": last['rsi'],
                "bb_position": last['bb_bb_position'],
                "bb_width": last.get('bb_bb_width', 0),
                "bb_squeeze": bb_squeeze,
                "vol_ratio": vol_ratio,
                "vol_surge": vol_surge,
                "funding_rate": last.get('funding_rate', 0),
                "cvd_slope": cvd_slope,
            },
            "levels": {
                "bb_upper": last['bb_bb_upper'],
                "bb_mid": last['bb_bb_mid'],
                "bb_lower": last['bb_bb_lower'],
            }
        }
    
    def execute_buy(self, analysis: Dict, equity: float, risk_mult: float = 1.0) -> Optional[Dict]:
        if not self.position.is_active and analysis["signal"] == "buy":
            entry_price = analysis["indicators"]["close"]
            hard_stop = analysis["stops"]["hard_stop"]
            
            position_usdt, _ = self.risk.calculate_position_size(
                portfolio=None, symbol=self.config.symbol,
                entry_price=entry_price, stop_price=hard_stop,
                strategy="meanrev", win_rate=0.6,  # Mean rev win rate genelde yüksek
                regime_multiplier=risk_mult, atr_pct=analysis["stops"]["atr_pct"]/100
            )
            
            max_usdt = equity * self.config.max_position_pct
            position_usdt = min(position_usdt, max_usdt)
            
            if position_usdt < 15:
                return None
            
            price = self.connector.get_current_price(self.config.symbol)
            if not price:
                return None
            
            qty = position_usdt / price
            qty_rounded = self.connector.round_quantity(self.config.symbol, qty)
            
            if qty_rounded <= 0 or not self.connector.validate_notional(self.config.symbol, qty_rounded, price):
                return None
            
            order = self.connector.place_buy_order(self.config.symbol, qty_rounded)
            if not order:
                return None
            
            real_price = self.connector.get_real_price_from_fills(order) or price
            spent = qty_rounded * real_price
            
            self.position.is_active = True
            self.position.qty = qty_rounded
            self.position.entry_price = real_price
            self.position.entry_time = datetime.now()
            self.position.hard_stop = analysis["stops"]["hard_stop"]
            self.position.trailing_stop = analysis["stops"]["trailing_stop"]
            self.position.peak_price = real_price
            self.position.entry_rsi = analysis["indicators"]["rsi"]
            self.position.entry_bb_pos = analysis["indicators"]["bb_position"]
            
            self.save_state()
            
            logger.info(f"🟢 MEANREV GİRİŞ {self.config.symbol} | "
                       f"Miktar: {qty_rounded:.6f} @ ${real_price:.2f} | "
                       f"RSI: {self.position.entry_rsi:.1f} | "
                       f"BB Pos: {self.position.entry_bb_pos:.2f} | "
                       f"HardStop: ${self.position.hard_stop:.2f}")
            
            return {
                "symbol": self.config.symbol,
                "action": "entry",
                "qty": qty_rounded,
                "price": real_price,
                "spent": spent,
                "stops": {"hard": self.position.hard_stop, "trail": self.position.trailing_stop},
                "analysis": analysis,
            }
        
        return None
    
    def execute_exit(self, analysis: Dict, reason: str) -> Optional[Dict]:
        if not self.position.is_active:
            return None
        
        price = self.connector.get_current_price(self.config.symbol)
        if not price:
            return None
        
        order = self.connector.place_sell_order(self.config.symbol, self.position.qty)
        if not order:
            return None
        
        sell_price = self.connector.get_real_price_from_fills(order) or price
        pnl_pct = (sell_price - self.position.entry_price) / self.position.entry_price * 100
        pnl_usdt = self.position.qty * (sell_price - self.position.entry_price)
        hold_days = (datetime.now() - self.position.entry_time).days if self.position.entry_time else 0
        
        logger.info(f"🔴 MEANREV ÇIKIŞ {self.config.symbol} | "
                   f"Sebep: {reason} | "
                   f"Satış: ${sell_price:.2f} | "
                   f"K/Z: %{pnl_pct:.2f} (${pnl_usdt:.2f}) | "
                   f"Süre: {hold_days}g | "
                   f"Entry RSI: {self.position.entry_rsi:.1f} -> Exit RSI: {analysis['indicators']['rsi']:.1f}")
        
        result = {
            "symbol": self.config.symbol,
            "action": "exit",
            "qty": self.position.qty,
            "entry_price": self.position.entry_price,
            "exit_price": sell_price,
            "pnl_pct": pnl_pct,
            "pnl_usdt": pnl_usdt,
            "reason": reason,
            "hold_days": hold_days,
        }
        
        self.position = MeanRevPosition(symbol=self.config.symbol)
        self.save_state()
        
        return result
    
    def update_trailing(self, current_price: float):
        if not self.position.is_active:
            return
        
        if current_price > self.position.peak_price:
            self.position.peak_price = current_price
            new_trail = current_price * (1 - self.config.trailing_stop_pct / 100)
            if new_trail > self.position.trailing_stop:
                self.position.trailing_stop = new_trail
                self.save_state()
    
    def get_status(self) -> Dict:
        return {
            "symbol": self.config.symbol,
            "is_active": self.position.is_active,
            "qty": self.position.qty,
            "entry_price": self.position.entry_price,
            "peak_price": self.position.peak_price,
            "hard_stop": self.position.hard_stop,
            "trailing_stop": self.position.trailing_stop,
            "unrealized_pnl_pct": self.position.unrealized_pnl_pct,
            "entry_time": self.position.entry_time.isoformat() if self.position.entry_time else None,
            "hold_days": (datetime.now() - self.position.entry_time).days if self.position.entry_time else 0,
            "entry_rsi": self.position.entry_rsi,
            "entry_bb_pos": self.position.entry_bb_pos,
        }


# ──────────────────────────────────────────────────────────────
# PORTFÖY YÖNETİCİSİ
# ──────────────────────────────────────────────────────────────

class MeanRevPortfolioManager:
    def __init__(self, binance_connector, risk_engine, regime_manager):
        self.connector = binance_connector
        self.risk = risk_engine
        self.regime = regime_manager
        self.strategies: Dict[str, MeanRevStrategy] = {}
        self.enabled = True
        self.max_concurrent = 5  # Mean rev daha çok pozisyon alabilir
    
    def add_symbol(self, config: MeanRevConfig):
        strat = MeanRevStrategy(config, self.connector, self.risk)
        strat.load_state()
        self.strategies[config.symbol] = strat
        logger.info(f"MeanRev stratejisi eklendi: {config.symbol}")
    
    def run_all(self, klines_data: Dict[str, pd.DataFrame], equity: float) -> List[Dict]:
        if not self.enabled:
            return []
        
        results = []
        regime_info = self.regime.get_regime_info()
        regime = regime_info["regime"]
        risk_mult = regime_info["risk_multiplier"]
        
        # Sadece sideways rejimlerde
        allowed_regimes = ["SIDEWAYS_LOW_VOL", "SIDEWAYS_HIGH_VOL"]
        if regime not in allowed_regimes:
            return []
        
        active_count = sum(1 for s in self.strategies.values() if s.position.is_active)
        
        for symbol, strat in self.strategies.items():
            if symbol not in klines_data:
                continue
            
            df = klines_data[symbol]
            analysis = strat.analyze(df)
            
            if strat.position.is_active:
                current_price = analysis["indicators"]["close"]
                strat.update_trailing(current_price)
                strat.position.unrealized_pnl_pct = (
                    (current_price - strat.position.entry_price) / strat.position.entry_price * 100
                )
                
                if analysis["signal"] == "exit":
                    for reason in analysis["exit_reasons"]:
                        result = strat.execute_exit(analysis, reason)
                        if result:
                            results.append(result)
                            active_count -= 1
                            break
            
            elif analysis["signal"] == "buy" and active_count < self.max_concurrent:
                allowed, reason = self.risk.is_trading_allowed(
                    self._get_portfolio_state(), "meanrev"
                )
                if allowed:
                    result = strat.execute_buy(analysis, equity, risk_mult)
                    if result:
                        results.append(result)
                        active_count += 1
        
        return results

    def _get_portfolio_state(self):
        """Risk engine için portföy state oluştur"""
        from risk_engine import PortfolioState, Position
        state = PortfolioState()
        for s in self.strategies.values():
            if s.position.is_active:
                state.positions[s.config.symbol] = Position(
                    symbol=s.config.symbol,
                    qty=s.position.total_qty if hasattr(s.position, 'total_qty') else s.position.qty,
                    entry_price=s.position.avg_entry_price if hasattr(s.position, 'avg_entry_price') else s.position.entry_price,
                    entry_time=s.position.entry_time or datetime.now(),
                    current_price=s.position.peak_price,
                    strategy="meanrev",
                )
        return state

    def get_all_status(self) -> Dict:
        return {s: st.get_status() for s, st in self.strategies.items()}


# ──────────────────────────────────────────────────────────────
# TEST
# ──────────────────────────────────────────────────────────────

def generate_meanrev_test_data(n: int = 200) -> pd.DataFrame:
    """Yatay piyasa + dip/tepe formları"""
    np.random.seed(456)
    dates = pd.date_range(end=datetime.now(), periods=n, freq='4H')
    
    prices = [50000]
    for i in range(1, n):
        # Yatay: sinus dalgası + noise
        cycle = np.sin(i * 0.05) * 0.02  # %2 aralıkta dalga
        noise = np.random.normal(0, 0.008)
        ret = cycle + noise
        prices.append(prices[-1] * (1 + ret))
    
    data = []
    for ts, close in zip(dates, prices):
        vol_pct = abs(np.random.normal(0, 0.006))
        high = close * (1 + abs(np.random.normal(0, vol_pct)))
        low = close * (1 - abs(np.random.normal(0, vol_pct)))
        open_ = prices[len(data)-1] if data else close
        volume = np.random.lognormal(15, 0.3)
        # Dipte hacim artışı simüle et
        if close < np.mean(prices[max(0,i-20):i]) * 0.98:
            volume *= 2
        data.append({
            'timestamp': ts, 'open': open_, 'high': high, 'low': low, 'close': close, 'volume': volume,
        })
    
    return pd.DataFrame(data)


class MockConnector:
    def __init__(self):
        self.balances = {"USDT": 50000}
        self.prices = {"BTCUSDT": 50000}
    def get_account_balance(self, a): return self.balances.get(a, 0)
    def get_current_price(self, s): return self.prices.get(s, 0)
    def round_quantity(self, s, q): return round(q, 6)
    def validate_notional(self, s, q, p): return q * p >= 10
    def place_buy_order(self, s, q): return {"orderId": 1, "fills": [{"price": str(self.prices[s]), "qty": str(q)}]}
    def place_sell_order(self, s, q): return {"orderId": 2, "fills": [{"price": str(self.prices[s]), "qty": str(q)}]}
    def get_real_price_from_fills(self, o): return float(o["fills"][0]["price"])

class MockRisk:
    def calculate_position_size(self, *args, **kwargs): return 500, {}
    def is_trading_allowed(self, *args): return True, "OK"

class MockRegime:
    def get_regime_info(self): return {"regime": "SIDEWAYS_LOW_VOL", "risk_multiplier": 0.5}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
    
    df = generate_meanrev_test_data(200)
    print(f"Test verisi: {len(df)} mum, fiyat ${df['close'].iloc[-1]:.0f}")
    
    connector = MockConnector()
    risk = MockRisk()
    regime = MockRegime()
    
    config = MeanRevConfig(
        symbol="BTCUSDT",
        rsi_oversold=30,
        rsi_overbought=70,
        bb_period=20,
        bb_std=2.0,
        require_vol_surge=False,
        time_stop_days=10,
    )
    
    strat = MeanRevStrategy(config, connector, risk)
    
    print("\n=== MEANREV ANALİZ ===")
    for idx in [49, 79, 99, 119, 149, 179, 199]:
        test_df = df.iloc[:idx+1]
        analysis = strat.analyze(test_df)
        ind = analysis['indicators']
        print(f"Idx {idx:3d}: Signal={analysis['signal']:4s} | "
              f"RSI={ind['rsi']:5.1f} BBpos={ind['bb_position']:.2f} "
              f"VolR={ind['vol_ratio']:.1f} Price={ind['close']:.0f}")
        if analysis['exit_reasons']:
            print(f"         Exit: {analysis['exit_reasons']}")
    
    print("\n✅ MeanRev Strategy test tamamlandı")