import json
import pandas as pd
from binance.client import Client
import config

def get_historical_klines(symbol, interval='1d', limit=1000):
    client = Client(config.API_KEY, config.API_SECRET, tld='com')
    if config.ENV != "production":
        client.API_URL = config.BASE_URL
    klines = client.get_klines(symbol=symbol, interval=interval, limit=limit)
    df = pd.DataFrame(klines, columns=[
        'timestamp', 'open', 'high', 'low', 'close', 'volume', 'close_time',
        'quote_asset_vol', 'trades', 'taker_buy_base', 'taker_buy_quote', 'ignore'
    ])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    df['close'] = df['close'].astype(float)
    return df[['timestamp', 'close']]

def backtest_dca(symbol, interval_days, investment_usdt, start_date, end_date):
    # Tarih aralığındaki günleri al
    date_range = pd.date_range(start=start_date, end=end_date, freq=f'{interval_days}D')
    df = get_historical_klines(symbol, '1d', 2000)
    df = df[(df['timestamp'] >= start_date) & (df['timestamp'] <= end_date)]
    if df.empty:
        return None
    total_invested = 0
    total_coins = 0
    trades = []
    for buy_date in date_range:
        # O günün kapanış fiyatını bul (en yakın)
        closest = df.iloc[(df['timestamp'] - buy_date).abs().argsort()[:1]]
        if closest.empty:
            continue
        price = closest.iloc[0]['close']
        qty = investment_usdt / price
        total_invested += investment_usdt
        total_coins += qty
        trades.append({'date': buy_date, 'price': price, 'qty': qty})
    if total_coins == 0:
        return None
    last_price = df.iloc[-1]['close']
    current_value = total_coins * last_price
    pnl = current_value - total_invested
    pnl_pct = (pnl / total_invested) * 100
    return {
        'symbol': symbol,
        'start_date': start_date,
        'end_date': end_date,
        'total_invested': total_invested,
        'total_coins': total_coins,
        'last_price': last_price,
        'current_value': current_value,
        'pnl': pnl,
        'pnl_pct': pnl_pct,
        'trades': trades
    }

def main():
    with open('config.json', 'r') as f:
        cfg = json.load(f)
    dca_coins = cfg.get('dca_coins', [])
    for coin in dca_coins:
        symbol = coin['symbol']
        interval_days = coin['interval_days']
        investment = coin['investment_usdt']
        # Son 2 yıllık backtest
        end = pd.Timestamp.now().normalize()
        start = end - pd.DateOffset(years=2)
        result = backtest_dca(symbol, interval_days, investment, start, end)
        if result:
            print(f"\n📊 {symbol} DCA Backtest ({interval_days} günde bir {investment} USDT)")
            print(f"   Yatırılan toplam: ${result['total_invested']:.2f}")
            print(f"   Toplam coin: {result['total_coins']:.6f}")
            print(f"   Son fiyat: ${result['last_price']:.2f}")
            print(f"   Güncel değer: ${result['current_value']:.2f}")
            print(f"   Kâr/Zarar: ${result['pnl']:.2f} (%{result['pnl_pct']:.2f})")
        else:
            print(f"❌ {symbol} için yeterli veri yok.")

if __name__ == "__main__":
    main()
