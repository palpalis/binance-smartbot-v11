#!/usr/bin/env python3
"""
backtest_walkforward.py — Katman 9: Backtest ve Doğrulama
Walk-forward test, Monte Carlo simülasyon, performans analizi
"""

from __future__ import annotations
import logging
import json
import os
import pickle
from datetime import datetime, timedelta
from dataclasses import dataclass, asdict, field
from typing import Dict, List, Optional, Tuple, Callable, Any
from enum import Enum
import numpy as np
import pandas as pd
from collections import deque
import multiprocessing as mp
from concurrent.futures import ProcessPoolExecutor, as_completed

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────
# VERİ YAPILARI
# ──────────────────────────────────────────────────────────────

@dataclass
class Trade:
    """Tek bir trade kaydı"""
    symbol: str
    strategy: str
    entry_time: datetime
    entry_price: float
    qty: float
    exit_time: Optional[datetime] = None
    exit_price: float = 0.0
    exit_reason: str = ""
    pnl_pct: float = 0.0
    pnl_usdt: float = 0.0
    hold_days: float = 0.0
    fees_usdt: float = 0.0
    pyramid_level: int = 0


@dataclass
class BacktestResult:
    """Backtest sonucu"""
    config_name: str
    start_date: str
    end_date: str
    initial_equity: float
    final_equity: float
    total_return_pct: float
    annualized_return_pct: float
    max_drawdown_pct: float
    max_drawdown_duration_days: int
    sharpe_ratio: float
    sortino_ratio: float
    calmar_ratio: float
    win_rate: float
    profit_factor: float
    avg_win_pct: float
    avg_loss_pct: float
    total_trades: int
    winning_trades: int
    losing_trades: int
    avg_hold_days: float
    max_concurrent_positions: int
    equity_curve: List[float]
    daily_returns: List[float]
    trades: List[Trade]
    monthly_returns: Dict[str, float]
    
    # Risk metrikleri
    var_95: float = 0.0          # Value at Risk %95
    cvar_95: float = 0.0         # Conditional VaR
    skewness: float = 0.0
    kurtosis: float = 0.0
    tail_ratio: float = 0.0
    
    # Benchmark karşılaştırması
    benchmark_return_pct: float = 0.0
    alpha: float = 0.0
    beta: float = 0.0
    information_ratio: float = 0.0


# ──────────────────────────────────────────────────────────────
# VERİ YÜKLEYİCİ
# ──────────────────────────────────────────────────────────────

class DataLoader:
    """Geçmiş veriyi yükle ve hazırla"""
    
    def __init__(self, data_dir: str = "data", connector=None):
        self.data_dir = data_dir
        self.connector = connector
        os.makedirs(data_dir, exist_ok=True)
        self.cache: Dict[str, pd.DataFrame] = {}
    
    def load_or_fetch(self, symbol: str, interval: str, start: str, end: str,
                      force_refresh: bool = False) -> pd.DataFrame:
        """Cache'den yükle veya API'den çek"""
        cache_key = f"{symbol}_{interval}_{start}_{end}"
        
        if not force_refresh and cache_key in self.cache:
            return self.cache[cache_key]
        
        # Dosya cache
        cache_file = os.path.join(self.data_dir, f"{cache_key}.parquet")
        if not force_refresh and os.path.exists(cache_file):
            df = pd.read_parquet(cache_file)
            self.cache[cache_key] = df
            return df
        
        # API'den çek
        if self.connector:
            df = self._fetch_from_api(symbol, interval, start, end)
        else:
            # Dummy data for testing
            df = self._generate_dummy_data(symbol, start, end)
        
        # Cache'e kaydet
        df.to_parquet(cache_file)
        self.cache[cache_key] = df
        return df
    
    def _fetch_from_api(self, symbol: str, interval: str, 
                        start: str, end: str) -> pd.DataFrame:
        """Binance API'den veri çek"""
        start_ts = int(pd.Timestamp(start).timestamp() * 1000)
        end_ts = int(pd.Timestamp(end).timestamp() * 1000)
        
        all_klines = []
        current_start = start_ts
        limit = 1000
        
        while current_start < end_ts:
            klines = self.connector.get_klines(symbol, interval, limit)
            if not klines:
                break
            
            df_batch = pd.DataFrame(klines, columns=[
                'timestamp', 'open', 'high', 'low', 'close', 'volume',
                'close_time', 'quote_asset_vol', 'trades',
                'taker_buy_base', 'taker_buy_quote', 'ignore'
            ])
            
            df_batch['timestamp'] = pd.to_datetime(df_batch['timestamp'], unit='ms')
            df_batch = df_batch[df_batch['timestamp'] <= pd.Timestamp(end)]
            
            if df_batch.empty:
                break
            
            all_klines.append(df_batch)
            current_start = int(df_batch['timestamp'].iloc[-1].timestamp() * 1000) + 1
            
            if len(klines) < limit:
                break
        
        if not all_klines:
            return pd.DataFrame()
        
        df = pd.concat(all_klines, ignore_index=True)
        df = df.drop_duplicates(subset='timestamp')
        df = df.sort_values('timestamp').reset_index(drop=True)
        
        # Tip dönüşüm
        for col in ['open', 'high', 'low', 'close', 'volume']:
            df[col] = df[col].astype(float)
        
        return df
    
    def _generate_dummy_data(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        """Test için sahte veri üret"""
        dates = pd.date_range(start=start, end=end, freq='4H')
        n = len(dates)
        
        np.random.seed(hash(symbol) % 2**32)
        prices = [50000 if 'BTC' in symbol else 3000]
        
        for i in range(1, n):
            drift = np.random.normal(0.0001, 0.0002)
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
                'timestamp': ts, 'open': open_, 'high': high, 'low': low, 'close': close, 'volume': volume,
            })
        
        return pd.DataFrame(data)


# ──────────────────────────────────────────────────────────────
# WALK-FORWARD BACKTEST MOTORU
# ──────────────────────────────────────────────────────────────

class WalkForwardBacktest:
    """
    Walk-Forward Backtest:
    - Eğitim penceresi: Parametre optimizasyonu
    - Test penceresi: Out-of-sample performans
    - Pencereleri kaydırarak tekrarla
    """
    
    def __init__(
        self,
        strategy_func: Callable,  # config, df -> trades
        data_loader: DataLoader,
        train_window_days: int = 90,
        test_window_days: int = 30,
        step_days: int = 30,
        initial_equity: float = 10000,
        fee_pct: float = 0.001,  # %0.1 fee
        slippage_pct: float = 0.0005,  # %0.05 slippage
    ):
        self.strategy_func = strategy_func
        self.data_loader = data_loader
        self.train_window_days = train_window_days
        self.test_window_days = test_window_days
        self.step_days = step_days
        self.initial_equity = initial_equity
        self.fee_pct = fee_pct
        self.slippage_pct = slippage_pct
        
        self.results: List[BacktestResult] = []
        self.windows: List[Dict] = []
    
    def run(self, symbols: List[str], start_date: str, end_date: str) -> List[BacktestResult]:
        """Walk-forward backtest çalıştır"""
        start = pd.Timestamp(start_date)
        end = pd.Timestamp(end_date)
        
        # Veri yükle
        data = {}
        for symbol in symbols:
            df = self.data_loader.load_or_fetch(symbol, '4h', start_date, end_date)
            if not df.empty:
                data[symbol] = df
        
        if not data:
            raise ValueError("Hiç veri yüklenemedi")
        
        current_train_start = start
        window_num = 0
        
        while True:
            train_end = current_train_start + timedelta(days=self.train_window_days)
            test_start = train_end
            test_end = test_start + timedelta(days=self.test_window_days)
            
            if test_end > end:
                break
            
            window_num += 1
            logger.info(f"=== Walk-Forward Window {window_num} ===")
            logger.info(f"  Train: {current_train_start.date()} - {train_end.date()}")
            logger.info(f"  Test:  {test_start.date()} - {test_end.date()}")
            
            # Eğitim verisi için config optimizasyonu (basitleştirilmiş)
            train_config = self._optimize_on_train_window(data, current_train_start, train_end)
            
            # Test verisi ile backtest
            test_result = self._run_backtest_window(
                data, train_config, test_start, test_end, f"WF_{window_num}"
            )
            
            self.results.append(test_result)
            self.windows.append({
                "window": window_num,
                "train_start": current_train_start.isoformat(),
                "train_end": train_end.isoformat(),
                "test_start": test_start.isoformat(),
                "test_end": test_end.isoformat(),
                "config": train_config,
                "metrics": asdict(test_result),
            })
            
            logger.info(f"  Test Return: {test_result.total_return_pct:.2f}% | "
                       f"Sharpe: {test_result.sharpe_ratio:.2f} | "
                       f"MaxDD: {test_result.max_drawdown_pct:.2f}% | "
                       f"Trades: {test_result.total_trades}")
            
            current_train_start += timedelta(days=self.step_days)
        
        return self.results
    
    def _optimize_on_train_window(self, data: Dict, train_start: pd.Timestamp, 
                                  train_end: pd.Timestamp) -> Dict:
        """Eğitim penceresinde basit grid search ile parametre bul"""
        # Basit implementasyon: varsayılan config döndür
        # Gerçek implementasyon Optuna kullanır
        return {
            "supertrend_params": {"atr_period": 10, "multiplier": 3.0},
            "trading_risk": {
                "max_single_trade_pct": 0.02,
                "max_open_positions": 3,
                "trailing_stop_pct": 8.0,
                "hard_stop_pct": 8.0,
                "kelly_fraction": 0.25,
            },
            "meanrev_params": {"rsi_oversold": 30, "rsi_overbought": 70, "bb_period": 20},
            "breakout_params": {"dc_period": 20, "vol_confirm_mult": 2.0},
        }
    
    def _run_backtest_window(
        self, data: Dict, config: Dict, 
        test_start: pd.Timestamp, test_end: pd.Timestamp,
        config_name: str
    ) -> BacktestResult:
        """Tek pencere backtest"""
        # Test verisi filtrele
        test_data = {}
        for symbol, df in data.items():
            mask = (df['timestamp'] >= test_start) & (df['timestamp'] <= test_end)
            test_data[symbol] = df[mask].reset_index(drop=True)
        
        # Strateji çalıştır
        all_trades = self.strategy_func(config, test_data, self.initial_equity)
        
        # Metrikleri hesapla
        return self._calculate_metrics(config_name, test_start, test_end, all_trades)
    
    def _calculate_metrics(self, config_name: str, start: pd.Timestamp, end: pd.Timestamp,
                           trades: List[Trade]) -> BacktestResult:
        """Performans metrikleri hesapla"""
        if not trades:
            return BacktestResult(
                config_name=config_name,
                start_date=start.isoformat(),
                end_date=end.isoformat(),
                initial_equity=self.initial_equity,
                final_equity=self.initial_equity,
                total_return_pct=0, annualized_return_pct=0,
                max_drawdown_pct=0, max_drawdown_duration_days=0,
                sharpe_ratio=0, sortino_ratio=0, calmar_ratio=0,
                win_rate=0, profit_factor=0, avg_win_pct=0, avg_loss_pct=0,
                total_trades=0, winning_trades=0, losing_trades=0,
                avg_hold_days=0, max_concurrent_positions=0,
                equity_curve=[self.initial_equity], daily_returns=[0],
                trades=[], monthly_returns={},
            )
        
        # Equity curve oluştur
        equity_curve = self._build_equity_curve(trades, start, end)
        daily_returns = self._calculate_daily_returns(equity_curve)
        
        # Temel metrikler
        final_equity = equity_curve[-1]
        total_return = (final_equity - self.initial_equity) / self.initial_equity * 100
        
        # Yıllık getiri
        days = (end - start).days
        years = days / 365.25
        annualized = (final_equity / self.initial_equity) ** (1/years) - 1 if years > 0 else 0
        annualized *= 100
        
        # Drawdown
        peak = equity_curve[0]
        max_dd = 0
        max_dd_duration = 0
        current_dd_duration = 0
        
        for eq in equity_curve:
            if eq > peak:
                peak = eq
                current_dd_duration = 0
            else:
                dd = (peak - eq) / peak * 100
                max_dd = max(max_dd, dd)
                current_dd_duration += 1
                max_dd_duration = max(max_dd_duration, current_dd_duration)
        
        # Trade metrikleri
        winning = [t for t in trades if t.pnl_usdt > 0]
        losing = [t for t in trades if t.pnl_usdt <= 0]
        
        win_rate = len(winning) / len(trades) * 100 if trades else 0
        avg_win = np.mean([t.pnl_pct for t in winning]) if winning else 0
        avg_loss = np.mean([t.pnl_pct for t in losing]) if losing else 0
        gross_profit = sum(t.pnl_usdt for t in winning)
        gross_loss = abs(sum(t.pnl_usdt for t in losing))
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else 999
        
        # Risk metrikleri
        returns = np.array(daily_returns)
        sharpe = 0
        sortino = 0
        if len(returns) > 1 and np.std(returns) > 0:
            sharpe = np.mean(returns) / np.std(returns) * np.sqrt(365)
            downside_returns = returns[returns < 0]
            if len(downside_returns) > 0:
                sortino = np.mean(returns) / np.std(downside_returns) * np.sqrt(365)
        
        calmar = annualized / max_dd if max_dd > 0 else 0
        
        # VaR / CVaR
        var_95 = np.percentile(returns, 5) * 100 if len(returns) > 0 else 0
        cvar_95 = np.mean(returns[returns <= np.percentile(returns, 5)]) * 100 if len(returns) > 0 else 0
        
        # Skewness / Kurtosis
        skewness = float(pd.Series(returns).skew()) if len(returns) > 2 else 0
        kurtosis = float(pd.Series(returns).kurtosis()) if len(returns) > 3 else 0
        
        # Tail ratio
        tail_ratio = abs(np.percentile(returns, 95) / np.percentile(returns, 5)) if len(returns) > 0 else 0
        
        # Aylık getiriler
        monthly = self._calculate_monthly_returns(equity_curve, start, end)
        
        return BacktestResult(
            config_name=config_name,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            initial_equity=self.initial_equity,
            final_equity=final_equity,
            total_return_pct=total_return,
            annualized_return_pct=annualized,
            max_drawdown_pct=max_dd,
            max_drawdown_duration_days=max_dd_duration,
            sharpe_ratio=sharpe,
            sortino_ratio=sortino,
            calmar_ratio=calmar,
            win_rate=win_rate,
            profit_factor=profit_factor,
            avg_win_pct=avg_win,
            avg_loss_pct=avg_loss,
            total_trades=len(trades),
            winning_trades=len(winning),
            losing_trades=len(losing),
            avg_hold_days=np.mean([t.hold_days for t in trades]),
            max_concurrent_positions=self._max_concurrent(trades),
            equity_curve=equity_curve,
            daily_returns=daily_returns,
            trades=trades,
            monthly_returns=monthly,
            var_95=var_95,
            cvar_95=cvar_95,
            skewness=skewness,
            kurtosis=kurtosis,
            tail_ratio=tail_ratio,
        )
    
    def _build_equity_curve(self, trades: List[Trade], start: pd.Timestamp, end: pd.Timestamp) -> List[float]:
        """Günlük equity curve oluştur"""
        dates = pd.date_range(start=start, end=end, freq='D')
        equity = self.initial_equity
        curve = [equity]
        
        # Trade'leri tarihe göre grupla
        trades_by_date = {}
        for t in trades:
            if t.exit_time:
                date_key = t.exit_time.date()
                if date_key not in trades_by_date:
                    trades_by_date[date_key] = []
                trades_by_date[date_key].append(t)
        
        for date in dates:
            if date.date() in trades_by_date:
                for t in trades_by_date[date.date()]:
                    equity += t.pnl_usdt - t.fees_usdt
            curve.append(equity)
        
        return curve
    
    def _calculate_daily_returns(self, equity_curve: List[float]) -> List[float]:
        """Günlük getiriler"""
        returns = []
        for i in range(1, len(equity_curve)):
            if equity_curve[i-1] > 0:
                returns.append((equity_curve[i] - equity_curve[i-1]) / equity_curve[i-1])
            else:
                returns.append(0)
        return returns
    
    def _calculate_monthly_returns(self, equity_curve: List[float], 
                                   start: pd.Timestamp, end: pd.Timestamp) -> Dict[str, float]:
        """Aylık getiriler"""
        monthly = {}
        dates = pd.date_range(start=start, end=end, freq='D')
        
        current_month = None
        month_start_equity = self.initial_equity
        
        for i, date in enumerate(dates):
            if current_month is None:
                current_month = date.to_period('M')
                month_start_equity = equity_curve[i]
            
            if date.to_period('M') != current_month:
                # Önceki ay bitiş
                month_end_equity = equity_curve[i-1]
                monthly[str(current_month)] = (month_end_equity - month_start_equity) / month_start_equity * 100
                
                current_month = date.to_period('M')
                month_start_equity = equity_curve[i]
        
        # Son ay
        if current_month:
            monthly[str(current_month)] = (equity_curve[-1] - month_start_equity) / month_start_equity * 100
        
        return monthly
    
    def _max_concurrent(self, trades: List[Trade]) -> int:
        """Maksimum eşzamanlı pozisyon"""
        events = []
        for t in trades:
            if t.exit_time:
                events.append((t.entry_time, 1))
                events.append((t.exit_time, -1))
        
        events.sort()
        current = 0
        max_concurrent = 0
        for _, delta in events:
            current += delta
            max_concurrent = max(max_concurrent, current)
        return max_concurrent
    
    def get_summary(self) -> Dict:
        """Tüm pencereler özeti"""
        if not self.results:
            return {}
        
        returns = [r.total_return_pct for r in self.results]
        sharpes = [r.sharpe_ratio for r in self.results]
        dds = [r.max_drawdown_pct for r in self.results]
        wrs = [r.win_rate for r in self.results]
        
        return {
            "n_windows": len(self.results),
            "avg_return": np.mean(returns),
            "std_return": np.std(returns),
            "avg_sharpe": np.mean(sharpes),
            "avg_maxdd": np.mean(dds),
            "avg_winrate": np.mean(wrs),
            "consistency": sum(1 for r in returns if r > 0) / len(returns) * 100,
            "best_window": max(returns),
            "worst_window": min(returns),
        }
    
    def save_results(self, path: str):
        """Sonuçları kaydet"""
        data = {
            "timestamp": datetime.now().isoformat(),
            "params": {
                "train_window_days": self.train_window_days,
                "test_window_days": self.test_window_days,
                "step_days": self.step_days,
                "initial_equity": self.initial_equity,
                "fee_pct": self.fee_pct,
                "slippage_pct": self.slippage_pct,
            },
            "summary": self.get_summary(),
            "windows": self.windows,
        }
        with open(path, 'w') as f:
            json.dump(data, f, indent=2, default=str)


# ──────────────────────────────────────────────────────────────
# MONTE CARLO SİMÜLASYONU
# ──────────────────────────────────────────────────────────────

class MonteCarloSimulator:
    """
    Monte Carlo Simülasyonu:
    - Trade sonuçlarını bootstrap ile yeniden örnekle
    - Olasılıksal getiri/dağıtım çiz
    - Ruin riski, beklenen drawdown hesapla
    """
    
    def __init__(self, trades: List[Trade], initial_equity: float = 10000,
                 n_simulations: int = 1000, n_days: int = 365):
        self.trades = trades
        self.initial_equity = initial_equity
        self.n_simulations = n_simulations
        self.n_days = n_days
        
        # Trade dağılımları
        self.trade_returns = [t.pnl_pct / 100 for t in trades]
        self.trade_hold_days = [t.hold_days for t in trades]
        self.win_rate = sum(1 for t in trades if t.pnl_usdt > 0) / len(trades) if trades else 0
        self.avg_trades_per_day = len(trades) / max(1, (trades[-1].exit_time - trades[0].entry_time).days) if trades else 0
    
    def run(self) -> Dict:
        """Simülasyonları çalıştır"""
        logger.info(f"Monte Carlo başlatılıyor: {self.n_simulations} simülasyon, {self.n_days} gün")
        
        results = {
            "final_equities": [],
            "max_drawdowns": [],
            "max_drawdown_durations": [],
            "ruin_count": 0,  # %50+ kayıp
            "positive_count": 0,
            "percentiles": {},
            "worst_case": {},
            "best_case": {},
            "median_case": {},
        }
        
        for sim in range(self.n_simulations):
            equity_curve = self._simulate_one_path()
            
            final_eq = equity_curve[-1]
            max_dd, max_dd_dur = self._calc_drawdown(equity_curve)
            
            results["final_equities"].append(final_eq)
            results["max_drawdowns"].append(max_dd)
            results["max_drawdown_durations"].append(max_dd_dur)
            
            if final_eq < self.initial_equity * 0.5:
                results["ruin_count"] += 1
            if final_eq > self.initial_equity:
                results["positive_count"] += 1
        
        # Percentile hesapla
        equities = np.array(results["final_equities"])
        dd = np.array(results["max_drawdowns"])
        
        results["percentiles"] = {
            "equity_5": float(np.percentile(equities, 5)),
            "equity_25": float(np.percentile(equities, 25)),
            "equity_50": float(np.percentile(equities, 50)),
            "equity_75": float(np.percentile(equities, 75)),
            "equity_95": float(np.percentile(equities, 95)),
            "dd_5": float(np.percentile(dd, 5)),
            "dd_25": float(np.percentile(dd, 25)),
            "dd_50": float(np.percentile(dd, 50)),
            "dd_75": float(np.percentile(dd, 75)),
            "dd_95": float(np.percentile(dd, 95)),
        }
        
        results["ruin_probability"] = results["ruin_count"] / self.n_simulations * 100
        results["profit_probability"] = results["positive_count"] / self.n_simulations * 100
        results["expected_return"] = float(np.mean(equities) - self.initial_equity) / self.initial_equity * 100
        results["expected_max_dd"] = float(np.mean(dd))
        
        # En kötü/iyı/orta senaryo
        worst_idx = np.argmin(equities)
        best_idx = np.argmax(equities)
        median_idx = np.argsort(equities)[len(equities)//2]
        
        return results
    
    def _simulate_one_path(self) -> List[float]:
        """Tek bir simülasyon yolu"""
        equity = self.initial_equity
        curve = [equity]
        current_day = 0
        
        while current_day < self.n_days:
            # Rastgele trade sayısı (Poisson)
            n_trades_today = np.random.poisson(self.avg_trades_per_day)
            
            for _ in range(n_trades_today):
                # Rastgele trade seç (bootstrap)
                ret = np.random.choice(self.trade_returns)
                equity *= (1 + ret)
            
            curve.append(equity)
            current_day += 1
        
        return curve
    
    def _calc_drawdown(self, equity_curve: List[float]) -> Tuple[float, int]:
        """Drawdown hesapla"""
        peak = equity_curve[0]
        max_dd = 0
        max_dur = 0
        cur_dur = 0
        
        for eq in equity_curve:
            if eq > peak:
                peak = eq
                cur_dur = 0
            else:
                dd = (peak - eq) / peak * 100
                max_dd = max(max_dd, dd)
                cur_dur += 1
                max_dur = max(max_dur, cur_dur)
        
        return max_dd, max_dur


# ──────────────────────────────────────────────────────────────
# STRATEJİ BACKTEST FONKSİYONU (Örnek)
# ──────────────────────────────────────────────────────────────

def example_strategy_backtest(config: Dict, data: Dict[str, pd.DataFrame], 
                              initial_equity: float) -> List[Trade]:
    """
    Örnek backtest stratejisi - Gerçek implementasyon strateji modüllerini kullanır
    """
    trades = []
    
    for symbol, df in data.items():
        if len(df) < 50:
            continue
        
        # Basit SuperTrend backtest
        close = df['close'].values
        high = df['high'].values
        low = df['low'].values
        
        # SuperTrend hesapla
        period = config.get("supertrend_params", {}).get("atr_period", 10)
        mult = config.get("supertrend_params", {}).get("multiplier", 3.0)
        
        tr1 = np.maximum(high - low, np.abs(high - np.roll(close, 1)))
        tr1[0] = high[0] - low[0]
        tr2 = np.abs(high - np.roll(close, 1))
        tr3 = np.abs(low - np.roll(close, 1))
        tr = np.maximum(np.maximum(tr1, tr2), tr3)
        atr = pd.Series(tr).ewm(alpha=1/period, adjust=False).mean().values
        
        hl_avg = (high + low) / 2
        upper = hl_avg + mult * atr
        lower = hl_avg - mult * atr
        
        trend = np.ones(len(close))
        for i in range(1, len(close)):
            if close[i] > upper[i-1]:
                trend[i] = 1
            elif close[i] < lower[i-1]:
                trend[i] = -1
            else:
                trend[i] = trend[i-1]
        
        # Trade simülasyonu
        in_position = False
        entry_price = 0
        entry_time = None
        qty = 0
        
        for i in range(1, len(df)):
            if not in_position and trend[i] == 1 and trend[i-1] == -1:
                # Long giriş
                entry_price = close[i]
                entry_time = df['timestamp'].iloc[i]
                in_position = True
                qty = (initial_equity * 0.02) / entry_price  # %2 pozisyon
            
            elif in_position and trend[i] == -1 and trend[i-1] == 1:
                # Çıkış
                exit_price = close[i]
                exit_time = df['timestamp'].iloc[i]
                pnl_pct = (exit_price - entry_price) / entry_price * 100
                pnl_usdt = qty * (exit_price - entry_price)
                fees = (entry_price + exit_price) * qty * 0.001
                
                trades.append(Trade(
                    symbol=symbol,
                    strategy="supertrend",
                    entry_time=entry_time,
                    entry_price=entry_price,
                    qty=qty,
                    exit_time=exit_time,
                    exit_price=exit_price,
                    exit_reason="trend_flip",
                    pnl_pct=pnl_pct,
                    pnl_usdt=pnl_usdt - fees,
                    hold_days=(exit_time - entry_time).days,
                    fees_usdt=fees,
                ))
                in_position = False
    
    return trades


# ──────────────────────────────────────────────────────────────
# RAPOR OLUŞTURUCU
# ──────────────────────────────────────────────────────────────

class BacktestReporter:
    """Backtest sonuçlarını raporla"""
    
    @staticmethod
    def print_summary(result: BacktestResult):
        print(f"\n{'='*60}")
        print(f"BACKTEST SONUÇLARI: {result.config_name}")
        print(f"{'='*60}")
        print(f"Dönem: {result.start_date[:10]} - {result.end_date[:10]}")
        print(f"Başlangıç Sermaye: ${result.initial_equity:,.2f}")
        print(f"Bitiş Sermaye:     ${result.final_equity:,.2f}")
        print(f"Toplam Getiri:     %{result.total_return_pct:.2f}")
        print(f"Yıllık Getiri:     %{result.annualized_return_pct:.2f}")
        print(f"Max Drawdown:      %{result.max_drawdown_pct:.2f} ({result.max_drawdown_duration_days}g)")
        print(f"Sharpe Ratio:      {result.sharpe_ratio:.2f}")
        print(f"Sortino Ratio:     {result.sortino_ratio:.2f}")
        print(f"Calmar Ratio:      {result.calmar_ratio:.2f}")
        print(f"Win Rate:          %{result.win_rate:.1f}")
        print(f"Profit Factor:     {result.profit_factor:.2f}")
        print(f"Avg Win:           %{result.avg_win_pct:.2f}")
        print(f"Avg Loss:          %{result.avg_loss_pct:.2f}")
        print(f"Toplam Trade:      {result.total_trades}")
        print(f"Ort. Tutma Süresi: {result.avg_hold_days:.1f}g")
        print(f"Max Eşzamanlı:     {result.max_concurrent_positions}")
        print(f"VaR %95:           %{result.var_95:.2f}")
        print(f"CVaR %95:          %{result.cvar_95:.2f}")
        print(f"Skewness:          {result.skewness:.2f}")
        print(f"Kurtosis:          {result.kurtosis:.2f}")
        print(f"Tail Ratio:        {result.tail_ratio:.2f}")
    
    @staticmethod
    def print_monte_carlo(results: Dict):
        print(f"\n{'='*60}")
        print(f"MONTE CARLO SİMÜLASYONU")
        print(f"{'='*60}")
        print(f"Simülasyon Sayısı: {results.get('n_simulations', 'N/A')}")
        print(f"Beklenen Getiri:   %{results['expected_return']:.2f}")
        print(f"Beklenen Max DD:   %{results['expected_max_dd']:.2f}")
        print(f"Ruin Olasılığı:    %{results['ruin_probability']:.1f}")
        print(f"Kâr Olasılığı:     %{results['profit_probability']:.1f}")
        print(f"\nPercentile (Final Equity):")
        p = results['percentiles']
        print(f"  %5:  ${p['equity_5']:,.0f}")
        print(f"  %25: ${p['equity_25']:,.0f}")
        print(f"  %50: ${p['equity_50']:,.0f}")
        print(f"  %75: ${p['equity_75']:,.0f}")
        print(f"  %95: ${p['equity_95']:,.0f}")
        print(f"\nPercentile (Max Drawdown):")
        print(f"  %5:  %{p['dd_5']:.1f}")
        print(f"  %50: %{p['dd_50']:.1f}")
        print(f"  %95: %{p['dd_95']:.1f}")


# ──────────────────────────────────────────────────────────────
# TEST / DEMO
# ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
    
    # DataLoader
    loader = DataLoader(data_dir="data")
    
    # Walk-forward backtest
    wf = WalkForwardBacktest(
        strategy_func=example_strategy_backtest,
        data_loader=loader,
        train_window_days=90,
        test_window_days=30,
        step_days=30,
        initial_equity=10000,
    )
    
    # Test çalıştır
    results = wf.run(["BTCUSDT"], "2023-01-01", "2024-01-01")
    
    print(f"\nToplam pencere: {len(results)}")
    
    for r in results:
        BacktestReporter.print_summary(r)
    
    print(f"\nÖzet: {wf.get_summary()}")
    
    # Monte Carlo (ilk pencere trade'leriyle)
    if results and results[0].trades:
        mc = MonteCarloSimulator(results[0].trades, 10000, n_simulations=500)
        mc_results = mc.run()
        BacktestReporter.print_monte_carlo(mc_results)
    
    print("\n✅ Backtest test tamamlandı")