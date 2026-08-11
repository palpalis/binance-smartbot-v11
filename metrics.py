# Prometheus metrics for Smart Bot v11.0
from prometheus_client import Counter, Gauge, Histogram, Summary, CollectorRegistry, start_http_server
from typing import Dict
import threading
import time

# Registry
registry = CollectorRegistry()

# ──────────────────────────────────────────────────────────────
# METRICS
# ──────────────────────────────────────────────────────────────

# Trade metrics
trades_total = Counter(
    'smartbot_trades_total',
    'Total number of trades',
    ['symbol', 'strategy', 'action', 'result'],  # result: win/loss
    registry=registry
)

trade_pnl_usdt = Histogram(
    'smartbot_trade_pnl_usdt',
    'Trade PnL in USDT',
    ['symbol', 'strategy'],
    buckets=[-1000, -500, -100, -50, -10, -5, -1, 0, 1, 5, 10, 50, 100, 500, 1000],
    registry=registry
)

trade_pnl_pct = Histogram(
    'smartbot_trade_pnl_pct',
    'Trade PnL percentage',
    ['symbol', 'strategy'],
    buckets=[-50, -20, -10, -5, -2, -1, -0.5, 0, 0.5, 1, 2, 5, 10, 20, 50],
    registry=registry
)

trade_hold_time = Histogram(
    'smartbot_trade_hold_time_seconds',
    'Trade hold time in seconds',
    ['symbol', 'strategy'],
    buckets=[300, 3600, 86400, 604800, 2592000],  # 5m, 1h, 1d, 1w, 1m
    registry=registry
)

# Portfolio metrics
portfolio_equity = Gauge(
    'smartbot_portfolio_equity_usdt',
    'Total portfolio equity in USDT',
    registry=registry
)

portfolio_cash = Gauge(
    'smartbot_portfolio_cash_usdt',
    'Cash reserves in USDT',
    registry=registry
)

portfolio_positions = Gauge(
    'smartbot_portfolio_positions',
    'Number of open positions',
    ['strategy'],
    registry=registry
)

portfolio_heat = Gauge(
    'smartbot_portfolio_heat',
    'Portfolio heat (0-1)',
    registry=registry
)

portfolio_drawdown = Gauge(
    'smartbot_portfolio_drawdown_pct',
    'Current drawdown from peak',
    registry=registry
)

portfolio_daily_pnl = Gauge(
    'smartbot_portfolio_daily_pnl_pct',
    'Daily PnL percentage',
    registry=registry
)

# Risk metrics
risk_circuit_breaker_active = Gauge(
    'smartbot_risk_circuit_breaker_active',
    'Whether a circuit breaker is active',
    ['breaker_type'],
    registry=registry
)

risk_position_size_usdt = Histogram(
    'smartbot_risk_position_size_usdt',
    'Calculated position size in USDT',
    ['symbol', 'strategy'],
    buckets=[10, 50, 100, 200, 500, 1000, 2000, 5000],
    registry=registry
)

risk_kelly_fraction = Gauge(
    'smartbot_risk_kelly_fraction',
    'Current Kelly fraction used',
    registry=registry
)

# Regime metrics
regime_current = Gauge(
    'smartbot_regime_current',
    'Current market regime (0=UNKNOWN, 1=BEAR, 2=WEAK, 3=SIDE_LOW, 4=SIDE_HIGH, 5=BULL, 6=HIGH_VOL, 7=RECOVERY)',
    registry=registry
)

regime_confidence = Gauge(
    'smartbot_regime_confidence',
    'Confidence in current regime classification',
    registry=registry
)

regime_changes_total = Counter(
    'smartbot_regime_changes_total',
    'Total regime changes',
    ['from_regime', 'to_regime'],
    registry=registry
)

# DCA metrics
dca_buys_total = Counter(
    'smartbot_dca_buys_total',
    'Total DCA buys',
    ['symbol'],
    registry=registry
)

dca_avg_price = Gauge(
    'smartbot_dca_avg_price',
    'DCA average price',
    ['symbol'],
    registry=registry
)

dca_total_invested = Gauge(
    'smartbot_dca_total_invested_usdt',
    'Total invested in DCA',
    ['symbol'],
    registry=registry
)

# Strategy specific metrics
strategy_signals = Counter(
    'smartbot_strategy_signals_total',
    'Strategy signals generated',
    ['symbol', 'strategy', 'signal'],  # signal: buy/sell/hold
    registry=registry
)

strategy_pyramid_level = Gauge(
    'smartbot_strategy_pyramid_level',
    'Current pyramid level for trend strategy',
    ['symbol'],
    registry=registry
)

# API metrics
api_calls_total = Counter(
    'smartbot_api_calls_total',
    'Total API calls',
    ['endpoint', 'status'],  # status: success/error
    registry=registry
)

api_latency = Histogram(
    'smartbot_api_latency_seconds',
    'API call latency',
    ['endpoint'],
    buckets=[0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0],
    registry=registry
)

api_errors_total = Counter(
    'smartbot_api_errors_total',
    'Total API errors',
    ['endpoint', 'error_type'],
    registry=registry
)

# System metrics
bot_uptime = Gauge(
    'smartbot_uptime_seconds',
    'Bot uptime in seconds',
    registry=registry
)

bot_loop_duration = Histogram(
    'smartbot_loop_duration_seconds',
    'Main loop iteration duration',
    buckets=[0.1, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0],
    registry=registry
)

bot_errors_total = Counter(
    'smartbot_errors_total',
    'Total bot errors',
    ['component', 'error_type'],
    registry=registry
)

# Param optimizer metrics
optimizer_trials_total = Counter(
    'smartbot_optimizer_trials_total',
    'Total optimization trials',
    ['study_name', 'status'],  # status: complete/pruned/failed
    registry=registry
)

optimizer_best_score = Gauge(
    'smartbot_optimizer_best_score',
    'Best optimization score',
    ['study_name'],
    registry=registry
)

shadow_tests_total = Counter(
    'smartbot_shadow_tests_total',
    'Total shadow tests',
    ['status'],  # status: running/completed/approved/rejected
    registry=registry
)

# ──────────────────────────────────────────────────────────────
# METRICS HELPER CLASS
# ──────────────────────────────────────────────────────────────

class MetricsCollector:
    """Prometheus metrics collector for Smart Bot"""
    
    def __init__(self, port: int = 9091):
        self.port = port
        self.server_thread = None
        self.start_time = time.time()
    
    def start_server(self):
        """Start Prometheus HTTP server in background"""
        def run():
            start_http_server(self.port, registry=registry)
        
        self.server_thread = threading.Thread(target=run, daemon=True)
        self.server_thread.start()
        print(f"Prometheus metrics server started on port {self.port}")
    
    def update_uptime(self):
        """Update uptime metric"""
        bot_uptime.set(time.time() - self.start_time)
    
    # Trade recording
    def record_trade(self, symbol: str, strategy: str, action: str, 
                     result: str, pnl_usdt: float, pnl_pct: float, hold_seconds: float):
        trades_total.labels(symbol=symbol, strategy=strategy, action=action, result=result).inc()
        trade_pnl_usdt.labels(symbol=symbol, strategy=strategy).observe(pnl_usdt)
        trade_pnl_pct.labels(symbol=symbol, strategy=strategy).observe(pnl_pct)
        trade_hold_time.labels(symbol=symbol, strategy=strategy).observe(hold_seconds)
    
    # Portfolio
    def update_portfolio(self, equity: float, cash: float, positions: Dict[str, int],
                         heat: float, drawdown: float, daily_pnl: float):
        portfolio_equity.set(equity)
        portfolio_cash.set(cash)
        for strat, count in positions.items():
            portfolio_positions.labels(strategy=strat).set(count)
        portfolio_heat.set(heat)
        portfolio_drawdown.set(drawdown)
        portfolio_daily_pnl.set(daily_pnl)
    
    # Risk
    def update_circuit_breakers(self, breakers: Dict[str, bool]):
        for name, active in breakers.items():
            risk_circuit_breaker_active.labels(breaker_type=name).set(1 if active else 0)
    
    def record_position_size(self, symbol: str, strategy: str, size_usdt: float):
        risk_position_size_usdt.labels(symbol=symbol, strategy=strategy).observe(size_usdt)
    
    def update_kelly(self, fraction: float):
        risk_kelly_fraction.set(fraction)
    
    # Regime
    def update_regime(self, regime_idx: int, confidence: float, 
                      prev_regime: str = None, new_regime: str = None):
        regime_current.set(regime_idx)
        regime_confidence.set(confidence)
        if prev_regime and new_regime and prev_regime != new_regime:
            regime_changes_total.labels(from_regime=prev_regime, to_regime=new_regime).inc()
    
    # DCA
    def record_dca_buy(self, symbol: str):
        dca_buys_total.labels(symbol=symbol).inc()
    
    def update_dca(self, symbol: str, avg_price: float, total_invested: float):
        dca_avg_price.labels(symbol=symbol).set(avg_price)
        dca_total_invested.labels(symbol=symbol).set(total_invested)
    
    # Strategy signals
    def record_signal(self, symbol: str, strategy: str, signal: str):
        strategy_signals.labels(symbol=symbol, strategy=strategy, signal=signal).inc()
    
    def update_pyramid(self, symbol: str, level: int):
        strategy_pyramid_level.labels(symbol=symbol).set(level)
    
    # API
    def record_api_call(self, endpoint: str, success: bool, latency: float, error_type: str = None):
        status = "success" if success else "error"
        api_calls_total.labels(endpoint=endpoint, status=status).inc()
        api_latency.labels(endpoint=endpoint).observe(latency)
        if not success and error_type:
            api_errors_total.labels(endpoint=endpoint, error_type=error_type).inc()
    
    # System
    def record_loop_duration(self, duration: float):
        bot_loop_duration.observe(duration)
    
    def record_error(self, component: str, error_type: str):
        bot_errors_total.labels(component=component, error_type=error_type).inc()
    
    # Optimizer
    def record_trial(self, study_name: str, status: str):
        optimizer_trials_total.labels(study_name=study_name, status=status).inc()
    
    def update_best_score(self, study_name: str, score: float):
        optimizer_best_score.labels(study_name=study_name).set(score)
    
    # Shadow tests
    def record_shadow_test(self, status: str):
        shadow_tests_total.labels(status=status).inc()


# Global instance
metrics = MetricsCollector()

# ──────────────────────────────────────────────────────────────
# INTEGRATION HELPERS
# ──────────────────────────────────────────────────────────────

def init_metrics(port: int = 9091) -> MetricsCollector:
    """Initialize and start metrics server"""
    global metrics
    metrics = MetricsCollector(port)
    metrics.start_server()
    return metrics

def get_metrics() -> MetricsCollector:
    """Get global metrics instance"""
    return metrics