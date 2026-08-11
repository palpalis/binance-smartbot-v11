#!/usr/bin/env python3
"""
Backtest: SuperTrend + DCA (mevcut parametrelerle)
- Trading: günlük SuperTrend sinyalleri + trailing stop + hard stop
- DCA: zaman bazlı alım (Ichimoku filtresi kapalı)
- config.json'daki değerleri kullanır
"""

import json
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from binance.client import Client
import config

# ------------------- VERİ -------------------
def get_klines(symbol, interval='1d', limit=1000):
    client = Client(config.API_KEY, config.API_SECRET, tld='com')
    if config.ENV != "production":
        client.API_URL = config.BASE_URL
    k = client.get_klines(symbol=symbol, interval=interval, limit=limit)
    df = pd.DataFrame(k, columns=[
        'timestamp','open','high','low','close','volume',
        'close_time','qav','trades','tbb','tbq','ignore'
    ])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    df['close'] = df['close'].astype(float)
    df['high'] = df['high'].astype(float)
    df['low'] = df['low'].astype(float)
    df['volume'] = df['volume'].astype(float)
    return df

# ------------------- SUPERTREND -------------------
def supertrend(df, period, mult):
    high, low, close = df['high'], df['low'], df['close']
    tr = pd.concat([high-low, (high-close.shift()).abs(), (low-close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    hl_avg = (high + low) / 2
    upper = hl_avg + mult * atr
    lower = hl_avg - mult * atr
    trend = pd.Series(1, index=df.index)
    st = pd.Series(index=df.index, dtype=float)
    for i in range(1, len(df)):
        if close.iloc[i] > upper.iloc[i-1]:
            trend.iloc[i] = 1
        elif close.iloc[i] < lower.iloc[i-1]:
            trend.iloc[i] = -1
        else:
            trend.iloc[i] = trend.iloc[i-1]
        st.iloc[i] = lower.iloc[i] if trend.iloc[i] == 1 else upper.iloc[i]
    return trend, st

# ------------------- DCA BACKTEST -------------------
def dca_backtest(cfg, start, end):
    results = []
    for coin in cfg.get('dca_coins', []):
        sym = coin['symbol']
        interval = coin['interval_days']
        invest = coin['investment_usdt']
        df = get_klines(sym, '1d', 2000)
        if df is None or df.empty: continue
        df = df[(df['timestamp'] >= start) & (df['timestamp'] <= end)]
        if df.empty: continue
        dates = pd.date_range(start=start, end=end, freq=f'{interval}D')
        total_inv, total_coins = 0.0, 0.0
        for d in dates:
            closest = df.iloc[(df['timestamp']-d).abs().argsort()[:1]]
            if closest.empty: continue
            price = closest.iloc[0]['close']
            total_inv += invest
            total_coins += invest / price
        if total_coins == 0: continue
        last_price = df.iloc[-1]['close']
        curr = total_coins * last_price
        results.append({
            'symbol': sym,
            'invested': total_inv,
            'current': curr,
            'pnl': curr - total_inv,
            'pnl_pct': (curr - total_inv)/total_inv*100
        })
    return results

# ------------------- TRADING BACKTEST -------------------
def trading_backtest(cfg, start, end):
    coins = cfg.get('trading_coins', [])
    if not coins:
        return [], 0
    st = cfg.get('supertrend_params', {'atr_period':10, 'multiplier':3.0})
    risk = cfg.get('trading_risk', {
        'max_single_trade_pct':2,
        'max_open_positions':3,
        'trailing_stop_pct':8.0,
        'hard_stop_pct':-8.0
    })
    max_trade = risk['max_single_trade_pct']
    max_pos = risk['max_open_positions']
    trail = risk['trailing_stop_pct']
    hard = risk['hard_stop_pct']
    comm = 0.00075
    all_trades = []
    for sym in coins:
        print(f"  Simulating {sym} ...")
        df = get_klines(sym, '1d', 2000)
        if df is None or len(df) < 100: continue
        df = df[(df['timestamp'] >= start) & (df['timestamp'] <= end)].copy()
        if len(df) < 50: continue
        trend, _ = supertrend(df, st['atr_period'], st['multiplier'])
        cash = 1000.0
        positions = {}
        for i in range(len(df)):
            price = df.iloc[i]['close']
            # satış kontrolleri
            to_close = []
            for sym_pos, pos in positions.items():
                # trailing stop
                if price > pos['peak']:
                    pos['peak'] = price
                if (pos['peak'] - price)/pos['peak']*100 >= trail:
                    to_close.append((sym_pos, pos, price, 'trailing_stop'))
                elif (price - pos['entry'])/pos['entry']*100 <= hard:
                    to_close.append((sym_pos, pos, price, 'hard_stop'))
                elif i>0 and trend.iloc[i-1]==1 and trend.iloc[i]==-1:
                    to_close.append((sym_pos, pos, price, 'trend_down'))
            for _, pos, price, reason in to_close:
                revenue = pos['qty'] * price
                pnl = revenue - pos['qty']*pos['entry']
                pnl_pct = pnl/(pos['qty']*pos['entry'])*100
                cash += revenue * (1-comm)
                all_trades.append({
                    'symbol': sym_pos,
                    'entry_time': df.iloc[pos['idx']]['timestamp'],
                    'exit_time': df.iloc[i]['timestamp'],
                    'entry_price': pos['entry'],
                    'exit_price': price,
                    'pnl_pct': pnl_pct,
                    'exit_reason': reason
                })
                del positions[sym_pos]
            # alım sinyali (trend yeni yukarı dönmüş)
            if len(positions) < max_pos and (i==0 or (trend.iloc[i-1]==-1 and trend.iloc[i]==1)):
                trade_amt = cash * (max_trade/100)
                if trade_amt > 0:
                    qty = trade_amt / price
                    cost = qty * price * (1+comm)
                    if cost <= cash:
                        cash -= cost
                        positions[sym] = {
                            'qty': qty,
                            'entry': price,
                            'peak': price,
                            'idx': i
                        }
        # kalan pozisyonları kapat
        if len(df)>0:
            last_price = df.iloc[-1]['close']
            for _, pos in positions.items():
                revenue = pos['qty'] * last_price
                pnl = revenue - pos['qty']*pos['entry']
                pnl_pct = pnl/(pos['qty']*pos['entry'])*100
                cash += revenue * (1-comm)
                all_trades.append({
                    'symbol': sym,
                    'entry_time': df.iloc[pos['idx']]['timestamp'],
                    'exit_time': df.iloc[-1]['timestamp'],
                    'entry_price': pos['entry'],
                    'exit_price': last_price,
                    'pnl_pct': pnl_pct,
                    'exit_reason': 'end_of_test'
                })
        final_pnl = (cash - 1000)/1000*100
    return all_trades, final_pnl

# ------------------- ANA -------------------
def main():
    with open('config.json', 'r') as f:
        cfg = json.load(f)
    end = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=365)
    print(f"Backtest periyodu: {start.date()} -> {end.date()}\n")
    print("="*60)
    print("DCA SONUÇLARI (zaman bazlı, Ichimoku filtresiz)")
    print("="*60)
    dca_res = dca_backtest(cfg, start, end)
    total_inv = total_cur = 0
    for r in dca_res:
        print(f"{r['symbol']}: Yatırım=${r['invested']:.2f}, Güncel=${r['current']:.2f}, K/Z=${r['pnl']:.2f} (%{r['pnl_pct']:.2f})")
        total_inv += r['invested']
        total_cur += r['current']
    if total_inv>0:
        print(f"\n📊 DCA Toplam: Yatırım=${total_inv:.2f}, Güncel=${total_cur:.2f}, K/Z=${total_cur-total_inv:.2f} (%{(total_cur-total_inv)/total_inv*100:.2f})")
    else:
        print("DCA verisi yok.")
    print("\n"+"="*60)
    print("TRADING (SUPERTREND) SONUÇLARI")
    print("="*60)
    trades, final_pnl = trading_backtest(cfg, start, end)
    if trades:
        df_t = pd.DataFrame(trades)
        df_t.to_csv('supertrend_trades.csv', index=False)
        win = df_t[df_t['pnl_pct']>0]
        loss = df_t[df_t['pnl_pct']<=0]
        print(f"Toplam işlem: {len(df_t)}")
        print(f"Kazanan: {len(win)} , Kaybeden: {len(loss)}")
        print(f"Kazanma oranı: %{len(win)/len(df_t)*100:.2f}")
        print(f"Ortalama kazanç: %{win['pnl_pct'].mean():.2f}" if len(win)>0 else "")
        print(f"Ortalama kayıp: %{loss['pnl_pct'].mean():.2f}" if len(loss)>0 else "")
        print(f"Net PnL (1000 USDT başlangıç): %{final_pnl:.2f}")
        df_t['cum'] = (1+df_t['pnl_pct']/100).cumprod()
        max_dd = (df_t['cum']/df_t['cum'].cummax()-1).min()*100
        print(f"Maksimum drawdown: %{max_dd:.2f}")
        print("\nÇıkış sebepleri:")
        print(df_t['exit_reason'].value_counts())
        print("\nDetaylı işlemler 'supertrend_trades.csv' dosyasına kaydedildi.")
    else:
        print("Trading işlemi yok.")

if __name__ == "__main__":
    main()
