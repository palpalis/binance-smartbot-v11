#!/usr/bin/env python3
"""
strategy_trend.py — Katman 4.2: Trend Following Strateji Modülü
SuperTrend + EMA200 + ADX filtresi + Pyramiding (kârda pozisyon artırma)
"""

from __future__ import annotations
import logging
from datetime import datetime, timedelta
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from enum import Enum
import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────
# STRATEJİ KONFİGÜRASYONU
# ──────────────────────────────────────────────────────────────

@dataclass
class TrendConfig:
    symbol: str
    
    # SuperTrend
    st_period: int = 10
    st_multiplier: float = 3.0
    
    # EMA Trend Filtresi
    ema_trend_period: int = 200
    ema_fast_period: int = 20
    ema_medium_period: int = 50
    
    # ADX
    adx_period: int = 14
    adx_threshold: float = 25.0  # Trend gücü minimum
    
    # Giriş
    require_st_flip: bool = True      # SuperTrend flip UP gerekli
    require_price_above_ema: bool = True  # Fiyat EMA200 üstünde
    require_adx: bool = True          # ADX > threshold
    require_ema_alignment: bool = True    # EMA20 > EMA50 > EMA200
    
    # Pyramiding
    enable_pyramiding: bool = True
    pyramid_trigger_pct: float = 5.0   # Her %5 kârda
    pyramid_max_additions: int = 2     # Max 2 kez ekleme (toplam 3 parça)
    pyramid_size_pct: float = 0.5      # Her eklemede orijinal pozisyonun %50'si
    
    # Çıkış
    trailing_stop_pct: float = 8.0
    hard_stop_pct: float = 8.0
    time_stop_days: int = 30
    trend_flip_exit: bool = True      # SuperTrend flip DOWN -> çık
    
    # Risk
    max_position_pct: float = 0.02    # Sermayenin max %2'si (ilk giriş)
    kelly_fraction: float = 0.25
    
    # Filtreler
    min_volume_ratio: float = 0.5     # Hacim ortalamanın yarısından az olmasın
    max_spread_pct: float = 0.1       # Spread %0.1'den az


@dataclass
class TrendPosition:
    symbol: str
    # Ana pozisyon
    qty: float = 0.0
    entry_price: float = 0.0
    entry_time: Optional[datetime] = None
    # Pyramiding takibi
    pyramid_entries: List[Dict] = field(default_factory=list)  # Her ekleme kaydı
    total_qty: float = 0.0
    avg_entry_price: float = 0.0
    # Stop'lar
    hard_stop: float = 0.0
    trailing_stop: float = 0.0
    peak_price: float = 0.0
    # Durum
    is_active: bool = False
    strategy: str = "trend"
    unrealized_pnl_pct: float = 0.0


# ──────────────────────────────────────────────────────────────
# İNDİKATÖR HESAPLAMALARI
# ──────────────────────────────────────────────────────────────

class TrendIndicators:
    """Trend stratejisi için tüm indikatörler"""
    
    @staticmethod
    def supertrend(df: pd.DataFrame, period: int = 10, mult: float = 3.0) -> pd.DataFrame:
        high = df['high'].astype(float)
        low = df['low'].astype(float)
        close = df['close'].astype(float)
        
        result = pd.DataFrame(index=df.index)
        
        tr1 = high - low
        tr2 = (high - close.shift()).abs()
        tr3 = (low - close.shift()).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
        
        hl_avg = (high + low) / 2
        upper = hl_avg + mult * atr
        lower = hl_avg - mult * atr
        
        trend = pd.Series(1, index=df.index)
        for i in range(1, len(df)):
            if close.iloc[i] > upper.iloc[i-1]:
                trend.iloc[i] = 1
            elif close.iloc[i] < lower.iloc[i-1]:
                trend.iloc[i] = -1
            else:
                trend.iloc[i] = trend.iloc[i-1]
        
        result['trend'] = trend
        result['upper'] = upper
        result['lower'] = lower
        result['atr'] = atr
        result['st_line'] = np.where(trend == 1, lower, upper)
        result['flip_up'] = (trend == 1) & (trend.shift(1) == -1)
        result['flip_down'] = (trend == -1) & (trend.shift(1) == 1)
        
        return result
    
    @staticmethod
    def ema(df: pd.DataFrame, periods: List[int]) -> pd.DataFrame:
        close = df['close'].astype(float)
        result = pd.DataFrame(index=df.index)
        for p in periods:
            result[f'ema_{p}'] = close.ewm(span=p, adjust=False).mean()
            result[f'ema_{p}_slope'] = (result[f'ema_{p}'] / result[f'ema_{p}'].shift(5) - 1) * 100
        return result
    
    @staticmethod
    def adx(df: pd.DataFrame, period: int = 14) -> pd.DataFrame:
        high = df['high'].astype(float)
        low = df['low'].astype(float)
        close = df['close'].astype(float)
        
        result = pd.DataFrame(index=df.index)
        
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
        
        result['adx'] = adx.fillna(20)
        result['plus_di'] = plus_di.fillna(0)
        result['minus_di'] = minus_di.fillna(0)
        result['di_cross_up'] = (plus_di > minus_di) & (plus_di.shift(1) <= minus_di.shift(1))
        result['di_cross_down'] = (plus_di < minus_di) & (plus_di.shift(1) >= minus_di.shift(1))
        
        return result
    
    @staticmethod
    def volume_analysis(df: pd.DataFrame) -> pd.DataFrame:
        volume = df['volume'].astype(float)
        close = df['close'].astype(float)
        
        result = pd.DataFrame(index=df.index)
        result['vol_ma_20'] = volume.rolling(20).mean()
        result['vol_ratio'] = volume / result['vol_ma_20']
        result['vol_surge'] = volume > result['vol_ma_20'] * 1.5
        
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
        result['obv_slope'] = (obv / obv.shift(10) - 1) * 100
        
        return result
    
    @staticmethod
    def compute_all(df: pd.DataFrame, config: TrendConfig) -> pd.DataFrame:
        """Tüm indikatörleri birleştir"""
        result = pd.DataFrame(index=df.index)
        
        # SuperTrend
        st = TrendIndicators.supertrend(df, config.st_period, config.st_multiplier)
        for col in st.columns:
            result[f'st_{col}'] = st[col]
        
        # EMAs
        emas = TrendIndicators.ema(df, [config.ema_fast_period, config.ema_medium_period, config.ema_trend_period])
        for col in emas.columns:
            result[col] = emas[col]
        
        # ADX
        adx_df = TrendIndicators.adx(df, config.adx_period)
        for col in adx_df.columns:
            result[f'adx_{col}'] = adx_df[col]
        
        # Volume
        vol_df = TrendIndicators.volume_analysis(df)
        for col in vol_df.columns:
            result[f'vol_{col}'] = vol_df[col]
        
        # Fiyat
        result['close'] = df['close'].astype(float)
        result['high'] = df['high'].astype(float)
        result['low'] = df['low'].astype(float)
        
        return result


# ──────────────────────────────────────────────────────────────
# TREND STRATEJİ MOTORU
# ──────────────────────────────────────────────────────────────

class TrendStrategy:
    """
    Trend Following: SuperTrend + EMA200 + ADX + Pyramiding
    Sadece BULL_TREND / WEAK_TREND / CRASH_RECOVERY rejimlerinde aktif
    """
    
    def __init__(self, config: TrendConfig, binance_connector, risk_engine):
        self.config = config
        self.connector = binance_connector
        self.risk = risk_engine
        self.position = TrendPosition(symbol=config.symbol)
        self.indicators = TrendIndicators()
        self.state_file = f"trend_state_{config.symbol}.json"
    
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
            self.position.pyramid_entries = data.get('pyramid_entries', [])
            self.position.total_qty = data.get('total_qty', 0)
            self.position.avg_entry_price = data.get('avg_entry_price', 0)
            self.position.hard_stop = data.get('hard_stop', 0)
            self.position.trailing_stop = data.get('trailing_stop', 0)
            self.position.peak_price = data.get('peak_price', 0)
            self.position.is_active = data.get('is_active', False)
            self.position.unrealized_pnl_pct = data.get('unrealized_pnl_pct', 0)
            
            logger.info(f"Trend state yüklendi: {self.config.symbol} - Aktif: {self.position.is_active}")
        except Exception as e:
            logger.error(f"Trend state yükleme hatası: {e}")
    
    def save_state(self):
        import json, portalocker
        data = {
            'symbol': self.config.symbol,
            'qty': self.position.qty,
            'entry_price': self.position.entry_price,
            'entry_time': self.position.entry_time.isoformat() if self.position.entry_time else None,
            'pyramid_entries': self.position.pyramid_entries,
            'total_qty': self.position.total_qty,
            'avg_entry_price': self.position.avg_entry_price,
            'hard_stop': self.position.hard_stop,
            'trailing_stop': self.position.trailing_stop,
            'peak_price': self.position.peak_price,
            'is_active': self.position.is_active,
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
            logger.error(f"Trend state kaydetme hatası: {e}")
    
    def analyze(self, df: pd.DataFrame) -> Dict:
        """
        Piyasa analizi ve sinyal üret.
        Returns: dict with signal, entry/exit prices, stops
        """
        if len(df) < max(self.config.ema_trend_period, self.config.st_period * 3) + 10:
            return {"signal": "none", "reason": "Yetersiz veri"}
        
        # İndikatörler
        ind = self.indicators.compute_all(df, self.config)
        last = ind.iloc[-1]
        prev = ind.iloc[-2]
        
        close = last['close']
        
        # ─── GİRİŞ KOŞULLARI ───
        
        # 1. SuperTrend flip UP
        st_flip_up = last['st_flip_up']
        st_trend = last['st_trend']
        
        # 2. Fiyat EMA200 üstünde
        price_above_ema200 = close > last[f'ema_{self.config.ema_trend_period}']
        ema200_slope = last[f'ema_{self.config.ema_trend_period}_slope']
        
        # 3. ADX > threshold
        adx_ok = last['adx_adx'] > self.config.adx_threshold
        
        # 4. EMA hiyerarşisi: EMA20 > EMA50 > EMA200
        ema_aligned = (last[f'ema_{self.config.ema_fast_period}'] > 
                       last[f'ema_{self.config.ema_medium_period}'] > 
                       last[f'ema_{self.config.ema_trend_period}'])
        
        # 5. Hacim filtresi
        vol_ok = last['vol_vol_ratio'] > self.config.min_volume_ratio
        
        # 6. DI crossover (ekstra onay)
        di_bullish = last['adx_plus_di'] > last['adx_minus_di']
        
        # ─── SİNYAL KARARI ───
        
        long_conditions = []
        if self.config.require_st_flip:
            long_conditions.append(("ST Flip UP", st_flip_up))
        long_conditions.append(("ST Trend UP", st_trend == 1))
        if self.config.require_price_above_ema:
            long_conditions.append(("Price > EMA200", price_above_ema200))
        if self.config.require_adx:
            long_conditions.append((f"ADX > {self.config.adx_threshold}", adx_ok))
        if self.config.require_ema_alignment:
            long_conditions.append(("EMA Aligned", ema_aligned))
        long_conditions.append(("Volume OK", vol_ok))
        long_conditions.append(("DI Bullish", di_bullish))
        
        all_long = all(v for _, v in long_conditions)
        
        # ─── ÇIKIŞ KOŞULLARI (pozisyon varsa) ───
        exit_conditions = []
        exit_reasons = []
        
        if self.position.is_active:
            # Trailing stop
            if close <= self.position.trailing_stop:
                exit_conditions.append(True)
                exit_reasons.append(f"Trailing Stop hit: ${self.position.trailing_stop:.2f}")
            
            # Hard stop
            if close <= self.position.hard_stop:
                exit_conditions.append(True)
                exit_reasons.append(f"Hard Stop hit: ${self.position.hard_stop:.2f}")
            
            # Trend flip DOWN
            if self.config.trend_flip_exit and last['st_flip_down']:
                exit_conditions.append(True)
                exit_reasons.append("SuperTrend Flip DOWN")
            
            # Time stop
            if self.position.entry_time:
                hold_days = (datetime.now() - self.position.entry_time).days
                if hold_days > self.config.time_stop_days:
                    exit_conditions.append(True)
                    exit_reasons.append(f"Time Stop: {hold_days} gün")
            
            # EMA200 altına düşüş (trend bitti)
            if price_above_ema200 == False and close < last[f'ema_{self.config.ema_trend_period}']:
                exit_conditions.append(True)
                exit_reasons.append("Price < EMA200 (Trend bitti)")
        
        should_exit = any(exit_conditions) if self.position.is_active else False
        
        # ─── STOP HESAPLAMA ───
        atr = last['st_atr']
        atr_pct = atr / close * 100 if close > 0 else 2.0
        
        # Hard stop: entry'den ATR x multiplier 아래
        hard_stop_mult = 2.5
        hard_stop_price = close * (1 - hard_stop_mult * atr_pct / 100)
        
        # Trailing stop: peak'ten %trailing_pct
        trailing_stop_price = close * (1 - self.config.trailing_stop_pct / 100)
        
        # ─── PYRAMIDING KONTROLÜ ───
        pyramid_info = {
            "can_pyramid": False,
            "current_level": len(self.position.pyramid_entries),
            "max_level": self.config.pyramid_max_additions,
            "next_trigger_price": 0,
            "next_size_usdt": 0,
        }
        
        if (self.position.is_active and self.config.enable_pyramiding and 
            len(self.position.pyramid_entries) < self.config.pyramid_max_additions):
            
            # Kâr yüzdesi
            pnl_pct = (close - self.position.avg_entry_price) / self.position.avg_entry_price * 100
            next_trigger = self.config.pyramid_trigger_pct * (len(self.position.pyramid_entries) + 1)
            
            if pnl_pct >= next_trigger:
                pyramid_info["can_pyramid"] = True
                pyramid_info["next_trigger_price"] = self.position.avg_entry_price * (1 + next_trigger / 100)
                # Pyramid boyutu: orijinal pozisyon * pyramid_size_pct
                # Bu risk engine'den hesaplanacak
        
        return {
            "signal": "buy" if all_long and not self.position.is_active else 
                      "exit" if should_exit else 
                      "hold",
            "entry_conditions": long_conditions,
            "exit_reasons": exit_reasons,
            "stops": {
                "hard_stop": hard_stop_price,
                "trailing_stop": trailing_stop_price,
                "atr_pct": atr_pct,
            },
            "pyramid": pyramid_info,
            "indicators": {
                "close": close,
                "st_trend": int(st_trend),
                "st_flip_up": bool(st_flip_up),
                "st_flip_down": bool(last['st_flip_down']),
                "price_vs_ema200": (close / last[f'ema_{self.config.ema_trend_period}'] - 1) * 100,
                "ema200_slope": ema200_slope,
                "adx": last['adx_adx'],
                "plus_di": last['adx_plus_di'],
                "minus_di": last['adx_minus_di'],
                "ema_aligned": bool(ema_aligned),
                "vol_ratio": last['vol_vol_ratio'],
            },
            "levels": {
                "ema20": last[f'ema_{self.config.ema_fast_period}'],
                "ema50": last[f'ema_{self.config.ema_medium_period}'],
                "ema200": last[f'ema_{self.config.ema_trend_period}'],
                "st_line": last['st_st_line'],
            }
        }
    
    def execute_buy(self, analysis: Dict, equity: float, risk_mult: float = 1.0) -> Optional[Dict]:
        """İlk giriş emri"""
        if not self.position.is_active and analysis["signal"] == "buy":
            # Pozisyon boyutu hesapla (RiskEngine kullan)
            entry_price = analysis["indicators"]["close"]
            hard_stop = analysis["stops"]["hard_stop"]
            
            position_usdt, details = self.risk.calculate_position_size(
                portfolio=None,  # PortfolioManager'dan gelecek
                symbol=self.config.symbol,
                entry_price=entry_price,
                stop_price=hard_stop,
                strategy="trend",
                win_rate=0.55,
                regime_multiplier=risk_mult,
                atr_pct=analysis["stops"]["atr_pct"] / 100,
            )
            
            # Max position pct limiti
            max_usdt = equity * self.config.max_position_pct
            position_usdt = min(position_usdt, max_usdt)
            
            if position_usdt < 15:  # Min notional
                logger.warning(f"Trend {self.config.symbol}: Pozisyon çok küçük (${position_usdt:.2f})")
                return None
            
            # Emir gönder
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
            
            # Pozisyon başlat
            self.position.is_active = True
            self.position.qty = qty_rounded
            self.position.entry_price = real_price
            self.position.entry_time = datetime.now()
            self.position.total_qty = qty_rounded
            self.position.avg_entry_price = real_price
            self.position.hard_stop = analysis["stops"]["hard_stop"]
            self.position.trailing_stop = analysis["stops"]["trailing_stop"]
            self.position.peak_price = real_price
            
            # İlk pyramid kaydı (ana pozisyon)
            self.position.pyramid_entries.append({
                "level": 0,
                "qty": qty_rounded,
                "price": real_price,
                "time": datetime.now().isoformat(),
                "trigger": "initial",
            })
            
            self.save_state()
            
            logger.info(f"🟢 TREND GİRİŞ {self.config.symbol} | "
                       f"Miktar: {qty_rounded:.6f} @ ${real_price:.2f} | "
                       f"HardStop: ${self.position.hard_stop:.2f} | "
                       f"TrailStop: ${self.position.trailing_stop:.2f} | "
                       f"ADX: {analysis['indicators']['adx']:.1f}")
            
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
    
    def execute_pyramid(self, analysis: Dict, equity: float, risk_mult: float = 1.0) -> Optional[Dict]:
        """Pyramiding ekleme emri"""
        if (not self.position.is_active or not analysis["pyramid"]["can_pyramid"]):
            return None
        
        pyr = analysis["pyramid"]
        current_price = analysis["indicators"]["close"]
        
        # Pyramid boyutu: orijinal pozisyon miktarı * pyramid_size_pct
        base_qty = self.position.pyramid_entries[0]["qty"]
        pyramid_qty = base_qty * self.config.pyramid_size_pct
        
        # Risk limitine göre ayarla
        position_usdt = pyramid_qty * current_price
        max_add_usdt = equity * self.config.max_position_pct * self.config.pyramid_size_pct
        position_usdt = min(position_usdt, max_add_usdt)
        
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
        level = len(self.position.pyramid_entries)
        
        # Pozisyon güncelle
        old_total = self.position.total_qty
        old_avg = self.position.avg_entry_price
        self.position.total_qty += qty_rounded
        self.position.avg_entry_price = ((old_total * old_avg) + (qty_rounded * real_price)) / self.position.total_qty
        self.position.qty = self.position.total_qty  # Toplam qty
        
        # Stop'ları güncelle (yeni ortalama fiyata göre)
        self.position.hard_stop = analysis["stops"]["hard_stop"]
        self.position.trailing_stop = analysis["stops"]["trailing_stop"]
        
        # Pyramid kaydı
        self.position.pyramid_entries.append({
            "level": level,
            "qty": qty_rounded,
            "price": real_price,
            "time": datetime.now().isoformat(),
            "trigger": f"pyramid_{level}_at_{pyr['next_trigger_price']:.2f}",
        })
        
        self.save_state()
        
        logger.info(f"📈 TREND PYRAMID {self.config.symbol} L{level} | "
                   f"Miktar: {qty_rounded:.6f} @ ${real_price:.2f} | "
                   f"Yeni Ort: ${self.position.avg_entry_price:.2f} | "
                   f"Toplam: {self.position.total_qty:.6f}")
        
        return {
            "symbol": self.config.symbol,
            "action": "pyramid",
            "level": level,
            "qty": qty_rounded,
            "price": real_price,
            "spent": spent,
            "new_avg": self.position.avg_entry_price,
            "total_qty": self.position.total_qty,
        }
    
    def execute_exit(self, analysis: Dict, reason: str) -> Optional[Dict]:
        """Pozisyon kapat"""
        if not self.position.is_active:
            return None
        
        price = self.connector.get_current_price(self.config.symbol)
        if not price:
            return None
        
        order = self.connector.place_sell_order(self.config.symbol, self.position.total_qty)
        if not order:
            return None
        
        sell_price = self.connector.get_real_price_from_fills(order) or price
        pnl_pct = (sell_price - self.position.avg_entry_price) / self.position.avg_entry_price * 100
        pnl_usdt = self.position.total_qty * (sell_price - self.position.avg_entry_price)
        
        # Log
        logger.info(f"🔴 TREND ÇIKIŞ {self.config.symbol} | "
                   f"Sebep: {reason} | "
                   f"Satış: ${sell_price:.2f} | "
                   f"Ort. Alış: ${self.position.avg_entry_price:.2f} | "
                   f"K/Z: %{pnl_pct:.2f} (${pnl_usdt:.2f}) | "
                   f"Pyramid: {len(self.position.pyramid_entries)-1}x")
        
        # Pozisyon sıfırla
        result = {
            "symbol": self.config.symbol,
            "action": "exit",
            "qty": self.position.total_qty,
            "entry_price": self.position.avg_entry_price,
            "exit_price": sell_price,
            "pnl_pct": pnl_pct,
            "pnl_usdt": pnl_usdt,
            "reason": reason,
            "hold_days": (datetime.now() - self.position.entry_time).days if self.position.entry_time else 0,
            "pyramid_count": len(self.position.pyramid_entries) - 1,
        }
        
        self.position = TrendPosition(symbol=self.config.symbol)
        self.save_state()
        
        return result
    
    def update_trailing(self, current_price: float):
        """Trailing stop güncelle (her tick/bar)"""
        if not self.position.is_active:
            return
        
        if current_price > self.position.peak_price:
            self.position.peak_price = current_price
            new_trail = current_price * (1 - self.config.trailing_stop_pct / 100)
            if new_trail > self.position.trailing_stop:
                self.position.trailing_stop = new_trail
                self.save_state()
                logger.debug(f"Trend {self.config.symbol} Trailing güncellendi: ${new_trail:.4f}")
    
    def get_status(self) -> Dict:
        return {
            "symbol": self.config.symbol,
            "is_active": self.position.is_active,
            "total_qty": self.position.total_qty,
            "avg_entry_price": self.position.avg_entry_price,
            "peak_price": self.position.peak_price,
            "hard_stop": self.position.hard_stop,
            "trailing_stop": self.position.trailing_stop,
            "unrealized_pnl_pct": self.position.unrealized_pnl_pct,
            "pyramid_level": len(self.position.pyramid_entries) - 1 if self.position.is_active else 0,
            "entry_time": self.position.entry_time.isoformat() if self.position.entry_time else None,
            "hold_days": (datetime.now() - self.position.entry_time).days if self.position.entry_time else 0,
        }


# ──────────────────────────────────────────────────────────────
# TREND PORTFÖY YÖNETİCİSİ
# ──────────────────────────────────────────────────────────────

class TrendPortfolioManager:
    """Birden fazla coin için Trend stratejisi yönetimi"""
    
    def __init__(self, binance_connector, risk_engine, regime_manager):
        self.connector = binance_connector
        self.risk = risk_engine
        self.regime = regime_manager
        self.strategies: Dict[str, TrendStrategy] = {}
        self.enabled = True
        self.max_concurrent = 3
    
    def add_symbol(self, config: TrendConfig):
        strategy = TrendStrategy(config, self.connector, self.risk)
        strategy.load_state()
        self.strategies[config.symbol] = strategy
        logger.info(f"Trend stratejisi eklendi: {config.symbol}")
    
    def run_all(self, klines_data: Dict[str, pd.DataFrame], equity: float) -> List[Dict]:
        if not self.enabled:
            return []
        
        results = []
        regime_info = self.regime.get_regime_info()
        regime = regime_info["regime"]
        risk_mult = regime_info["risk_multiplier"]
        
        # Rejim filtresi: Sadece trend dostu rejimlerde
        allowed_regimes = ["BULL_TREND", "WEAK_TREND", "CRASH_RECOVERY"]
        if regime not in allowed_regimes:
            logger.debug(f"Trend stratejisi {regime} rejiminde pasif")
            return []
        
        # Aktif pozisyon sayısı
        active_count = sum(1 for s in self.strategies.values() if s.position.is_active)
        
        for symbol, strategy in self.strategies.items():
            if symbol not in klines_data:
                continue
            
            df = klines_data[symbol]
            analysis = strategy.analyze(df)
            
            # Mevcut pozisyon güncelle
            if strategy.position.is_active:
                current_price = analysis["indicators"]["close"]
                strategy.update_trailing(current_price)
                strategy.position.unrealized_pnl_pct = (
                    (current_price - strategy.position.avg_entry_price) / 
                    strategy.position.avg_entry_price * 100
                )
                
                # Çıkış kontrolü
                if analysis["signal"] == "exit":
                    for reason in analysis["exit_reasons"]:
                        result = strategy.execute_exit(analysis, reason)
                        if result:
                            results.append(result)
                            active_count -= 1
                            break
                
                # Pyramiding
                elif analysis["pyramid"]["can_pyramid"]:
                    result = strategy.execute_pyramid(analysis, equity, risk_mult)
                    if result:
                        results.append(result)
            
            # Yeni giriş
            elif analysis["signal"] == "buy" and active_count < self.max_concurrent:
                allowed, reason = self.risk.is_trading_allowed(
                    self._get_portfolio_state(), "trend"
                )
                if allowed:
                    result = strategy.execute_buy(analysis, equity, risk_mult)
                    if result:
                        results.append(result)
                        active_count += 1
                else:
                    logger.debug(f"Trend {symbol}: Risk reddetti - {reason}")
        
        return results
    
    def _get_portfolio_state(self):
        """Risk engine için portföy state oluştur"""
        from risk_engine import PortfolioState, Position
        state = PortfolioState()
        for s in self.strategies.values():
            if s.position.is_active:
                state.positions[s.config.symbol] = Position(
                    symbol=s.config.symbol,
                    qty=s.position.total_qty,
                    entry_price=s.position.avg_entry_price,
                    entry_time=s.position.entry_time or datetime.now(),
                    current_price=s.position.peak_price,  # approx
                    strategy="trend",
                )
        return state
    
    def get_all_status(self) -> Dict:
        return {symbol: strat.get_status() for symbol, strat in self.strategies.items()}


# ──────────────────────────────────────────────────────────────
# TEST / DEMO
# ──────────────────────────────────────────────────────────────

def generate_trend_test_data(n: int = 300) -> pd.DataFrame:
    """Trend test verisi: Güçlü bull trend + pullback"""
    np.random.seed(123)
    dates = pd.date_range(end=datetime.now(), periods=n, freq='4H')
    
    prices = [50000]
    for i in range(1, n):
        if i < 50:
            drift = 0.0002  # Yavaş başlangıç
        elif i < 150:
            drift = 0.0008  # Güçlü trend
        elif i < 200:
            drift = -0.0005  # Pullback
        elif i < 250:
            drift = 0.0006  # Trend devam
        else:
            drift = -0.001  # Trend kırılımı
        vol = 0.012
        ret = np.random.normal(drift, vol)
        prices.append(prices[-1] * (1 + ret))
    
    data = []
    for ts, close in zip(dates, prices):
        vol_pct = abs(np.random.normal(0, 0.008))
        high = close * (1 + abs(np.random.normal(0, vol_pct)))
        low = close * (1 - abs(np.random.normal(0, vol_pct)))
        open_ = prices[len(data)-1] if data else close
        volume = np.random.lognormal(15, 0.3)
        data.append({
            'timestamp': ts,
            'open': open_,
            'high': high,
            'low': low,
            'close': close,
            'volume': volume,
        })
    
    return pd.DataFrame(data)


class MockConnector:
    def __init__(self):
        self.balances = {"USDT": 50000}
        self.prices = {"BTCUSDT": 50000}
    
    def get_account_balance(self, asset): return self.balances.get(asset, 0)
    def get_current_price(self, symbol): return self.prices.get(symbol, 0)
    def round_quantity(self, symbol, qty): return round(qty, 6)
    def validate_notional(self, symbol, qty, price): return qty * price >= 10
    def place_buy_order(self, symbol, qty): 
        return {"orderId": 12345, "fills": [{"price": str(self.prices[symbol]), "qty": str(qty)}]}
    def place_sell_order(self, symbol, qty):
        return {"orderId": 12346, "fills": [{"price": str(self.prices[symbol]), "qty": str(qty)}]}
    def get_real_price_from_fills(self, order): return float(order["fills"][0]["price"])


class MockRisk:
    def calculate_position_size(self, portfolio, symbol, entry_price, stop_price, strategy, 
                                win_rate, regime_multiplier, atr_pct):
        risk_per_share = abs(entry_price - stop_price) / entry_price
        kelly = 0.25 * 0.55 * 2 / 2  # basit
        position_pct = kelly * regime_multiplier * 0.5  # conservative
        position_pct = min(position_pct, 0.02)
        equity = 50000
        return equity * position_pct, {}
    
    def is_trading_allowed(self, portfolio, strategy):
        return True, "OK"


class MockRegime:
    def get_regime_info(self):
        return {"regime": "BULL_TREND", "risk_multiplier": 1.0}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
    
    # Test verisi
    df = generate_trend_test_data(300)
    print(f"Test verisi: {len(df)} mum, fiyat ${df['close'].iloc[-1]:.0f}")
    
    # Connector & Risk
    connector = MockConnector()
    risk = MockRisk()
    regime = MockRegime()
    
    # Trend stratejisi
    config = TrendConfig(
        symbol="BTCUSDT",
        st_period=10,
        st_multiplier=3.0,
        ema_trend_period=200,
        adx_threshold=25,
        enable_pyramiding=True,
        pyramid_trigger_pct=5.0,
        pyramid_max_additions=2,
    )
    
    strategy = TrendStrategy(config, connector, risk)
    
    # Farklı noktalarda analiz
    print("\n=== TREND STRATEJİ ANALİZ ===")
    for idx in [49, 99, 149, 199, 249, 299]:
        test_df = df.iloc[:idx+1]
        analysis = strategy.analyze(test_df)
        print(f"Idx {idx:3d}: Signal={analysis['signal']:4s} | "
              f"ST={analysis['indicators']['st_trend']} "
              f"ADX={analysis['indicators']['adx']:.1f} "
              f"EMA200={'✓' if analysis['indicators']['price_vs_ema200']>0 else '✗'} "
              f"Price={analysis['indicators']['close']:.0f}")
        if analysis['exit_reasons']:
            print(f"         Exit: {analysis['exit_reasons']}")
    
    # Portfolio manager test
    print("\n=== PORTFOLIO MANAGER SIMULATION ===")
    pm = TrendPortfolioManager(connector, risk, regime)
    pm.add_symbol(config)
    
    equity = 50000
    for idx in range(50, 300, 25):
        klines = {"BTCUSDT": df.iloc[:idx+1]}
        results = pm.run_all(klines, equity)
        for r in results:
            print(f"  Idx {idx}: {r['action'].upper()} {r['symbol']} @ ${r.get('price', r.get('exit_price', 0)):.2f} "
                  f"| {r.get('reason', '')}")
    
    print("\n✅ Trend Strategy test tamamlandı")