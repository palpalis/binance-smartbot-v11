#!/usr/bin/env python3
"""
smart_dca.py — Katman 4.1: Akıllı DCA Modülü
Ichimoku Cloud + SuperTrend filtresi ile trend yönünde birikim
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
# DCA STRATEJİ TİPLERİ
# ──────────────────────────────────────────────────────────────

class DCAMode(Enum):
    FIXED_INTERVAL = "fixed_interval"           # Klasik: her X günde bir
    TREND_FILTERED = "trend_filtered"           # Sadece trend yönünde
    DIP_ENHANCED = "dip_enhanced"               # Dipte artırılmış miktar
    VOLATILITY_ADJUSTED = "volatility_adjusted" # Volatiliteye göre miktar
    SMART_COMBO = "smart_combo"                 # Hepsi bir arada (varsayılan)


@dataclass
class DCAConfig:
    symbol: str
    base_interval_days: int = 7
    base_investment_usdt: float = 50.0
    mode: DCAMode = DCAMode.SMART_COMBO
    
    # Trend filtresi
    use_ichimoku: bool = True
    use_supertrend: bool = True
    supertrend_period: int = 10
    supertrend_mult: float = 3.0
    
    # Dip artırma
    dip_rsi_threshold: float = 40.0
    dip_volume_threshold: float = 0.8  # Hacim ortalamanın altına
    dip_multiplier: float = 1.5
    
    # Tepe kaçınma
    avoid_rsi_threshold: float = 70.0
    avoid_price_above_cloud: bool = True
    
    # Volatilite ajustonu
    vol_lookback_days: int = 30
    vol_target_pct: float = 2.0  # Hedef günlük volatilite %
    
    # Mikro zamanlama
    use_funding_rate: bool = True
    funding_rate_threshold: float = 0.0  # Negatif funding'te al
    use_4h_candle_close: bool = True
    
    # Limitler
    max_single_buy_usdt: float = 200.0
    max_dca_positions: int = 10  # Aynı coinde max DCA sayısı


@dataclass
class DCAPosition:
    symbol: str
    total_qty: float = 0.0
    total_cost: float = 0.0
    total_invested_usdt: float = 0.0
    avg_price: float = 0.0
    buy_count: int = 0
    last_buy_time: Optional[datetime] = None
    last_buy_price: float = 0.0
    buy_history: List[Dict] = field(default_factory=list)


# ──────────────────────────────────────────────────────────────
# İCHIMOKU CLOUD HESAPLAMA
# ──────────────────────────────────────────────────────────────

class IchimokuCloud:
    """Ichimoku Cloud (Kumo) hesaplayıcı"""
    
    def __init__(self, tenkan: int = 9, kijun: int = 26, senkou_b: int = 52, displacement: int = 26):
        self.tenkan_period = tenkan
        self.kijun_period = kijun
        self.senkou_b_period = senkou_b
        self.displacement = displacement
    
    def compute(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Ichimoku bileşenlerini hesapla.
        Returns: DataFrame with tenkan, kijun, senkou_a, senkou_b, chikou, cloud_top, cloud_bottom
        """
        high = df['high'].astype(float)
        low = df['low'].astype(float)
        close = df['close'].astype(float)
        
        result = pd.DataFrame(index=df.index)
        
        # Tenkan-sen (Conversion Line): (9-period high + 9-period low) / 2
        tenkan_high = high.rolling(self.tenkan_period).max()
        tenkan_low = low.rolling(self.tenkan_period).min()
        result['tenkan'] = (tenkan_high + tenkan_low) / 2
        
        # Kijun-sen (Base Line): (26-period high + 26-period low) / 2
        kijun_high = high.rolling(self.kijun_period).max()
        kijun_low = low.rolling(self.kijun_period).min()
        result['kijun'] = (kijun_high + kijun_low) / 2
        
        # Senkou Span A (Leading Span A): (Tenkan + Kijun) / 2, 26 periyot ileri şınlanmış
        result['senkou_a'] = ((result['tenkan'] + result['kijun']) / 2).shift(self.displacement)
        
        # Senkou Span B (Leading Span B): (52-period high + 52-period low) / 2, 26 periyot ileri
        senkou_b_high = high.rolling(self.senkou_b_period).max()
        senkou_b_low = low.rolling(self.senkou_b_period).min()
        result['senkou_b'] = ((senkou_b_high + senkou_b_low) / 2).shift(self.displacement)
        
        # Chikou Span (Lagging Span): Close, 26 periyot geri şınlanmış
        result['chikou'] = close.shift(-self.displacement)
        
        # Cloud (Kumo) sınırları
        result['cloud_top'] = result[['senkou_a', 'senkou_b']].max(axis=1)
        result['cloud_bottom'] = result[['senkou_a', 'senkou_b']].min(axis=1)
        result['cloud_thickness'] = (result['cloud_top'] - result['cloud_bottom']) / result['cloud_bottom'] * 100
        result['cloud_color'] = np.where(result['senkou_a'] > result['senkou_b'], 'green', 'red')
        
        # Fiyat konumu bulutu relative
        result['price_vs_cloud'] = 0  # 0: içinde, 1: üstünde, -1: altında
        result.loc[close > result['cloud_top'], 'price_vs_cloud'] = 1
        result.loc[close < result['cloud_bottom'], 'price_vs_cloud'] = -1
        
        # Trend sinyalleri
        result['tk_cross'] = 0  # Tenkan-Kijun kesişimi
        result.loc[(result['tenkan'] > result['kijun']) & (result['tenkan'].shift(1) <= result['kijun'].shift(1)), 'tk_cross'] = 1  # Golden cross
        result.loc[(result['tenkan'] < result['kijun']) & (result['tenkan'].shift(1) >= result['kijun'].shift(1)), 'tk_cross'] = -1  # Dead cross
        
        # Kijun eğimi
        result['kijun_slope'] = (result['kijun'] / result['kijun'].shift(5) - 1) * 100
        
        return result


# ──────────────────────────────────────────────────────────────
# SUPER TREND HESAPLAMA
# ──────────────────────────────────────────────────────────────

class SuperTrend:
    """SuperTrend hesaplayıcı"""
    
    def __init__(self, period: int = 10, multiplier: float = 3.0):
        self.period = period
        self.multiplier = multiplier
    
    def compute(self, df: pd.DataFrame) -> pd.DataFrame:
        high = df['high'].astype(float)
        low = df['low'].astype(float)
        close = df['close'].astype(float)
        
        result = pd.DataFrame(index=df.index)
        
        # ATR
        tr1 = high - low
        tr2 = (high - close.shift()).abs()
        tr3 = (low - close.shift()).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.ewm(alpha=1/self.period, min_periods=self.period, adjust=False).mean()
        result['atr'] = atr
        
        # Bands
        hl_avg = (high + low) / 2
        result['upper_band'] = hl_avg + self.multiplier * atr
        result['lower_band'] = hl_avg - self.multiplier * atr
        
        # Trend
        trend = pd.Series(1, index=df.index)
        for i in range(1, len(df)):
            if close.iloc[i] > result['upper_band'].iloc[i-1]:
                trend.iloc[i] = 1
            elif close.iloc[i] < result['lower_band'].iloc[i-1]:
                trend.iloc[i] = -1
            else:
                trend.iloc[i] = trend.iloc[i-1]
        
        result['trend'] = trend
        result['trend_change'] = trend.diff()
        result['supertrend_line'] = np.where(trend == 1, result['lower_band'], result['upper_band'])
        
        return result


# ──────────────────────────────────────────────────────────────
# AKILLI DCA MOTORU
# ──────────────────────────────────────────────────────────────

class SmartDCA:
    """
    Akıllı DCA: Trend filtresi + Dip artırma + Volatilite ajustonu + Mikro zamanlama
    """
    
    def __init__(self, config: DCAConfig, binance_connector, risk_engine):
        self.config = config
        self.connector = binance_connector
        self.risk = risk_engine
        self.position = DCAPosition(symbol=config.symbol)
        self.ichimoku = IchimokuCloud()
        self.supertrend = SuperTrend(config.supertrend_period, config.supertrend_mult)
        
        # State dosyası
        self.state_file = f"dca_state_{config.symbol}.json"
    
    def load_state(self):
        """State yükle"""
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
            
            self.position.total_qty = data.get('total_qty', 0)
            self.position.total_cost = data.get('total_cost', 0)
            self.position.total_invested_usdt = data.get('total_invested_usdt', 0)
            self.position.avg_price = data.get('avg_price', 0)
            self.position.buy_count = data.get('buy_count', 0)
            if data.get('last_buy_time'):
                self.position.last_buy_time = datetime.fromisoformat(data['last_buy_time'])
            self.position.last_buy_price = data.get('last_buy_price', 0)
            self.position.buy_history = data.get('buy_history', [])
            logger.info(f"DCA state yüklendi: {self.config.symbol} - {self.position.buy_count} alım, ort. ${self.position.avg_price:.2f}")
        except Exception as e:
            logger.error(f"DCA state yükleme hatası: {e}")
    
    def save_state(self):
        """State kaydet"""
        import json, portalocker
        data = {
            'symbol': self.config.symbol,
            'total_qty': self.position.total_qty,
            'total_cost': self.position.total_cost,
            'total_invested_usdt': self.position.total_invested_usdt,
            'avg_price': self.position.avg_price,
            'buy_count': self.position.buy_count,
            'last_buy_time': self.position.last_buy_time.isoformat() if self.position.last_buy_time else None,
            'last_buy_price': self.position.last_buy_price,
            'buy_history': self.position.buy_history[-50:],  # Son 50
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
            logger.error(f"DCA state kaydetme hatası: {e}")
    
    def analyze_market(self, df: pd.DataFrame) -> Dict:
        """
        Piyasa analizi: Ichimoku + SuperTrend + RSI + Volume
        Returns: dict with signals and metrics
        """
        if len(df) < 60:
            return {"error": "Yetersiz veri"}
        
        # İndikatörler
        ichimoku_df = self.ichimoku.compute(df)
        st_df = self.supertrend.compute(df)
        
        # Son değerler
        last_idx = -1
        prev_idx = -2
        
        close = df['close'].astype(float).iloc[last_idx]
        
        # Ichimoku
        price_vs_cloud = ichimoku_df['price_vs_cloud'].iloc[last_idx]
        cloud_color = ichimoku_df['cloud_color'].iloc[last_idx]
        cloud_thickness = ichimoku_df['cloud_thickness'].iloc[last_idx]
        tk_cross = ichimoku_df['tk_cross'].iloc[last_idx]
        kijun_slope = ichimoku_df['kijun_slope'].iloc[last_idx]
        tenkan = ichimoku_df['tenkan'].iloc[last_idx]
        kijun = ichimoku_df['kijun'].iloc[last_idx]
        cloud_top = ichimoku_df['cloud_top'].iloc[last_idx]
        cloud_bottom = ichimoku_df['cloud_bottom'].iloc[last_idx]
        
        # SuperTrend
        st_trend = st_df['trend'].iloc[last_idx]
        st_trend_prev = st_df['trend'].iloc[prev_idx]
        st_line = st_df['supertrend_line'].iloc[last_idx]
        atr = st_df['atr'].iloc[last_idx]
        atr_pct = atr / close * 100
        
        # RSI
        rsi = self._compute_rsi(df['close'], 14).iloc[last_idx]
        
        # Volume
        volume = df['volume'].astype(float)
        vol_ma = volume.rolling(20).mean().iloc[last_idx]
        vol_ratio = volume.iloc[last_idx] / vol_ma if vol_ma > 0 else 1
        
        # Funding rate (placeholder - gerçek veride Binance API'den gelecek)
        funding_rate = 0.0
        
        # ─── SİNYAL ÜRET ───
        
        # Trend yönü
        trend_bullish = (st_trend == 1 and price_vs_cloud >= 0 and cloud_color == 'green')
        trend_bearish = (st_trend == -1 and price_vs_cloud <= 0 and cloud_color == 'red')
        trend_neutral = not trend_bullish and not trend_bearish
        
        # Dip sinyali
        is_dip = (rsi < self.config.dip_rsi_threshold and vol_ratio < self.config.dip_volume_threshold)
        
        # Tepe sinyali
        is_top = (rsi > self.config.avoid_rsi_threshold and price_vs_cloud > 0)
        
        # Mikro zamanlama
        good_funding = funding_rate <= self.config.funding_rate_threshold
        
        # 4h mum kapanışı (son mum kapanmış mı?)
        last_candle_time = df['timestamp'].iloc[last_idx] if 'timestamp' in df.columns else datetime.now()
        candle_age = (datetime.now() - last_candle_time).total_seconds() / 3600
        fresh_candle = candle_age < 4.5  # 4h mum yakınında kapanmış
        
        # ─── KARAR ───
        
        should_buy = False
        buy_reason = ""
        multiplier = 1.0
        
        if self.config.mode == DCAMode.FIXED_INTERVAL:
            should_buy = True
            buy_reason = "Fixed interval"
            
        elif self.config.mode == DCAMode.TREND_FILTERED:
            should_buy = trend_bullish or trend_neutral
            buy_reason = "Trend filtered" if should_buy else "Bear trend - skip"
            
        elif self.config.mode == DCAMode.DIP_ENHANCED:
            should_buy = trend_bullish or trend_neutral
            if should_buy and is_dip:
                multiplier = self.config.dip_multiplier
                buy_reason = "Dip enhanced"
            elif should_buy:
                buy_reason = "Normal DCA"
            else:
                buy_reason = "Bear trend - skip"
                
        elif self.config.mode == DCAMode.VOLATILITY_ADJUSTED:
            should_buy = trend_bullish or trend_neutral
            if should_buy:
                # Volatilite ajustonu
                vol_adj = min(2.0, max(0.5, self.config.vol_target_pct / max(atr_pct, 0.5)))
                multiplier = vol_adj
                buy_reason = f"Vol adjusted (x{vol_adj:.2f})"
            else:
                buy_reason = "Bear trend - skip"
                
        elif self.config.mode == DCAMode.SMART_COMBO:
            # Kombinasyon: Trend filtresi + Dip artırma + Vol ajustonu + Mikro zamanlama
            base_allowed = trend_bullish or trend_neutral
            
            if not base_allowed:
                should_buy = False
                buy_reason = f"Bear trend blocked (ST={st_trend}, Cloud={price_vs_cloud}, Color={cloud_color})"
            elif is_top:
                should_buy = False
                buy_reason = f"Top avoidance (RSI={rsi:.1f}, Price>Cloud)"
            else:
                should_buy = True
                buy_reason = "Smart combo"
                
                # Dip artırma
                if is_dip:
                    multiplier *= self.config.dip_multiplier
                    buy_reason += f" + DIP(x{self.config.dip_multiplier})"
                
                # Volatilite ajustonu
                vol_adj = min(1.5, max(0.7, self.config.vol_target_pct / max(atr_pct, 0.5)))
                multiplier *= vol_adj
                buy_reason += f" + VOL(x{vol_adj:.2f})"
                
                # Funding rate bonus
                if good_funding:
                    multiplier *= 1.1
                    buy_reason += " + FUNDING"
                
                # Taze mum bonusu
                if fresh_candle:
                    multiplier *= 1.05
                    buy_reason += " + FRESH_CANDLE"
        
        # Multiplier sınırla
        multiplier = min(multiplier, 2.0)
        
        return {
            "should_buy": should_buy,
            "buy_reason": buy_reason,
            "multiplier": multiplier,
            "trend": {
                "supertrend": int(st_trend),
                "price_vs_cloud": int(price_vs_cloud),
                "cloud_color": cloud_color,
                "trend_bullish": trend_bullish,
                "trend_bearish": trend_bearish,
            },
            "indicators": {
                "rsi": rsi,
                "atr_pct": atr_pct,
                "vol_ratio": vol_ratio,
                "funding_rate": funding_rate,
                "kijun_slope": kijun_slope,
                "tk_cross": int(tk_cross),
            },
            "levels": {
                "close": close,
                "cloud_top": cloud_top,
                "cloud_bottom": cloud_bottom,
                "supertrend_line": st_line,
                "tenkan": tenkan,
                "kijun": kijun,
            },
            "timing": {
                "fresh_candle": fresh_candle,
                "candle_age_hours": candle_age,
            }
        }
    
    def _compute_rsi(self, close: pd.Series, period: int = 14) -> pd.Series:
        delta = close.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
        rs = avg_gain / avg_loss.replace(0, np.nan)
        rsi = 100 - (100 / (1 + rs))
        return rsi.fillna(50)
    
    def execute_buy(self, analysis: Dict, usdt_balance: float) -> Optional[Dict]:
        """
        Alım emri gönder.
        Returns: order result dict or None
        """
        if not analysis["should_buy"]:
            logger.info(f"DCA {self.config.symbol}: {analysis['buy_reason']} - atlanıyor")
            return None
        
        # Miktar hesapla
        base_amount = self.config.base_investment_usdt
        amount = base_amount * analysis["multiplier"]
        amount = min(amount, self.config.max_single_buy_usdt)
        amount = min(amount, usdt_balance * 0.95)  # %5 buffer
        
        if amount < 5:  # Min notional (Binance \$5 için çoğu pair)
            logger.warning(f"DCA {self.config.symbol}: Miktar çok küçük (${amount:.2f})")
            return None
        
        # Fiyat al
        price = self.connector.get_current_price(self.config.symbol)
        if not price:
            return None
        
        qty = amount / price
        qty_rounded = self.connector.round_quantity(self.config.symbol, qty)
        
        if qty_rounded <= 0 or not self.connector.validate_notional(self.config.symbol, qty_rounded, price):
            logger.warning(f"DCA {self.config.symbol}: Geçersiz miktar/notional")
            return None
        
        # Emir gönder
        order = self.connector.place_buy_order(self.config.symbol, qty_rounded)
        if not order:
            return None
        
        # Gerçek fiyat
        real_price = self.connector.get_real_price_from_fills(order) or price
        spent = qty_rounded * real_price
        
        # Pozisyon güncelle
        self.position.total_qty += qty_rounded
        self.position.total_cost += spent
        self.position.total_invested_usdt += spent
        self.position.avg_price = self.position.total_cost / self.position.total_qty if self.position.total_qty > 0 else 0
        self.position.buy_count += 1
        self.position.last_buy_time = datetime.now()
        self.position.last_buy_price = real_price
        
        # Geçmişe ekle
        self.position.buy_history.append({
            "timestamp": datetime.now().isoformat(),
            "qty": qty_rounded,
            "price": real_price,
            "spent_usdt": spent,
            "reason": analysis["buy_reason"],
            "multiplier": analysis["multiplier"],
            "rsi": analysis["indicators"]["rsi"],
            "trend": analysis["trend"]["supertrend"],
        })
        
        self.save_state()
        
        logger.info(f"🟢 SMART DCA ALIM {self.config.symbol} | "
                   f"Miktar: {qty_rounded:.6f} @ ${real_price:.2f} | "
                   f"Harcanan: ${spent:.2f} (x{analysis['multiplier']:.2f}) | "
                   f"Ort. Maliyet: ${self.position.avg_price:.2f} | "
                   f"Sebep: {analysis['buy_reason']}")
        
        return {
            "symbol": self.config.symbol,
            "qty": qty_rounded,
            "price": real_price,
            "spent": spent,
            "avg_price": self.position.avg_price,
            "total_qty": self.position.total_qty,
            "buy_count": self.position.buy_count,
            "analysis": analysis,
        }
    
    def should_buy_now(self, df: pd.DataFrame) -> Tuple[bool, Dict]:
        """
        Şimdi alım yapılmalı mı? (Zaman kontrolü + Analiz)
        Returns: (should_buy, analysis_dict)
        """
        # Zaman kontrolü
        if self.position.last_buy_time:
            days_since = (datetime.now() - self.position.last_buy_time).days
            if days_since < self.config.base_interval_days:
                return False, {"reason": f"Interval not reached: {days_since}/{self.config.base_interval_days} days"}
        
        # Max pozisyon sayısı kontrolü
        if self.position.buy_count >= self.config.max_dca_positions:
            return False, {"reason": f"Max DCA count reached: {self.position.buy_count}"}
        
        # Piyasa analizi
        analysis = self.analyze_market(df)
        
        if "error" in analysis:
            return False, analysis
        
        return analysis["should_buy"], analysis
    
    def get_status(self) -> Dict:
        """DCA durumu"""
        unrealized_pnl_pct = 0
        if self.position.avg_price > 0:
            current_price = self.connector.get_current_price(self.config.symbol)
            if current_price:
                unrealized_pnl_pct = (current_price - self.position.avg_price) / self.position.avg_price * 100
        
        return {
            "symbol": self.config.symbol,
            "total_qty": self.position.total_qty,
            "total_invested_usdt": self.position.total_invested_usdt,
            "avg_price": self.position.avg_price,
            "buy_count": self.position.buy_count,
            "last_buy_time": self.position.last_buy_time.isoformat() if self.position.last_buy_time else None,
            "last_buy_price": self.position.last_buy_price,
            "unrealized_pnl_pct": unrealized_pnl_pct,
            "config": {
                "mode": self.config.mode.value,
                "interval_days": self.config.base_interval_days,
                "base_investment_usdt": self.config.base_investment_usdt,
                "use_ichimoku": self.config.use_ichimoku,
                "use_supertrend": self.config.use_supertrend,
            }
        }


# ──────────────────────────────────────────────────────────────
# DCA PORTFÖY YÖNETİCİSİ (Birden fazla coin)
# ──────────────────────────────────────────────────────────────

class DCAPortfolioManager:
    """Birden fazla coin için Smart DCA yönetimi"""
    
    def __init__(self, binance_connector, risk_engine):
        self.connector = binance_connector
        self.risk = risk_engine
        self.dca_bots: Dict[str, SmartDCA] = {}
        self.enabled = True
    
    def add_coin(self, config: DCAConfig):
        """Coin ekle"""
        bot = SmartDCA(config, self.connector, self.risk)
        bot.load_state()
        self.dca_bots[config.symbol] = bot
        logger.info(f"DCA eklendi: {config.symbol} (mode={config.mode.value})")
    
    def remove_coin(self, symbol: str):
        """Coin çıkar"""
        if symbol in self.dca_bots:
            del self.dca_bots[symbol]
            logger.info(f"DCA çıkarıldı: {symbol}")
    
    def run_all(self, klines_data: Dict[str, pd.DataFrame]) -> List[Dict]:
        """Tüm DCA botlarını çalıştır"""
        if not self.enabled:
            return []
        
        results = []
        usdt_balance = self.connector.get_account_balance('USDT')
        
        for symbol, bot in self.dca_bots.items():
            if symbol not in klines_data:
                logger.warning(f"DCA {symbol}: Kline verisi yok")
                continue
            
            df = klines_data[symbol]
            should_buy, analysis = bot.should_buy_now(df)
            
            if should_buy:
                result = bot.execute_buy(analysis, usdt_balance)
                if result:
                    results.append(result)
                    usdt_balance -= result["spent"]  # Bakiyeyi güncelle
            else:
                logger.debug(f"DCA {symbol}: {analysis.get('reason', analysis.get('buy_reason', 'skip'))}")
        
        return results
    
    def get_all_status(self) -> Dict:
        """Tüm DCA'ların durumu"""
        return {symbol: bot.get_status() for symbol, bot in self.dca_bots.items()}


# ──────────────────────────────────────────────────────────────
# CONFIG OLUŞTURUCU (config.json'dan)
# ──────────────────────────────────────────────────────────────

def create_dca_configs_from_json(config_json: Dict) -> List[DCAConfig]:
    """config.json'dan DCAConfig listesi oluştur"""
    configs = []
    
    dca_coins = config_json.get("dca_coins", [])
    dca_ichimoku = config_json.get("dca_ichimoku_filter", False)
    
    for coin in dca_coins:
        symbol = coin.get("symbol")
        interval = coin.get("interval_days", 7)
        investment = coin.get("investment_usdt", 50)
        
        # Mode belirle
        if dca_ichimoku:
            mode = DCAMode.SMART_COMBO
        else:
            mode = DCAMode.FIXED_INTERVAL
        
        config = DCAConfig(
            symbol=symbol,
            base_interval_days=interval,
            base_investment_usdt=investment,
            mode=mode,
            use_ichimoku=dca_ichimoku,
            use_supertrend=True,
        )
        configs.append(config)
    
    return configs


# ──────────────────────────────────────────────────────────────
# TEST / DEMO
# ──────────────────────────────────────────────────────────────

def generate_test_data(symbol: str = "BTCUSDT", n: int = 200) -> pd.DataFrame:
    """Test verisi üret"""
    np.random.seed(42)
    dates = pd.date_range(end=datetime.now(), periods=n, freq='4H')
    
    # Trendlere göre fiyat
    prices = [50000]
    for i in range(1, n):
        if i < 50:
            drift = 0.0005  # Bull
        elif i < 100:
            drift = -0.0003  # Bear
        elif i < 150:
            drift = 0.0001  # Sideways
        else:
            drift = 0.0008  # Recovery
        vol = 0.015
        ret = np.random.normal(drift, vol)
        prices.append(prices[-1] * (1 + ret))
    
    data = []
    for ts, close in zip(dates, prices):
        vol_pct = abs(np.random.normal(0, 0.01))
        high = close * (1 + abs(np.random.normal(0, vol_pct)))
        low = close * (1 - abs(np.random.normal(0, vol_pct)))
        open_ = prices[len(data)-1] if data else close
        volume = np.random.lognormal(15, 0.5)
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
    """Test için sahte connector"""
    def __init__(self):
        self.balances = {"USDT": 10000}
        self.prices = {"BTCUSDT": 50000, "ETHUSDT": 3000}
    
    def get_account_balance(self, asset: str) -> float:
        return self.balances.get(asset, 0)
    
    def get_current_price(self, symbol: str) -> float:
        return self.prices.get(symbol, 0)
    
    def round_quantity(self, symbol: str, qty: float) -> float:
        return round(qty, 6)
    
    def validate_notional(self, symbol: str, qty: float, price: float) -> bool:
        return qty * price >= 10
    
    def place_buy_order(self, symbol: str, qty: float) -> Dict:
        return {"orderId": 12345, "fills": [{"price": str(self.prices[symbol]), "qty": str(qty)}]}
    
    def get_real_price_from_fills(self, order: Dict) -> float:
        return float(order["fills"][0]["price"])


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
    
    # Test verisi
    df = generate_test_data("BTCUSDT", 200)
    print(f"Test verisi: {len(df)} mum, fiyat ${df['close'].iloc[-1]:.0f}")
    
    # Connector
    connector = MockConnector()
    
    # Risk engine (mock)
    class MockRisk:
        pass
    risk = MockRisk()
    
    # Smart DCA test - farklı modlar
    print("\n=== SMART DCA TEST ===")
    
    for mode in [DCAMode.FIXED_INTERVAL, DCAMode.TREND_FILTERED, DCAMode.DIP_ENHANCED, 
                 DCAMode.VOLATILITY_ADJUSTED, DCAMode.SMART_COMBO]:
        config = DCAConfig(
            symbol="BTCUSDT",
            base_interval_days=7,
            base_investment_usdt=50,
            mode=mode,
        )
        bot = SmartDCA(config, connector, risk)
        
        # Farklı zaman dilimlerinde test et
        for idx in [49, 99, 149, 199]:
            test_df = df.iloc[:idx+1]
            should_buy, analysis = bot.should_buy_now(test_df)
            print(f"  Mode={mode.value:20s} Idx={idx:3d} Buy={should_buy} | {analysis.get('buy_reason', analysis.get('reason', 'N/A'))}")
    
    # Portfolio manager test
    print("\n=== PORTFOLIO MANAGER TEST ===")
    pm = DCAPortfolioManager(connector, risk)
    
    configs = [
        DCAConfig("BTCUSDT", 7, 50, DCAMode.SMART_COMBO),
        DCAConfig("ETHUSDT", 7, 30, DCAMode.SMART_COMBO),
    ]
    for c in configs:
        pm.add_coin(c)
    
    klines = {"BTCUSDT": df, "ETHUSDT": df}
    results = pm.run_all(klines)
    print(f"Sonuçlar: {len(results)} alım")
    for r in results:
        print(f"  {r['symbol']}: {r['qty']:.6f} @ ${r['price']:.2f}")
    
    print("\n✅ Smart DCA test tamamlandı")