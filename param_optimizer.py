#!/usr/bin/env python3
"""
param_optimizer.py — Katman 5.2: AI Destekli Parametre Optimizasyonu (Optuna)
Walk-forward optimization, TPE sampler, pruning, shadow testing
"""

from __future__ import annotations
import json
import os
import logging
import pickle
import warnings
from datetime import datetime, timedelta
from dataclasses import dataclass, asdict, field
from typing import Dict, List, Optional, Tuple, Any, Callable
from enum import Enum
import numpy as np
import pandas as pd
from collections import deque

# Optuna opsiyonel
try:
    import optuna
    from optuna.samplers import TPESampler
    from optuna.pruners import MedianPruner, SuccessiveHalvingPruner
    OPTUNA_AVAILABLE = True
except ImportError:
    OPTUNA_AVAILABLE = False
    optuna = None

warnings.filterwarnings("ignore")

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────
# PARAMETRE ARALIKLARI (Search Space)
# ──────────────────────────────────────────────────────────────

PARAM_SPACES = {
    # SuperTrend parametreleri
    "supertrend": {
        "atr_period": {"type": "int", "low": 7, "high": 20, "step": 1},
        "multiplier": {"type": "float", "low": 1.5, "high": 4.5, "step": 0.1},
    },
    # Trailing stop
    "trailing": {
        "trail_pct": {"type": "float", "low": 3.0, "high": 15.0, "step": 0.5},
        "activation_pct": {"type": "float", "low": 1.0, "high": 5.0, "step": 0.5},  # Kâr başladığında aktif ol
    },
    # Hard stop
    "hard_stop": {
        "stop_pct": {"type": "float", "low": -12.0, "high": -3.0, "step": 0.5},
    },
    # DCA
    "dca": {
        "interval_days": {"type": "int", "low": 3, "high": 14, "step": 1},
        "investment_pct": {"type": "float", "low": 0.5, "high": 3.0, "step": 0.25},
        "ichimoku_filter": {"type": "categorical", "choices": [True, False]},
    },
    # Mean Reversion
    "meanrev": {
        "rsi_period": {"type": "int", "low": 10, "high": 21, "step": 1},
        "rsi_oversold": {"type": "int", "low": 20, "high": 40, "step": 1},
        "rsi_overbought": {"type": "int", "low": 60, "high": 80, "step": 1},
        "bb_period": {"type": "int", "low": 15, "high": 30, "step": 1},
        "bb_std": {"type": "float", "low": 1.5, "high": 2.5, "step": 0.1},
        "volume_surge_ratio": {"type": "float", "low": 1.5, "high": 4.0, "step": 0.25},
    },
    # Breakout
    "breakout": {
        "donchian_period": {"type": "int", "low": 10, "high": 30, "step": 1},
        "volume_mult": {"type": "float", "low": 1.5, "high": 3.0, "step": 0.25},
        "retest_wait": {"type": "categorical", "choices": [True, False]},
    },
    # Risk/Portfolio
    "risk": {
        "max_single_trade_pct": {"type": "float", "low": 0.5, "high": 3.0, "step": 0.25},
        "max_open_positions": {"type": "int", "low": 3, "high": 8, "step": 1},
        "kelly_fraction": {"type": "float", "low": 0.1, "high": 0.5, "step": 0.05},
        "regime_bull_mult": {"type": "float", "low": 0.8, "high": 1.5, "step": 0.1},
        "regime_bear_mult": {"type": "float", "low": 0.1, "high": 0.5, "step": 0.05},
        "regime_sideways_mult": {"type": "float", "low": 0.3, "high": 0.8, "step": 0.05},
        "regime_highvol_mult": {"type": "float", "low": 0.2, "high": 0.6, "step": 0.05},
    },
    # Opportunistic Buy
    "opportunistic": {
        "enabled": {"type": "categorical", "choices": [True, False]},
        "max_single_buy_pct": {"type": "float", "low": 0.5, "high": 2.0, "step": 0.25},
        "cooldown_hours": {"type": "int", "low": 12, "high": 72, "step": 6},
        "signal_type": {"type": "categorical", "choices": ["supertrend", "rsi_volume"]},
    },
}

# ──────────────────────────────────────────────────────────────
# OPTUNA HEDEF FONKSİYONU (Objective)
# ──────────────────────────────────────────────────────────────

class OptimizationObjective:
    """
    Optuna için hedef fonksiyon.
    Backtest sonucundan metrik hesaplar.
    """
    
    def __init__(self, backtest_func: Callable, config_template: Dict):
        """
        Args:
            backtest_func: config_dict -> metrics_dict fonksiyonu
            config_template: temel config şablonu
        """
        self.backtest_func = backtest_func
        self.config_template = config_template
        self.trial_count = 0
    
    def __call__(self, trial: 'optuna.Trial') -> float:
        self.trial_count += 1
        
        # Parametreleri öner
        params = self._suggest_params(trial)
        
        # Config oluştur
        config = self._build_config(params)
        
        try:
            # Backtest çalıştır
            metrics = self.backtest_func(config)
            
            # Hedef metrik hesapla (composite score)
            score = self._compute_score(metrics)
            
            # Metrikleri trial'a kaydet (dashboard için)
            for k, v in metrics.items():
                trial.set_user_attr(k, v)
            
            logger.debug(f"Trial {self.trial_count}: Score={score:.4f}, Metrics={metrics}")
            return score
            
        except Exception as e:
            logger.warning(f"Trial {self.trial_count} başarısız: {e}")
            # Kötü skor döndür (pruning tetikler)
            return -1000.0
    
    def _suggest_params(self, trial: 'optuna.Trial') -> Dict:
        """Tüm parametre alanları için değer öner"""
        params = {}
        
        for category, space in PARAM_SPACES.items():
            for param_name, param_config in space.items():
                full_name = f"{category}.{param_name}"
                ptype = param_config["type"]
                
                if ptype == "int":
                    params[full_name] = trial.suggest_int(
                        full_name, param_config["low"], param_config["high"], 
                        step=param_config.get("step", 1)
                    )
                elif ptype == "float":
                    params[full_name] = trial.suggest_float(
                        full_name, param_config["low"], param_config["high"], 
                        step=param_config.get("step", 0.1)
                    )
                elif ptype == "categorical":
                    params[full_name] = trial.suggest_categorical(
                        full_name, param_config["choices"]
                    )
        
        return params
    
    def _build_config(self, params: Dict) -> Dict:
        """Flat param dict'ini nested config'e dönüştür"""
        config = json.loads(json.dumps(self.config_template))  # Deep copy
        
        for full_name, value in params.items():
            category, param = full_name.split(".", 1)
            
            if category == "supertrend":
                config.setdefault("supertrend_params", {})[param] = value
            elif category == "trailing":
                config.setdefault("trading_risk", {})[f"trailing_{param}"] = value
            elif category == "hard_stop":
                config.setdefault("trading_risk", {})[f"hard_{param}"] = value
            elif category == "dca":
                if param == "ichimoku_filter":
                    config["dca_ichimoku_filter"] = value
                else:
                    # DCA coins için default değer - gerçek implementasyonda coin bazlı
                    pass
            elif category == "meanrev":
                config.setdefault("opportunistic_buy", {})[param] = value
            elif category == "breakout":
                config.setdefault("breakout_params", {})[param] = value
            elif category == "risk":
                config.setdefault("trading_risk", {})[param] = value
            elif category == "opportunistic":
                config.setdefault("opportunistic_buy", {})[param] = value
        
        return config
    
    def _compute_score(self, metrics: Dict) -> float:
        """
        Composite skor hesapla.
        Hedef: Sharpe > 1.5, MaxDD < 15%, Calmar > 1.0, WinRate > 55%, PF > 1.8
        """
        # Metrikler
        sharpe = metrics.get("sharpe_ratio", 0)
        max_dd = abs(metrics.get("max_drawdown_pct", 100))
        calmar = metrics.get("calmar_ratio", 0)
        win_rate = metrics.get("win_rate", 0) / 100 if metrics.get("win_rate", 0) > 1 else metrics.get("win_rate", 0)
        profit_factor = metrics.get("profit_factor", 0)
        total_trades = metrics.get("total_trades", 0)
        avg_hold_days = metrics.get("avg_hold_days", 0)
        
        # Ceza puanları
        penalties = 0
        
        # Minimum trade sayısı
        if total_trades < 10:
            penalties += (10 - total_trades) * 10
        
        # Max Drawdown cezası
        if max_dd > 15:
            penalties += (max_dd - 15) * 5
        if max_dd > 25:
            penalties += (max_dd - 25) * 20
        
        # Sharpe hedefi
        sharpe_score = min(sharpe / 2.0, 1.0) * 100  # Max 100 puan
        
        # Calmar hedefi
        calmar_score = min(calmar / 2.0, 1.0) * 50  # Max 50 puan
        
        # Win rate hedefi
        wr_score = max(0, (win_rate - 0.5) * 200)  # 55% = 10 puan, 60% = 20 puan
        
        # Profit factor hedefi
        pf_score = max(0, (profit_factor - 1.5) * 50)  # 1.8 = 15 puan
        
        # Hold time dengesi (çok kısa = noise, çok uzun = capital lock)
        hold_score = 0
        if 3 <= avg_hold_days <= 20:
            hold_score = 10
        elif avg_hold_days > 30:
            hold_score = -10
        
        total_score = sharpe_score + calmar_score + wr_score + pf_score + hold_score - penalties
        
        return total_score


# ──────────────────────────────────────────────────────────────
# WALK-FORWARD OPTIMIZER
# ──────────────────────────────────────────────────────────────

@dataclass
class WalkForwardResult:
    """Walk-forward pencere sonucu"""
    window_start: str
    window_end: str
    train_start: str
    train_end: str
    test_start: str
    test_end: str
    best_params: Dict
    train_metrics: Dict
    test_metrics: Dict
    score: float


class WalkForwardOptimizer:
    """
    Walk-Forward Optimization:
    - Eğitim penceresinde optimize et
    - Test penceresinde doğrula
    - Pencereleri kaydırarak tekrarla
    - Out-of-sample performans ölç
    """
    
    def __init__(
        self,
        backtest_func: Callable,
        config_template: Dict,
        train_window_days: int = 90,
        test_window_days: int = 30,
        step_days: int = 30,
        n_trials_per_window: int = 50,
        study_name: str = "wf_optimization",
        storage: Optional[str] = None,  # SQLite URL: "sqlite:///optuna.db"
    ):
        if not OPTUNA_AVAILABLE:
            raise RuntimeError("Optuna yüklü değil: pip install optuna")
        
        self.backtest_func = backtest_func
        self.config_template = config_template
        self.train_window_days = train_window_days
        self.test_window_days = test_window_days
        self.step_days = step_days
        self.n_trials = n_trials_per_window
        self.study_name = study_name
        self.storage = storage
        
        self.objective = OptimizationObjective(backtest_func, config_template)
        self.results: List[WalkForwardResult] = []
        self.best_overall_params: Optional[Dict] = None
    
    def run(self, data_start: str, data_end: str) -> List[WalkForwardResult]:
        """
        Walk-forward optimizasyonu çalıştır.
        Args:
            data_start: "YYYY-MM-DD" formatında veri başlangıcı
            data_end: "YYYY-MM-DD" formatında veri bitişi
        """
        start_date = pd.Timestamp(data_start)
        end_date = pd.Timestamp(data_end)
        
        current_train_start = start_date
        window_num = 0
        
        while True:
            # Pencere hesapla
            train_end = current_train_start + timedelta(days=self.train_window_days)
            test_start = train_end
            test_end = test_start + timedelta(days=self.test_window_days)
            
            if test_end > end_date:
                break
            
            window_num += 1
            logger.info(f"=== Walk-Forward Window {window_num} ===")
            logger.info(f"  Train: {current_train_start.date()} - {train_end.date()}")
            logger.info(f"  Test:  {test_start.date()} - {test_end.date()}")
            
            # Config'e tarih aralıklarını ekle
            train_config = self._add_date_range(self.config_template, current_train_start, train_end)
            test_config = self._add_date_range(self.config_template, test_start, test_end)
            
            # Eğitim için yeni objective
            train_objective = OptimizationObjective(
                lambda cfg: self.backtest_func({**cfg, **train_config}),
                self.config_template
            )
            
            # Optuna study
            study = optuna.create_study(
                study_name=f"{self.study_name}_w{window_num}",
                storage=self.storage,
                direction="maximize",
                sampler=TPESampler(seed=42, n_startup_trials=10),
                pruner=MedianPruner(n_startup_trials=10, n_warmup_steps=5),
                load_if_exists=True,
            )
            
            # Optimize
            study.optimize(train_objective, n_trials=self.n_trials, timeout=1800, show_progress_bar=True)
            
            # En iyi parametreler
            best_params = study.best_params
            train_metrics = study.best_trial.user_attrs
            
            # Test penceresinde değerlendir
            test_objective = OptimizationObjective(
                lambda cfg: self.backtest_func({**cfg, **test_config}),
                self.config_template
            )
            
            # Test için config oluştur
            test_config_full = self.objective._build_config(best_params)
            test_config_full.update(test_config)
            test_metrics = self.backtest_func(test_config_full)
            test_score = test_objective._compute_score(test_metrics)
            
            # Sonuç kaydet
            result = WalkForwardResult(
                window_start=current_train_start.isoformat(),
                window_end=test_end.isoformat(),
                train_start=current_train_start.isoformat(),
                train_end=train_end.isoformat(),
                test_start=test_start.isoformat(),
                test_end=test_end.isoformat(),
                best_params=best_params,
                train_metrics=train_metrics,
                test_metrics=test_metrics,
                score=test_score,
            )
            
            self.results.append(result)
            
            logger.info(f"  Train Score: {study.best_value:.2f}")
            logger.info(f"  Test Score:  {test_score:.2f}")
            logger.info(f"  Test Metrics: Sharpe={test_metrics.get('sharpe_ratio',0):.2f}, "
                       f"MaxDD={test_metrics.get('max_drawdown_pct',0):.1f}%, "
                       f"WR={test_metrics.get('win_rate',0):.1f}%")
            
            # Sonraki pencere
            current_train_start += timedelta(days=self.step_days)
        
        # Genel en iyi parametreleri belirle (test skorlarına göre)
        self._select_best_overall()
        
        return self.results
    
    def _add_date_range(self, config: Dict, start: pd.Timestamp, end: pd.Timestamp) -> Dict:
        """Config'e backtest tarih aralığı ekle"""
        return {
            **config,
            "backtest_start": start.isoformat(),
            "backtest_end": end.isoformat(),
        }
    
    def _select_best_overall(self):
        """Tüm pencerelerden en iyi parametre setini seç"""
        if not self.results:
            return
        
        # Test skorlarına göre ağırlıklı ortalama
        param_scores = {}
        
        for r in self.results:
            for k, v in r.best_params.items():
                if k not in param_scores:
                    param_scores[k] = {"values": [], "weights": []}
                param_scores[k]["values"].append(v)
                param_scores[k]["weights"].append(max(r.score, 0))
        
        # Ağırlıklı mod/ortalama
        best = {}
        for k, data in param_scores.items():
            values = data["values"]
            weights = data["weights"]
            
            if all(isinstance(v, (int, float)) for v in values):
                # Sayısal: ağırlıklı ortalama
                best[k] = np.average(values, weights=weights)
                if isinstance(values[0], int):
                    best[k] = int(round(best[k]))
            else:
                # Kategorik: en yüksek ağırlıklı olan
                weight_map = {}
                for v, w in zip(values, weights):
                    weight_map[v] = weight_map.get(v, 0) + w
                best[k] = max(weight_map, key=weight_map.get)
        
        self.best_overall_params = best
        logger.info(f"Genel en iyi parametreler: {best}")
    
    def get_summary(self) -> Dict:
        """Özet rapor"""
        if not self.results:
            return {}
        
        test_scores = [r.score for r in self.results]
        test_sharpes = [r.test_metrics.get("sharpe_ratio", 0) for r in self.results]
        test_dds = [r.test_metrics.get("max_drawdown_pct", 0) for r in self.results]
        test_wrs = [r.test_metrics.get("win_rate", 0) for r in self.results]
        
        return {
            "n_windows": len(self.results),
            "avg_test_score": np.mean(test_scores),
            "std_test_score": np.std(test_scores),
            "avg_test_sharpe": np.mean(test_sharpes),
            "avg_test_maxdd": np.mean(test_dds),
            "avg_test_winrate": np.mean(test_wrs),
            "best_overall_params": self.best_overall_params,
            "windows": [
                {
                    "train": f"{r.train_start[:10]} - {r.train_end[:10]}",
                    "test": f"{r.test_start[:10]} - {r.test_end[:10]}",
                    "test_score": r.score,
                    "test_sharpe": r.test_metrics.get("sharpe_ratio", 0),
                    "test_maxdd": r.test_metrics.get("max_drawdown_pct", 0),
                    "test_winrate": r.test_metrics.get("win_rate", 0),
                }
                for r in self.results
            ],
        }
    
    def save_results(self, path: str = "wf_results.json"):
        """Sonuçları kaydet"""
        data = {
            "timestamp": datetime.now().isoformat(),
            "config": {
                "train_window_days": self.train_window_days,
                "test_window_days": self.test_window_days,
                "step_days": self.step_days,
                "n_trials_per_window": self.n_trials,
            },
            "summary": self.get_summary(),
            "results": [
                {
                    "window_start": r.window_start,
                    "window_end": r.window_end,
                    "train_start": r.train_start,
                    "train_end": r.train_end,
                    "test_start": r.test_start,
                    "test_end": r.test_end,
                    "best_params": r.best_params,
                    "train_metrics": r.train_metrics,
                    "test_metrics": r.test_metrics,
                    "score": r.score,
                }
                for r in self.results
            ],
        }
        
        with open(path, 'w') as f:
            json.dump(data, f, indent=2, default=str)
        
        logger.info(f"Walk-forward sonuçları kaydedildi: {path}")


# ──────────────────────────────────────────────────────────────
# SHADOW TESTING (Canlı öncesi test)
# ──────────────────────────────────────────────────────────────

@dataclass
class ShadowTestResult:
    """Shadow test sonucu"""
    config_name: str
    params: Dict
    start_date: str
    end_date: str
    virtual_trades: List[Dict]
    metrics: Dict
    approved: bool
    approval_reason: str


class ShadowTester:
    """
    Shadow Testing: Yeni parametreleri canlı para riski olmadan test et.
    Bot çalışırken arka planda "sanal" trade'ler yapar, gerçek performansla karşılaştırır.
    """
    
    def __init__(self, risk_engine, regime_manager, binance_connector):
        self.risk = risk_engine
        self.regime = regime_manager
        self.connector = binance_connector
        self.shadow_configs: Dict[str, Dict] = {}  # name -> config
        self.shadow_positions: Dict[str, Dict] = {}  # config_name -> positions
        self.shadow_history: List[ShadowTestResult] = []
        self.max_shadow_configs = 5
    
    def add_shadow_config(self, name: str, params: Dict):
        """Yeni shadow config ekle"""
        if len(self.shadow_configs) >= self.max_shadow_configs:
            logger.warning(f"Max shadow config sayısına ulaşıldı ({self.max_shadow_configs})")
            return False
        
        self.shadow_configs[name] = {
            "params": params,
            "created_at": datetime.now().isoformat(),
            "virtual_equity": 10000,  # Sanal başlangıç sermayesi
            "positions": {},
            "trades": [],
        }
        self.shadow_positions[name] = {}
        logger.info(f"Shadow config eklendi: {name}")
        return True
    
    def remove_shadow_config(self, name: str) -> Optional[ShadowTestResult]:
        """Shadow config'i kaldır ve sonuç raporla"""
        if name not in self.shadow_configs:
            return None
        
        config_data = self.shadow_configs.pop(name)
        self.shadow_positions.pop(name, None)
        
        # Metrikleri hesapla
        metrics = self._calculate_shadow_metrics(config_data)
        
        # Onay kararı
        approved, reason = self._evaluate_approval(metrics)
        
        result = ShadowTestResult(
            config_name=name,
            params=config_data["params"],
            start_date=config_data["created_at"][:10],
            end_date=datetime.now().isoformat()[:10],
            virtual_trades=config_data["trades"][-100:],  # Son 100
            metrics=metrics,
            approved=approved,
            approval_reason=reason,
        )
        
        self.shadow_history.append(result)
        logger.info(f"Shadow test tamamlandı: {name} | Onay: {approved} | {reason}")
        
        return result
    
    def on_market_update(self, symbol: str, price: float, df: pd.DataFrame):
        """Her piyasa güncellemesinde shadow config'leri güncelle"""
        for name, config_data in self.shadow_configs.items():
            self._update_shadow_config(name, config_data, symbol, price, df)
    
    def _update_shadow_config(self, name: str, config_data: Dict, symbol: str, 
                              price: float, df: pd.DataFrame):
        """Tek bir shadow config'i güncelle"""
        params = config_data["params"]
        positions = config_data["positions"]
        equity = config_data["virtual_equity"]
        
        # Rejim al
        regime_info = self.regime.get_regime_info()
        regime = regime_info["regime"]
        risk_mult = regime_info["risk_multiplier"]
        
        # Mevcut pozisyonları kontrol et
        for sym, pos in list(positions.items()):
            pos["current_price"] = price if sym == symbol else pos["current_price"]
            
            # Stop kontrolü
            if price <= pos["hard_stop"]:
                self._close_shadow_position(config_data, sym, pos["hard_stop"], "hard_stop")
            elif price <= pos["trailing_stop"] and price > pos["entry_price"]:
                self._close_shadow_position(config_data, sym, pos["trailing_stop"], "trailing_stop")
            elif (datetime.now() - pos["entry_time"]).days > pos["time_stop_days"]:
                self._close_shadow_position(config_data, sym, price, "time_stop")
        
        # Yeni sinyal ara (basitleştirilmiş)
        # Gerçek implementasyonda strateji modülleri çağrılır
        if symbol not in positions and len(positions) < params.get("max_open_positions", 3):
            signal = self._check_shadow_signal(symbol, df, params, regime)
            if signal == "buy":
                self._open_shadow_position(config_data, symbol, price, params, regime, risk_mult)
    
    def _check_shadow_signal(self, symbol: str, df: pd.DataFrame, 
                             params: Dict, regime: str) -> str:
        """Shadow için basit sinyal kontrolü"""
        # Basit SuperTrend kontrolü
        if len(df) < 50:
            return "hold"
        
        close = df['close'].astype(float)
        high = df['high'].astype(float)
        low = df['low'].astype(float)
        
        atr_period = params.get("supertrend.atr_period", 10)
        mult = params.get("supertrend.multiplier", 3.0)
        
        # SuperTrend hesapla
        tr1 = high - low
        tr2 = (high - close.shift()).abs()
        tr3 = (low - close.shift()).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.ewm(alpha=1/atr_period, adjust=False).mean()
        hl_avg = (high + low) / 2
        upper = hl_avg + mult * atr
        lower = hl_avg - mult * atr
        
        trend = 1
        for i in range(1, len(close)):
            if close.iloc[i] > upper.iloc[i-1]:
                trend = 1
            elif close.iloc[i] < lower.iloc[i-1]:
                trend = -1
        
        if trend == 1 and regime in ["BULL_TREND", "WEAK_TREND", "CRASH_RECOVERY"]:
            return "buy"
        
        return "hold"
    
    def _open_shadow_position(self, config_data: Dict, symbol: str, price: float,
                              params: Dict, regime: str, risk_mult: float):
        """Shadow pozisyon aç"""
        equity = config_data["virtual_equity"]
        
        # Pozisyon büyüklüğü (basitleştirilmiş Kelly)
        kelly_frac = params.get("risk.kelly_fraction", 0.25)
        max_trade_pct = params.get("risk.max_single_trade_pct", 0.02)
        position_pct = min(kelly_frac * risk_mult, max_trade_pct)
        position_usdt = equity * position_pct
        
        # Stop hesapla
        atr_pct = 0.02  # placeholder
        hard_mult = 2.5 * (1.5 if regime == "HIGH_VOL" else 1.0)
        trail_mult = 3.0 * (1.5 if regime == "HIGH_VOL" else 1.0)
        
        hard_stop = price * (1 - hard_mult * atr_pct)
        trailing_stop = price * (1 - trail_mult * atr_pct)
        
        qty = position_usdt / price
        
        config_data["positions"][symbol] = {
            "symbol": symbol,
            "qty": qty,
            "entry_price": price,
            "entry_time": datetime.now(),
            "hard_stop": hard_stop,
            "trailing_stop": trailing_stop,
            "time_stop_days": 30,
            "peak_price": price,
        }
        
        config_data["virtual_equity"] -= position_usdt
        
        logger.debug(f"Shadow [{name}] OPEN {symbol} @ ${price:.2f} | Qty: {qty:.6f}")
    
    def _close_shadow_position(self, config_data: Dict, symbol: str, 
                               exit_price: float, reason: str):
        """Shadow pozisyon kapat"""
        if symbol not in config_data["positions"]:
            return
        
        pos = config_data["positions"].pop(symbol)
        pnl_pct = (exit_price - pos["entry_price"]) / pos["entry_price"] * 100
        pnl_usdt = pos["qty"] * (exit_price - pos["entry_price"])
        
        config_data["virtual_equity"] += pos["qty"] * exit_price
        
        trade = {
            "symbol": symbol,
            "entry_price": pos["entry_price"],
            "exit_price": exit_price,
            "qty": pos["qty"],
            "pnl_pct": pnl_pct,
            "pnl_usdt": pnl_usdt,
            "reason": reason,
            "entry_time": pos["entry_time"].isoformat(),
            "exit_time": datetime.now().isoformat(),
            "hold_days": (datetime.now() - pos["entry_time"]).days,
        }
        
        config_data["trades"].append(trade)
        
        logger.debug(f"Shadow CLOSE {symbol} @ ${exit_price:.2f} | PnL: {pnl_pct:.2f}% ({reason})")
    
    def _calculate_shadow_metrics(self, config_data: Dict) -> Dict:
        """Shadow metrikleri hesapla"""
        trades = config_data["trades"]
        
        if not trades:
            return {"total_trades": 0}
        
        wins = [t for t in trades if t["pnl_pct"] > 0]
        losses = [t for t in trades if t["pnl_pct"] <= 0]
        
        total_pnl = sum(t["pnl_usdt"] for t in trades)
        win_rate = len(wins) / len(trades) * 100
        avg_win = np.mean([t["pnl_pct"] for t in wins]) if wins else 0
        avg_loss = np.mean([t["pnl_pct"] for t in losses]) if losses else 0
        profit_factor = abs(sum(t["pnl_usdt"] for t in wins) / sum(t["pnl_usdt"] for t in losses)) if losses else 999
        
        # Equity curve
        equity = 10000
        equity_curve = [equity]
        for t in trades:
            equity += t["pnl_usdt"]
            equity_curve.append(equity)
        
        # Drawdown
        peak = equity_curve[0]
        max_dd = 0
        for eq in equity_curve:
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak * 100
            max_dd = max(max_dd, dd)
        
        # Sharpe (günlük getirilerden)
        daily_returns = []
        for i in range(1, len(equity_curve)):
            daily_returns.append((equity_curve[i] - equity_curve[i-1]) / equity_curve[i-1])
        
        sharpe = 0
        if len(daily_returns) > 1 and np.std(daily_returns) > 0:
            sharpe = np.mean(daily_returns) / np.std(daily_returns) * np.sqrt(365)
        
        return {
            "total_trades": len(trades),
            "win_rate": win_rate,
            "avg_win_pct": avg_win,
            "avg_loss_pct": avg_loss,
            "profit_factor": profit_factor,
            "total_pnl_usdt": total_pnl,
            "total_pnl_pct": total_pnl / 10000 * 100,
            "max_drawdown_pct": max_dd,
            "sharpe_ratio": sharpe,
            "calmar_ratio": (total_pnl / 10000 * 100) / max_dd if max_dd > 0 else 0,
            "avg_hold_days": np.mean([t["hold_days"] for t in trades]),
        }
    
    def _evaluate_approval(self, metrics: Dict) -> Tuple[bool, str]:
        """Shadow test onay kriterleri"""
        if metrics.get("total_trades", 0) < 10:
            return False, "Yetersiz trade sayısı (< 10)"
        
        if metrics.get("max_drawdown_pct", 100) > 15:
            return False, f"Max drawdown çok yüksek: {metrics['max_drawdown_pct']:.1f}%"
        
        if metrics.get("sharpe_ratio", 0) < 1.0:
            return False, f"Sharpe yetersiz: {metrics['sharpe_ratio']:.2f}"
        
        if metrics.get("win_rate", 0) < 50:
            return False, f"Win rate düşük: {metrics['win_rate']:.1f}%"
        
        if metrics.get("profit_factor", 0) < 1.5:
            return False, f"Profit factor düşük: {metrics['profit_factor']:.2f}"
        
        if metrics.get("total_pnl_pct", 0) < 0:
            return False, "Toplam zarar"
        
        return True, "Tüm kriterler sağlandı"


# ──────────────────────────────────────────────────────────────
# PARAM OPTIMIZER FAÇAD (Kolay kullanım)
# ──────────────────────────────────────────────────────────────

class ParamOptimizer:
    """
    Ana arayüz: Walk-forward + Shadow testing + Canlı parametre güncelleme
    """
    
    def __init__(self, backtest_func: Callable, config_template: Dict,
                 risk_engine, regime_manager, binance_connector):
        self.backtest_func = backtest_func
        self.config_template = config_template
        self.risk = risk_engine
        self.regime = regime_manager
        self.connector = binance_connector
        
        self.wf_optimizer: Optional[WalkForwardOptimizer] = None
        self.shadow_tester = ShadowTester(risk_engine, regime_manager, binance_connector)
        self.current_live_params: Dict = {}
        self.optimization_history: List[Dict] = []
    
    def run_walkforward(self, data_start: str, data_end: str,
                        train_days: int = 90, test_days: int = 30, step_days: int = 30,
                        n_trials: int = 50) -> Dict:
        """Walk-forward optimizasyonu başlat"""
        self.wf_optimizer = WalkForwardOptimizer(
            backtest_func=self.backtest_func,
            config_template=self.config_template,
            train_window_days=train_days,
            test_window_days=test_days,
            step_days=step_days,
            n_trials_per_window=n_trials,
        )
        
        results = self.wf_optimizer.run(data_start, data_end)
        summary = self.wf_optimizer.get_summary()
        
        # En iyi parametreleri shadow test'e gönder
        if self.wf_optimizer.best_overall_params:
            self.shadow_tester.add_shadow_config(
                "wf_best", 
                self.wf_optimizer.best_overall_params
            )
        
        self.optimization_history.append({
            "type": "walkforward",
            "timestamp": datetime.now().isoformat(),
            "summary": summary,
        })
        
        return summary
    
    def run_single_optimization(self, n_trials: int = 100, 
                                study_name: str = "single_opt") -> Dict:
        """Tek seferlik optimizasyon (Optuna study)"""
        if not OPTUNA_AVAILABLE:
            raise RuntimeError("Optuna yüklü değil")
        
        objective = OptimizationObjective(self.backtest_func, self.config_template)
        
        study = optuna.create_study(
            study_name=study_name,
            direction="maximize",
            sampler=TPESampler(seed=42),
            pruner=MedianPruner(n_startup_trials=10),
        )
        
        study.optimize(objective, n_trials=n_trials, timeout=3600)
        
        best_params = study.best_params
        best_value = study.best_value
        
        # Shadow test'e ekle
        self.shadow_tester.add_shadow_config(f"opt_{study_name}", best_params)
        
        self.optimization_history.append({
            "type": "single",
            "timestamp": datetime.now().isoformat(),
            "best_params": best_params,
            "best_value": best_value,
            "n_trials": n_trials,
        })
        
        return {
            "best_params": best_params,
            "best_value": best_value,
            "n_trials": len(study.trials),
        }
    
    def promote_shadow_to_live(self, shadow_name: str) -> bool:
        """Shadow config'i canlıya al"""
        # Shadow testi bitir
        result = self.shadow_tester.remove_shadow_config(shadow_name)
        
        if result and result.approved:
            self.current_live_params = result.params
            logger.info(f"✅ Shadow config canlıya alındı: {shadow_name}")
            return True
        else:
            logger.warning(f"❌ Shadow config reddedildi: {shadow_name} - {result.approval_reason if result else 'Bulunamadı'}")
            return False
    
    def get_live_config(self) -> Dict:
        """Canlı config'i döndür (base + optimized params)"""
        config = json.loads(json.dumps(self.config_template))
        
        if self.current_live_params:
            # Flat params'i nested config'e merge et
            for full_name, value in self.current_live_params.items():
                category, param = full_name.split(".", 1)
                
                if category == "supertrend":
                    config.setdefault("supertrend_params", {})[param] = value
                elif category == "trailing":
                    config.setdefault("trading_risk", {})[f"trailing_{param}"] = value
                elif category == "hard_stop":
                    config.setdefault("trading_risk", {})[f"hard_{param}"] = value
                elif category == "risk":
                    config.setdefault("trading_risk", {})[param] = value
                elif category == "opportunistic":
                    config.setdefault("opportunistic_buy", {})[param] = value
                elif category == "meanrev":
                    config.setdefault("opportunistic_buy", {})[param] = value
                elif category == "breakout":
                    config.setdefault("breakout_params", {})[param] = value
        
        return config
    
    def schedule_daily_optimization(self):
        """Günlük optimizasyon (cron ile çağrılacak)"""
        logger.info("Günlük optimizasyon başlatılıyor...")
        
        # Son 90 günlük veri ile tek optimizasyon
        end_date = datetime.now().strftime("%Y-%m-%d")
        start_date = (datetime.now() - timedelta(days=120)).strftime("%Y-%m-%d")
        
        # Hızlı optimizasyon (az trial)
        result = self.run_single_optimization(n_trials=30, study_name=f"daily_{end_date}")
        
        # Sonuçları logla
        logger.info(f"Günlük optimizasyon tamamlandı: {result}")
        
        return result
    
    def get_status(self) -> Dict:
        """Optimizasyon durumu"""
        return {
            "live_params": self.current_live_params,
            "shadow_configs": list(self.shadow_tester.shadow_configs.keys()),
            "shadow_history_count": len(self.shadow_tester.shadow_history),
            "optimization_history": self.optimization_history[-10:],
            "wf_results": self.wf_optimizer.get_summary() if self.wf_optimizer else None,
        }


# ──────────────────────────────────────────────────────────────
# TEST / DEMO
# ──────────────────────────────────────────────────────────────

def dummy_backtest(config: Dict) -> Dict:
    """Test için sahte backtest fonksiyonu"""
    # Parametrelerden belirli bir skor üret
    np.random.seed(hash(str(sorted(config.items()))) % 2**32)
    
    # Baz skor
    base_sharpe = 1.2
    base_dd = 12
    base_wr = 55
    base_pf = 1.6
    
    # Parametre etkileri (basit simülasyon)
    st_mult = config.get("supertrend_params", {}).get("multiplier", 3.0)
    trail_pct = config.get("trading_risk", {}).get("trailing_stop_pct", 8.0)
    kelly = config.get("trading_risk", {}).get("kelly_fraction", 0.25)
    
    # Multiplier etkisi
    if 2.5 <= st_mult <= 3.5:
        base_sharpe += 0.2
    else:
        base_sharpe -= 0.1
    
    # Trailing etkisi
    if 6 <= trail_pct <= 10:
        base_sharpe += 0.15
        base_dd -= 1
    else:
        base_sharpe -= 0.1
    
    # Kelly etkisi
    if 0.2 <= kelly <= 0.3:
        base_sharpe += 0.1
    
    # Rastgele varyasyon
    sharpe = base_sharpe + np.random.normal(0, 0.15)
    max_dd = base_dd + np.random.normal(0, 2)
    win_rate = base_wr + np.random.normal(0, 3)
    profit_factor = base_pf + np.random.normal(0, 0.15)
    
    return {
        "sharpe_ratio": max(0, sharpe),
        "max_drawdown_pct": max(5, max_dd),
        "win_rate": max(30, min(80, win_rate)),
        "profit_factor": max(1.0, profit_factor),
        "total_trades": int(np.random.normal(50, 10)),
        "avg_hold_days": np.random.normal(10, 3),
        "calmar_ratio": max(0, sharpe * 100 / max(5, max_dd)),
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
    
    if not OPTUNA_AVAILABLE:
        print("Optuna yüklü değil, test atlanıyor. pip install optuna")
        exit(0)
    
    # Config template
    config_template = {
        "supertrend_params": {"atr_period": 10, "multiplier": 3.0},
        "trading_risk": {
            "max_single_trade_pct": 0.02,
            "max_open_positions": 3,
            "trailing_stop_pct": 8.0,
            "hard_stop_pct": -8.0,
            "kelly_fraction": 0.25,
        },
        "opportunistic_buy": {
            "enabled": False,
            "max_single_buy_pct": 1.0,
            "cooldown_hours": 24,
        },
    }
    
    # Tek optimizasyon test
    print("=== TEK OPTİMİZASYON TEST ===")
    objective = OptimizationObjective(dummy_backtest, config_template)
    
    study = optuna.create_study(direction="maximize", sampler=TPESampler(seed=42))
    study.optimize(objective, n_trials=30, timeout=60)
    
    print(f"En iyi değer: {study.best_value:.2f}")
    print(f"En iyi parametreler: {study.best_params}")
    
    # Walk-forward test (küçük)
    print("\n=== WALK-FORWARD TEST (Mini) ===")
    wf = WalkForwardOptimizer(
        backtest_func=dummy_backtest,
        config_template=config_template,
        train_window_days=60,
        test_window_days=20,
        step_days=20,
        n_trials_per_window=10,
    )
    
    results = wf.run("2024-01-01", "2024-06-01")
    print(f"Pencere sayısı: {len(results)}")
    print(f"Özet: {wf.get_summary()}")
    
    print("\n✅ Param Optimizer test tamamlandı")