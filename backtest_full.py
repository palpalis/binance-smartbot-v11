#!/usr/bin/env python3
import json
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from binance.client import Client
import config

GUN_SAYISI = 730
BASLANGIC_SERMAYESI = 10000

def get_klines(symbol, interval='1d', limit=2000):
    client = Client(config.API_KEY, config.API_SECRET, tld='com')
    if config.ENV != "production":
        client.API_URL = config.BASE_URL
    k = client.get_klines(symbol=symbol, interval=interval, limit=limit)
    df = pd.DataFrame(k, columns=['timestamp','open','high','low','close','volume','close_time','qav','trades','tbb','tbq','ignore'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    df['close'] = df['close'].astype(float)
    df['high'] = df['high'].astype(float)
    df['low'] = df['low'].astype(float)
    df['volume'] = df['volume'].astype(float)
    return df

def compute_supertrend(df, period, mult):
    high, low, close = df['high'], df['low'], df['close']
    tr1 = high - low
    tr2 = (high - close.shift()).abs()
    tr3 = (low - close.shift()).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    hl_avg = (high + low) / 2
    upper = hl_avg + mult * atr
    lower = hl_avg - mult * atr
    trend = pd.Series(1, index=df.index)
    for i in range(1, len(df)):
        if close.iloc[i] > upper.iloc[i-1]:
            trend.iloc[i] = 1
        elif close.iloc[i] < lower.iloc[i-1]:
            trend.iloc[i] = -1
        else:
            trend.iloc[i] = trend.iloc[i-1]
    return trend

def dca_backtest(dca_coins, start, end):
    results = []
    for coin in dca_coins:
        symbol = coin['symbol']
        interval_days = coin['interval_days']
        invest = coin['investment_usdt']
        df = get_klines(symbol, '1d', 2000)
        if df is None or df.empty: continue
        df = df[(df['timestamp'] >= start) & (df['timestamp'] <= end)]
        if df.empty: continue
        dates = pd.date_range(start=start, end=end, freq=f'{interval_days}D')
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
        results.append({'symbol': symbol, 'invested': total_inv, 'current': curr, 'pnl': curr - total_inv, 'pnl_pct': (curr - total_inv)/total_inv*100})
    return results

def trading_backtest(trading_coins, trading_risk, supertrend_params, start, end):
    if not trading_coins:
        return [], 0
    max_trade = trading_risk.get('max_single_trade_pct', 2)
    max_pos = trading_risk.get('max_open_positions', 3)
    trail = trading_risk.get('trailing_stop_pct', 8.0)
    hard = trading_risk.get('hard_stop_pct', -8.0)
    comm = 0.00075
    all_trades = []
    for sym in trading_coins:
        df = get_klines(sym, '1d', 2000)
        if df is None or len(df) < 100: continue
        df = df[(df['timestamp'] >= start) & (df['timestamp'] <= end)].copy()
        if len(df) < 50: continue
        trend = compute_supertrend(df, supertrend_params.get('atr_period',10), supertrend_params.get('multiplier',3.0))
        cash = BASLANGIC_SERMAYESI
        positions = {}
        for i in range(len(df)):
            price = df.iloc[i]['close']
            to_close = []
            for sym_pos, pos in positions.items():
                if price > pos['peak']: pos['peak'] = price
                if (pos['peak'] - price)/pos['peak']*100 >= trail:
                    to_close.append((sym_pos, pos, price, 'trailing_stop'))
                elif (price - pos['entry'])/pos['entry']*100 <= hard:
                    to_close.append((sym_pos, pos, price, 'hard_stop'))
                elif i>0 and trend.iloc[i-1]==1 and trend.iloc[i]==-1:
                    to_close.append((sym_pos, pos, price, 'trend_down'))
            for _, pos, price, reason in to_close:
                revenue = pos['qty'] * price
                cash += revenue * (1-comm)
                all_trades.append({'symbol': sym_pos, 'pnl_pct': (price - pos['entry'])/pos['entry']*100, 'exit_reason': reason})
                del positions[sym_pos]
            if len(positions) < max_pos and (i==0 or (trend.iloc[i-1]==-1 and trend.iloc[i]==1)):
                trade_amt = cash * (max_trade/100)
                if trade_amt > 0:
                    qty = trade_amt / price
                    cost = qty * price * (1+comm)
                    if cost <= cash:
                        cash -= cost
                        positions[sym] = {'qty': qty, 'entry': price, 'peak': price, 'idx': i}
        if len(df)>0:
            last_price = df.iloc[-1]['close']
            for _, pos in positions.items():
                revenue = pos['qty'] * last_price
                cash += revenue * (1-comm)
                all_trades.append({'symbol': sym, 'pnl_pct': (last_price - pos['entry'])/pos['entry']*100, 'exit_reason': 'end_of_test'})
        final_pnl = (cash - BASLANGIC_SERMAYESI)/BASLANGIC_SERMAYESI*100
    return all_trades, final_pnl

def opportunistic_backtest(opp_cfg, trading_coins, supertrend_params, start, end):
    # Eğer modül kapalıysa veya trading_coins boşsa boş liste ve 0 döndür
    if not opp_cfg.get('enabled', False):
        return [], 0.0
    if not trading_coins:
        return [], 0.0
    max_single_pct = opp_cfg.get('max_single_buy_pct', 1)
    cooldown_hours = opp_cfg.get('cooldown_hours', 24)
    max_monthly_pct = opp_cfg.get('max_monthly_buy_pct', 5)
    signal_type = opp_cfg.get('signal_type', 'supertrend')
    comm = 0.00075
    all_trades = []
    cash = BASLANGIC_SERMAYESI
    monthly_buy_total = 0.0
    last_month = None
    last_buy_time = {}
    total_spent = 0.0
    for sym in trading_coins:
        df = get_klines(sym, '1d', 2000)
        if df is None or len(df) < 100: continue
        df = df[(df['timestamp'] >= start) & (df['timestamp'] <= end)].copy()
        if len(df) < 50: continue
        if signal_type == 'supertrend':
            trend = compute_supertrend(df, supertrend_params.get('atr_period',10), supertrend_params.get('multiplier',3.0))
        for i in range(len(df)):
            price = df.iloc[i]['close']
            current_date = df.iloc[i]['timestamp']
            current_month = current_date.strftime('%Y-%m')
            if last_month != current_month:
                monthly_buy_total = 0.0
                last_month = current_month
            if monthly_buy_total >= max_monthly_pct * BASLANGIC_SERMAYESI / 100:
                continue
            last = last_buy_time.get(sym)
            if last and (current_date - last) < timedelta(hours=cooldown_hours):
                continue
            signal = False
            if signal_type == 'supertrend':
                if i>0 and trend.iloc[i-1]==-1 and trend.iloc[i]==1:
                    signal = True
            elif signal_type == 'rsi_volume':
                # RSI hesapla
                rsi_period = opp_cfg.get('rsi_period', 14)
                rsi_oversold = opp_cfg.get('rsi_oversold', 35)
                vol_ratio = opp_cfg.get('volume_surge_ratio', 2.0)
                close = df['close']
                delta = close.diff()
                gain = delta.clip(lower=0)
                loss = -delta.clip(upper=0)
                avg_gain = gain.ewm(alpha=1/rsi_period, min_periods=rsi_period, adjust=False).mean()
                avg_loss = loss.ewm(alpha=1/rsi_period, min_periods=rsi_period, adjust=False).mean()
                rs = avg_gain / avg_loss
                rsi = 100 - (100/(1+rs))
                if i>0 and rsi.iloc[i] < rsi_oversold:
                    vol_ma = df['volume'].rolling(20).mean().iloc[i]
                    if df['volume'].iloc[i] > vol_ma * vol_ratio:
                        signal = True
            if signal:
                amount = cash * (max_single_pct / 100)
                if amount <= 0: continue
                qty = amount / price
                cost = qty * price * (1+comm)
                if cost <= cash:
                    cash -= cost
                    monthly_buy_total += amount
                    total_spent += amount
                    last_buy_time[sym] = current_date
                    all_trades.append({'symbol': sym, 'date': current_date, 'price': price, 'amount': amount, 'qty': qty})
    return all_trades, total_spent

def main():
    with open('config.json', 'r') as f:
        cfg = json.load(f)
    end = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=GUN_SAYISI)
    print(f"\n🔍 BACKTEST PERİYODU: {start.date()} -> {end.date()} (Son {GUN_SAYISI} gün)")
    print("="*60)

    dca_res = dca_backtest(cfg.get('dca_coins', []), start, end)
    if dca_res:
        print("\n📈 DCA SONUÇLARI:")
        total_inv, total_cur = 0, 0
        for r in dca_res:
            print(f"   {r['symbol']}: Yatırım=${r['invested']:.2f}, Güncel=${r['current']:.2f}, K/Z=${r['pnl']:.2f} (%{r['pnl_pct']:.2f})")
            total_inv += r['invested']
            total_cur += r['current']
        print(f"\n   📊 DCA TOPLAM: Yatırım=${total_inv:.2f}, Güncel=${total_cur:.2f}, K/Z=${total_cur-total_inv:.2f} (%{(total_cur-total_inv)/total_inv*100:.2f})")
    else:
        print("\n📈 DCA: Veri yok.")

    trading_coins = cfg.get('trading_coins', [])
    trading_risk = cfg.get('trading_risk', {})
    supertrend_params = cfg.get('supertrend_params', {})
    trades, trading_pnl = trading_backtest(trading_coins, trading_risk, supertrend_params, start, end)
    if trades:
        df_t = pd.DataFrame(trades)
        win = df_t[df_t['pnl_pct']>0]
        loss = df_t[df_t['pnl_pct']<=0]
        print(f"\n🔄 TRADING SONUÇLARI ({len(df_t)} işlem):")
        print(f"   Kazanma oranı: %{len(win)/len(df_t)*100:.2f}")
        print(f"   Ortalama kazanç: %{win['pnl_pct'].mean():.2f}" if len(win)>0 else "   Ortalama kazanç: -")
        print(f"   Ortalama kayıp: %{loss['pnl_pct'].mean():.2f}" if len(loss)>0 else "   Ortalama kayıp: -")
        print(f"   Net PnL: %{trading_pnl:.2f} (başlangıç {BASLANGIC_SERMAYESI} USDT)")
    else:
        print("\n🔄 TRADING: İşlem yok veya modül kapalı.")

    opp_cfg = cfg.get('opportunistic_buy', {})
    opp_trades, opp_spent = opportunistic_backtest(opp_cfg, trading_coins, supertrend_params, start, end)
    if opp_trades:
        print(f"\n🌟 OPPORTUNISTIC BUY SONUÇLARI ({len(opp_trades)} alım):")
        print(f"   Toplam harcanan: ${opp_spent:.2f}")
        if len(opp_trades) > 0:
            print(f"   Ortalama alım: ${opp_spent/len(opp_trades):.2f}")
            print(f"   İlk alım: {opp_trades[0]['date'].date()} son alım: {opp_trades[-1]['date'].date()}")
        else:
            print("   Hiç alım yapılmadı.")
    else:
        print("\n🌟 OPPORTUNISTIC BUY: Modül kapalı veya işlem yok.")

    print("\n" + "="*60)
    print("Backtest tamamlandı.")
    print("="*60)

if __name__ == "__main__":
    main()
