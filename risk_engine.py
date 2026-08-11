#!/usr/bin/env python3
"""
risk_engine.py — Katman 1-3: Güvenlik Devreleri + Risk Mühendisliği + Portföy Yönetimi
Bu modül botun "kalkanı"dır. AI'dan, stratejiden, kullanıcıdan BAĞIMSIZ çalışır.
"""

from __future__ import annotations
import json
import time
import logging
from datetime import datetime, timedelta
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Tuple
from enum import Enum
import numpy as np
import pandas as pd
from collections import deque
import portalocker
import os

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────
# SABİTLER (Hard-coded, aşılmaz)
# ──────────────────────────────────────────────────────────────

class CircuitBreaker(Enum):
    DAILY_LOSS = "daily_loss_limit"
    WEEKLY_LOSS = "weekly_loss_limit"
    MONTHLY_LOSS = "monthly_loss_limit"
    MAX_DRAWDOWN = "max_drawdown"
    CORRELATION_SHOCK = "correlation_shock"
    VOLATILITY_SPIKE = "volatility_spike"
    BLACK_SWAN = "black_swan"
    API_FAILURE = "api_failure"

# ZORUNLU LIMITLER (Değiştirilemez - güvenlik için)
HARD_LIMITS = {
    "daily_loss_pct": -2.0,       # Günlük max kayıp %2
    "weekly_loss_pct": -5.0,      # Haftalık max kayıp %5
    "monthly_loss_pct": -10.0,    # Aylık max kayıp %10
    "max_drawdown_pct": -15.0,    # Peak'ten max çekilme %15
    "max_portfolio_heat": 0.60,   # Portföy ısısı max %60
    "critical_portfolio_heat": 0.80,  # Kritik ısı %80
    "max_correlation": 0.80,      # Açık pozisyonlar arası max korelasyon
    "volatility_spike_mult": 3.0, # ATR 3x ortalaması
    "black_swan_drop": -8.0,      # Tek mumda %8+ düşüş
    "max_consecutive_api_errors": 3,
    "min_cash_reserve_pct": 0.15, # Minimum nakit rezerv %15
    "kelly_fraction": 0.25,       # 1/4 Kelly (güvenli)
    "max_single_trade_pct": 0.02, # Tek trade max %2 sermaye
    "max_open_positions": 5,      # Max açık pozisyon
}

# ──────────────────────────────────────────────────────────────
# VERİ YAPILARI
# ──────────────────────────────────────────────────────────────

@dataclass
class Position:
    symbol: str
    qty: float
    entry_price: float
    entry_time: datetime
    current_price: float = 0.0
    peak_price: float = 0.0
    stop_price: float = 0.0
    trailing_stop: float = 0.0
    strategy: str = "unknown"  # dca, trend, meanrev, breakout
    unrealized_pnl_pct: float = 0.0
    atr_pct: float = 0.0
    
    def update_price(self, price: float):
        self.current_price = price
        if price > self.peak_price:
            self.peak_price = price
        self.unrealized_pnl_pct = (price - self.entry_price) / self.entry_price * 100

@dataclass
class PortfolioState:
    total_equity: float = 0.0
    cash_usdt: float = 0.0
    positions: Dict[str, Position] = field(default_factory=dict)
    daily_pnl: float = 0.0
    weekly_pnl: float = 0.0
    monthly_pnl: float = 0.0
    peak_equity: float = 0.0
    max_drawdown_pct: float = 0.0
    portfolio_heat: float = 0.0
    correlation_matrix: Dict[str, Dict[str, float]] = field(default_factory=dict)
    regime: str = "UNKNOWN"
    last_update: datetime = field(default_factory=datetime.now)

@dataclass
class CircuitState:
    triggered: Dict[CircuitBreaker, bool] = field(default_factory=dict)
    trigger_time: Dict[CircuitBreaker, datetime] = field(default_factory=dict)
    trigger_value: Dict[CircuitBreaker, float] = field(default_factory=dict)
    cooldown_until: Dict[CircuitBreaker, datetime] = field(default_factory=dict)
    
    def is_triggered(self, breaker: CircuitBreaker) -> bool:
        if breaker not in self.triggered:
            return False
        if not self.triggered[breaker]:
            return False
        # Cooldown kontrolü
        if breaker in self.cooldown_until:
            if datetime.now() < self.cooldown_until[breaker]:
                return True
            else:
                # Cooldown bitti, resetle
                self.triggered[breaker] = False
                return False
        return True
    
    def trigger(self, breaker: CircuitBreaker, value: float, cooldown_hours: int = 24):
        self.triggered[breaker] = True
        self.trigger_time[breaker] = datetime.now()
        self.trigger_value[breaker] = value
        self.cooldown_until[breaker] = datetime.now() + timedelta(hours=cooldown_hours)
        logger.critical(f"🚨 CIRCUIT BREAKER TETİKLENDİ: {breaker.value} = {value:.2f}")

# ──────────────────────────────────────────────────────────────
# ANA RİSK MOTORU
# ──────────────────────────────────────────────────────────────

class RiskEngine:
    """
    Tüm risk hesaplamaları, güvenlik devreleri ve portföy yönetimi tek yerde.
    Bu sınıf STATELESS olmalı - state dışarıdan verilir, sonuç döner.
    """
    
    def __init__(self, config: Optional[Dict] = None):
        self.config = config or {}
        self.limits = {**HARD_LIMITS, **self.config.get("risk_limits", {})}
        self.circuit_state = CircuitState()
        self.price_history: Dict[str, deque] = {}  # symbol -> deque of (timestamp, price)
        self.atr_history: Dict[str, deque] = {}
        self.daily_pnl_history: deque = deque(maxlen=365)
        self.weekly_pnl_history: deque = deque(maxlen=52)
        self.monthly_pnl_history: deque = deque(maxlen=24)
        
    # ──────────────────────────────────────────────────────────
    # KATMAN 1: GÜVENLİK DEVRELERİ (CIRCUIT BREAKERS)
    # ──────────────────────────────────────────────────────────
    
    def check_all_circuits(self, portfolio: PortfolioState) -> Tuple[bool, List[str]]:
        """
        Tüm devreleri kontrol et. 
        Returns: (durdur_mu, tetiklenen_devreler_listesi)
        """
        triggered = []
        
        # 1. Günlük Loss Limit
        if portfolio.daily_pnl <= self.limits["daily_loss_pct"]:
            self.circuit_state.trigger(CircuitBreaker.DAILY_LOSS, portfolio.daily_pnl, 24)
            triggered.append(f"Günlük loss limiti: {portfolio.daily_pnl:.2f}%")
        
        # 2. Haftalık Loss Limit
        if portfolio.weekly_pnl <= self.limits["weekly_loss_pct"]:
            self.circuit_state.trigger(CircuitBreaker.WEEKLY_LOSS, portfolio.weekly_pnl, 168)
            triggered.append(f"Haftalık loss limiti: {portfolio.weekly_pnl:.2f}%")
        
        # 3. Aylık Loss Limit
        if portfolio.monthly_pnl <= self.limits["monthly_loss_pct"]:
            self.circuit_state.trigger(CircuitBreaker.MONTHLY_LOSS, portfolio.monthly_pnl, 720)
            triggered.append(f"Aylık loss limiti: {portfolio.monthly_pnl:.2f}%")
        
        # 4. Max Drawdown
        if portfolio.max_drawdown_pct <= self.limits["max_drawdown_pct"]:
            self.circuit_state.trigger(CircuitBreaker.MAX_DRAWDOWN, portfolio.max_drawdown_pct, 168)
            triggered.append(f"Max drawdown aşıldı: {portfolio.max_drawdown_pct:.2f}%")
        
        # 5. Portföy Isısı
        if portfolio.portfolio_heat >= self.limits["critical_portfolio_heat"]:
            self.circuit_state.trigger(CircuitBreaker.VOLATILITY_SPIKE, portfolio.portfolio_heat, 12)
            triggered.append(f"Kritik portföy ısısı: {portfolio.portfolio_heat:.1%}")
        elif portfolio.portfolio_heat >= self.limits["max_portfolio_heat"]:
            # Uyarı ama durdurma
            logger.warning(f"⚠️ Portföy ısısı yüksek: {portfolio.portfolio_heat:.1%}")
        
        # 6. Korelasyon Şoku
        max_corr = self._get_max_correlation(portfolio)
        if max_corr >= self.limits["max_correlation"]:
            self.circuit_state.trigger(CircuitBreaker.CORRELATION_SHOCK, max_corr, 24)
            triggered.append(f"Yüksek korelasyon: {max_corr:.2f}")
        
        # 7. Black Swan (anlık büyük düşüş kontrolü)
        for symbol, pos in portfolio.positions.items():
            if pos.unrealized_pnl_pct <= self.limits["black_swan_drop"]:
                self.circuit_state.trigger(CircuitBreaker.BLACK_SWAN, pos.unrealized_pnl_pct, 6)
                triggered.append(f"BLACK SWAN: {symbol} {pos.unrealized_pnl_pct:.1f}%")
                break
        
        # 8. Nakit Rezerv Kontrolü
        cash_pct = portfolio.cash_usdt / portfolio.total_equity if portfolio.total_equity > 0 else 1.0
        if cash_pct < self.limits["min_cash_reserve_pct"]:
            logger.warning(f"⚠️ Nakit rezerv düşük: {cash_pct:.1%} (min {self.limits['min_cash_reserve_pct']:.1%})")
        
        should_stop = len(triggered) > 0
        return should_stop, triggered
    
    def is_trading_allowed(self, portfolio: PortfolioState, strategy: str = "trend") -> Tuple[bool, str]:
        """
        Belirli bir strateji için trade izni ver.
        Returns: (allowed, reason)
        """
        # Herhangi bir kritik devre tetiklenmişse
        critical_breakers = [
            CircuitBreaker.DAILY_LOSS,
            CircuitBreaker.WEEKLY_LOSS,
            CircuitBreaker.MONTHLY_LOSS,
            CircuitBreaker.MAX_DRAWDOWN,
            CircuitBreaker.BLACK_SWAN,
            CircuitBreaker.CORRELATION_SHOCK,
        ]
        
        for breaker in critical_breakers:
            if self.circuit_state.is_triggered(breaker):
                return False, f"{breaker.value} aktif - trading durduruldu"
        
        # Portföy ısısı kontrolü
        if portfolio.portfolio_heat >= self.limits["critical_portfolio_heat"]:
            return False, f"Portföy ısısı kritik: {portfolio.portfolio_heat:.1%}"
        
        # Pozisyon sayısı kontrolü
        if len(portfolio.positions) >= self.limits["max_open_positions"]:
            return False, f"Max pozisyon sayısına ulaşıldı: {len(portfolio.positions)}"
        
        # Nakit rezerv kontrolü
        cash_pct = portfolio.cash_usdt / portfolio.total_equity if portfolio.total_equity > 0 else 1.0
        if cash_pct < self.limits["min_cash_reserve_pct"]:
            return False, f"Nakit rezerv yetersiz: {cash_pct:.1%}"
        
        # Strateji özel kontrolleri
        if strategy == "trend" and portfolio.regime in ["BEAR_TREND", "HIGH_VOL"]:
            return False, f"Trend stratejisi {portfolio.regime} rejiminde uygun değil"
        
        if strategy == "meanrev" and portfolio.regime not in ["SIDEWAYS_LOW_VOL", "SIDEWAYS_HIGH_VOL"]:
            return False, f"Mean reversion sadece yatay piyasada çalışır (şu an: {portfolio.regime})"
        
        if strategy == "breakout" and portfolio.regime != "HIGH_VOL":
            return False, f"Breakout sadece yüksek volatilitede çalışır"
        
        # DCA her zaman izinli (güvenlik devreleri hariç)
        if strategy == "dca":
            if self.circuit_state.is_triggered(CircuitBreaker.MONTHLY_LOSS):
                return False, "Aylık loss limiti - DCA bile durduruldu"
            return True, "DCA izinli"
        
        return True, "İzin verildi"
    
    # ──────────────────────────────────────────────────────────
    # KATMAN 3: RİSK MÜHENDİSLİĞİ - POZİSYON BOYUTLANDIRMA
    # ──────────────────────────────────────────────────────────
    
    def calculate_position_size(
        self,
        portfolio: PortfolioState,
        symbol: str,
        entry_price: float,
        stop_price: float,
        strategy: str,
        win_rate: float = 0.55,
        regime_multiplier: float = 1.0,
        atr_pct: float = 0.02
    ) -> Tuple[float, Dict]:
        """
        Kelly Criterion + Volatilite ajustasyonu + Rejim çarpanı ile pozisyon hesapla.
        Returns: (qty_usdt, details_dict)
        """
        equity = portfolio.total_equity
        if equity <= 0:
            return 0.0, {"error": "Sermaye sıfır veya negatif"}
        
        # 1. Risk per trade (stop mesafesi)
        risk_per_share = abs(entry_price - stop_price) / entry_price
        if risk_per_share <= 0:
            return 0.0, {"error": "Stop fiyatı geçersiz"}
        
        # 2. Kelly Fraction (güvenli: 1/4 Kelly)
        # f* = (bp - q) / b  где b = reward/risk ratio
        # Varsayılan: 1:2 risk/ödül (stop %2, target %4) -> b = 2
        reward_risk_ratio = 2.0  # config'den alınabilir
        b = reward_risk_ratio
        p = win_rate
        q = 1 - p
        kelly_full = (b * p - q) / b if b > 0 else 0
        kelly_safe = max(0, kelly_full * self.limits["kelly_fraction"])  # 1/4 Kelly
        
        # 3. Rejim çarpanı
        regime_adj = regime_multiplier
        
        # 4. Volatilite ajustasyonu (ATR bazlı)
        # Volatilite yüksekse pozisyon küçült
        vol_adj = min(1.0, 0.02 / max(atr_pct, 0.005))  # %2 ATR baz alınır
        
        # 5. Korelasyon ajustonu (mevcut pozisyonlarla korelasyon)
        corr_adj = self._calculate_correlation_adjustment(portfolio, symbol)
        
        # 6. Portföy ısı ajustonu
        heat_adj = max(0.2, 1.0 - portfolio.portfolio_heat / self.limits["max_portfolio_heat"])
        
        # 7. Final pozisyon büyüklüğü (sermaye % olarak)
        position_pct = kelly_safe * regime_adj * vol_adj * corr_adj * heat_adj
        
        # Hard limitler
        position_pct = min(position_pct, self.limits["max_single_trade_pct"])
        position_pct = max(0, position_pct)
        
        # USDT cinsinden
        position_usdt = equity * position_pct
        
        # Nakit kontrolü
        available_cash = portfolio.cash_usdt * 0.9  # %10 buffer
        position_usdt = min(position_usdt, available_cash)
        
        # Minimum notional (Binance $10-20)
        position_usdt = max(position_usdt, 15.0) if position_usdt > 0 else 0.0
        
        details = {
            "kelly_full": kelly_full,
            "kelly_safe": kelly_safe,
            "regime_multiplier": regime_adj,
            "volatility_adj": vol_adj,
            "correlation_adj": corr_adj,
            "heat_adj": heat_adj,
            "final_pct": position_pct,
            "position_usdt": position_usdt,
            "risk_per_share_pct": risk_per_share * 100,
            "available_cash": available_cash,
        }
        
        logger.info(f"Pozisyon hesaplandı: {symbol} ${position_usdt:.2f} ({position_pct:.2%}) | "
                   f"Kelly={kelly_safe:.3f} Regime={regime_adj:.2f} Vol={vol_adj:.2f} "
                   f"Corr={corr_adj:.2f} Heat={heat_adj:.2f}")
        
        return position_usdt, details
    
    def _calculate_correlation_adjustment(self, portfolio: PortfolioState, new_symbol: str) -> float:
        """Yeni pozisyonun mevcut portföyle korelasyonuna göre ajuston"""
        if not portfolio.positions:
            return 1.0
        
        # Basit heuristik: BTC/ETH varsa yenisi BTC/ETH korelasyonluysa azalt
        btc_like = {"BTCUSDT", "ETHUSDT", "BTC", "ETH"}
        is_btc_like = new_symbol in btc_like or any(s in btc_like for s in portfolio.positions)
        
        if is_btc_like:
            btc_positions = [s for s in portfolio.positions if s in btc_like]
            if btc_positions:
                # Zaten BTC/ETH var, yenisini azalt
                return 0.5
        
        # Genel korelasyon matrisi varsa kullan
        if portfolio.correlation_matrix and new_symbol in portfolio.correlation_matrix:
            max_corr = max(
                portfolio.correlation_matrix[new_symbol].get(s, 0) 
                for s in portfolio.positions
            )
            return max(0.3, 1.0 - max_corr)
        
        return 1.0
    
    def _get_max_correlation(self, portfolio: PortfolioState) -> float:
        """Portföydeki en yüksek korelasyon çiftini bul"""
        if not portfolio.correlation_matrix:
            return 0.0
        
        max_corr = 0.0
        symbols = list(portfolio.positions.keys())
        for i, s1 in enumerate(symbols):
            for s2 in symbols[i+1:]:
                corr = portfolio.correlation_matrix.get(s1, {}).get(s2, 0)
                max_corr = max(max_corr, abs(corr))
        return max_corr
    
    # ──────────────────────────────────────────────────────────
    # STOP HESAPLAMALARI
    # ──────────────────────────────────────────────────────────
    
    def calculate_stops(
        self,
        entry_price: float,
        atr: float,
        strategy: str,
        regime: str,
        side: str = "long"
    ) -> Dict[str, float]:
        """
        Strateji ve rejime göre hard stop, trailing stop, time stop hesapla.
        """
        atr_pct = atr / entry_price if entry_price > 0 else 0.02
        
        # Strateji bazlı temel parametreler
        params = {
            "trend": {"hard_mult": 2.5, "trail_mult": 3.0, "time_days": 30},
            "meanrev": {"hard_mult": 1.5, "trail_mult": 2.0, "time_days": 10},
            "breakout": {"hard_mult": 2.0, "trail_mult": 2.5, "time_days": 15},
            "dca": {"hard_mult": 3.0, "trail_mult": 4.0, "time_days": 90},
        }.get(strategy, {"hard_mult": 2.0, "trail_mult": 2.5, "time_days": 20})
        
        # Rejim ajustonu
        regime_adj = {
            "BULL_TREND": 1.0,
            "WEAK_TREND": 1.2,
            "SIDEWAYS_LOW_VOL": 0.8,
            "SIDEWAYS_HIGH_VOL": 1.3,
            "BEAR_TREND": 1.5,
            "HIGH_VOL": 1.5,
            "CRASH_RECOVERY": 0.7,
        }.get(regime, 1.0)
        
        hard_mult = params["hard_mult"] * regime_adj
        trail_mult = params["trail_mult"] * regime_adj
        
        if side == "long":
            hard_stop = entry_price * (1 - hard_mult * atr_pct)
            trailing_stop = entry_price * (1 - trail_mult * atr_pct)
        else:
            hard_stop = entry_price * (1 + hard_mult * atr_pct)
            trailing_stop = entry_price * (1 + trail_mult * atr_pct)
        
        return {
            "hard_stop": hard_stop,
            "trailing_stop": trailing_stop,
            "time_stop_days": params["time_days"],
            "atr_pct": atr_pct,
            "hard_mult": hard_mult,
            "trail_mult": trail_mult,
        }
    
    def update_trailing_stop(
        self,
        position: Position,
        current_price: float,
        atr: float,
        strategy: str,
        regime: str
    ) -> float:
        """Trailing stop güncelle - sadece kâr yönünde hareket eder"""
        stops = self.calculate_stops(position.entry_price, atr, strategy, regime)
        new_trail = stops["trailing_stop"]
        
        # Sadece kârda olduğunda ve yeni trail eskisinden yüksekse güncelle
        if current_price > position.entry_price and new_trail > position.trailing_stop:
            position.trailing_stop = new_trail
            logger.debug(f"Trailing stop güncellendi: {position.symbol} -> ${new_trail:.4f}")
        
        return position.trailing_stop
    
    # ──────────────────────────────────────────────────────────
    # PORTFÖY ISISI (HEAT) HESAPLAMA
    # ──────────────────────────────────────────────────────────
    
    def calculate_portfolio_heat(self, portfolio: PortfolioState) -> float:
        """
        Portfolio Heat = Σ (pozisyon_değeri × atr_pct × risk_factor) / equity
        """
        if portfolio.total_equity <= 0:
            return 0.0
        
        total_heat = 0.0
        for pos in portfolio.positions.values():
            pos_value = pos.qty * pos.current_price
            # Her pozisyonun risk katkısı: değer × ATR% × korelasyon faktörü
            risk_factor = 1.0
            # Aynı yöndeki pozisyonlar varsa risk artar
            same_direction = sum(
                1 for p in portfolio.positions.values() 
                if (p.unrealized_pnl_pct > 0) == (pos.unrealized_pnl_pct > 0)
            )
            if same_direction > 1:
                risk_factor *= (1 + 0.1 * (same_direction - 1))
            
            heat_contribution = (pos_value / portfolio.total_equity) * pos.atr_pct * risk_factor
            total_heat += heat_contribution
        
        return min(1.0, total_heat)
    
    # ──────────────────────────────────────────────────────────
    # PNL VE DRAWDOWN HESAPLAMA
    # ──────────────────────────────────────────────────────────
    
    def update_pnl_tracking(self, portfolio: PortfolioState) -> PortfolioState:
        """Günlük/haftalık/aylık PnL ve drawdown güncelle"""
        now = datetime.now()
        equity = portfolio.total_equity
        
        # Peak equity güncelle
        if equity > portfolio.peak_equity:
            portfolio.peak_equity = equity
        
        # Drawdown
        if portfolio.peak_equity > 0:
            portfolio.max_drawdown_pct = (equity - portfolio.peak_equity) / portfolio.peak_equity * 100
        
        # PnL hesapla (basit: equity değişimi)
        # Gerçek implementasyonda realized + unrealized ayrılır
        # Şimdilik placeholder
        
        portfolio.last_update = now
        return portfolio
    
    # ──────────────────────────────────────────────────────────
    # KELLY CRITERION YARDIMCI
    # ──────────────────────────────────────────────────────────
    
    @staticmethod
    def kelly_fraction(win_rate: float, avg_win: float, avg_loss: float) -> float:
        """
        Kelly Criterion: f* = (p * b - q) / b
        b = avg_win / avg_loss (kazanç/kayıp oranı)
        """
        if avg_loss <= 0:
            return 0.0
        b = avg_win / avg_loss
        p = win_rate
        q = 1 - p
        kelly = (b * p - q) / b if b > 0 else 0
        return max(0, kelly)
    
    @staticmethod
    def half_kelly(win_rate: float, avg_win: float, avg_loss: float) -> float:
        return RiskEngine.kelly_fraction(win_rate, avg_win, avg_loss) * 0.5
    
    @staticmethod
    def quarter_kelly(win_rate: float, avg_win: float, avg_loss: float) -> float:
        return RiskEngine.kelly_fraction(win_rate, avg_win, avg_loss) * 0.25


# ──────────────────────────────────────────────────────────────
# PORTFÖY YÖNETİCİSİ (KATMAN 2)
# ──────────────────────────────────────────────────────────────

class PortfolioManager:
    """
    Sermaye havuzları, compound motoru, rebalance, nakit yönetimi.
    """
    
    def __init__(self, risk_engine: RiskEngine):
        self.risk = risk_engine
        self.compound_log: List[Dict] = []
        
    def allocate_capital(self, total_equity: float, config: Dict) -> Dict[str, float]:
        """
        Sermayeyi havuzlara böl.
        Returns: {pool_name: amount_usdt}
        """
        # Varsayılan dağılım
        defaults = {
            "cash_reserve": 0.25,      # %25 nakit
            "dca_pool": 0.40,          # %40 DCA
            "trading_pool": 0.25,      # %25 Trading
            "profit_pool": 0.10,       # %10 Kâr (compound)
        }
        
        allocation = {k: total_equity * v for k, v in defaults.items()}
        allocation.update({k: total_equity * v for k, v in config.get("capital_allocation", {}).items()})
        
        # Minimum nakit garantisi
        min_cash = total_equity * self.risk.limits["min_cash_reserve_pct"]
        if allocation["cash_reserve"] < min_cash:
            allocation["cash_reserve"] = min_cash
            # Farkı trading pool'dan al
            allocation["trading_pool"] = max(0, allocation["trading_pool"] - (min_cash - allocation["cash_reserve"]))
        
        return allocation
    
    def monthly_compound(self, portfolio: PortfolioState, config: Dict) -> Dict:
        """
        Aylık bileşik büyüme: Kârı dağıt.
        Returns: {action: amount, ...}
        """
        # Bu ayki kâr (basit: equity değişimi - aportlar)
        # Gerçek implementasyonda cash flow tracking gerekir
        monthly_profit = portfolio.monthly_pnl / 100 * portfolio.total_equity
        
        if monthly_profit <= 0:
            return {"compounded": 0, "reason": "Kâr yok"}
        
        # Dağıtım oranları
        reinvest_pct = config.get("compound_reinvest_pct", 0.50)    # %50 yeniden yatır
        dca_boost_pct = config.get("compound_dca_boost_pct", 0.30)  # %30 DCA'ya
        withdraw_pct = config.get("compound_withdraw_pct", 0.20)    # %20 çekilebilir
        
        reinvest = monthly_profit * reinvest_pct
        dca_boost = monthly_profit * dca_boost_pct
        withdraw = monthly_profit * withdraw_pct
        
        log_entry = {
            "date": datetime.now().isoformat(),
            "monthly_profit": monthly_profit,
            "reinvest_to_trading": reinvest,
            "boost_to_dca": dca_boost,
            "withdrawable": withdraw,
            "equity_before": portfolio.total_equity,
        }
        self.compound_log.append(log_entry)
        
        logger.info(f"📈 Aylık Compound: Kâr=${monthly_profit:.2f} | "
                   f"Trading+${reinvest:.2f} DCA+${dca_boost:.2f} Çekilebilir=${withdraw:.2f}")
        
        return {
            "reinvest": reinvest,
            "dca_boost": dca_boost,
            "withdraw": withdraw,
            "log": log_entry,
        }
    
    def rebalance_check(self, portfolio: PortfolioState, target_allocation: Dict) -> List[Dict]:
        """
        Portföy hedef dağılımdan sapmış mı? Rebalance gerekli mi?
        Returns: [{action, symbol, amount, reason}, ...]
        """
        actions = []
        equity = portfolio.total_equity
        if equity <= 0:
            return actions
        
        # Mevcut dağılım
        current = {
            "cash": portfolio.cash_usdt / equity,
            "dca": sum(p.qty * p.current_price for p in portfolio.positions.values() 
                       if p.strategy == "dca") / equity,
            "trading": sum(p.qty * p.current_price for p in portfolio.positions.values() 
                          if p.strategy != "dca") / equity,
        }
        
        # Sapma kontrolü (> %5 sapma)
        for pool, target_pct in target_allocation.items():
            current_pct = current.get(pool, 0)
            deviation = current_pct - target_pct
            
            if abs(deviation) > 0.05:  # %5 tolerans
                amount = deviation * equity
                if amount > 0:
                    actions.append({
                        "action": "reduce",
                        "pool": pool,
                        "amount": amount,
                        "reason": f"{pool} hedefin {deviation:.1%} üzerinde"
                    })
                else:
                    actions.append({
                        "action": "increase",
                        "pool": pool,
                        "amount": abs(amount),
                        "reason": f"{pool} hedefin {abs(deviation):.1%} altında"
                    })
        
        return actions


# ──────────────────────────────────────────────────────────────
# STATE PERSISTENCE
# ──────────────────────────────────────────────────────────────

RISK_STATE_FILE = "risk_state.json"

def save_risk_state(risk_engine: RiskEngine, portfolio: PortfolioState, 
                    portfolio_mgr: PortfolioManager):
    """Risk durumunu disk'e kaydet (portalocker ile güvenli)"""
    state = {
        "circuit_state": {
            "triggered": {k.value: v for k, v in risk_engine.circuit_state.triggered.items()},
            "trigger_time": {k.value: v.isoformat() for k, v in risk_engine.circuit_state.trigger_time.items()},
            "trigger_value": risk_engine.circuit_state.trigger_value,
            "cooldown_until": {k.value: v.isoformat() for k, v in risk_engine.circuit_state.cooldown_until.items()},
        },
        "portfolio": {
            "total_equity": portfolio.total_equity,
            "cash_usdt": portfolio.cash_usdt,
            "daily_pnl": portfolio.daily_pnl,
            "weekly_pnl": portfolio.weekly_pnl,
            "monthly_pnl": portfolio.monthly_pnl,
            "peak_equity": portfolio.peak_equity,
            "max_drawdown_pct": portfolio.max_drawdown_pct,
            "portfolio_heat": portfolio.portfolio_heat,
            "regime": portfolio.regime,
            "last_update": portfolio.last_update.isoformat(),
            "positions": {
                sym: {
                    "symbol": pos.symbol,
                    "qty": pos.qty,
                    "entry_price": pos.entry_price,
                    "entry_time": pos.entry_time.isoformat(),
                    "current_price": pos.current_price,
                    "peak_price": pos.peak_price,
                    "stop_price": pos.stop_price,
                    "trailing_stop": pos.trailing_stop,
                    "strategy": pos.strategy,
                    "unrealized_pnl_pct": pos.unrealized_pnl_pct,
                    "atr_pct": pos.atr_pct,
                }
                for sym, pos in portfolio.positions.items()
            }
        },
        "compound_log": portfolio_mgr.compound_log[-50:],  # Son 50
        "saved_at": datetime.now().isoformat(),
    }
    
    with open(RISK_STATE_FILE, 'w') as f:
        portalocker.lock(f, portalocker.LOCK_EX)
        try:
            json.dump(state, f, indent=2)
        finally:
            portalocker.unlock(f)

def load_risk_state(risk_engine: RiskEngine, portfolio: PortfolioState,
                    portfolio_mgr: PortfolioManager) -> bool:
    """Risk durumunu diskten yükle"""
    if not os.path.exists(RISK_STATE_FILE):
        return False
    
    try:
        with open(RISK_STATE_FILE, 'r') as f:
            portalocker.lock(f, portalocker.LOCK_SH)
            try:
                state = json.load(f)
            finally:
                portalocker.unlock(f)
        
        # Circuit state
        cs = state.get("circuit_state", {})
        for k, v in cs.get("triggered", {}).items():
            risk_engine.circuit_state.triggered[CircuitBreaker(k)] = v
        for k, v in cs.get("trigger_time", {}).items():
            risk_engine.circuit_state.trigger_time[CircuitBreaker(k)] = datetime.fromisoformat(v)
        risk_engine.circuit_state.trigger_value = cs.get("trigger_value", {})
        for k, v in cs.get("cooldown_until", {}).items():
            risk_engine.circuit_state.cooldown_until[CircuitBreaker(k)] = datetime.fromisoformat(v)
        
        # Portfolio
        p = state.get("portfolio", {})
        portfolio.total_equity = p.get("total_equity", 0)
        portfolio.cash_usdt = p.get("cash_usdt", 0)
        portfolio.daily_pnl = p.get("daily_pnl", 0)
        portfolio.weekly_pnl = p.get("weekly_pnl", 0)
        portfolio.monthly_pnl = p.get("monthly_pnl", 0)
        portfolio.peak_equity = p.get("peak_equity", 0)
        portfolio.max_drawdown_pct = p.get("max_drawdown_pct", 0)
        portfolio.portfolio_heat = p.get("portfolio_heat", 0)
        portfolio.regime = p.get("regime", "UNKNOWN")
        portfolio.last_update = datetime.fromisoformat(p.get("last_update", datetime.now().isoformat()))
        
        # Positions
        portfolio.positions = {}
        for sym, pos_data in p.get("positions", {}).items():
            portfolio.positions[sym] = Position(
                symbol=pos_data["symbol"],
                qty=pos_data["qty"],
                entry_price=pos_data["entry_price"],
                entry_time=datetime.fromisoformat(pos_data["entry_time"]),
                current_price=pos_data["current_price"],
                peak_price=pos_data["peak_price"],
                stop_price=pos_data["stop_price"],
                trailing_stop=pos_data["trailing_stop"],
                strategy=pos_data["strategy"],
                unrealized_pnl_pct=pos_data["unrealized_pnl_pct"],
                atr_pct=pos_data["atr_pct"],
            )
        
        # Compound log
        portfolio_mgr.compound_log = state.get("compound_log", [])
        
        logger.info("✅ Risk state yüklendi")
        return True
        
    except Exception as e:
        logger.error(f"Risk state yüklenemedi: {e}")
        return False


# ──────────────────────────────────────────────────────────────
# TEST / DEMO
# ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
    
    # Test
    risk = RiskEngine()
    portfolio = PortfolioState(
        total_equity=10000,
        cash_usdt=3000,
        peak_equity=10000,
        regime="BULL_TREND"
    )
    
    # Pozisyon ekle
    portfolio.positions["BTCUSDT"] = Position(
        symbol="BTCUSDT",
        qty=0.1,
        entry_price=50000,
        entry_time=datetime.now() - timedelta(days=5),
        current_price=52000,
        peak_price=53000,
        strategy="trend",
        atr_pct=0.02
    )
    
    # Circuit check
    portfolio.daily_pnl = -1.5
    portfolio.weekly_pnl = -3.0
    portfolio.monthly_pnl = -8.0
    
    should_stop, triggered = risk.check_all_circuits(portfolio)
    print(f"Stop: {should_stop}, Triggered: {triggered}")
    
    # Position sizing
    qty, details = risk.calculate_position_size(
        portfolio, "ETHUSDT", 3000, 2900, "trend", 
        win_rate=0.55, regime_multiplier=1.0, atr_pct=0.025
    )
    print(f"Position: ${qty:.2f}, Details: {details}")
    
    # Stops
    stops = risk.calculate_stops(3000, 60, "trend", "BULL_TREND")
    print(f"Stops: {stops}")
    
    # Portfolio heat
    heat = risk.calculate_portfolio_heat(portfolio)
    print(f"Portfolio Heat: {heat:.2%}")
    
    # Portfolio manager
    pm = PortfolioManager(risk)
    alloc = pm.allocate_capital(10000, {})
    print(f"Allocation: {alloc}")
    
    print("\n✅ Risk Engine test tamamlandı")