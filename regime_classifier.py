#!/usr/bin/env python3
"""
regime_classifier.py — Katman 5.1: Piyasa Rejim Sınıflandırıcı (LightGBM)
4h mum verisi ile BULL / BEAR / SIDEWAYS_LOW_VOL / SIDEWAYS_HIGH_VOL / HIGH_VOL / CRASH_RECOVERY tespiti
"""

from __future__ import annotations
import json
import os
import logging
import pickle
import warnings
from datetime import datetime, timedelta
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional, Tuple, Any
from enum import Enum
import numpy as np
import pandas as pd
from collections import deque

# LightGBM opsiyonel - yoksa fallback heuristic kullan
try:
    import lightgbm as lgb
    LGBM_AVAILABLE = True
except ImportError:
    LGBM_AVAILABLE = False
    lgb = None

warnings.filterwarnings("ignore", category=UserWarning)

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────
# REJİM TANIMLARI
# ──────────────────────────────────────────────────────────────

class MarketRegime(Enum):
    BEAR_TREND = "BEAR_TREND"           # Güçlü düşüş trendi
    WEAK_TREND = "WEAK_TREND"           # Zayıf trend (yukarı veya aşağı)
    SIDEWAYS_LOW_VOL = "SIDEWAYS_LOW_VOL"  # Yatay, düşük volatilite
    SIDEWAYS_HIGH_VOL = "SIDEWAYS_HIGH_VOL"  # Yatay, yüksek volatilite
    BULL_TREND = "BULL_TREND"           # Güçlü yükseliş trendi
    HIGH_VOL = "HIGH_VOL"               # Yüksek volatilite (kriz/panic)
    CRASH_RECOVERY = "CRASH_RECOVERY"   # Çöküşten toparlanma
    UNKNOWN = "UNKNOWN"

# Rejim açıklamaları ve strateji uygunluğu
REGIME_INFO = {
    MarketRegime.BULL_TREND: {
        "description": "Güçlü yükseliş trendi - Trend takip + Pyramiding",
        "preferred_strategies": ["trend", "dca", "breakout"],
        "avoid_strategies": ["meanrev"],
        "risk_multiplier": 1.0,
        "position_bias": "LONG",
    },
    MarketRegime.WEAK_TREND: {
        "description": "Zayıf trend - Seçici giriş, sıkı stop",
        "preferred_strategies": ["trend", "dca"],
        "avoid_strategies": ["breakout", "meanrev"],
        "risk_multiplier": 0.7,
        "position_bias": "LONG",
    },
    MarketRegime.SIDEWAYS_LOW_VOL: {
        "description": "Yatay piyasa, düşük volatilite - Mean reversion ideal",
        "preferred_strategies": ["meanrev", "dca"],
        "avoid_strategies": ["trend", "breakout"],
        "risk_multiplier": 0.5,
        "position_bias": "NEUTRAL",
    },
    MarketRegime.SIDEWAYS_HIGH_VOL: {
        "description": "Yatay piyasa, yüksek volatilite - Dikkatli, küçük pozisyon",
        "preferred_strategies": ["meanrev", "breakout"],
        "avoid_strategies": ["trend"],
        "risk_multiplier": 0.6,
        "position_bias": "NEUTRAL",
    },
    MarketRegime.BEAR_TREND: {
        "description": "Düşüş trendi - Sadece DCA, kısa pozisyon yok (spot bot)",
        "preferred_strategies": ["dca"],
        "avoid_strategies": ["trend", "meanrev", "breakout"],
        "risk_multiplier": 0.3,
        "position_bias": "CASH",
    },
    MarketRegime.HIGH_VOL: {
        "description": "Kriz/panic volatilitesi - Nakit, sadece dip DCA",
        "preferred_strategies": ["dca"],
        "avoid_strategies": ["trend", "meanrev", "breakout"],
        "risk_multiplier": 0.4,
        "position_bias": "CASH",
    },
    MarketRegime.CRASH_RECOVERY: {
        "description": "Çöküşten toparlanma - Erken trend, agresif DCA",
        "preferred_strategies": ["dca", "trend"],
        "avoid_strategies": ["meanrev"],
        "risk_multiplier": 0.7,
        "position_bias": "LONG",
    },
}

# ──────────────────────────────────────────────────────────────
# ÖZELLİK MÜHENDİSLİĞİ
# ──────────────────────────────────────────────────────────────

class FeatureEngineer:
    """4h mum verisinden rejim sınıflandırması için özellikler çıkarır"""
    
    def __init__(self, lookback: int = 200):
        self.lookback = lookback
        self.feature_names: List[str] = []
    
    def compute_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Ham OHLCV verisinden özellikler üret.
        df columns: timestamp, open, high, low, close, volume
        """
        df = df.copy()
        df = df.sort_values('timestamp').reset_index(drop=True)
        
        # Temel fiyat serileri
        close = df['close'].astype(float)
        high = df['high'].astype(float)
        low = df['low'].astype(float)
        volume = df['volume'].astype(float)
        
        features = pd.DataFrame(index=df.index)
        
        # ─── TREND ÖZELLİKLERİ ───
        
        # EMA eğimleri (farklı periyotlar)
        for period in [20, 50, 100, 200]:
            ema = close.ewm(span=period, adjust=False).mean()
            features[f'ema_{period}_slope'] = (ema / ema.shift(1) - 1) * 100
            features[f'price_vs_ema_{period}'] = (close / ema - 1) * 100
        
        # Higher Highs / Lower Lows sayısı (son 20 mum)
        features['hh_count_20'] = high.rolling(20).apply(
            lambda x: np.sum(np.diff(x) > 0), raw=True
        )
        features['ll_count_20'] = low.rolling(20).apply(
            lambda x: np.sum(np.diff(x) < 0), raw=True
        )
        
        # Trend gücü: (HH - LL) / 20
        features['trend_strength_20'] = (features['hh_count_20'] - features['ll_count_20']) / 20
        
        # ADX (Average Directional Index)
        features['adx_14'] = self._compute_adx(high, low, close, 14)
        features['adx_20'] = self._compute_adx(high, low, close, 20)
        
        # SuperTrend durumu
        st_trend = self._compute_supertrend(high, low, close, 10, 3.0)
        features['supertrend'] = st_trend
        features['supertrend_flip'] = st_trend.diff().abs()
        
        # ─── VOLATİLİTE ÖZELLİKLERİ ───
        
        # ATR ve normalize edilmiş ATR
        atr = self._compute_atr(high, low, close, 14)
        features['atr_14'] = atr
        features['atr_pct_14'] = (atr / close) * 100
        features['atr_20'] = self._compute_atr(high, low, close, 20)
        features['atr_pct_20'] = (features['atr_20'] / close) * 100
        
        # Bollinger Bands genişliği
        bb_mid = close.rolling(20).mean()
        bb_std = close.rolling(20).std()
        features['bb_width'] = (bb_std * 4 / bb_mid) * 100  # % olarak
        features['bb_position'] = (close - (bb_mid - 2*bb_std)) / (4*bb_std)  # 0-1 arası
        
        # Keltner Channel genişliği
        kc_mid = close.ewm(span=20, adjust=False).mean()
        kc_atr = atr.ewm(span=20, adjust=False).mean()
        features['kc_width'] = (kc_atr * 4 / kc_mid) * 100
        
        # Volatilite rejimi: ATR percentile (son 100 mum)
        features['atr_percentile_100'] = features['atr_pct_14'].rolling(100).rank(pct=True)
        
        # ─── MOMENTUM ÖZELLİKLERİ ───
        
        # RSI
        features['rsi_14'] = self._compute_rsi(close, 14)
        features['rsi_7'] = self._compute_rsi(close, 7)
        
        # MACD
        macd_line, macd_signal, macd_hist = self._compute_macd(close)
        features['macd_hist'] = macd_hist
        features['macd_signal_cross'] = (macd_line > macd_signal).astype(int)
        
        # Rate of Change
        for period in [5, 10, 20, 50]:
            features[f'roc_{period}'] = (close / close.shift(period) - 1) * 100
        
        # Momentum kalitesi: ROC / ATR
        features['momentum_quality_20'] = features['roc_20'] / features['atr_pct_20'].replace(0, np.nan)
        
        # ─── HACİM ÖZELLİKLERİ ───
        
        # Hacim trendi
        vol_ma_20 = volume.rolling(20).mean()
        features['volume_trend'] = (volume / vol_ma_20 - 1) * 100
        features['volume_surge'] = (volume > vol_ma_20 * 2).astype(int)
        
        # OBV (On Balance Volume)
        features['obv'] = self._compute_obv(close, volume)
        features['obv_slope'] = (features['obv'] / features['obv'].shift(5) - 1) * 100
        
        # CVD (Cumulative Volume Delta) - yaklaşık
        typical_price = (high + low + close) / 3
        price_change = typical_price.diff()
        buy_vol = volume.where(price_change > 0, 0)
        sell_vol = volume.where(price_change < 0, 0)
        features['cvd'] = (buy_vol - sell_vol).cumsum()
        features['cvd_slope'] = (features['cvd'] / features['cvd'].shift(20) - 1).replace([np.inf, -np.inf], 0)
        
        # ─── MICROSTRUCTURE (Eğer varsa) ───
        # Funding rate, Open Interest, Basis - placeholder
        features['funding_rate'] = 0.0  # Binance'ten alınacak
        features['oi_change_24h'] = 0.0
        features['basis_pct'] = 0.0
        
        # ─── REGİM ETİKETLERİ (Eğitim için - geçmiş veride hesaplanır) ───
        # Bu canlıda hesaplanmaz, sadece eğitimde kullanılır
        
        # NaN temizle
        features = features.replace([np.inf, -np.inf], np.nan)
        features = features.ffill().fillna(0)
        
        self.feature_names = features.columns.tolist()
        return features
    
    @staticmethod
    def _compute_atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int) -> pd.Series:
        tr1 = high - low
        tr2 = (high - close.shift()).abs()
        tr3 = (low - close.shift()).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        return tr.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    
    @staticmethod
    def _compute_rsi(close: pd.Series, period: int) -> pd.Series:
        delta = close.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
        rs = avg_gain / avg_loss.replace(0, np.nan)
        rsi = 100 - (100 / (1 + rs))
        return rsi.fillna(50)
    
    @staticmethod
    def _compute_macd(close: pd.Series, fast=12, slow=26, signal=9) -> Tuple[pd.Series, pd.Series, pd.Series]:
        ema_fast = close.ewm(span=fast, adjust=False).mean()
        ema_slow = close.ewm(span=slow, adjust=False).mean()
        macd_line = ema_fast - ema_slow
        macd_signal = macd_line.ewm(span=signal, adjust=False).mean()
        macd_hist = macd_line - macd_signal
        return macd_line, macd_signal, macd_hist
    
    @staticmethod
    def _compute_adx(high: pd.Series, low: pd.Series, close: pd.Series, period: int) -> pd.Series:
        """ADX hesapla (Wilder's smoothing)"""
        plus_dm = high.diff()
        minus_dm = low.diff().abs()
        plus_dm[plus_dm < minus_dm] = 0
        minus_dm[minus_dm < plus_dm] = 0
        
        atr = FeatureEngineer._compute_atr(high, low, close, period)
        
        plus_di = 100 * (plus_dm.ewm(alpha=1/period, adjust=False).mean() / atr)
        minus_di = 100 * (minus_dm.ewm(alpha=1/period, adjust=False).mean() / atr)
        
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        adx = dx.ewm(alpha=1/period, adjust=False).mean()
        return adx.fillna(20)
    
    @staticmethod
    def _compute_supertrend(high: pd.Series, low: pd.Series, close: pd.Series, 
                           period: int, mult: float) -> pd.Series:
        atr = FeatureEngineer._compute_atr(high, low, close, period)
        hl_avg = (high + low) / 2
        upper = hl_avg + mult * atr
        lower = hl_avg - mult * atr
        
        trend = pd.Series(1, index=close.index)
        for i in range(1, len(close)):
            if close.iloc[i] > upper.iloc[i-1]:
                trend.iloc[i] = 1
            elif close.iloc[i] < lower.iloc[i-1]:
                trend.iloc[i] = -1
            else:
                trend.iloc[i] = trend.iloc[i-1]
        return trend
    
    @staticmethod
    def _compute_obv(close: pd.Series, volume: pd.Series) -> pd.Series:
        obv = pd.Series(0.0, index=close.index)
        obv.iloc[0] = volume.iloc[0]
        for i in range(1, len(close)):
            if close.iloc[i] > close.iloc[i-1]:
                obv.iloc[i] = obv.iloc[i-1] + volume.iloc[i]
            elif close.iloc[i] < close.iloc[i-1]:
                obv.iloc[i] = obv.iloc[i-1] - volume.iloc[i]
            else:
                obv.iloc[i] = obv.iloc[i-1]
        return obv


# ──────────────────────────────────────────────────────────────
# HEURISTIC REGİM SINIFLANDIRICI (LightGBM yoksa fallback)
# ──────────────────────────────────────────────────────────────

class HeuristicRegimeClassifier:
    """Kural tabanlı rejim tespiti - ML modeli yoksa veya yedek olarak"""
    
    def __init__(self):
        self.name = "HeuristicRegimeClassifier"
        self.feature_engineer = FeatureEngineer()
    
    def classify(self, features: pd.DataFrame) -> Tuple[MarketRegime, Dict[str, float]]:
        """Son satırın özelliklerine göre rejim belirle"""
        if len(features) == 0:
            return MarketRegime.UNKNOWN, {}
        
        last = features.iloc[-1]
        
        # Temel metrikler
        adx = last.get('adx_14', 20)
        atr_pct = last.get('atr_pct_14', 2.0)
        atr_percentile = last.get('atr_percentile_100', 0.5)
        trend_strength = last.get('trend_strength_20', 0)
        supertrend = last.get('supertrend', 1)
        rsi = last.get('rsi_14', 50)
        bb_width = last.get('bb_width', 10)
        volume_trend = last.get('volume_trend', 0)
        price_vs_ema200 = last.get('price_vs_ema_200', 0)
        ema20_slope = last.get('ema_20_slope', 0)
        ema50_slope = last.get('ema_50_slope', 0)
        
        # Volatilite sınıflandırması
        is_high_vol = atr_percentile > 0.8 or atr_pct > 4.0
        is_low_vol = atr_percentile < 0.3 and atr_pct < 1.5
        
        # Trend sınıflandırması
        strong_uptrend = (supertrend == 1 and adx > 25 and ema20_slope > 0 and ema50_slope > 0 
                          and price_vs_ema200 > 0)
        strong_downtrend = (supertrend == -1 and adx > 25 and ema20_slope < 0 and ema50_slope < 0 
                            and price_vs_ema200 < 0)
        weak_trend = (adx > 15 and adx <= 25) or (abs(trend_strength) > 0.3 and abs(trend_strength) < 0.6)
        
        # Olasılık skorları
        scores = {regime: 0.0 for regime in MarketRegime}
        
        if is_high_vol:
            if strong_downtrend or (rsi < 30 and volume_trend > 50):
                scores[MarketRegime.HIGH_VOL] = 0.7
                scores[MarketRegime.CRASH_RECOVERY] = 0.3
            else:
                scores[MarketRegime.HIGH_VOL] = 0.6
                scores[MarketRegime.SIDEWAYS_HIGH_VOL] = 0.4
        elif strong_uptrend:
            scores[MarketRegime.BULL_TREND] = 0.8
            scores[MarketRegime.WEAK_TREND] = 0.2
        elif strong_downtrend:
            scores[MarketRegime.BEAR_TREND] = 0.8
            scores[MarketRegime.HIGH_VOL] = 0.2
        elif weak_trend:
            if supertrend == 1:
                scores[MarketRegime.WEAK_TREND] = 0.6
                scores[MarketRegime.BULL_TREND] = 0.4
            else:
                scores[MarketRegime.WEAK_TREND] = 0.6
                scores[MarketRegime.BEAR_TREND] = 0.4
        elif is_low_vol:
            scores[MarketRegime.SIDEWAYS_LOW_VOL] = 0.8
            scores[MarketRegime.WEAK_TREND] = 0.2
        else:
            scores[MarketRegime.SIDEWAYS_HIGH_VOL] = 0.6
            scores[MarketRegime.SIDEWAYS_LOW_VOL] = 0.4
        
        # En yüksek skorlu rejim
        best_regime = max(scores, key=scores.get)
        confidence = scores[best_regime]
        
        # Normalize et
        total = sum(scores.values())
        if total > 0:
            probs = {k.value: v/total for k, v in scores.items()}
        else:
            probs = {k.value: 0.0 for k in MarketRegime}
            probs[best_regime.value] = 1.0
        
        return best_regime, probs


# ──────────────────────────────────────────────────────────────
# LIGHTGBM REGİM SINIFLANDIRICI
# ──────────────────────────────────────────────────────────────

class LightGBMRegimeClassifier:
    """LightGBM tabanlı rejim sınıflandırıcı - Online learning destekli"""
    
    MODEL_FILE = "regime_model_lgbm.pkl"
    METADATA_FILE = "regime_model_meta.json"
    
    def __init__(self, n_estimators: int = 200, num_leaves: int = 31, 
                 learning_rate: float = 0.05, min_child_samples: int = 20):
        if not LGBM_AVAILABLE:
            raise RuntimeError("LightGBM yüklü değil: pip install lightgbm")
        
        self.params = {
            'objective': 'multiclass',
            'num_class': len(MarketRegime),
            'metric': 'multi_logloss',
            'n_estimators': n_estimators,
            'num_leaves': num_leaves,
            'learning_rate': learning_rate,
            'min_child_samples': min_child_samples,
            'verbose': -1,
            'random_state': 42,
            'n_jobs': -1,
            'class_weight': 'balanced',
        }
        
        self.model: Optional[lgb.LGBMClassifier] = None
        self.feature_engineer = FeatureEngineer()
        self.label_encoder: Dict[int, MarketRegime] = {}
        self.is_trained = False
        self.training_history: List[Dict] = []
        
        # Sınıf eşleştirmesi
        self.regime_to_idx = {regime: i for i, regime in enumerate(MarketRegime)}
        self.idx_to_regime = {i: regime for i, regime in enumerate(MarketRegime)}
    
    def prepare_training_data(self, df: pd.DataFrame, lookforward: int = 20) -> Tuple[np.ndarray, np.ndarray]:
        """
        Eğitim verisi hazırla.
        Etiketler: lookforward periyot sonrası rejim (geleceği bilmek için)
        Gerçek kullanımda: manuel etiketleme veya kural tabanlı etiketleme
        """
        features_df = self.feature_engineer.compute_features(df)
        
        # Etiketleme: Gelecek 20 mum (80 saat) yönüne göre
        # Bu basit bir proxy - production'da daha gelişmiş etiketleme gerekir
        close = df['close'].astype(float)
        future_return = close.shift(-lookforward) / close - 1
        future_vol = close.rolling(lookforward).std() / close * 100
        
        labels = []
        for i in range(len(df)):
            ret = future_return.iloc[i] if i < len(future_return) else 0
            vol = future_vol.iloc[i] if i < len(future_vol) else 2
            
            if pd.isna(ret) or pd.isna(vol):
                labels.append(self.regime_to_idx[MarketRegime.UNKNOWN])
            elif ret > 0.15 and vol < 3:
                labels.append(self.regime_to_idx[MarketRegime.BULL_TREND])
            elif ret < -0.15 and vol < 3:
                labels.append(self.regime_to_idx[MarketRegime.BEAR_TREND])
            elif abs(ret) < 0.05 and vol < 2:
                labels.append(self.regime_to_idx[MarketRegime.SIDEWAYS_LOW_VOL])
            elif abs(ret) < 0.05 and vol >= 2:
                labels.append(self.regime_to_idx[MarketRegime.SIDEWAYS_HIGH_VOL])
            elif ret > 0.05:
                labels.append(self.regime_to_idx[MarketRegime.WEAK_TREND])
            elif ret < -0.05:
                labels.append(self.regime_to_idx[MarketRegime.WEAK_TREND])
            else:
                labels.append(self.regime_to_idx[MarketRegime.UNKNOWN])
        
        # Son lookforward satırı etiketsiz (gelecek bilinmez)
        X = features_df.iloc[:-lookforward].values
        y = np.array(labels[:-lookforward])
        
        # UNKNOWN sınıfını filtrele
        mask = y != self.regime_to_idx[MarketRegime.UNKNOWN]
        X = X[mask]
        y = y[mask]
        
        return X, y
    
    def train(self, df: pd.DataFrame, lookforward: int = 20, 
              validation_split: float = 0.2) -> Dict:
        """Modeli eğit"""
        logger.info("Regim modeli eğitiliyor...")
        
        X, y = self.prepare_training_data(df, lookforward)
        
        if len(X) < 100:
            raise ValueError(f"Yetersiz eğitim verisi: {len(X)} örnek (min 100)")
        
        # Train/val split
        split_idx = int(len(X) * (1 - validation_split))
        X_train, X_val = X[:split_idx], X[split_idx:]
        y_train, y_val = y[:split_idx], y[split_idx:]
        
        # Model oluştur ve eğit
        self.model = lgb.LGBMClassifier(**self.params)
        self.model.fit(
            X_train, y_train,
            eval_set=[(X_val, y_val)],
            callbacks=[lgb.early_stopping(20), lgb.log_evaluation(0)]
        )
        
        self.is_trained = True
        
        # Performans
        train_score = self.model.score(X_train, y_train)
        val_score = self.model.score(X_val, y_val) if len(X_val) > 0 else 0
        
        # Feature importance
        importance = dict(zip(
            self.feature_engineer.feature_names,
            self.model.feature_importances_
        ))
        top_features = sorted(importance.items(), key=lambda x: x[1], reverse=True)[:20]
        
        result = {
            "train_accuracy": train_score,
            "val_accuracy": val_score,
            "n_samples": len(X),
            "n_features": len(self.feature_engineer.feature_names),
            "top_features": top_features,
            "trained_at": datetime.now().isoformat(),
        }
        
        self.training_history.append(result)
        logger.info(f"Model eğitildi: Train Acc={train_score:.3f}, Val Acc={val_score:.3f}")
        
        return result
    
    def predict(self, df: pd.DataFrame) -> Tuple[MarketRegime, Dict[str, float]]:
        """Tahmin yap"""
        if not self.is_trained or self.model is None:
            raise RuntimeError("Model eğitilmemiş")
        
        features_df = self.feature_engineer.compute_features(df)
        X = features_df.iloc[[-1]].values  # Son satır
        
        probs = self.model.predict_proba(X)[0]
        pred_idx = np.argmax(probs)
        
        regime = self.idx_to_regime[pred_idx]
        prob_dict = {self.idx_to_regime[i].value: float(p) for i, p in enumerate(probs)}
        
        return regime, prob_dict
    
    def partial_fit(self, df: pd.DataFrame, lookforward: int = 20):
        """Online learning - yeni veriyle modeli güncelle"""
        if not self.is_trained:
            self.train(df, lookforward)
            return
        
        X, y = self.prepare_training_data(df, lookforward)
        if len(X) < 10:
            return
        
        # LightGBM incremental learning desteklemez, yeniden eğit
        # Production'da: modeli kaydet, yeni veriyle birleştir, haftada bir yeniden eğit
        logger.info(f"Online update: {len(X)} yeni örnek (haftalık yeniden eğitim önerilir)")
        
        # Basit yaklaşım: son N günlük veriyle yeniden eğit (rolling window)
        # Bu örnekte sadece logluyoruz
    
    def save(self, path: str = "."):
        """Modeli disk'e kaydet"""
        model_path = os.path.join(path, self.MODEL_FILE)
        meta_path = os.path.join(path, self.METADATA_FILE)
        
        with open(model_path, 'wb') as f:
            pickle.dump({
                'model': self.model,
                'feature_names': self.feature_engineer.feature_names,
                'regime_to_idx': self.regime_to_idx,
                'idx_to_regime': self.idx_to_regime,
                'is_trained': self.is_trained,
                'training_history': self.training_history,
            }, f)
        
        with open(meta_path, 'w') as f:
            json.dump({
                'saved_at': datetime.now().isoformat(),
                'is_trained': self.is_trained,
                'feature_count': len(self.feature_engineer.feature_names),
                'training_history': self.training_history,
            }, f, indent=2)
        
        logger.info(f"Model kaydedildi: {model_path}")
    
    @classmethod
    def load(cls, path: str = ".") -> 'LightGBMRegimeClassifier':
        """Modeli diskten yükle"""
        model_path = os.path.join(path, cls.MODEL_FILE)
        meta_path = os.path.join(path, cls.METADATA_FILE)
        
        if not os.path.exists(model_path):
            raise FileNotFoundError(f"Model dosyası bulunamadı: {model_path}")
        
        with open(model_path, 'rb') as f:
            data = pickle.load(f)
        
        clf = cls()
        clf.model = data['model']
        clf.feature_engineer.feature_names = data['feature_names']
        clf.regime_to_idx = data['regime_to_idx']
        clf.idx_to_regime = data['idx_to_regime']
        clf.is_trained = data['is_trained']
        clf.training_history = data.get('training_history', [])
        
        logger.info(f"Model yüklendi: {model_path} (eğitimli: {clf.is_trained})")
        return clf


# ──────────────────────────────────────────────────────────────
# BİRLİKTE ÇALIŞAN REGİM YÖNETİCİSİ
# ──────────────────────────────────────────────────────────────

class RegimeManager:
    """
    Hem ML hem heuristic sınıflandırıcıyı yönetir.
    ML varsa kullanır, yoksa heuristic'e düşer.
    """
    
    def __init__(self, use_ml: bool = True, model_path: str = "."):
        self.use_ml = use_ml and LGBM_AVAILABLE
        self.heuristic = HeuristicRegimeClassifier()
        self.ml_classifier: Optional[LightGBMRegimeClassifier] = None
        self.current_regime = MarketRegime.UNKNOWN
        self.regime_probs: Dict[str, float] = {}
        self.regime_history: deque = deque(maxlen=1000)
        self.last_update: Optional[datetime] = None
        
        if self.use_ml:
            try:
                self.ml_classifier = LightGBMRegimeClassifier.load(model_path)
                logger.info("ML Regim sınıflandırıcı yüklendi")
            except FileNotFoundError:
                self.ml_classifier = LightGBMRegimeClassifier()
                logger.info("Yeni ML Regim sınıflandırıcı oluşturuldu (eğitim gerekli)")
            except Exception as e:
                logger.warning(f"ML model yüklenemedi, heuristic kullanılacak: {e}")
                self.use_ml = False
    
    def update(self, df: pd.DataFrame) -> MarketRegime:
        """Yeni veriyle rejim güncelle"""
        if len(df) < 50:
            logger.warning("Yetersiz veri için rejim hesaplanamıyor")
            return self.current_regime
        
        # Her iki yöntemle de tahmin et
        heuristic_regime, heuristic_probs = self.heuristic.classify(
            self.heuristic.feature_engineer.compute_features(df)
        )
        
        ml_regime = None
        ml_probs = {}
        if self.use_ml and self.ml_classifier and self.ml_classifier.is_trained:
            try:
                ml_regime, ml_probs = self.ml_classifier.predict(df)
            except Exception as e:
                logger.warning(f"ML tahmini başarısız: {e}")
        
        # Birleştir: ML varsa öncelikli, yoksa heuristic
        if ml_regime and ml_probs:
            # ML güven skoru
            ml_confidence = max(ml_probs.values())
            heuristic_confidence = max(heuristic_probs.values())
            
            if ml_confidence > 0.6:
                final_regime = ml_regime
                final_probs = ml_probs
                method = "ML"
            else:
                final_regime = heuristic_regime
                final_probs = heuristic_probs
                method = "Heuristic (ML düşük güven)"
        else:
            final_regime = heuristic_regime
            final_probs = heuristic_probs
            method = "Heuristic"
        
        # Rejim değişimi logla
        if final_regime != self.current_regime and self.current_regime != MarketRegime.UNKNOWN:
            logger.info(f"🔄 REJİM DEĞİŞİMİ: {self.current_regime.value} → {final_regime.value} ({method})")
        
        self.current_regime = final_regime
        self.regime_probs = final_probs
        self.last_update = datetime.now()
        
        # Geçmişe kaydet
        self.regime_history.append({
            'timestamp': self.last_update.isoformat(),
            'regime': final_regime.value,
            'probs': final_probs,
            'method': method,
        })
        
        return final_regime
    
    def get_regime_info(self) -> Dict:
        """Mevcut rejim bilgisi"""
        info = REGIME_INFO.get(self.current_regime, {})
        return {
            'regime': self.current_regime.value,
            'description': info.get('description', 'Bilinmiyor'),
            'preferred_strategies': info.get('preferred_strategies', []),
            'avoid_strategies': info.get('avoid_strategies', []),
            'risk_multiplier': info.get('risk_multiplier', 0.5),
            'position_bias': info.get('position_bias', 'NEUTRAL'),
            'probabilities': self.regime_probs,
            'last_update': self.last_update.isoformat() if self.last_update else None,
            'confidence': max(self.regime_probs.values()) if self.regime_probs else 0,
        }
    
    def train_ml(self, df: pd.DataFrame, lookforward: int = 20) -> Dict:
        """ML modelini eğit (manuel tetikleme)"""
        if not self.use_ml or not self.ml_classifier:
            raise RuntimeError("ML sınıflandırıcı kullanılabilir değil")
        
        result = self.ml_classifier.train(df, lookforward)
        self.ml_classifier.save()
        return result
    
    def schedule_retrain(self, df: pd.DataFrame, interval_days: int = 7):
        """Periyodik yeniden eğitim (cron/job ile çağrılacak)"""
        if not self.use_ml or not self.ml_classifier:
            return
        
        last_train = None
        if self.ml_classifier.training_history:
            last_train = datetime.fromisoformat(self.ml_classifier.training_history[-1]['trained_at'])
        
        if last_train is None or (datetime.now() - last_train).days >= interval_days:
            logger.info("Periyodik yeniden eğitim başlatılıyor...")
            self.train_ml(df)


# ──────────────────────────────────────────────────────────────
# TEST / DEMO
# ──────────────────────────────────────────────────────────────

def generate_sample_data(n: int = 500) -> pd.DataFrame:
    """Test için sentetik veri üret"""
    np.random.seed(42)
    dates = pd.date_range(end=datetime.now(), periods=n, freq='4H')
    
    # Farklı rejimler simüle et
    prices = [50000]
    regime_changes = [100, 200, 300, 400]  # Rejim değişim noktaları
    
    for i in range(1, n):
        # Rejim belirle
        if i < 100:
            drift = 0.0005  # Bull
            vol = 0.015
        elif i < 200:
            drift = -0.0003  # Bear
            vol = 0.02
        elif i < 300:
            drift = 0.0001  # Sideways low vol
            vol = 0.008
        elif i < 400:
            drift = 0.0  # Sideways high vol
            vol = 0.03
        else:
            drift = 0.0008  # Recovery
            vol = 0.015
        
        ret = np.random.normal(drift, vol)
        prices.append(prices[-1] * (1 + ret))
    
    # OHLCV oluştur
    data = []
    for i, (ts, close) in enumerate(zip(dates, prices)):
        vol_pct = abs(np.random.normal(0, 0.01))
        high = close * (1 + abs(np.random.normal(0, vol_pct)))
        low = close * (1 - abs(np.random.normal(0, vol_pct)))
        open_ = prices[i-1] if i > 0 else close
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


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
    
    # Test verisi
    df = generate_sample_data(500)
    print(f"Veri şekli: {df.shape}")
    print(f"Fiyat aralığı: ${df['close'].min():.0f} - ${df['close'].max():.0f}")
    
    # Heuristic test
    print("\n=== HEURISTIC TEST ===")
    heuristic = HeuristicRegimeClassifier()
    fe = FeatureEngineer()
    features = fe.compute_features(df)
    
    for i in [99, 199, 299, 399, 499]:
        regime, probs = heuristic.classify(features.iloc[:i+1])
        print(f"Idx {i}: {regime.value} (Confidence: {max(probs.values()):.2f})")
    
    # ML Test (eğer LightGBM varsa)
    if LGBM_AVAILABLE:
        print("\n=== LIGHTGBM TEST ===")
        ml_clf = LightGBMRegimeClassifier()
        
        # Eğit
        result = ml_clf.train(df)
        print(f"Eğitim sonucu: {result}")
        
        # Tahmin
        for i in [99, 199, 299, 399, 499]:
            regime, probs = ml_clf.predict(df.iloc[:i+1])
            print(f"Idx {i}: {regime.value} (Confidence: {max(probs.values()):.2f})")
        
        # Kaydet
        ml_clf.save(".")
        print("Model kaydedildi")
    
    # RegimeManager test
    print("\n=== REGIME MANAGER TEST ===")
    rm = RegimeManager(use_ml=LGBM_AVAILABLE)
    
    for i in range(100, 501, 50):
        regime = rm.update(df.iloc[:i])
        info = rm.get_regime_info()
        print(f"Idx {i}: {regime.value} | Bias: {info['position_bias']} | Risk Mult: {info['risk_multiplier']}")
    
    print("\n✅ Regime Classifier test tamamlandı")