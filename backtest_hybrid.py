#!/usr/bin/env python3
import json, pandas as pd, numpy as np
from datetime import datetime, timedelta
from binance.client import Client
import config

def get_klines(symbol, limit=1000):
    client = Client(config.API_KEY, config.API_SECRET, tld='com')
    if config.ENV != "production":
        client.API_URL = config.BASE_URL
    k = client.get_klines(symbol=symbol, interval='1d', limit=limit)
    df = pd.DataFrame(k, columns=['timestamp','open','high','low','close','volume','close_time','qav','trades','tbb','tbq','ig'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    df['close'] = df['close'].astype(float)
    df['volume'] = df['volume'].astype(float)
    return df

def rsi(s, p=14):
    d = s.diff()
    g = d.clip(lower=0)
    l = -d.clip(upper=0)
    ag = g.ewm(alpha=1/p, min_periods=p, adjust=False).mean()
    al = l.ewm(alpha=1/p, min_periods=p, adjust=False).mean()
    rs = ag/al
    rsi = 100 - 100/(1+rs)
    rsi[al==0]=100
    rsi[ag==0]=0
    return rsi

def main():
    with open('config.json') as f:
        cfg = json.load(f)
    end = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=365)
    print(f"Backtest: {start.date()} -> {end.date()}\n")
    # DCA
    print("=== DCA ===")
    dca = cfg.get('dca_coins', [])
    total_inv, total_cur = 0,0
    for c in dca:
        sym = c['symbol']
        inv = c['investment_usdt']
        days = c['interval_days']
        df = get_klines(sym)
        if df is None or df.empty: continue
        df = df[(df['timestamp']>=start) & (df['timestamp']<=end)]
        if df.empty: continue
        dates = pd.date_range(start=start, end=end, freq=f'{days}D')
        coins = 0.0
        invested = 0.0
        for d in dates:
            closest = df.iloc[(df['timestamp']-d).abs().argsort()[:1]]
            if closest.empty: continue
            price = closest.iloc[0]['close']
            qty = inv / price
            coins += qty
            invested += inv
        if coins == 0: continue
        last = df.iloc[-1]['close']
        value = coins * last
        pnl = value - invested
        pct = (pnl/invested)*100
        print(f"{sym}: yatırım=${invested:.2f}, değer=${value:.2f}, K/Z=${pnl:.2f} (%{pct:.2f})")
        total_inv += invested
        total_cur += value
    if total_inv>0:
        print(f"TOPLAM DCA: yatırım=${total_inv:.2f}, güncel=${total_cur:.2f}, K/Z=${total_cur-total_inv:.2f} (%{(total_cur-total_inv)/total_inv*100:.2f})")
    else:
        print("DCA verisi yok")
    # Trading (kısa özet)
    print("\n=== TRADING ===")
    trade_cfg = cfg.get('trading_settings', {})
    trade_coins = cfg.get('trading_coins', [])
    if not trade_coins:
        print("Trading coin listesi boş")
        return
    # Basit trading simülasyonu (sadece RSI oversold al, trailing stop ile sat)
    all_trades = []
    for sym in trade_coins:
        df = get_klines(sym)
        if df is None or df.empty: continue
        df = df[(df['timestamp']>=start) & (df['timestamp']<=end)].copy()
        if len(df)<50: continue
        df['rsi'] = rsi(df['close'], trade_cfg.get('rsi_period',14))
        df['vol_ma20'] = df['volume'].rolling(20).mean()
        df['vol_surge'] = df['volume'] > (df['vol_ma20'].shift(1) * trade_cfg.get('volume_surge_ratio',2.0))
        df['ma200'] = df['close'].rolling(trade_cfg.get('ma_period',200)).mean()
        cash = 1000.0
        pos = None
        for i in range(max(200,50), len(df)):
            price = df.iloc[i]['close']
            rsi_val = df.iloc[i]['rsi']
            surge = df.iloc[i]['vol_surge']
            ma = df.iloc[i]['ma200']
            if pos is None:
                # al sinyali
                if rsi_val < trade_cfg.get('rsi_oversold',35) and surge and price < ma:
                    trade_amt = cash * (trade_cfg.get('max_single_trade_pct',2)/100)
                    if trade_amt > 0:
                        qty = trade_amt / price
                        cost = qty * price * 1.00075
                        if cost <= cash:
                            cash -= cost
                            pos = {'entry': price, 'qty': qty, 'peak': price, 'entry_i': i}
            else:
                # satış kontrolleri
                pnl_pct = (price - pos['entry']) / pos['entry'] * 100
                # trailing stop
                peak = max(pos['peak'], price)
                drop = (peak - price)/peak * 100
                if drop >= trade_cfg.get('trailing_stop_pct',5.0):
                    revenue = pos['qty'] * price
                    cash += revenue * (1 - 0.00075)
                    all_trades.append({'pnl_pct': pnl_pct, 'exit':'trailing'})
                    pos = None
                elif pnl_pct <= trade_cfg.get('hard_stop_pct', -8.0):
                    revenue = pos['qty'] * price
                    cash += revenue * (1 - 0.00075)
                    all_trades.append({'pnl_pct': pnl_pct, 'exit':'hard_stop'})
                    pos = None
                elif price > ma:
                    # fiyat MA üzerine çıktı, takip et
                    pos['peak'] = max(pos['peak'], price)
                elif price < ma and pos.get('was_above', False):
                    # MA altına düştü ve daha önce üzerindeydi
                    revenue = pos['qty'] * price
                    cash += revenue * (1 - 0.00075)
                    all_trades.append({'pnl_pct': pnl_pct, 'exit':'ma_drop'})
                    pos = None
                else:
                    if price > ma:
                        pos['was_above'] = True
        if pos:
            # kalan pozisyonu kapat
            revenue = pos['qty'] * df.iloc[-1]['close']
            cash += revenue * (1 - 0.00075)
            pnl_pct = (df.iloc[-1]['close'] - pos['entry']) / pos['entry'] * 100
            all_trades.append({'pnl_pct': pnl_pct, 'exit':'end'})
    if all_trades:
        df_t = pd.DataFrame(all_trades)
        win = df_t[df_t['pnl_pct']>0]
        loss = df_t[df_t['pnl_pct']<=0]
        print(f"İşlem sayısı: {len(df_t)}")
        print(f"Kazanan: {len(win)} (%{len(win)/len(df_t)*100:.2f}) Kaybeden: {len(loss)}")
        print(f"Ort. kazanç: %{win['pnl_pct'].mean():.2f}" if len(win)>0 else "")
        print(f"Ort. kayıp: %{loss['pnl_pct'].mean():.2f}" if len(loss)>0 else "")
        print(f"Net PnL: %{df_t['pnl_pct'].sum():.2f}")
        print(f"Çıkışlar:\n{df_t['exit'].value_counts()}")
    else:
        print("Trading işlemi yok.")

if __name__ == "__main__":
    main()
