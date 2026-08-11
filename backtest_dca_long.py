#!/usr/bin/env python3
"""
UZUN VADELİ DCA BACKTEST
- config.json'daki dca_coins listesini kullanır
- Belirtilen gün sayısı kadar geçmişe gider
- Her coin için kendi periyodunda (interval_days) alım simülasyonu yapar
"""

import json
import pandas as pd
from datetime import datetime, timedelta
from binance.client import Client
import config

# ------------------- AYARLAR -------------------
GUN_SAYISI = 1460   # 2 yıl (730 gün). İsterseniz 1095 (3 yıl) yapın.
# ----------------------------------------------

def get_klines(symbol, interval='1d', limit=1500):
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
    return df

def dca_backtest_long(cfg, start_date, end_date):
    sonuclar = []
    for coin in cfg.get('dca_coins', []):
        symbol = coin['symbol']
        interval_days = coin['interval_days']
        investment_usdt = coin['investment_usdt']
        df = get_klines(symbol, '1d', 2000)
        if df is None or df.empty:
            print(f"{symbol} için veri alınamadı.")
            continue
        df = df[(df['timestamp'] >= start_date) & (df['timestamp'] <= end_date)]
        if df.empty:
            print(f"{symbol} için belirtilen tarih aralığında veri yok.")
            continue
        # Alım günleri
        dates = pd.date_range(start=start_date, end=end_date, freq=f'{interval_days}D')
        total_invested = 0.0
        total_coins = 0.0
        for buy_date in dates:
            closest = df.iloc[(df['timestamp'] - buy_date).abs().argsort()[:1]]
            if closest.empty:
                continue
            price = closest.iloc[0]['close']
            qty = investment_usdt / price
            total_invested += investment_usdt
            total_coins += qty
        if total_coins == 0:
            continue
        last_price = df.iloc[-1]['close']
        current_value = total_coins * last_price
        pnl = current_value - total_invested
        pnl_pct = (pnl / total_invested) * 100 if total_invested > 0 else 0
        sonuclar.append({
            'symbol': symbol,
            'interval_days': interval_days,
            'investment_usdt': investment_usdt,
            'total_invested': total_invested,
            'total_coins': total_coins,
            'last_price': last_price,
            'current_value': current_value,
            'pnl': pnl,
            'pnl_pct': pnl_pct,
            'trade_count': len(dates)
        })
    return sonuclar

def main():
    with open('config.json', 'r') as f:
        cfg = json.load(f)
    end_date = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    start_date = end_date - timedelta(days=GUN_SAYISI)
    print(f"\n🔍 UZUN VADELİ DCA BACKTEST (Son {GUN_SAYISI} gün)")
    print(f"Periyot: {start_date.date()} -> {end_date.date()}\n")
    print("="*60)
    print("DCA SONUÇLARI")
    print("="*60)
    sonuclar = dca_backtest_long(cfg, start_date, end_date)
    if not sonuclar:
        print("Hiçbir DCA coin işlenemedi.")
        return
    total_invested_all = 0
    total_current_all = 0
    for r in sonuclar:
        print(f"{r['symbol']}: Periyot={r['interval_days']} gün, "
              f"Alım başına={r['investment_usdt']} USDT, "
              f"Toplam yatırım=${r['total_invested']:.2f}, "
              f"Biriken coin={r['total_coins']:.4f}, "
              f"Son fiyat=${r['last_price']:.2f}, "
              f"Güncel değer=${r['current_value']:.2f}, "
              f"K/Z=${r['pnl']:.2f} (%{r['pnl_pct']:.2f})")
        total_invested_all += r['total_invested']
        total_current_all += r['current_value']
    overall_pnl = total_current_all - total_invested_all
    overall_pct = (overall_pnl / total_invested_all) * 100 if total_invested_all > 0 else 0
    print(f"\n📊 TÜM DCA PORTFÖYÜ: Yatırım=${total_invested_all:.2f}, "
          f"Güncel=${total_current_all:.2f}, "
          f"Toplam K/Z=${overall_pnl:.2f} (%{overall_pct:.2f})")
    print("="*60)

if __name__ == "__main__":
    main()
