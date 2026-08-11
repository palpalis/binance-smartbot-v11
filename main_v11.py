#!/usr/bin/env python3
"""
main_v11.py — SMART BOT v11.0 HYBRID
Ana bot: Risk Engine + Regime Classifier + 4 Strateji + Smart DCA + Param Optimizer
Tüm modülleri birleştiren, hibrit karar mekanizmasıyla çalışan ana döngü.
"""

from __future__ import annotations
import time
import json
import logging
import logging.handlers
import os
import sys
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any
from dataclasses import asdict

# Mevcut modüller
import config
from binance_client import BinanceConnector

# Yeni modüller
from risk_engine import RiskEngine, PortfolioState, Position, PortfolioManager, CircuitBreaker, load_risk_state, save_risk_state
from regime_classifier import RegimeManager, MarketRegime
from smart_dca import DCAPortfolioManager, create_dca_configs_from_json, DCAConfig
from strategy_trend import TrendPortfolioManager, TrendConfig
from strategy_meanrev import MeanRevPortfolioManager, MeanRevConfig
from strategy_breakout import BreakoutPortfolioManager, BreakoutConfig
from param_optimizer import ParamOptimizer
from metrics import MetricsCollector, init_metrics, get_metrics

# ──────────────────────────────────────────────────────────────
# LOGGING
# ──────────────────────────────────────────────────────────────

LOG_DIR = "logs"
os.makedirs(LOG_DIR, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    handlers=[
        logging.handlers.RotatingFileHandler(
            os.path.join(LOG_DIR, "smart_bot.log"), 
            maxBytes=10*1024*1024, backupCount=5
        ),
        logging.StreamHandler(sys.stdout)
    ]
)

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────
# ANA BOT SINIFI
# ──────────────────────────────────────────────────────────────

class SmartBot:
    """
    Hibrit Akıllı Ticaret Botu v11.0
    
    Mimarisi:
    - Katman 1: Güvenlik Devreleri (RiskEngine.circuit_breakers)
    - Katman 2: Portföy Yönetimi (PortfolioManager)
    - Katman 3: Risk Mühendisliği (RiskEngine.position_sizing, stops)
    - Katman 4: Strateji Motorları (DCA, Trend, MeanRev, Breakout)
    - Katman 5: AI Danışman (RegimeManager + ParamOptimizer)
    """
    
    def __init__(self):
        logger.info("=" * 60)
        logger.info("🤖 SMART BOT v11.0 HYBRID BAŞLATILIYOR")
        logger.info("=" * 60)
        
        # ─── TEMEL BİLEŞENLER ───
        self.connector = BinanceConnector()
        self.running = False
        self.consecutive_errors = 0
        self.max_consecutive_errors = 5
        
        # ─── KATMAN 1-3: RİSK MOTORU ───
        self.risk = RiskEngine()
        self.portfolio = PortfolioState()
        self.portfolio_mgr = PortfolioManager(self.risk)
        
        # ─── KATMAN 5.1: REJİM SINIFLANDIRICI ───
        self.regime = RegimeManager(use_ml=True, model_path=".")
        
        # ─── KATMAN 4: STRATEJİ MOTORLARI ───
        self.dca_mgr = DCAPortfolioManager(self.connector, self.risk)
        self.trend_mgr = TrendPortfolioManager(self.connector, self.risk, self.regime)
        self.meanrev_mgr = MeanRevPortfolioManager(self.connector, self.risk, self.regime)
        self.breakout_mgr = BreakoutPortfolioManager(self.connector, self.risk, self.regime)
        
        # ─── KATMAN 5.2: PARAMETRE OPTİMİZASYONU ───
        self.param_optimizer = ParamOptimizer(
            backtest_func=self._run_backtest,
            config_template=self._get_base_config(),
            risk_engine=self.risk,
            regime_manager=self.regime,
            binance_connector=self.connector,
        )
        
        # ─── STATE ───
        self.state_file = "smart_bot_state.json"
        self.klines_cache: Dict[str, Any] = {}
        self.last_klines_update = 0
        self.klines_update_interval = 300  # 5 dakika
        
        # ─── PERFORMANS TAKİP ───
        self.daily_stats = {
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "pnl_usdt": 0.0,
            "start_equity": 0.0,
        }
        
        # Başlangıç equtiy
        self._update_portfolio_equity()
        self.daily_stats["start_equity"] = self.portfolio.total_equity
        
        # State yükle
        self._load_all_state()
        
        # Strateji konfigürasyonlarını yükle
        self._setup_strategies()
        
        # Metrics collector başlat
        self.metrics = init_metrics(9091)
        
        # Başlangıç mesajı
        self.send_telegram(
            "🤖 <b>SMART BOT v11.0 HYBRID BAŞLATILDI</b>\n"
            f"Sermaye: ${self.portfolio.total_equity:,.2f}\n"
            f"Rejim: {self.regime.current_regime.value}\n"
            f"Modüller: DCA✓ Trend✓ MeanRev✓ Breakout✓\n"
            f"Risk: Kelly/4, Circuit Breakers AKTİF"
        )
        
        logger.info("✅ SmartBot başlatma tamamlandı")
    
    # ──────────────────────────────────────────────────────────
    # KURULUM
    # ──────────────────────────────────────────────────────────
    
    def _get_base_config(self) -> Dict:
        """Temel config şablonu (param_optimizer için)"""
        return {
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
            "dca_ichimoku_filter": True,
        }
    
    def _setup_strategies(self):
        """Config.json'dan strateji konfigürasyonlarını yükle"""
        cfg = config.load_config("config.json") if os.path.exists("config.json") else {}
        
        # DCA Coins
        dca_configs = create_dca_configs_from_json(cfg)
        for dc in dca_configs:
            self.dca_mgr.add_coin(dc)
        
        # Trading Coins - Trend
        trading_coins = cfg.get("trading_coins", [])
        for symbol in trading_coins:
            # Trend
            trend_cfg = TrendConfig(
                symbol=symbol,
                st_period=cfg.get("supertrend_params", {}).get("atr_period", 10),
                st_multiplier=cfg.get("supertrend_params", {}).get("multiplier", 3.0),
                adx_threshold=25,
                enable_pyramiding=True,
                pyramid_trigger_pct=5.0,
                pyramid_max_additions=2,
            )
            self.trend_mgr.add_symbol(trend_cfg)
            
            # MeanRev
            meanrev_cfg = MeanRevConfig(
                symbol=symbol,
                rsi_oversold=30,
                rsi_overbought=70,
                bb_period=20,
                bb_std=2.0,
                time_stop_days=10,
            )
            self.meanrev_mgr.add_symbol(meanrev_cfg)
            
            # Breakout
            breakout_cfg = BreakoutConfig(
                symbol=symbol,
                dc_period=20,
                vol_confirm_mult=2.0,
                wait_for_retest=True,
                target_pct=15,
                hard_stop_pct=5,
            )
            self.breakout_mgr.add_symbol(breakout_cfg)
        
        logger.info(f"Stratejiler yüklendi: DCA={len(dca_configs)}, "
                   f"Trend={len(trading_coins)}, MeanRev={len(trading_coins)}, Breakout={len(trading_coins)}")
    
    # ──────────────────────────────────────────────────────────
    # STATE YÖNETİMİ
    # ──────────────────────────────────────────────────────────
    
    def _load_all_state(self):
        """Tüm modüllerin state'ini yükle"""
        # Risk & Portfolio
        load_risk_state(self.risk, self.portfolio, self.portfolio_mgr)
        
        # Stratejiler (her biri kendi state dosyasını yükler)
        # zaten _setup_strategies içinde load_state çağrılıyor
        
        logger.info("📂 Tüm state'ler yüklendi")
    
    def _save_all_state(self):
        """Tüm state'leri kaydet"""
        # Portfolio equity güncelle
        self._update_portfolio_equity()
        
        # Risk & Portfolio
        save_risk_state(self.risk, self.portfolio, self.portfolio_mgr)
        
        # Bot state
        bot_state = {
            "last_update": datetime.now().isoformat(),
            "running": self.running,
            "consecutive_errors": self.consecutive_errors,
            "daily_stats": self.daily_stats,
            "current_regime": self.regime.current_regime.value,
            "regime_probs": self.regime.regime_probs,
        }
        try:
            with open(self.state_file, 'w') as f:
                json.dump(bot_state, f, indent=2, default=str)
        except Exception as e:
            logger.error(f"Bot state kaydetme hatası: {e}")
        
        logger.debug("💾 Tüm state'ler kaydedildi")
    
    def _update_portfolio_equity(self):
        """Portföy toplam sermayesini güncelle"""
        usdt_balance = self.connector.get_account_balance('USDT')
        self.portfolio.cash_usdt = usdt_balance
        
        total_value = usdt_balance
        
        # Açık pozisyonları topla (tüm stratejilerden)
        all_positions = {}
        
        for mgr in [self.trend_mgr, self.meanrev_mgr, self.breakout_mgr]:
            for symbol, strat in mgr.strategies.items():
                if strat.position.is_active:
                    price = self.connector.get_current_price(symbol)
                    if price:
                        all_positions[symbol] = Position(
                            symbol=symbol,
                            qty=strat.position.total_qty if hasattr(strat.position, 'total_qty') else strat.position.qty,
                            entry_price=strat.position.avg_entry_price if hasattr(strat.position, 'avg_entry_price') else strat.position.entry_price,
                            entry_time=strat.position.entry_time,
                            current_price=price,
                            peak_price=strat.position.peak_price,
                            stop_price=strat.position.hard_stop,
                            trailing_stop=strat.position.trailing_stop,
                            strategy=strat.position.strategy,
                            unrealized_pnl_pct=(price - (strat.position.avg_entry_price if hasattr(strat.position, 'avg_entry_price') else strat.position.entry_price)) / (strat.position.avg_entry_price if hasattr(strat.position, 'avg_entry_price') else strat.position.entry_price) * 100,
                            atr_pct=0.02,
                        )
                        total_value += strat.position.qty * price
        
        # DCA pozisyonları
        for symbol, bot in self.dca_mgr.dca_bots.items():
            if bot.position.total_qty > 0:
                price = self.connector.get_current_price(symbol)
                if price:
                    all_positions[symbol] = Position(
                        symbol=symbol,
                        qty=bot.position.total_qty,
                        entry_price=bot.position.avg_price,
                        entry_time=bot.position.last_buy_time,
                        current_price=price,
                        strategy="dca",
                        unrealized_pnl_pct=(price - bot.position.avg_price) / bot.position.avg_price * 100,
                        atr_pct=0.02,
                    )
                    total_value += bot.position.total_qty * price
        
        self.portfolio.positions = all_positions
        self.portfolio.total_equity = total_value
        
        # Peak equity
        if total_value > self.portfolio.peak_equity:
            self.portfolio.peak_equity = total_value
        
        # Drawdown
        if self.portfolio.peak_equity > 0:
            self.portfolio.max_drawdown_pct = (total_value - self.portfolio.peak_equity) / self.portfolio.peak_equity * 100
        
        # Portfolio heat
        self.portfolio.portfolio_heat = self.risk.calculate_portfolio_heat(self.portfolio)
        
        # Rejim
        self.portfolio.regime = self.regime.current_regime.value
        self.portfolio.last_update = datetime.now()
    
    # ──────────────────────────────────────────────────────────
    # VERİ YÖNETİMİ
    # ──────────────────────────────────────────────────────────
    
    def _fetch_all_klines(self) -> Dict[str, Any]:
        """Tüm gerekli semboller için kline verisi çek (cache'li)"""
        now = time.time()
        if now - self.last_klines_update < self.klines_update_interval and self.klines_cache:
            return self.klines_cache
        
        # Sembol listesi topla
        symbols = set()
        symbols.update(self.dca_mgr.dca_bots.keys())
        symbols.update(self.trend_mgr.strategies.keys())
        symbols.update(self.meanrev_mgr.strategies.keys())
        symbols.update(self.breakout_mgr.strategies.keys())
        
        klines = {}
        for symbol in symbols:
            try:
                # 4h mumlar - 200 bar yeterli
                data = self.connector.get_klines(symbol, '4h', 200)
                if data:
                    df = self._klines_to_dataframe(data)
                    klines[symbol] = df
            except Exception as e:
                logger.warning(f"Kline çekme hatası {symbol}: {e}")
        
        self.klines_cache = klines
        self.last_klines_update = now
        return klines
    
    @staticmethod
    def _klines_to_dataframe(klines) -> Any:
        import pandas as pd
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
    
    # ──────────────────────────────────────────────────────────
    # ANA DÖNGÜ ADIMLARI
    # ──────────────────────────────────────────────────────────
    
    def step_regime_update(self):
        """Adım 1: Rejim güncelle"""
        klines = self._fetch_all_klines()
        if not klines:
            return
        
        # Ana sembol (BTCUSDT veya ilk olan) için rejim hesapla
        main_symbol = "BTCUSDT" if "BTCUSDT" in klines else list(klines.keys())[0]
        df = klines[main_symbol]
        
        # Önceki rejim kaydet
        prev_regime = self.regime.current_regime.value
        
        regime = self.regime.update(df)
        regime_info = self.regime.get_regime_info()
        
        # Rejim mapping
        regime_map = {
            "UNKNOWN": 0, "BEAR_TREND": 1, "WEAK_TREND": 2,
            "SIDEWAYS_LOW_VOL": 3, "SIDEWAYS_HIGH_VOL": 4,
            "BULL_TREND": 5, "HIGH_VOL": 6, "CRASH_RECOVERY": 7
        }
        
        logger.info(f"📊 Rejim: {regime.value} | Güven: {regime_info['confidence']:.1%} | "
                   f"Bias: {regime_info['position_bias']} | Risk Mult: {regime_info['risk_multiplier']}")
        
        # Metrics
        self.metrics.update_regime(
            regime_map.get(regime.value, 0),
            regime_info['confidence'],
            prev_regime,
            regime.value
        )
        
        # Rejim bilgisi portföy state'ine
        self.portfolio.regime = regime.value
    
    def step_risk_check(self) -> bool:
        """Adım 2: Güvenlik devreleri kontrolü"""
        should_stop, triggered = self.risk.check_all_circuits(self.portfolio)
        
        # Metrics: circuit breaker status
        breaker_status = {b.value: self.risk.circuit_state.is_triggered(b) 
                         for b in self.risk.circuit_state.triggered.keys()}
        self.metrics.update_circuit_breakers(breaker_status)
        
        if should_stop:
            msg = "🚨 <b>GÜVENLİK DEVRESİ TETİKLENDİ</b>\n" + "\n".join(f"• {t}" for t in triggered)
            self.send_telegram(msg)
            logger.critical(f"Circuit breakers triggered: {triggered}")
            return False
        
        return True
    
    def step_bnb_fuel(self):
        """Adım 3: BNB yakıt kontrolü"""
        if config.AUTO_BNB_ENABLED:
            try:
                # Basit BNB kontrolü (risk_engine'de değil, ayrı)
                bnb_balance = self.connector.get_account_balance('BNB')
                if bnb_balance < config.AUTO_BNB_THRESHOLD:
                    usdt_balance = self.connector.get_account_balance('USDT')
                    if usdt_balance > config.AUTO_BNB_AMOUNT_USDT:
                        bnb_price = self.connector.get_current_price('BNBUSDT')
                        if bnb_price:
                            qty = config.AUTO_BNB_AMOUNT_USDT / bnb_price
                            qty = self.connector.round_quantity('BNBUSDT', qty)
                            if qty > 0:
                                order = self.connector.place_buy_order('BNBUSDT', qty)
                                if order:
                                    self.send_telegram(f"🟡 BNB takviyesi: {qty} BNB @ ${bnb_price:.2f}")
            except Exception as e:
                logger.error(f"BNB fuel error: {e}")
    
    def step_dca(self):
        """Adım 4: Smart DCA çalıştır"""
        if not config.MODULES.get("dca", True):
            return
        
        klines = self._fetch_all_klines()
        equity = self.portfolio.total_equity
        
        results = self.dca_mgr.run_all(klines)
        
        for r in results:
            self.daily_stats["trades"] += 1
            self.daily_stats["pnl_usdt"] -= r["spent"]  # Nakit çıkışı
            self.send_telegram(
                f"🟢 <b>SMART DCA ALIM</b> {r['symbol']}\n"
                f"Miktar: {r['qty']:.6f}\n"
                f"Fiyat: ${r['price']:.2f}\n"
                f"Harcanan: ${r['spent']:.2f}\n"
                f"Ort. Maliyet: ${r['avg_price']:.2f}\n"
                f"Sebep: {r['analysis']['buy_reason']}"
            )
    
    def step_trend(self):
        """Adım 5: Trend Following çalıştır"""
        if not config.MODULES.get("trading", True):
            return
        
        klines = self._fetch_all_klines()
        equity = self.portfolio.total_equity
        
        results = self.trend_mgr.run_all(klines, equity)
        
        for r in results:
            self.daily_stats["trades"] += 1
            if r["action"] == "entry":
                self.daily_stats["pnl_usdt"] -= r["spent"]
                self.send_telegram(
                    f"🟢 <b>TREND GİRİŞ</b> {r['symbol']}\n"
                    f"Miktar: {r['qty']:.6f} @ ${r['price']:.2f}\n"
                    f"Stop: ${r['stops']['hard']:.2f} / ${r['stops']['trail']:.2f}\n"
                    f"ADX: {r['analysis']['indicators']['adx']:.1f}"
                )
            elif r["action"] == "pyramid":
                self.daily_stats["pnl_usdt"] -= r["spent"]
                self.send_telegram(
                    f"📈 <b>TREND PYRAMID L{r['level']}</b> {r['symbol']}\n"
                    f"Miktar: {r['qty']:.6f} @ ${r['price']:.2f}\n"
                    f"Yeni Ort: ${r['new_avg']:.2f}"
                )
            elif r["action"] == "exit":
                pnl = r["pnl_usdt"]
                if pnl > 0:
                    self.daily_stats["wins"] += 1
                else:
                    self.daily_stats["losses"] += 1
                self.daily_stats["pnl_usdt"] += pnl
                emoji = "🟢" if pnl > 0 else "🔴"
                self.send_telegram(
                    f"{emoji} <b>TREND ÇIKIŞ</b> {r['symbol']}\n"
                    f"Sebep: {r['reason']}\n"
                    f"Giriş: ${r['entry_price']:.2f} -> Çıkış: ${r['exit_price']:.2f}\n"
                    f"K/Z: %{r['pnl_pct']:.2f} (${pnl:.2f})\n"
                    f"Pyramid: {r['pyramid_count']}x | Süre: {r['hold_days']}g"
                )
    
    def step_meanrev(self):
        """Adım 6: Mean Reversion çalıştır"""
        if not config.MODULES.get("trading", True):
            return
        
        klines = self._fetch_all_klines()
        equity = self.portfolio.total_equity
        
        results = self.meanrev_mgr.run_all(klines, equity)
        
        for r in results:
            self.daily_stats["trades"] += 1
            if r["action"] == "entry":
                self.daily_stats["pnl_usdt"] -= r["spent"]
                self.send_telegram(
                    f"🟢 <b>MEANREV GİRİŞ</b> {r['symbol']}\n"
                    f"Miktar: {r['qty']:.6f} @ ${r['price']:.2f}\n"
                    f"RSI: {r['analysis']['indicators']['rsi']:.1f}\n"
                    f"BB Pos: {r['analysis']['indicators']['bb_position']:.2f}"
                )
            elif r["action"] == "exit":
                pnl = r["pnl_usdt"]
                if pnl > 0:
                    self.daily_stats["wins"] += 1
                else:
                    self.daily_stats["losses"] += 1
                self.daily_stats["pnl_usdt"] += pnl
                emoji = "🟢" if pnl > 0 else "🔴"
                self.send_telegram(
                    f"{emoji} <b>MEANREV ÇIKIŞ</b> {r['symbol']}\n"
                    f"Sebep: {r['reason']}\n"
                    f"K/Z: %{r['pnl_pct']:.2f} (${pnl:.2f})\n"
                    f"Süre: {r['hold_days']}g"
                )
    
    def step_breakout(self):
        """Adım 7: Breakout çalıştır"""
        if not config.MODULES.get("trading", True):
            return
        
        klines = self._fetch_all_klines()
        equity = self.portfolio.total_equity
        
        results = self.breakout_mgr.run_all(klines, equity)
        
        for r in results:
            self.daily_stats["trades"] += 1
            if r["action"] == "entry":
                self.daily_stats["pnl_usdt"] -= r["spent"]
                self.send_telegram(
                    f"🟢 <b>BREAKOUT GİRİŞ</b> {r['symbol']}\n"
                    f"Miktar: {r['qty']:.6f} @ ${r['price']:.2f}\n"
                    f"Breakout: ${r['stops']['hard']:.2f}\n"
                    f"Target: ${r['stops']['target']:.2f}"
                )
            elif r["action"] == "exit":
                pnl = r["pnl_usdt"]
                if pnl > 0:
                    self.daily_stats["wins"] += 1
                else:
                    self.daily_stats["losses"] += 1
                self.daily_stats["pnl_usdt"] += pnl
                emoji = "🟢" if pnl > 0 else "🔴"
                self.send_telegram(
                    f"{emoji} <b>BREAKOUT ÇIKIŞ</b> {r['symbol']}\n"
                    f"Sebep: {r['reason']}\n"
                    f"K/Z: %{r['pnl_pct']:.2f} (${pnl:.2f})\n"
                    f"Süre: {r['hold_days']}g"
                )
    
    def step_param_optimization(self):
        """Adım 8: Günlük parametre optimizasyonu (belirli saatlerde)"""
        now = datetime.now()
        # Her gün 03:00 UTC'de çalıştır (düşük likidite saati)
        if now.hour == 3 and now.minute < 10:
            logger.info("⏰ Günlük parametre optimizasyonu başlatılıyor...")
            try:
                result = self.param_optimizer.schedule_daily_optimization()
                self.send_telegram(
                    f"🔧 <b>GÜNLÜK OPTİMİZASYON</b>\n"
                    f"En iyi skor: {result.get('best_value', 0):.2f}\n"
                    f"Deneme: {result.get('n_trials', 0)}"
                )
            except Exception as e:
                logger.error(f"Günlük optimizasyon hatası: {e}")
    
    def step_compound(self):
        """Adım 9: Aylık bileşik büyüme (ayın 1'i)"""
        now = datetime.now()
        if now.day == 1 and now.hour == 4 and now.minute < 10:
            logger.info("📈 Aylık compound işlemi...")
            result = self.portfolio_mgr.monthly_compound(self.portfolio, {
                "compound_reinvest_pct": 0.50,
                "compound_dca_boost_pct": 0.30,
                "compound_withdraw_pct": 0.20,
            })
            if result.get("compounded", 0) > 0:
                self.send_telegram(
                    f"📈 <b>AYLIK COMPOUND</b>\n"
                    f"Kâr: ${result['log']['monthly_profit']:.2f}\n"
                    f"Trading'e: ${result['reinvest']:.2f}\n"
                    f"DCA'ya: ${result['dca_boost']:.2f}\n"
                    f"Çekilebilir: ${result['withdraw']:.2f}"
                )
    
    def step_daily_report(self):
        """Adım 10: Günlük rapor (gece yarısı)"""
        now = datetime.now()
        if now.hour == 0 and now.minute < 5:
            self._send_daily_report()
            # Günlük sayaçları sıfırla
            self.daily_stats = {
                "trades": 0, "wins": 0, "losses": 0, "pnl_usdt": 0.0,
                "start_equity": self.portfolio.total_equity,
            }
    
    def _send_daily_report(self):
        """Günlük özet rapor"""
        equity = self.portfolio.total_equity
        start = self.daily_stats["start_equity"]
        daily_pnl = equity - start + self.daily_stats["pnl_usdt"]
        daily_pct = daily_pnl / start * 100 if start > 0 else 0
        
        regime_info = self.regime.get_regime_info()
        
        msg = (
            f"📊 <b>GÜNLÜK RAPOR</b> {datetime.now().strftime('%Y-%m-%d')}\n"
            f"Sermaye: ${equity:,.2f} ({daily_pct:+.2f}%)\n"
            f"Günlük K/Z: ${daily_pnl:+.2f}\n"
            f"İşlemler: {self.daily_stats['trades']} (W:{self.daily_stats['wins']} L:{self.daily_stats['losses']})\n"
            f"Rejim: {regime_info['regime']} ({regime_info['confidence']:.0%})\n"
            f"Portföy Isısı: {self.portfolio.portfolio_heat:.1%}\n"
            f"Max DD: {self.portfolio.max_drawdown_pct:.1f}%\n"
            f"Nakit: ${self.portfolio.cash_usdt:,.2f} ({self.portfolio.cash_usdt/equity:.1%})"
        )
        self.send_telegram(msg)
    
    # ──────────────────────────────────────────────────────────
    # TELEGRAM
    # ──────────────────────────────────────────────────────────
    
    def send_telegram(self, message: str):
        if not config.TELEGRAM_ENABLED:
            return
        try:
            import requests
            url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
            data = {"chat_id": config.TELEGRAM_CHAT_ID, "text": message, "parse_mode": "HTML"}
            requests.post(url, data=data, timeout=5)
        except Exception as e:
            logger.error(f"Telegram hatası: {e}")
    
    # ──────────────────────────────────────────────────────────
    # BACKTEST (ParamOptimizer için)
    # ──────────────────────────────────────────────────────────
    
    def _run_backtest(self, config: Dict) -> Dict:
        """Basit backtest wrapper - param_optimizer tarafından çağrılır"""
        # Bu fonksiyon param_optimizer'a geçilir
        # Gerçek implementasyon backtest_full.py veya benzeri kullanır
        # Şimdilik dummy döndür
        return {
            "sharpe_ratio": 1.5,
            "max_drawdown_pct": 10,
            "win_rate": 58,
            "profit_factor": 1.8,
            "total_trades": 50,
            "avg_hold_days": 10,
            "calmar_ratio": 1.2,
        }
    
    # ──────────────────────────────────────────────────────────
    # ANA DÖNGÜ
    # ──────────────────────────────────────────────────────────
    
    def run(self):
        """Ana döngü"""
        self.running = True
        logger.info("🔄 Ana döngü başlatıldı")
        
        scan_interval = config.BOT_SETTINGS.get('scan_interval_seconds', 300)  # 5 dakika
        
        while self.running:
            loop_start = time.time()
            
            try:
                # 1. Rejim güncelle
                self.step_regime_update()
                
                # 2. Güvenlik devreleri
                if not self.step_risk_check():
                    logger.critical("Güvenlik devresi tetiklendi - bot durduruluyor")
                    self.send_telegram("⛔ <b>BOT DURDURULDU</b> - Güvenlik devresi tetiklendi")
                    break
                
                # 3. BNB yakıt
                self.step_bnb_fuel()
                
                # 4. DCA
                self.step_dca()
                
                # 5. Trend Following
                self.step_trend()
                
                # 6. Mean Reversion
                self.step_meanrev()
                
                # 7. Breakout
                self.step_breakout()
                
                # 8. Parametre optimizasyonu (günlük)
                self.step_param_optimization()
                
                # 9. Compound (aylık)
                self.step_compound()
                
                # 10. Günlük rapor
                self.step_daily_report()
                
                # State kaydet
                self._save_all_state()
                
                self.consecutive_errors = 0
                
            except Exception as e:
                self.consecutive_errors += 1
                logger.error(f"Döngü hatası ({self.consecutive_errors}): {e}", exc_info=True)
                
                # Metrics: error
                self.metrics.record_error("main_loop", type(e).__name__)
                
                if self.consecutive_errors >= self.max_consecutive_errors:
                    self.send_telegram(f"⚠️ <b>KRİTİK HATA</b>: {self.consecutive_errors} ardışık hata - Bot durduruluyor")
                    break
                
                time.sleep(60)  # Hata durumunda 1 dk bekle
                continue
            
            # Metrics: loop duration
            elapsed = time.time() - loop_start
            self.metrics.record_loop_duration(elapsed)
            
            # Metrics: portfolio update
            self._update_portfolio_equity()
            positions_by_strat = {}
            for mgr in [self.trend_mgr, self.meanrev_mgr, self.breakout_mgr, self.dca_mgr]:
                if hasattr(mgr, 'strategies'):
                    for s in mgr.strategies.values():
                        if s.position.is_active:
                            strat = s.position.strategy
                            positions_by_strat[strat] = positions_by_strat.get(strat, 0) + 1
                elif hasattr(mgr, 'dca_bots'):
                    for s in mgr.dca_bots.values():
                        if s.position.total_qty > 0:
                            positions_by_strat["dca"] = positions_by_strat.get("dca", 0) + 1
            
            self.metrics.update_portfolio(
                equity=self.portfolio.total_equity,
                cash=self.portfolio.cash_usdt,
                positions=positions_by_strat,
                heat=self.portfolio.portfolio_heat,
                drawdown=abs(self.portfolio.max_drawdown_pct),
                daily_pnl=self.daily_stats["pnl_usdt"] / self.daily_stats["start_equity"] * 100 if self.daily_stats["start_equity"] > 0 else 0
            )
            
            # Metrics: uptime
            self.metrics.update_uptime()
            
            sleep_time = max(1, scan_interval - elapsed)
            time.sleep(sleep_time)
        
        self.running = False
        logger.info("🛑 Bot durduruldu")
        self.send_telegram("🛑 <b>BOT DURDURULDU</b>")


# ──────────────────────────────────────────────────────────────
# ENTRY POINT
# ──────────────────────────────────────────────────────────────

def main():
    """Ana giriş noktası"""
    try:
        bot = SmartBot()
        bot.run()
    except KeyboardInterrupt:
        logger.info("Kullanıcı tarafından durduruldu")
    except Exception as e:
        logger.critical(f"Başlatma hatası: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()