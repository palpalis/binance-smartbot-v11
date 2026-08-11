#!/usr/bin/env python3
"""
strategy_breakout.py — Katman 4.4: Breakout Strateji Modülü
Donchian Channel + Volume confirmation + Retest opsiyonel
Sadece HIGH_VOL / BULL_TREND (güçlü) rejimlerde aktif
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
class BreakoutConfig:
    symbol: str
    
    # Donchian Channel
    dc_period: int = 20
    dc_use_close: bool = True  # Close bazlı kırılım (mum kapanışı)
    
    # Volume
    vol_lookback: int = 20
    vol_confirm_mult: float = 2.0  # Hacim ortalamanın 2x'i
    vol_trend_min: float = 1.0     # Hacim trendi yukarı
    
    # Retest
    wait_for_retest: bool = True
    retest_tolerance_pct: float = 1.0  # Kırılım seviyesinin %1'i içinde
    retest_max_bars: int = 10          # Max bekleme mum sayısı
    
    # Çıkış
    target_pct: float = 15.0      # %15 kâr hedefi
    hard_stop_pct: float = 5.0    # Dar stop
    trailing_stop_pct: float = 3.0
    time_stop_days: int = 15
    
    # Risk
    max_position_pct: float = 0.01  # Sermayenin %1'i (lottery ticket)
    kelly_fraction: float = 0.25
    
    # Filtreler
    min_atr_pct: float = 1.0      # Minimum volatilite
    max_atr_pct: float = 8.0      # Maksimum volatilite (kaos önleme)
    require_adx: bool = True
    adx_min: float = 20.0         # ADX trend gücü (breakout için gerekli değil ama faydalı)


@dataclass
class BreakoutPosition:
    symbol: str
    qty: float = 0.0
    entry_price: float = 0.0
    entry_time: Optional[datetime] = None
    breakout_level: float = 0.0
    hard_stop: float = 0.0
    trailing_stop: float = 0.0
    target_price: float = 0.0
    peak_price: float = 0.0
    is_active: bool = False
    waiting_retest: bool = False
    retest_bars: int = 0
    strategy: str = "breakout"
    unrealized_pnl_pct: float = 0.0


# ──────────────────────────────────────────────────────────────
# İNDİKATÖRLER
# ──────────────────────────────────────────────────────────────

class BreakoutIndicators:
    @staticmethod
    def donchian_channel(df: pd.DataFrame, period: int, use_close: bool = True) -> pd.DataFrame:
        high = df['high'].astype(float)
        low = df['low'].astype(float)
        close = df['close'].astype(float)
        
        result = pd.DataFrame(index=df.index)
        
        if use_close:
            result['dc_upper'] = close.rolling(period).max()
            result['dc_lower'] = close.rolling(period).min()
        else:
            result['dc_upper'] = high.rolling(period).max()
            result['dc_lower'] = low.rolling(period).min()
        
        result['dc_mid'] = (result['dc_upper'] + result['dc_lower']) / 2
        result['dc_width'] = (result['dc_upper'] - result['dc_lower']) / result['dc_mid'] * 100
        
        # Kırılım sinyalleri
        result['breakout_up'] = close > result['dc_upper'].shift(1)
        result['breakout_down'] = close < result['dc_lower'].shift(1)
        
        # Retest kontrolü
        result['retest_up'] = (close <= result['dc_upper'].shift(1) * (1 + 0.01)) & \
                              (close >= result['dc_upper'].shift(1) * (1 - 0.01))
        result['retest_down'] = (close >= result['dc_lower'].shift(1) * (1 - 0.01)) & \
                                (close <= result['dc_lower'].shift(1) * (1 + 0.01))
        
        return result
    
    @staticmethod
    def volume_analysis(df: pd.DataFrame, lookback: int = 20) -> pd.DataFrame:
        volume = df['volume'].astype(float)
        close = df['close'].astype(float)
        
        result = pd.DataFrame(index=df.index)
        result['vol_ma'] = volume.rolling(lookback).mean()
        result['vol_ratio'] = volume / result['vol_ma']
        result['vol_surge'] = volume > result['vol_ma'] * 2
        result['vol_trend'] = (volume / volume.shift(5) - 1) * 100  # 5 mumluk trend
        
        # OBV
        obv = pd.Series(0.0, index=df.index)
        obv.iloc[0] = volume.iloc[0]
        for i in range(1, len(df)):
            if close.iloc[i] > close.iloc[i-1]:
                obv.iloc[i] = obv.iloc[i-1] + volume.iloc[i]
            elif close.iloc[i] < close.iloc[i-1]:
                obv.iloc[i] = obv.iloc[i-1] - volume.iloc[i]
            else:
                obv.iloc[i] = obv.iloc[i-1]
        result['obv'] = obv
        result['obv_breakout'] = obv > obv.shift(20).max()  # OBV yeni high
        
        return result
    
    @staticmethod
    def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
        high = df['high'].astype(float)
        low = df['low'].astype(float)
        close = df['close'].astype(float)
        
        tr1 = high - low
        tr2 = (high - close.shift()).abs()
        tr3 = (low - close.shift()).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        return tr.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    
    @staticmethod
    def adx(df: pd.DataFrame, period: int = 14) -> pd.DataFrame:
        high = df['high'].astype(float)
        low = df['low'].astype(float)
        close = df['close'].astype(float)
        
        plus_dm = high.diff()
        minus_dm = low.diff().abs()
        plus_dm[plus_dm < minus_dm] = 0
        minus_dm[minus_dm < plus_dm] = 0
        
        tr1 = high - low
        tr2 = (high - close.shift()).abs()
        tr3 = (low - close.shift()).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.ewm(alpha=1/period, adjust=False).mean()
        
        plus_di = 100 * (plus_dm.ewm(alpha=1/period, adjust=False).mean() / atr)
        minus_di = 100 * (minus_dm.ewm(alpha=1/period, adjust=False).mean() / atr)
        
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = dx.ewm(alpha=1/period, adjust=False).mean()
        
        result = pd.DataFrame(index=df.index)
        result['adx'] = adx.fillna(20)
        result['plus_di'] = plus_di.fillna(0)
        result['minus_di'] = minus_di.fillna(0)
        return result
    
    @staticmethod
    def compute_all(df: pd.DataFrame, config: BreakoutConfig) -> pd.DataFrame:
        result = pd.DataFrame(index=df.index)
        
        # Donchian
        dc = BreakoutIndicators.donchian_channel(df, config.dc_period, config.dc_use_close)
        for col in dc.columns:
            result[f'dc_{col}'] = dc[col]
        
        # Volume
        vol = BreakoutIndicators.volume_analysis(df, config.vol_lookback)
        for col in vol.columns:
            result[f'vol_{col}'] = vol[col]
        
        # ATR
        result['atr'] = BreakoutIndicators.atr(df)
        result['atr_pct'] = result['atr'] / df['close'].astype(float) * 100
        
        # ADX
        adx_df = BreakoutIndicators.adx(df)
        for col in adx_df.columns:
            result[f'adx_{col}'] = adx_df[col]
        
        # Fiyat
        result['close'] = df['close'].astype(float)
        result['high'] = df['high'].astype(float)
        result['low'] = df['low'].astype(float)
        
        return result


# ──────────────────────────────────────────────────────────────
# BREAKOUT STRATEJİ
# ──────────────────────────────────────────────────────────────

class BreakoutStrategy:
    """
    Breakout: Donchian üst kırılım + Volume confirmation
    Sadece HIGH_VOL / güçlü BULL_TREND rejimlerinde
    Küçük pozisyon, yüksek risk/ödül (lottery ticket)
    """
    
    def __init__(self, config: BreakoutConfig, binance_connector, risk_engine):
        self.config = config
        self.connector = binance_connector
        self.risk = risk_engine
        self.position = BreakoutPosition(symbol=config.symbol)
        self.indicators = BreakoutIndicators()
        self.state_file = f"breakout_state_{config.symbol}.json"
    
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
            self.position.breakout_level = data.get('breakout_level', 0)
            self.position.hard_stop = data.get('hard_stop', 0)
            self.position.trailing_stop = data.get('trailing_stop', 0)
            self.position.target_price = data.get('target_price', 0)
            self.position.peak_price = data.get('peak_price', 0)
            self.position.is_active = data.get('is_active', False)
            self.position.waiting_retest = data.get('waiting_retest', False)
            self.position.retest_bars = data.get('retest_bars', 0)
            self.position.unrealized_pnl_pct = data.get('unrealized_pnl_pct', 0)
        except Exception as e:
            logger.error(f"Breakout state yükleme hatası: {e}")
    
    def save_state(self):
        import json, portalocker
        data = {
            'symbol': self.config.symbol,
            'qty': self.position.qty,
            'entry_price': self.position.entry_price,
            'entry_time': self.position.entry_time.isoformat() if self.position.entry_time else None,
            'breakout_level': self.position.breakout_level,
            'hard_stop': self.position.hard_stop,
            'trailing_stop': self.position.trailing_stop,
            'target_price': self.position.target_price,
            'peak_price': self.position.peak_price,
            'is_active': self.position.is_active,
            'waiting_retest': self.position.waiting_retest,
            'retest_bars': self.position.retest_bars,
            'unrealized_pnl_pct': self.position.unrealized_pnl_pct,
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
            logger.error(f"Breakout state kaydetme hatası: {e}")
    
    def analyze(self, df: pd.DataFrame) -> Dict:
        if len(df) < self.config.dc_period + 20:
            return {"signal": "none", "reason": "Yetersiz veri"}
        
        ind = self.indicators.compute_all(df, self.config)
        last = ind.iloc[-1]
        prev = ind.iloc[-2]
        
        close = last['close']
        
        # ─── GİRİŞ KOŞULLARI ───
        entry_conditions = []
        
        # 1. Donchian üst kırılım (close bazlı)
        dc_breakout = last['dc_breakout_up']
        entry_conditions.append(("DC Breakout UP", dc_breakout))
        
        # 2. Volume confirmation
        vol_surge = last['vol_vol_ratio'] > self.config.vol_confirm_mult
        entry_conditions.append((f"Volume > {self.config.vol_confirm_mult}x MA", vol_surge))
        
        # 3. Volume trendi yukarı
        vol_trend_up = last['vol_vol_trend'] > self.config.vol_trend_min
        entry_conditions.append(("Volume Trend UP", vol_trend_up))
        
        # 4. OBV breakout
        obv_bo = last.get('vol_obv_breakout', False)
        entry_conditions.append(("OBV Breakout", obv_bo))
        
        # 5. ATR filtresi (volatilite uygun mu?)
        atr_pct = last['atr_pct']
        atr_ok = self.config.min_atr_pct <= atr_pct <= self.config.max_atr_pct
        entry_conditions.append((f"ATR % {self.config.min_atr_pct}-{self.config.max_atr_pct}", atr_ok))
        
        # 6. ADX (opsiyonel)
        adx_ok = True
        if self.config.require_adx:
            adx_ok = last['adx_adx'] > self.config.adx_min
            entry_conditions.append((f"ADX > {self.config.adx_min}", adx_ok))
        
        all_entry = all(v for _, v in entry_conditions)
        
        # ─── RETEST MANTIĞI ───
        retest_signal = False
        if self.config.wait_for_retest and self.position.waiting_retest:
            # Retest bekleme modunda
            self.position.retest_bars += 1
            
            # Retest gerçekleşti mi?
            near_breakout = abs(close - self.position.breakout_level) / self.position.breakout_level * 100
            if near_breakout <= self.config.retest_tolerance_pct:
                retest_signal = True
                logger.info(f"Breakout {self.config.symbol} RETEST tamamlandı @ ${close:.2f}")
            
            # Timeout
            elif self.position.retest_bars > self.config.retest_max_bars:
                self.position.waiting_retest = False
                logger.info(f"Breakout {self.config.symbol} RETEST timeout - iptal")
        
        elif all_entry and not self.position.is_active and not self.position.waiting_retest:
            # Yeni breakout tespit edildi
            if self.config.wait_for_retest:
                # Retest bekleme moduna geç
                self.position.waiting_retest = True
                self.position.retest_bars = 0
                self.position.breakout_level = last['dc_dc_upper']
                logger.info(f"Breakout {self.config.symbol} KIRILIM tespit edildi ${self.position.breakout_level:.2f} - RETEST bekleniyor")
                return {"signal": "wait_retest", "breakout_level": self.position.breakout_level}
            else:
                # Hemen gir
                retest_signal = True
        
        # ─── ÇIKIŞ KOŞULLARI ───
        exit_conditions = []
        exit_reasons = []
        
        if self.position.is_active:
            # Target hit
            if close >= self.position.target_price:
                exit_conditions.append(True)
                exit_reasons.append(f"Target Hit: ${self.position.target_price:.2f}")
            
            # Hard stop
            if close <= self.position.hard_stop:
                exit_conditions.append(True)
                exit_reasons.append(f"Hard Stop: ${self.position.hard_stop:.2f}")
            
            # Trailing stop (kârda)
            if close > self.position.entry_price and close <= self.position.trailing_stop:
                exit_conditions.append(True)
                exit_reasons.append(f"Trailing Stop: ${self.position.trailing_stop:.2f}")
            
            # Time stop
            if self.position.entry_time:
                hold_days = (datetime.now() - self.position.entry_time).days
                if hold_days > self.config.time_stop_days:
                    exit_conditions.append(True)
                    exit_reasons.append(f"Time Stop: {hold_days} gün")
            
            # Donchian alt kırılım (trend bitti)
            if last['dc_breakout_down']:
                exit_conditions.append(True)
                exit_reasons.append("DC Breakout DOWN - Trend bitti")
        
        should_exit = any(exit_conditions) if self.position.is_active else False
        
        # ─── STOP / TARGET HESAPLAMA ───
        if retest_signal and not self.position.is_active:
            entry_price = close
            breakout_level = self.position.breakout_level if self.position.breakout_level > 0 else last['dc_dc_upper']
            
            # Hard stop: breakout seviyesinin altına
            hard_stop = breakout_level * (1 - self.config.hard_stop_pct / 100)
            
            # Target: entry'den %target_pct
            target = entry_price * (1 + self.config.target_pct / 100)
            
            # Trailing: entry'den %trailing_pct (başlangıçta)
            trailing = entry_price * (1 - self.config.trailing_stop_pct / 100)
        else:
            entry_price = close
            hard_stop = close * (1 - self.config.hard_stop_pct / 100)
            target = close * (1 + self.config.target_pct / 100)
            trailing = close * (1 - self.config.trailing_stop_pct / 100)
        
        return {
            "signal": "buy" if retest_signal and not self.position.is_active else
                      "wait_retest" if self.position.waiting_retest else
                      "exit" if should_exit else
                      "hold",
            "entry_conditions": entry_conditions,
            "exit_reasons": exit_reasons,
            "stops": {
                "hard_stop": hard_stop,
                "trailing_stop": trailing,
                "target_price": target,
                "atr_pct": atr_pct,
            },
            "indicators": {
                "close": close,
                "dc_upper": last['dc_dc_upper'],
                "dc_lower": last['dc_dc_lower'],
                "dc_width": last['dc_dc_width'],
                "vol_ratio": last['vol_vol_ratio'],
                "vol_surge": last['vol_vol_surge'],
                "atr_pct": atr_pct,
                "adx": last['adx_adx'],
            },
            "levels": {
                "breakout_level": self.position.breakout_level if self.position.breakout_level > 0 else last['dc_dc_upper'],
            }
        }
    
    def execute_buy(self, analysis: Dict, equity: float, risk_mult: float = 1.0) -> Optional[Dict]:
        if not self.position.is_active and analysis["signal"] == "buy":
            entry_price = analysis["indicators"]["close"]
            hard_stop = analysis["stops"]["hard_stop"]
            
            position_usdt, _ = self.risk.calculate_position_size(
                portfolio=None, symbol=self.config.symbol,
                entry_price=entry_price, stop_price=hard_stop,
                strategy="breakout", win_rate=0.4,  # Breakout win rate düşük
                regime_multiplier=risk_mult, atr_pct=analysis["stops"]["atr_pct"]/100
            )
            
            # Breakout için çok küçük pozisyon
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
            self.position.waiting_retest = False
            self.position.qty = qty_rounded
            self.position.entry_price = real_price
            self.position.entry_time = datetime.now()
            self.position.breakout_level = analysis["levels"]["breakout_level"]
            self.position.hard_stop = analysis["stops"]["hard_stop"]
            self.position.trailing_stop = analysis["stops"]["trailing_stop"]
            self.position.target_price = analysis["stops"]["target_price"]
            self.position.peak_price = real_price
            
            self.save_state()
            
            logger.info(f"🟢 BREAKOUT GİRİŞ {self.config.symbol} | "
                       f"Miktar: {qty_rounded:.6f} @ ${real_price:.2f} | "
                       f"Breakout: ${self.position.breakout_level:.2f} | "
                       f"Target: ${self.position.target_price:.2f} | "
                       f"Stop: ${self.position.hard_stop:.2f} | "
                       f"RR: {(self.position.target_price-real_price)/(real_price-self.position.hard_stop):.1f}")
            
            return {
                "symbol": self.config.symbol,
                "action": "entry",
                "qty": qty_rounded,
                "price": real_price,
                "spent": spent,
                "stops": {"hard": self.position.hard_stop, "trail": self.position.trailing_stop, "target": self.position.target_price},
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
        
        logger.info(f"🔴 BREAKOUT ÇIKIŞ {self.config.symbol} | "
                   f"Sebep: {reason} | "
                   f"Satış: ${sell_price:.2f} | "
                   f"K/Z: %{pnl_pct:.2f} (${pnl_usdt:.2f}) | "
                   f"Süre: {hold_days}g | "
                   f"R:R = {(self.position.target_price-self.position.entry_price)/(self.position.entry_price-self.position.hard_stop):.1f}")
        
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
        
        self.position = BreakoutPosition(symbol=self.config.symbol)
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
            "waiting_retest": self.position.waiting_retest,
            "retest_bars": self.position.retest_bars,
            "qty": self.position.qty,
            "entry_price": self.position.entry_price,
            "breakout_level": self.position.breakout_level,
            "peak_price": self.position.peak_price,
            "hard_stop": self.position.hard_stop,
            "trailing_stop": self.position.trailing_stop,
            "target_price": self.position.target_price,
            "unrealized_pnl_pct": self.position.unrealized_pnl_pct,
            "entry_time": self.position.entry_time.isoformat() if self.position.entry_time else None,
            "hold_days": (datetime.now() - self.position.entry_time).days if self.position.entry_time else 0,
        }


# ──────────────────────────────────────────────────────────────
# PORTFÖY YÖNETİCİSİ
# ──────────────────────────────────────────────────────────────

class BreakoutPortfolioManager:
    def __init__(self, binance_connector, risk_engine, regime_manager):
        self.connector = binance_connector
        self.risk = risk_engine
        self.regime = regime_manager
        self.strategies: Dict[str, BreakoutStrategy] = {}
        self.enabled = True
        self.max_concurrent = 2  # Breakout çok riskli, az pozisyon
    
    def add_symbol(self, config: BreakoutConfig):
        strat = BreakoutStrategy(config, self.connector, self.risk)
        strat.load_state()
        self.strategies[config.symbol] = strat
        logger.info(f"Breakout stratejisi eklendi: {config.symbol}")
    
    def run_all(self, klines_data: Dict[str, pd.DataFrame], equity: float) -> List[Dict]:
        if not self.enabled:
            return []
        
        results = []
        regime_info = self.regime.get_regime_info()
        regime = regime_info["regime"]
        risk_mult = regime_info["risk_multiplier"]
        
        # Sadece high vol / güçlü trend rejimlerinde
        allowed_regimes = ["HIGH_VOL", "BULL_TREND"]
        if regime not in allowed_regimes:
            return []
        
        active_count = sum(1 for s in self.strategies.values() if s.position.is_active)
        
        for symbol, strat in self.strategies.items():
            if symbol not in klines_data:
                continue
            
            df = klines_data[symbol]
            analysis = strat.analyze(df)
            
            if strat.position.waiting_retest:
                # Retest bekleme modunda - analiz zaten güncelledi
                if analysis["signal"] == "buy":
                    allowed, _ = self.risk.is_trading_allowed(
                        self._get_portfolio_state(), "breakout"
                    )
                    if allowed and active_count < self.max_concurrent:
                        result = strat.execute_buy(analysis, equity, risk_mult)
                        if result:
                            results.append(result)
                            active_count += 1
            
            elif strat.position.is_active:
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
            
            elif analysis["signal"] == "wait_retest":
                # Yeni breakout tespit edildi, retest beklemeye al
                pass  # Strat analyze içinde waiting_retest=True yaptı
        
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
                    strategy="breakout",
                )
        return state

    def get_all_status(self) -> Dict:
        return {s: st.get_status() for s, st in self.strategies.items()}


# ──────────────────────────────────────────────────────────────
# TEST
# ──────────────────────────────────────────────────────────────

def generate_breakout_test_data(n: int = 200) -> pd.DataFrame:
    """Breakout test verisi: Sıkışma -> Kırılım -> Trend"""
    np.random.seed(789)
    dates = pd.date_range(end=datetime.now(), periods=n, freq='4H')
    
    prices = [50000]
    for i in range(1, n):
        if i < 50:
            drift = 0.0001  # Sıkışma
            vol = 0.005
        elif i < 55:
            drift = 0.008  # Kırılım mumları
            vol = 0.015
        elif i < 120:
            drift = 0.0006  # Trend
            vol = 0.01
        else:
            drift = -0.0008  # Dönüş
            vol = 0.012
        ret = np.random.normal(drift, vol)
        prices.append(prices[-1] * (1 + ret))
    
    data = []
    for ts, close in zip(dates, prices):
        vol_pct = abs(np.random.normal(0, 0.005))
        high = close * (1 + abs(np.random.normal(0, vol_pct)))
        low = close * (1 - abs(np.random.normal(0, vol_pct)))
        open_ = prices[len(data)-1] if data else close
        volume = np.random.lognormal(15, 0.3)
        # Kırılımda hacim patlaması
        if 50 <= len(data) < 55:
            volume *= 5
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
    def calculate_position_size(self, *args, **kwargs): return 300, {}
    def is_trading_allowed(self, *args): return True, "OK"

class MockRegime:
    def get_regime_info(self): return {"regime": "HIGH_VOL", "risk_multiplier": 0.4}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
    
    df = generate_breakout_test_data(200)
    print(f"Test verisi: {len(df)} mum, fiyat ${df['close'].iloc[-1]:.0f}")
    
    connector = MockConnector()
    risk = MockRisk()
    regime = MockRegime()
    
    config = BreakoutConfig(
        symbol="BTCUSDT",
        dc_period=20,
        vol_confirm_mult=2.0,
        wait_for_retest=True,
        target_pct=15,
        hard_stop_pct=5,
    )
    
    strat = BreakoutStrategy(config, connector, risk)
    
    print("\n=== BREAKOUT ANALİZ ===")
    for idx in [49, 52, 54, 59, 79, 119, 149, 199]:
        test_df = df.iloc[:idx+1]
        analysis = strat.analyze(test_df)
        ind = analysis['indicators']
        print(f"Idx {idx:3d}: Signal={analysis['signal']:10s} | "
              f"Close={ind['close']:.0f} DCup={ind['dc_upper']:.0f} "
              f"VolR={ind['vol_ratio']:.1f} ATR={ind['atr_pct']:.1f}%")
        if analysis['exit_reasons']:
            print(f"         Exit: {analysis['exit_reasons']}")
    
    print("\n✅ Breakout Strategy test tamamlandı")