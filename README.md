# Binance Hybrid Trading Bot v11.0 (SmartBot v11.0 Hybrid)

Binance üzerinde **DCA (Dollar-Cost Averaging)**, **Trading (SuperTrend / Triple MA)** ve **Opportunistic Buy (RSI + Volume)** stratejilerini birlikte çalıştıran hibrit bir otomatik alım-satım botu. Docker containerında çalışır; manuel kontrol için CLI terminal aracı, strateji optimizasyonu için backtest modülleri içerir.

## Mimari

```
┌─────────────────┐     ┌─────────────────┐
│   Docker        │     │   Host Makine   │
│  Container      │     │                 │
│  (trading_bot)  │     │  - .env         │
│                 │◄────│  - config.json  │
│  - main.py      │     │  - state.json   │
│  - binance_...  │     │  - logs/        │
│  - config.py    │     └────────┬────────┘
└────────┬────────┘              │
         │                       │
         ▼                       ▼
   Binance API            Terminal (sentinel)
   (Canlı/Testnet)        Manuel kontrol
```

- **main.py** — `HybridBot` ana sınıfı; DCA, Trading, Opportunistic Buy ve BNB yakıt modüllerini ana döngüde çalıştırır.
- **binance_client.py** — `BinanceConnector`: Binance API sarmalayıcı. Fiyat, bakiye, klines, emir gönderme, sembol filtreleri (LOT_SIZE / MIN_NOTIONAL). `tenacity` ile retry mekanizması.
- **config.py** — `.env` ve `config.json`'dan tüm ayarları yükler. Testnet / Canlı ortam ayrımı yapar.
- **config.json** — Modül açma-kapama, DCA coin listesi, trading coin listesi, strateji parametreleri, risk yönetimi, opportunistic buy ayarları.
- **control_server.py** — Unix socket (`/tmp/trading_bot.sock`) üzerinden "stop" komutu kabul eder. Docker'da ayrı bir container olarak çalışır.
- **healthcheck.py** — Docker healthcheck: socket'e "ping" atar, bot yaşamsa 0 döner.
- **terminal.py** — CLI aracı: interaktif menü veya altkomutolarla manuel alım/satım, bakiye sorgulama, bot durdurma. `state.json`'ı kilitliyerek (portalocker) güvenli okur-yazar.
- **backtest\*.py** — Strateji simülasyonları ( ayrıntılar aşağıda ).

## Özellikler

### DCA Modülü
- Her coin için tanımlı aralıkta (gün) sabit USDT tutarında otomatik alım.
- Ortalama maliyet takibi, pozisyon state.json'da kalıcı.
- İsteğe bağlı Ichimoku filtresi (`dca_ichimoku_filter`).

### Trading Modülü
- **SuperTrend** (ATR tabanlı trend takibi) veya **Triple Moving Average** (9/21/50) stratejisi.
- Trailing stop (%) ve hard stop (%) ile risk yönetimi.
- Maksimum eş zamanlı pozisyon sayısı kontrolü.
- Trend dönüşü sinyalinde otomatik satış.

### Opportunistic Buy Modülü
- RSI oversold + volume surge veya SuperTrend kırılımı sinyalleri.
- Coin başına cooldown süresi, aylık alım limiti.
- Tek seferlik ve aylık alım yüzde kapmaları.

### Risk ve Operasyon
- Otomatik BNB yakıt takviyesi (komisyon ödemesi için).
- Telegram bildirimleri (alım/satım/hata).
- `portalocker` ile güvenli state okuma-yazma (terminal <-> bot çakışmasını önler).
- 5 ardışık hatada güvenli shutdown + Telegram uyarısı.
- Docker `unless-stopped` restart politikası + healthcheck.

## Kurulum

### 1. .env dosyası oluşturun

```env
BINANCE_ENV=testnet                          # testnet | production

BINANCE_TESTNET_API_KEY=your_testnet_key
BINANCE_TESTNET_SECRET_KEY=your_testnet_secret
BINANCE_TESTNET_URL=https://testnet.binance.vision/api

BINANCE_LIVE_API_KEY=your_live_key
BINANCE_LIVE_SECRET_KEY=your_live_secret
BINANCE_LIVE_URL=https://api.binance.com/api

TELEGRAM_BOT_TOKEN=your_telegram_bot_token   # opsiyonel
TELEGRAM_CHAT_ID=your_telegram_chat_id        # opsiyonel
```

### 2. config.json düzenleyin

Modülleri açıp kapatın, coin listelerini ve parametreleri projenize göre ayarlayın. Mevcut örnek:

```json
{
    "modules": { "dca": true, "trading": false },
    "dca_coins": [
        { "symbol": "BTCUSDT", "interval_days": 7, "investment_usdt": 50 }
    ],
    "trading_strategy": "supertrend",
    "trading_risk": {
        "max_single_trade_pct": 2,
        "max_open_positions": 3,
        "trailing_stop_pct": 8.0,
        "hard_stop_pct": -8.0
    }
}
```

### 3. Docker ile çalıştırma

```bash
cd /home/prophetx/project/binance_bot/v11
docker compose up -d --build
```

Bu iki container başlatır:
- **trading_bot** — ana bot (`main.py`)
- **trading_control** — Unix socket kontrol sunucusu (`control_server.py`)

Loglar `logs/` dizinine yazılır. Healthcheck her 30 saniyede bir çalışır.

### Doğrudan Python ile çalıştırma (Docker'sız)

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python main.py
```

## Terminal CLI Aracı

Bot'la aynı hostta / containerda manuel işlem yapmak için:

```bash
# İnteraktif menü
python terminal.py

# Tek seferlik komutlar
python terminal.py balance                          # Bakiye özeti
python terminal.py buy --symbol BTCUSDT --amount 50 # Manuel alım (USDT)
python terminal.py sell --symbol BTCUSDT --qty all  # Manuel satım (miktar veya "all")
python terminal.py stop                              # Bot'u güvenli durdur
```

## Backtest Modülleri

Her modül `config.json` ve `.env` ayarlarını kullanır. Sonuçlar `.csv` dosyalarına yazılır.

| Dosya | Açıklama |
|---|---|
| `backtest.py` | Trading stratejisinin 4h klines üzerinde simülasyonu |
| `backtest_dca.py` | Sadece DCA zaman bazlı alım simülasyonu |
| `backtest_dca_long.py` | Uzun vadeli DCA (belirtilen gün sayısı, coin periyodu) |
| `backtest_hybrid.py` | DCA + Trading hibrit simülasyonu |
| `backtest_supertrend.py` | SuperTrend + DCA, mevcut parametrelerle |
| `backtest_full.py` | Tüm modülleri kapsayan tam simülasyon |

Çalıştırma örneği:

```bash
python backtest_supertrend.py
```

## Proje Yapısı

```
v11/
├── main.py              # Hibrit bot ana döngüsü (v10.9 - Legacy)
├── main_v11.py          # SmartBot v11.0 Hybrid (AI destekli - YENİ ANA BOT)
├── binance_client.py    # Binance API connector (retry + sembol filtreleri)
├── config.py            # .env + config.json yükleyici
├── config.json          # Strateji ve risk ayarları
├── control_server.py    # Unix socket stop sunucusu
├── healthcheck.py       # Docker healthcheck (socket ping)
├── terminal.py          # CLI terminal aracı (manuel alım/satım/bakiye)
├── backtest.py          # Trading backtest (4h)
├── backtest_dca.py      # DCA backtest
├── backtest_dca_long.py # DCA uzun vadeli backtest
├── backtest_hybrid.py   # Hibrit backtest
├── backtest_supertrend.py # SuperTrend + DCA backtest
├── backtest_full.py     # Tam backtest
├── risk_engine.py       # Risk Engine (Circuit breakers, Kelly, Portfolio heat)
├── regime_classifier.py # Regime Classifier (LightGBM + Heuristic)
├── smart_dca.py         # Smart DCA (Ichimoku + SuperTrend + RSI + Volume)
├── strategy_trend.py    # Trend Following stratejisi
├── strategy_meanrev.py  # Mean Reversion stratejisi
├── strategy_breakout.py # Breakout stratejisi
├── param_optimizer.py   # Param Optimizer (Optuna walk-forward + Shadow testing)
├── metrics.py           # Prometheus metrics
├── Dockerfile           # Python 3.11 slim
├── docker-compose.yml   # bot + control + redis + prometheus + grafana + loki + promtail
├── requirements.txt     # Bağımlılıklar
├── state.json           # Çalışma anı durumu (kalıcı - DCA pozisyonları)
├── risk_state.json      # Risk engine state (auto-created)
├── smart_bot_state.json # Bot state (auto-created)
├── .env                 # API anahtarları (git'e eklenmez)
└── logs/                # Log dosyaları (rotasyonlu, 10MB x 5)
```

## Bağımlılıklar

- `python-binance` — Binance API istemcisi
- `pandas`, `numpy` — Teknik indikatör hesaplamaları
- `python-dotenv` — Ortam değişkenleri
- `requests` — Telegram bildirimleri
- `portalocker` — state.json dosya kilidi
- `tenacity` — API çağrılarında exponential backoff retry

## Uyarı

Bu yazılım finansal tavsiye değildir. Kripto piyasasında yüksek risk vardır. Bot'u önce **testnet** ortamında deneyin; canlıya geçmeden önce risk parametrelerini (`hard_stop_pct`, `max_single_trade_pct`, `max_open_positions`) kendi risk toleransınıza göre ayarlayın.
