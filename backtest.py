#!/usr/bin/env python3
"""
Backtest modülü - TradingBot stratejisini 4h klines üzerinde simüle eder.
Kullanım: python backtest.py
Çıktı: backtest_results.csv (işlemler) + terminal raporu
"""

import json
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import requests
import sys
from binance.client import Client
import config
from binance_client import BinanceConnector

# Gerçek Binance'dan veri çekmek için geçici bir client (sadece okuma)
client = Client(config.API_KEY, config.API_SECRET, tld='com')
if config.ENV != "production":
    client.API_URL = config.BASE_URL

def get_historical_klines(symbol, interval='4h', limit=1000):
    """Binance'dan geçmiş mum verilerini al"""
    try:
        klines = client.get_klines(symbol=symbol, interval=interval, limit=limit)
        df = pd.DataFrame(klines, columns=[
            'timestamp', 'open', 'high', 'low', 'close', 'volume',
            'close_time', 'quote_asset_vol', 'trades',
            'taker_buy_base', 'taker_buy_quote', 'ignore'
        ])
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        df['close'] = df['close'].astype(float)
        df['high'] = df['high'].astype(float)
        df['low'] = df['low'].astype(float)
        df['volume'] = df['volume'].astype(float)
        return df
    except Exception as e:
        print(f"Hata: {symbol} için veri alınamadı: {e}")
        return None

def compute_rsi(df, period=14):
    delta = df['close'].diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss
    rsi = 100 - (100 / (1 + rs))
    rsi[avg_loss == 0] = 100.0
    rsi[avg_gain == 0] = 0.0
    return rsi

def compute_atr(df, period=14):
    high = df['high'].astype(float)
    low = df['low'].astype(float)
    close_prev = df['close'].astype(float).shift(1)
    tr1 = high - low
    tr2 = (high - close_prev).abs()
    tr3 = (low - close_prev).abs()
    true_range = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = true_range.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    return atr

def compute_macd(df, fast=12, slow=26, signal=9):
    ema_fast = df['close'].ewm(span=fast, adjust=False).mean()
    ema_slow = df['close'].ewm(span=slow, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    return macd_line, signal_line

def backtest_symbol(symbol, df, strategy_params):
    """Tek bir sembol için backtest yap, işlem listesi döndür"""
    trades = []
    position = None  # {'side': 'long', 'entry_price': float, 'entry_time': timestamp, 'qty': float, 'peak': float}
    trailing_pct = strategy_params.get('trailing_stop_pct', 3.0)
    hard_stop_opp = strategy_params.get('hard_stop_opportunistic', -5.0)
    hard_stop_cons = strategy_params.get('hard_stop_conservative', -12.0)
    atr_mult = strategy_params.get('atr_stop_multiplier', 2.0)
    rsi_oversold = strategy_params.get('rsi_oversold_threshold', 25)
    rsi_overbought = strategy_params.get('rsi_overbought_threshold', 70)
    volume_surge_ratio = strategy_params.get('volume_surge_ratio', 1.5)
    trend_ma_period = strategy_params.get('trend_ma_period', 200)
    commission = strategy_params.get('commission_rate', 0.00075)

    # Teknik göstergeleri hesapla (indicator'lar)
    df['rsi'] = compute_rsi(df, strategy_params.get('rsi_period', 14))
    df['atr'] = compute_atr(df, strategy_params.get('atr_period', 14))
    df['volume_avg10'] = df['volume'].rolling(10).mean()
    df['vol_surge'] = df['volume'] > (df['volume_avg10'].shift(1) * volume_surge_ratio)
    df['ma'] = df['close'].rolling(trend_ma_period).mean()
    macd, signal = compute_macd(df, strategy_params.get('macd_fast',12),
                                strategy_params.get('macd_slow',26),
                                strategy_params.get('macd_signal',9))
    df['macd'] = macd
    df['signal'] = signal
    df['trend_up'] = (df['close'] > df['ma']) & (df['macd'] > df['signal'])

    # Backtest döngüsü
    for i in range(1, len(df)):
        current = df.iloc[i]
        prev = df.iloc[i-1]
        current_price = current['close']
        current_time = current['timestamp']
        rsi_val = current['rsi']
        vol_surge = current['vol_surge']
        trend_up = current['trend_up']
        atr_val = current['atr']

        # Eğer pozisyon yoksa alım sinyali ara
        if position is None:
            # Opportunistic alım
            if rsi_val < rsi_oversold and vol_surge:
                # Fiyatın ne kadar olduğu önemli değil, simülasyonda miktarı sabit USDT ile hesaplayacağız
                entry_price = current_price
                # Qty daha sonra hesaplanacak, şimdilik 1 birim alalım (oransal kar/zarar için fark etmez)
                qty = 1.0  # 1 birim, gerçekte USDT bazlı olacak ama backtestte yüzde hesapları için 1 birim yeterli
                position = {
                    'side': 'opportunistic',
                    'entry_price': entry_price,
                    'entry_time': current_time,
                    'qty': qty,
                    'peak': entry_price
                }
                continue
            # Conservative alım
            if trend_up:
                entry_price = current_price
                position = {
                    'side': 'conservative',
                    'entry_price': entry_price,
                    'entry_time': current_time,
                    'qty': 1.0,
                    'peak': entry_price
                }
                continue
        else:
            # Pozisyon var: satış kontrolü
            exit_signal = False
            exit_reason = ""
            current_high = current_price
            # Tepe güncelleme (trailing stop)
            if current_price > position['peak']:
                position['peak'] = current_price
            # Trailing stop
            if trailing_pct > 0:
                drop_pct = (position['peak'] - current_price) / position['peak'] * 100
                if drop_pct >= trailing_pct:
                    exit_signal = True
                    exit_reason = "trailing_stop"
            # ATR stop (opportunistic için, conservative için de olabilir ama karışmasın)
            if not exit_signal and position['side'] == 'opportunistic':
                stop_price = position['entry_price'] - (atr_val * atr_mult)
                if current_price <= stop_price:
                    exit_signal = True
                    exit_reason = "atr_stop"
            # Hard stop
            if not exit_signal:
                pnl_pct = (current_price - position['entry_price']) / position['entry_price'] * 100
                if position['side'] == 'opportunistic' and pnl_pct <= hard_stop_opp:
                    exit_signal = True
                    exit_reason = "hard_stop"
                elif position['side'] == 'conservative' and pnl_pct <= hard_stop_cons:
                    exit_signal = True
                    exit_reason = "hard_stop"
            # RSI overbought (sadece opportunistic)
            if not exit_signal and position['side'] == 'opportunistic':
                if rsi_val > rsi_overbought:
                    exit_signal = True
                    exit_reason = "rsi_overbought"
            # Trend down (sadece conservative)
            if not exit_signal and position['side'] == 'conservative':
                if not trend_up:
                    exit_signal = True
                    exit_reason = "trend_down"

            if exit_signal:
                exit_price = current_price
                pnl_pct = (exit_price - position['entry_price']) / position['entry_price'] * 100
                # Komisyon netleştirme (alış ve satışta %0.075)
                net_return_pct = pnl_pct - 2 * commission * 100  # yaklaşık
                trades.append({
                    'symbol': symbol,
                    'entry_time': position['entry_time'],
                    'exit_time': current_time,
                    'side': position['side'],
                    'entry_price': position['entry_price'],
                    'exit_price': exit_price,
                    'pnl_pct': round(pnl_pct, 2),
                    'exit_reason': exit_reason
                })
                position = None

    return trades

def main():
    # Strateji parametrelerini config.json'dan oku
    with open('config.json', 'r') as f:
        cfg = json.load(f)
    symbols = cfg['symbols']
    strategy_params = cfg['strategy']
    bot_settings = cfg.get('bot_settings', {})
    # Backtest süresi: her sembol için son 1000 bar (4h -> 4000 saat ~ 166 gün)
    
    all_trades = []
    for sym in symbols:
        print(f"Backtest yapılıyor: {sym} ...")
        df = get_historical_klines(sym, '4h', limit=1000)
        if df is None or len(df) < 200:
            print(f"  {sym} için yeterli veri yok, atlanıyor.")
            continue
        trades = backtest_symbol(sym, df, strategy_params)
        all_trades.extend(trades)
        print(f"  {len(trades)} işlem bulundu.")
    
    # Raporlama
    if not all_trades:
        print("Hiç işlem yapılmadı. Parametreleri kontrol edin.")
        return
    
    trades_df = pd.DataFrame(all_trades)
    trades_df.to_csv('backtest_results.csv', index=False)
    print("\n" + "="*60)
    print("BACKTEST RAPORU")
    print("="*60)
    print(f"Toplam işlem sayısı: {len(trades_df)}")
    print(f"Kazanan işlem sayısı: {len(trades_df[trades_df['pnl_pct'] > 0])}")
    print(f"Kaybeden işlem sayısı: {len(trades_df[trades_df['pnl_pct'] <= 0])}")
    win_rate = len(trades_df[trades_df['pnl_pct'] > 0]) / len(trades_df) * 100
    print(f"Kazanma oranı: %{win_rate:.2f}")
    avg_win = trades_df[trades_df['pnl_pct'] > 0]['pnl_pct'].mean() if len(trades_df[trades_df['pnl_pct'] > 0]) > 0 else 0
    avg_loss = trades_df[trades_df['pnl_pct'] <= 0]['pnl_pct'].mean() if len(trades_df[trades_df['pnl_pct'] <= 0]) > 0 else 0
    print(f"Ortalama kazanç: %{avg_win:.2f}")
    print(f"Ortalama kayıp: %{avg_loss:.2f}")
    total_pnl = trades_df['pnl_pct'].sum()
    print(f"Toplam net PnL (yüzde): %{total_pnl:.2f}")
    # Maksimum drawdown (işlem bazlı basit)
    trades_df['cumulative'] = (1 + trades_df['pnl_pct']/100).cumprod()
    max_dd = (trades_df['cumulative'] / trades_df['cumulative'].cummax() - 1).min() * 100
    print(f"Maksimum drawdown: %{max_dd:.2f}")
    # En çok hangi sebepten çıkılmış
    print("\nÇıkış sebepleri:")
    print(trades_df['exit_reason'].value_counts())
    print("\nStratejiye göre ayrıştırma:")
    print(trades_df.groupby('side')['pnl_pct'].describe())
    print("="*60)
    print("Detaylı işlemler backtest_results.csv dosyasına kaydedildi.")

if __name__ == "__main__":
    main()
