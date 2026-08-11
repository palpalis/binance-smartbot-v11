# Binance SmartBot v11.0 Hybrid — Kapsamlı Proje Raporu

---

## 📋 İçindekiler

1. [Proje Genel Bakış](#1-proje-genel-bakış)
2. [AI Destekli Bot Mimarisi](#2-ai-destekli-bot-mimarisi)
3. [Katmanlı Güvenlik ve Risk Yönetimi](#3-katmanlı-güvenlik-ve-risk-yönetimi)
4. [Dört Strateji Motoru](#4-dört-strateji-motoru)
5. [Akıllı DCA (Dollar-Cost Averaging)](#5-akıllı-dca-dollar-cost-averaging)
6. [Piyasa Rejim Sınıflandırıcı (ML + Heuristic)](#6-piyasa-rejim-sınıflandırıcı-ml--heuristic)
7. [Parametre Optimizasyonu (Optuna)](#7-parametre-optimizasyonu-optuna)
8. [Kurulum ve Dağıtım](#8-kurulum-ve-dağıtım)
9. [Kullanım Kılavuzu](#9-kullanım-kılavuzu)
10. [İzleme ve Metrikler](#10-izleme-ve-metrikler)
11. [Dosya Yapısı](#11-dosya-yapısı)
12. [Sık Sorulan Sorular](#12-sık-sorulan-sorular)

---

## 1. Proje Genel Bakış

### 🎯 Vizyon
> **Akıllı, Kendi Kendini Yöneten Trading Botu** — Piyasa rejimini anlayan, riski dinamik hesaplayan, parametreleri sürekli optimize eden, kârı bileşik büyüterek (compound) kendi kendini finanse eden, Binance Spot piyasasında 7/24 güvenli otomatik alım-satım yapan production-ready trading botu.

### 🤖 SmartBot v11.0 Nedir?
Binance SmartBot v11.0, **yapay zeka destekli, hibrit mimarili, üretim-hazır (production-ready)** bir kripto para otomatik alım-satım botudur. Klasik "sabit kural" botlarının ötesinde; **piyasa rejimini anlayan, riski hesaplayan, parametreleri sürekli optimize eden, kendi kendini finanse eden** bir sistemdir.

### ✨ Temel Özellikler
| Özellik | Açıklama |
|---------|----------|
| **AI Destekli** | LightGBM tabanlı piyasa rejim sınıflandırıcı + Optuna parametre optimizasyonu |
| **Hibrit Mimarisi** | 5 katmanlı: Güvenlik → Portföy → Risk → Strateji → AI Danışman |
| **4 Paralel Strateji** | Smart DCA + Trend Following + Mean Reversion + Breakout |
| **Kendini Finanse Eden** | Aylık compound (kar dağılımı), BNB auto-buy, nakit rezerv yönetimi |
| **Dayanıklı** | Docker `unless-stopped`, healthcheck, circuit breakers, state persistence |
| **Şeffaf** | Prometheus + Grafana + Loki tam gözlemlenebilirlik stack'i |

---

## 2. AI Destekli Bot Mimarisi

### 🏗️ 5 Katmanlı Mimari

```
┌─────────────────────────────────────────────────────────────┐
│                    KATMAN 5: AI DANIŞMAN                     │
│  ┌─────────────────────┐  ┌─────────────────────────────┐   │
│  │ RegimeManager       │  │ ParamOptimizer (Optuna)     │   │
│  │ • LightGBM (ML)     │  │ • Walk-forward optimization │   │
│  │ • Heuristic fallback│  │ • Shadow testing            │   │
│  │ • 8 Rejim sınıfı    │  │ • TPE sampler + Pruning     │   │
│  └─────────────────────┘  └─────────────────────────────┘   │
└─────────────────────────────────────────────────────────────┘
┌─────────────────────────────────────────────────────────────┐
│                    KATMAN 4: STRATEJİ MOTORLARI              │
│  ┌──────────┐ ┌──────────┐ ┌────────────┐ ┌────────────┐    │
│  │Smart DCA │ │ Trend    │ │ MeanRev    │ │ Breakout   │    │
│  │Ichimoku+ │ │ SuperTrend│ │ RSI+BB    │ │ Donchian   │    │
│  │SuperTrend│ │ ADX+Pyramid│ │ Volume    │ │ Volume+Retest│   │
│  └──────────┘ └──────────┘ └────────────┘ └────────────┘    │
└─────────────────────────────────────────────────────────────┘
┌─────────────────────────────────────────────────────────────┐
│                    KATMAN 3: RİSK MÜHENDİSLİĞİ               │
│  • Kelly Criterion (1/4 Kelly = %25 güvenli)               │
│  • Volatility-adjusted position sizing                      │
│  • Regime-aware risk multipliers                            │
│  • ATR-based stops (hard/trailing/time)                     │
└─────────────────────────────────────────────────────────────┘
┌─────────────────────────────────────────────────────────────┐
│                    KATMAN 2: PORTFÖY YÖNETİMİ                │
│  • Capital allocation (Cash %25, DCA %40, Trading %25)      │
│  • Monthly compound (kar dağılımı: %50/%30/%20)             │
│  • Rebalancing & nakit rezerv garantisi (%15 minimum)       │
└─────────────────────────────────────────────────────────────┘
┌─────────────────────────────────────────────────────────────┐
│                    KATMAN 1: GÜVENLİK DEVRELERİ              │
│  🚨 Circuit Breakers: Daily/Weekly/Monthly loss limits      │
│  📉 Max Drawdown %15 | Portfolio Heat %60/%80               │
│  🔗 Correlation shock | Volatility spike | Black swan       │
│  ⚡ API failure tracking | Auto-shutdown on critical        │
└─────────────────────────────────────────────────────────────┘
```

### 🔄 Veri Akışı
```
Binance API (4h klines) 
    → FeatureEngineer (60+ teknik indikatör)
    → RegimeManager (ML + Heuristic) → Mevcut Rejim + Güven
    → RiskEngine (Circuit check + Position sizing)
    → Strateji Motorları (Rejim filtresiyle çalışır)
    → Binance API (Emir gönderme)
    → State Persistence (portalocker ile güvenli)
    → Metrics (Prometheus) + Logs (Loki) + Telegram
```

---

## 3. Katmanlı Güvenlik ve Risk Yönetimi

### 🚨 Katman 1: Circuit Breakers (Kesin Durdurma)
| Devre | Limit | Cooldown | Açıklama |
|-------|-------|----------|----------|
| **Daily Loss** | -%2 | 24 saat | Günlük zarar limiti |
| **Weekly Loss** | -%5 | 168 saat | Haftalık zarar limiti |
| **Monthly Loss** | -%10 | 720 saat | Aylık zarar limiti |
| **Max Drawdown** | -%15 | 168 saat | Peak'ten maksimum çekilme |
| **Portfolio Heat** | %80 kritik | 12 saat | Toplam risk marjı |
| **Correlation Shock** | >%80 | 24 saat | Pozisyonlar arası korelasyon |
| **Volatility Spike** | ATR 3x | 12 saat | Ani volatilite artışı |
| **Black Swan** | -%8 tek mum | 6 saat | Çöküş koruması |
| **API Failure** | 3 ardışık | - | Bağlantı sorunu |

> **Önemli:** Circuit breaker tetiklenince **tüm trading durur**, sadece DCA (aylık limit kontrolüyle) devam edebilir. Telegram anında bildirim gönderir.

### 🛡️ Katman 3: Risk Mühendisliği Detayları

#### Kelly Criterion (Güvenli: 1/4 Kelly)
```
f* = (b*p - q) / b
b = reward/risk ratio (varsayılan 2.0 = 1:2)
p = win_rate (varsayılan %55)
q = 1-p
Kelly_safe = f* × 0.25  → Maksimum %0.625 sermaye per trade
```

#### Pozisyon Boyutlandırma Formülü
```
position_pct = kelly_safe × regime_mult × vol_adj × corr_adj × heat_adj
position_pct = min(position_pct, max_single_trade_pct)  // Hard cap: %1.5
position_usdt = equity × position_pct
position_usdt = min(position_usdt, available_cash × 0.9)  // %10 buffer
```

#### Rejim Risk Çarpanları
| Rejim | Risk Multiplier | Açıklama |
|-------|----------------|----------|
| BULL_TREND | 1.0 | Normal risk |
| WEAK_TREND | 0.7 | Azaltılmış |
| SIDEWAYS_LOW_VOL | 0.5 | Düşük risk |
| SIDEWAYS_HIGH_VOL | 0.6 | Orta-düşük |
| BEAR_TREND | 0.3 | Minimum (sadece DCA) |
| HIGH_VOL | 0.4 | Düşük (sadece DCA) |
| CRASH_RECOVERY | 0.7 | Orta |

#### Stop Hesaplamaları (ATR Bazlı)
```
atr_pct = ATR / entry_price
hard_mult = base_hard_mult × regime_adj
trail_mult = base_trail_mult × regime_adj

LONG:
  hard_stop = entry × (1 - hard_mult × atr_pct)
  trailing_stop = entry × (1 - trail_mult × atr_pct)

SHORT:
  hard_stop = entry × (1 + hard_mult × atr_pct)
  trailing_stop = entry × (1 + trail_mult × atr_pct)
```

| Strateji | Hard Mult | Trail Mult | Time Stop |
|----------|-----------|------------|-----------|
| Trend | 2.5 | 3.0 | 30 gün |
| MeanRev | 1.5 | 2.0 | 10 gün |
| Breakout | 2.0 | 2.5 | 15 gün |
| DCA | 3.0 | 4.0 | 90 gün |

### 💰 Katman 2: Portföy Yönetimi

#### Sermaye Dağılımı (Varsayılan)
```json
{
  "cash_reserve": 0.25,    // %25 nakit (min %15 garantili)
  "dca_pool": 0.40,        // %40 DCA birikimi
  "trading_pool": 0.25,    // %25 aktif trading
  "profit_pool": 0.10      // %10 compound için
}
```

#### Aylık Compound (Her Ay 1'i 04:00 UTC)
```python
monthly_profit = portfolio.monthly_pnl
reinvest = monthly_profit × 0.50    # %50 → trading pool
dca_boost = monthly_profit × 0.30   # %30 → DCA pool
withdraw = monthly_profit × 0.20    # %20 → çekilebilir nakit
```

---

## 4. Dört Strateji Motoru

### 4.1 Smart DCA (Dollar-Cost Averaging) — Her Zaman Aktif

#### Modlar
| Mod | Açıklama | Kullanım Alanı |
|-----|----------|----------------|
| `FIXED_INTERVAL` | Her X günde bir sabit alım | Basit birikim |
| `TREND_FILTERED` | Sadece trend yönünde alım | Trend takip + DCA |
| `DIP_ENHANCED` | Dipte miktar artırma (×1.5) | Alçak fırsatları |
| `VOLATILITY_ADJUSTED` | Volatiliteye göre miktar ayarı | Risk dengeli |
| `SMART_COMBO` | **Tümü bir arada (varsayılan)** | **En kapsamlı** |

#### Smart Combo Karar Mantığı
```python
# 1. Temel izin: Trend yukarı veya nötr mü?
base_allowed = (supertrend == 1) and (price_vs_cloud >= 0)

# 2. Tepe kaçınma: RSI > 70 ve fiyat bulut üstünde mi?
if rsi > 70 and price_vs_cloud > 0: 
    should_buy = False  # Tepe riski

# 3. Dip artırma: RSI < 40 VE hacim < ortalama
if is_dip: multiplier ×= 1.5

# 4. Volatilite ajustonu: Hedef %2 günlük vol
vol_adj = min(1.5, max(0.7, 2.0 / max(atr_pct, 0.5)))
multiplier ×= vol_adj

# 5. Funding rate bonus: Negatif funding'te +%10
if funding_rate <= 0: multiplier ×= 1.1

# 6. Taze mum bonusu: 4h mum yeni kapanmışsa +%5
if candle_age < 4.5h: multiplier ×= 1.05

# Max multiplier: 2.0
```

#### DCA Config Örneği (config.json)
```json
{
  "dca_coins": [
    { "symbol": "BTCUSDT", "interval_days": 7, "investment_usdt": 30 },
    { "symbol": "ETHUSDT", "interval_days": 5, "investment_usdt": 25 },
    { "symbol": "SOLUSDT", "interval_days": 3, "investment_usdt": 20 },
    { "symbol": "BNBUSDT", "interval_days": 7, "investment_usdt": 15 },
    { "symbol": "LINKUSDT", "interval_days": 5, "investment_usdt": 10 }
  ],
  "dca_ichimoku_filter": true
}
```

---

### 4.2 Trend Following — Sadece BULL/WEAK/RECOVERY Rejiminde

#### Giriş Sinyali
- **SuperTrend** yukarı kesişimi (trend 1)
- **ADX > 25** (güçlü trend)
- **Fiyat > SuperTrend line**

#### Pyramiding (Maks 2 Ekleme)
```
Pyramid tetik: Kâr > %5
Pyramid boyutu: Orijinal pozisyon × %25 (config.pyramid_size_pct)
Max eklemeler: 2
Yeni ortalama: (eski_toplam × eski_ort + yeni_miktar × yeni_fiyat) / toplam_miktar
Stop'lar: Yeni ortalama fiyata göre yeniden hesaplanır
```

#### Çıkış Sinyalleri
| Sebep | Açıklama |
|-------|----------|
| `trend_sell` | SuperTrend aşağı kesişimi |
| `trailing_stop` | Trailing stop tetiklendi |
| `hard_stop` | Hard stop tetiklendi |
| `time_stop` | 30 gün geçti (config) |

---

### 4.3 Mean Reversion — Sadece SIDEWAYS_LOW/HIGH_VOL Rejiminde

#### Giriş Sinyali
- **RSI < 30** (aşırı satım) VEYA **BB pozisyon < 0.1** (alt banda yakın)
- **Volume surge** > 2x ortalama (onay)
- **Fiyat SuperTrend line'ın üzerinde** (destek)

#### Parametreler (config.json'da özelleştirilebilir)
```json
{
  "rsi_period": 14,
  "rsi_oversold": 30,
  "rsi_overbought": 70,
  "bb_period": 20,
  "bb_std": 2.0,
  "volume_surge_ratio": 2.0,
  "time_stop_days": 10
}
```

#### Çıkış Sinyalleri
| Sebep | Açıklama |
|-------|----------|
| `rsi_overbought` | RSI > 70 (aşırı alım) |
| `bb_top` | Fiyat üst banda dokundu |
| `trailing_stop` | Trailing stop tetiklendi |
| `hard_stop` | Hard stop tetiklendi |
| `time_stop` | 10 gün geçti |

---

### 4.4 Breakout — Sadece HIGH_VOL/BULL_TREND Rejiminde

#### Giriş Sinyali
1. **Donchian Channel** (20 periyot) üst bandı kırılımı
2. **Volume onayı** > 2x ortalama
3. **Retest bekleme** (opsiyonel, `wait_for_retest=true`)
   - Kırılım sonrası fiyat kırılan seviyeye geri dönene kadar bekle
   - Daha güvenli giriş, kaçıran fırsat riski

#### Parametreler
```json
{
  "dc_period": 20,
  "vol_confirm_mult": 2.0,
  "wait_for_retest": true,
  "target_pct": 15,      // %15 hedef
  "hard_stop_pct": 5     // %5 hard stop
}
```

#### Çıkış Sinyalleri
| Sebep | Açıklama |
|-------|----------|
| `target_hit` | %15 kâr hedefine ulaşıldı |
| `hard_stop` | %5 zarar limiti |
| `trailing_stop` | Trailing stop tetiklendi |
| `time_stop` | 15 gün geçti |

---

### 4.5 Opportunistic Buy — RSI + Volume Dip Alımları

#### Config
```json
{
  "enabled": true,
  "signal_type": "rsi_volume",
  "max_single_buy_pct": 1.5,
  "max_monthly_buy_pct": 8,
  "cooldown_hours": 12,
  "rsi_period": 14,
  "rsi_oversold": 35,
  "volume_surge_ratio": 2.0
}
```

#### Mantık
- **Sinyal**: RSI < 35 VE Volume > 2x MA20
- **Cooldown**: Aynı coinde 12 saat
- **Aylık limit**: Toplam portföyün %8'i
- **Tek seferde**: Portföyün %1.5'i

---

## 5. Akıllı DCA — Detaylı Teknik Analiz

### İchimoku Cloud Bileşenleri
| Bileşen | Formül | Periyot | Açıklama |
|---------|--------|---------|----------|
| **Tenkan-sen** | (9H + 9L) / 2 | 9 | Dönüş çizgisi (hızlı) |
| **Kijun-sen** | (26H + 26L) / 2 | 26 | Temel çizgi (yavaş) |
| **Senkou Span A** | (Tenkan + Kijun) / 2 | 26 ileri | Önde gelen Span A |
| **Senkou Span B** | (52H + 52L) / 2 | 26 ileri | Önde gelen Span B |
| **Chikou Span** | Close | 26 geri | Gecikmeli Span |
| **Kumo (Bulut)** | Senkou A & B arası | - | Destek/Direnç bölgesi |

#### Bulut Rengi ve Trend
- **Yeşil Bulut** (Senkou A > Senkou B) → **Bullish**
- **Kırmızı Bulut** (Senkou A < Senkou B) → **Bearish**
- **Fiyat Bulut Üstünde** → Güçlü yükseliş
- **Fiyat Bulut Altında** → Güçlü düşüş
- **Fiyat Bulut İçinde** → Kararsız/Geçiş

#### TK Cross (Tenkan-Kijun Kesişimi)
- **Golden Cross** (Tenkan ↑ kesişir Kijun) → Alım sinyali
- **Dead Cross** (Tenkan ↓ kesişir Kijun) → Satım sinyali

### SuperTrend Hesaplaması
```
ATR = EMA(TR, period=10)  // TR = max(H-L, |H-Cprev|, |L-Cprev|)
HL_Avg = (High + Low) / 2
Upper_Band = HL_Avg + 3.0 × ATR
Lower_Band = HL_Avg - 3.0 × ATR

Trend = 1 (Long)  if Close > Upper_Band_prev
Trend = -1 (Short) if Close < Lower_Band_prev
Trend = Trend_prev  otherwise

SuperTrend_Line = Trend == 1 ? Lower_Band : Upper_Band
```

---

## 6. Piyasa Rejim Sınıflandırıcı (ML + Heuristic)

### 8 Rejim Tanımı
| Rejim | Açıklama | Tercih Edilen Stratejiler | Kaçınılacak | Risk Mult | Bias |
|-------|----------|---------------------------|-------------|-----------|------|
| **BULL_TREND** | Güçlü yükseliş | Trend, DCA, Breakout | MeanRev | 1.0 | LONG |
| **WEAK_TREND** | Zayıf trend | Trend, DCA | Breakout, MeanRev | 0.7 | LONG |
| **SIDEWAYS_LOW_VOL** | Yatay, düşük vol | MeanRev, DCA | Trend, Breakout | 0.5 | NEUTRAL |
| **SIDEWAYS_HIGH_VOL** | Yatay, yüksek vol | MeanRev, Breakout | Trend | 0.6 | NEUTRAL |
| **BEAR_TREND** | Düşüş trendi | **Sadece DCA** | Trend, MeanRev, Breakout | 0.3 | CASH |
| **HIGH_VOL** | Kriz/panik | **Sadece DCA** | Trend, MeanRev, Breakout | 0.4 | CASH |
| **CRASH_RECOVERY** | Çöküşten toparlanma | DCA, Trend | MeanRev | 0.7 | LONG |
| **UNKNOWN** | Belirsiz | - | - | 0.5 | NEUTRAL |

### Feature Engineering (60+ Özellik)
| Kategori | Özellikler |
|----------|------------|
| **Trend** | EMA slope (20/50/100/200), Price vs EMA, HH/LL count, ADX, SuperTrend, TK cross, Kijun slope |
| **Volatilite** | ATR %, BB width, BB position, KC width, ATR percentile |
| **Momentum** | RSI (7/14), MACD hist, ROC (5/10/20/50), Momentum quality |
| **Hacim** | Volume trend, Volume surge, OBV, CVD |
| **Microstructure** | Funding rate, OI change, Basis (placeholder) |

### ML Model (LightGBM)
```python
# Eğitim verisi hazırlama
lookforward = 20  # 80 saat (4h × 20)
# Etiketler: Gelecek 20 mum getirisi/volatilitesine göre
# BULL_TREND: return > %15, vol < %3
# BEAR_TREND: return < -%15, vol < %3
# SIDEWAYS_LOW_VOL: |return| < %5, vol < %2
# SIDEWAYS_HIGH_VOL: |return| < %5, vol >= %2
# WEAK_TREND: %5 < return < %15 veya -%15 < return < -%5

# Model parametreleri
params = {
    'objective': 'multiclass',
    'num_class': 8,
    'metric': 'multi_logloss',
    'n_estimators': 200,
    'num_leaves': 31,
    'learning_rate': 0.05,
    'class_weight': 'balanced'
}
```

### Hibrit Karar Mekanizması
```python
# 1. Her iki yöntemle tahmin et
heuristic_regime, heuristic_probs = heuristic.classify(features)
ml_regime, ml_probs = ml_classifier.predict(df)  # Eğer eğitilmişse

# 2. Güven skorlarına göre birleştir
if ml_regime and ml_confidence > 0.6:
    final_regime = ml_regime
    method = "ML"
else:
    final_regime = heuristic_regime
    method = "Heuristic (ML düşük güven veya yok)"
```

### Periyodik Yeniden Eğitim
- Her 7 günde bir (configurable)
- Rolling window (son 90-180 gün verisi)
- Walk-forward validation ile overfitting önleme

---

## 7. Parametre Optimizasyonu (Optuna)

### Arama Uzayı (Search Space)
| Kategori | Parametreler |
|----------|--------------|
| **SuperTrend** | atr_period [7-20], multiplier [1.5-4.5] |
| **Trailing Stop** | trail_pct [3-15%], activation_pct [1-5%] |
| **Hard Stop** | stop_pct [-12% to -3%] |
| **DCA** | interval_days [3-14], investment_pct [0.5-3%], ichimoku_filter [T/F] |
| **MeanRev** | rsi_period [10-21], oversold [20-40], overbought [60-80], bb_period [15-30], bb_std [1.5-2.5] |
| **Breakout** | dc_period [10-30], vol_mult [1.5-3.0], retest_wait [T/F] |
| **Risk** | max_single_trade_pct [0.5-3%], max_positions [3-8], kelly_fraction [0.1-0.5] |
| **Rejim Mult** | bull [0.8-1.5], bear [0.1-0.5], sideways [0.3-0.8], highvol [0.2-0.6] |

### Composite Skor Fonksiyonu
```python
score = sharpe_score(100) + calmar_score(50) + wr_score + pf_score + hold_score - penalties

# Hedefler:
# Sharpe > 1.5 → max 100 puan
# Calmar > 1.0 → max 50 puan
# Win Rate > 55% → her %1 = 2 puan
# Profit Factor > 1.8 → her 0.1 = 5 puan
# Hold 3-20 gün → +10 puan, >30 gün → -10 puan
# Trade < 10 → -10 puan/trade
# MaxDD > 15% → -5 puan/%, >25% → -20 puan/%
```

### Walk-Forward Optimization
```
Train Window: 90 gün → Optimize (50 trial, 30 min timeout)
Test Window: 30 gün → Out-of-sample değerlendirme
Step: 30 gün → Kaydırıp tekrarla
```

**Çıktı**: Her pencere için en iyi parametreler + test metrikleri + genel ağırlıklı ortalama

### Shadow Testing (Canlı Öncesi)
- Yeni parametre setleri **sanal pozisyonlarla** test edilir
- Gerçek botla paralel çalışır, para riski yok
- Belirli süre (örn. 7 gün) sonra performans karşılaştırılır
- Onaylanırsa canlıya alınır

---

## 8. Kurulum ve Dağıtım

### 8.1 Gereksinimler
- **Docker** 20.10+ ve **Docker Compose** 2.0+
- **Linux** (Ubuntu 20.04+, Debian 11+, Kali)
- **Min 2GB RAM**, 2 CPU, 10GB disk
- **Binance API Key** (Testnet veya Live)

### 8.2 Hızlı Başlangıç (Docker - Önerilen)

```bash
# 1. Proje dizinine gir
cd /home/prophetx/project/binance_bot/v11

# 2. .env dosyası oluştur (API anahtarlarınızı girin)
cat > .env << 'EOF'
BINANCE_ENV=production
BINANCE_LIVE_API_KEY=your_api_key
BINANCE_LIVE_SECRET_KEY=your_secret_key
BINANCE_LIVE_URL=https://api.binance.com/api
TELEGRAM_BOT_TOKEN=your_bot_token
TELEGRAM_CHAT_ID=your_chat_id
EOF

# 3. config.json ayarlarını kontrol edin (varsayılanlar production için uygun)

# 4. Full stack'i başlat
docker-compose up -d --build

# 5. Logları izle
docker-compose logs -f trading_bot
```

### 8.3 Manuel Çalıştırma (Geliştirme/Test)

```bash
# Virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Bağımlılıklar
pip install -r requirements.txt

# Bot'u başlat
python main_v11.py
```

### 8.4 Docker Compose Servisleri

| Servis | Image | Port | Açıklama |
|--------|-------|------|----------|
| `trading_bot` | v11-trading_bot:latest | - | Ana bot (main_v11.py) |
| `trading_control` | v11-trading_control:latest | Unix socket | Stop komutu için |
| `redis` | redis:7-alpine | 6379 | Cache, pub/sub |
| `prometheus` | prom/prometheus:latest | 9090 | Metrics collection |
| `grafana` | grafana/grafana:latest | 3000 | Dashboard (admin/admin) |
| `loki` | grafana/loki:latest | 3100 | Log aggregation |
| `promtail` | grafana/promtail:latest | - | Log shipper |

### 8.5 Volume'lar (Kalıcı Veriler)
```yaml
volumes:
  - ./config.json:/app/config.json:ro
  - ./data:/app/data
  - ./logs:/app/logs
  - ./state.json:/app/state.json
  - ./risk_state.json:/app/risk_state.json
  - redis_data:/data
  - prometheus_data:/prometheus
  - grafana_data:/var/lib/grafana
  - loki_data:/loki
```

---

## 9. Kullanım Kılavuzu

### 9.1 Temel Komutlar

```bash
# Bot durumunu gör
docker-compose ps

# Logları canlı izle
docker-compose logs -f trading_bot

# Sadece bot'u yeniden başlat
docker-compose restart trading_bot

# Tüm stack'i durdur
docker-compose down

# Tüm stack'i durdur + volume'ları sil (TEMIZ BAŞLANGIÇ)
docker-compose down -v

# Image'ları yeniden build et
docker-compose build --no-cache
docker-compose up -d
```

### 9.2 Terminal CLI Aracı (Manuel Kontrol)

```bash
# Container içinde çalıştır
docker exec -it smart_bot_v11 python terminal.py

# VEYA host'ta (venv aktifse)
python terminal.py
```

**Terminal Menü Seçenekleri:**
```
1. Bakiye Özeti        → Tüm varlıklar + USDT karşılığı
2. Pozisyonlar         → Açık DCA/Trading pozisyonları
3. Manuel Alım         → Symbol + USDT miktarı gir
4. Manuel Satım        → Symbol + miktar (veya "all")
5. Bot Durdur          → Güvenli shutdown (state kaydeder)
6. Config Göster       → Mevcut ayarları listele
7. Rejim Bilgisi       → Mevcut piyasa rejimi + güven
8. Risk Durumu         → Circuit breakers, portfolio heat
```

### 9.3 Telegram Bildirimleri

Bot aşağıdaki olaylarda Telegram'a mesaj gönderir:
| Olay | Örnek Mesaj |
|------|-------------|
| Bot Başlangıcı | 🤖 SMART BOT v11.0 HYBRID BAŞLATILDI |
| DCA Alımı | 🟢 SMART DCA ALIM BTCUSDT - Miktar: 0.0005 @ $63,500 |
| Trend Girişi | 🟢 TREND GİRİŞ ETHUSDT - ADX: 28.5 |
| Trend Çıkışı | 🔴 TREND ÇIKIŞ BTCUSDT - K/Z: +%3.45 |
| MeanRev Girişi | 🟢 MEANREV GİRİŞ SOLUSDT - RSI: 28.5 |
| Breakout Girişi | 🟢 BREAKOUT GİRİŞ RENDERUSDT |
| Circuit Breaker | 🚨 GÜVENLİK DEVRESİ TETİKLENDİ - Daily loss: -2.1% |
| Günlük Rapor | 📊 GÜNLÜK RAPOR 2026-08-11 - Sermaye: $1,234.56 (+1.23%) |
| Aylık Compound | 📈 AYLIK COMPOUND - Kâr: $45.20 → Trading: $22.60 |

### 9.4 Grafana Dashboard (Port 3000)

**Erişim**: `http://<sunucu-ip>:3000` (varsayılan: admin / admin)

**Önemli Dashboard'lar**:
- **Portfolio Overview**: Toplam sermaye, nakit, pozisyonlar, PnL
- **Risk Metrics**: Portfolio heat, drawdown, circuit breaker status
- **Regime Tracker**: Zaman içinde rejim değişimleri, güven skorları
- **Strategy Performance**: Her stratejinin win rate, PnL, trade sayısı
- **System Health**: CPU, RAM, disk, Docker container status

### 9.5 Prometheus Metrics (Port 9090)

**Önemli Metrikler**:
```promql
# Sermaye
smartbot_portfolio_equity
smartbot_portfolio_cash
smartbot_portfolio_heat

# Risk
smartbot_circuit_breaker{breaker="daily_loss"}
smartbot_max_drawdown_pct

# Strateji
smartbot_trades_total{strategy="trend", action="entry"}
smartbot_pnl_usdt{strategy="meanrev"}
smartbot_win_rate{strategy="breakout"}

# Rejim
smartbot_regime{regime="BULL_TREND"}
smartbot_regime_confidence

# Sistem
smartbot_uptime_seconds
smartbot_loop_duration_seconds
smartbot_errors_total
```

---

## 10. İzleme ve Metrikler

### 10.1 Log Yapısı

```
logs/
├── smart_bot.log        # Ana bot logu (rotasyonlu: 10MB × 5)
├── hybrid_bot.log       # Legacy bot logu
└── dca_bot.log          # DCA modül logu
```

**Log Formatı**:
```
2026-08-11 22:30:15,123 [INFO] __main__: 📊 Rejim: BULL_TREND | Güven: 85.0% | Bias: LONG | Risk Mult: 1.0
2026-08-11 22:30:16,456 [INFO] smart_dca: 🟢 SMART DCA ALIM BTCUSDT | Miktar: 0.000512 | Fiyat: $63,421.50 | Harcanan: $32.48 | Ort. Maliyet: $61,234.12 | Sebep: Smart combo + DIP(x1.5) + VOL(x1.12)
```

### 10.2 State Dosyaları (Portalocker ile Güvenli)

| Dosya | İçerik | Güncelleme Sıklığı |
|-------|--------|-------------------|
| `state.json` | DCA pozisyonları, trading pozisyonları | Her döngü (5 dk) |
| `risk_state.json` | Circuit breakers, portfolio state, compound log | Her döngü |
| `smart_bot_state.json` | Bot runtime state, daily stats, regime history | Her döngü |
| `dca_state_<SYMBOL>.json` | Coin bazlı DCA geçmişi | Alım yapıldığında |
| `risk_state.json` | Risk engine kalıcı state | Her döngü |

### 10.3 Health Check

```bash
# Docker healthcheck (her 30 saniye)
docker inspect smart_bot_v11 | grep -A 10 Health

# Manuel kontrol
docker exec smart_bot_v11 python healthcheck.py
# Çıkış kodu 0 = sağlıklı, 1 = sağlıksız
```

---

## 11. Dosya Yapısı

```
v11/
├── 📄 Ana Uygulama
│   ├── main.py                 # Legacy HybridBot v10.9 (referans)
│   ├── main_v11.py             # 🎯 SmartBot v11.0 (ANA BOT)
│   ├── binance_client.py       # Binance API wrapper (retry + filters)
│   ├── config.py               # .env + config.json loader
│   ├── config.json             # ⚙️ Tüm strateji/risk ayarları
│   ├── control_server.py       # Unix socket stop server
│   ├── healthcheck.py          # Docker health check
│   ├── terminal.py             # CLI terminal aracı
│
├── 🧠 AI / Risk / Strateji Modülleri
│   ├── risk_engine.py          # Circuit breakers, Kelly, Portfolio heat
│   ├── regime_classifier.py    # LightGBM + Heuristic regime classifier
│   ├── smart_dca.py            # Ichimoku + SuperTrend + RSI + Volume DCA
│   ├── strategy_trend.py       # Trend Following (SuperTrend + ADX + Pyramid)
│   ├── strategy_meanrev.py     # Mean Reversion (RSI + BB + Volume)
│   ├── strategy_breakout.py    # Breakout (Donchian + Volume + Retest)
│   ├── param_optimizer.py      # Optuna walk-forward + Shadow testing
│   ├── metrics.py              # Prometheus metrics collector
│
├── 📊 Backtest Modülleri
│   ├── backtest.py             # Trading backtest (4h)
│   ├── backtest_dca.py         # DCA backtest
│   ├── backtest_dca_long.py    # Uzun vadeli DCA
│   ├── backtest_hybrid.py      # Hibrit backtest
│   ├── backtest_supertrend.py  # SuperTrend + DCA
│   ├── backtest_full.py        # Tam simülasyon
│   ├── backtest_walkforward.py # Walk-forward framework
│
├── 🐳 Deployment
│   ├── Dockerfile              # Python 3.11 slim (non-root user)
│   ├── docker-compose.yml      # Full stack (7 servis)
│   ├── requirements.txt        # Python bağımlılıkları
│   ├── prometheus.yml          # Prometheus config
│   ├── loki-config.yml         # Loki config
│   ├── promtail-config.yml     # Promtail config
│   ├── grafana/                # Dashboard + datasource provisioning
│
├── 💾 State / Config
│   ├── .env                    # API keys (GIT'TE YOK!)
│   ├── state.json              # DCA + Trading pozisyonları
│   ├── risk_state.json         # Risk engine state
│   ├── smart_bot_state.json    # Bot runtime state
│   ├── dca_state_*.json        # Coin bazlı DCA state
│
├── 📚 Dokümantasyon
│   ├── README.md               # Proje tanıtımı + kurulum
│   ├── PROJE_RAPORU_v11.md     # 📖 BU DOSYA
│   ├── SESSION_SUMMARY_20260811.md  # Geliştirme geçmişi
│   ├── SMART_BOT_STRATEGY.md   # Strateji detay belgesi
│   ├── sitem_mimarisi.txt      # Mimari şeması
│
└── 📁 Runtime
    ├── logs/                   # Rotasyonlu loglar (10MB × 5)
    ├── data/                   # Veri dosyaları
    ├── __pycache__/            # Python cache
    └── .venv/                  # Virtual environment
```

---

## 12. Sık Sorulan Sorular (SSS)

### ❓ Genel Sorular

**Q: Bot testnet mi canlı mı çalışıyor?**
A: `.env` dosyasındaki `BINANCE_ENV=production` canlı, `testnet` testnet için. Config.py otomatik algılar.

**Q: Ne kadar bütçe gerekiyor?**
A: Minimum **$50-100** önerilir (DCA için). Config.json'da `investment_usdt` ve `max_single_trade_pct` ayarlayarak küçültülebilir.

**Q: Bot para kaybedebilir mi?**
A: **EVET.** Kripto piyasası risklidir. Circuit breaker'lar büyük kayıpları sınırlar ama sıfır risk yoktur. Sadece kaybedebileceğiniz parayla çalıştırın.

**Q: Hangi coinler destekleniyor?**
A: Binance USDT pair'lerinin hepsi. `config.json`'da `dca_coins` ve `trading_coins` listelerini düzenleyin.

**Q: Birden fazla bot çalıştırabilir miyim?**
A: Evet, farklı port/volume ile. Ancak aynı API key ile rate limit aşılabilir.

---

### ⚙️ Teknik Sorular

**Q: `state.json` bozulursa ne olur?**
A: Bot başlangıçta `state.json` okur, hata verirse yedekten veya sıfırdan başlar. `portalocker` çakışmaları önler.

**Q: Circuit breaker tetiklenirse nasıl sıfırlanır?**
A: Cooldown süresi (24-720 saat) dolunca otomatik sıfırlanır. Acil durumda `risk_state.json` silinip bot yeniden başlatılabilir (pozisyonlar kaybolur).

**Q: LightGBM modeli nasıl eğitilir?**
```python
# Terminal'de
python -c "
from regime_classifier import RegimeManager
import pandas as pd
rm = RegimeManager(use_ml=True)
# Geçmiş veri çek (örn. 6 ay 4h klines)
df = pd.read_parquet('btc_4h_6months.parquet')
result = rm.train_ml(df)
print(result)
"
```

**Q: Prometheus metrikleri nasıl özel dashboard'a eklenir?**
A: Grafana'da `smartbot_` prefix'li metrikleri seçin. `rate()`, `increase()`, `histogram_quantile()` fonksiyonları kullanın.

**Q: `unhealthy` health status ne anlama geliyor?**
A: `healthcheck.py` Unix socket'e ping atıyor, kontrol server cevap vermiyorsa unhealthy. `smart_bot_control` container'ının loglarını kontrol edin.

---

### 🔧 Sorun Giderme

| Sorun | Olası Sebep | Çözüm |
|-------|-------------|-------|
| Bot başlıyor ama hemen çıkıyor | `.env` eksik/yanlış | `.env` dosyasını kontrol edin |
| `PermissionError: /app/logs` | Docker build eski | `docker-compose build --no-cache` |
| `smart_bot_control` restarting | `/tmp/trading_bot.sock` permission | Container yeniden build edildi mi? |
| DCA alım yapmıyor | Nakit rezerv < %15 | USDT ekleyin veya bekleyin |
| Trading sinyali yok | Rejim SIDEWAYS | Normal, rejim değişince aktif olur |
| Telegram gelmiyor | Token/Chat ID yanlış | `.env` ve bot father kontrolü |

---

### 📞 Destek ve Katkı

- **Issues**: GitHub Issues (eğer public repo ise)
- **Logs**: `docker-compose logs -f trading_bot | grep -i error`
- **Debug Mode**: `LOG_LEVEL=DEBUG python main_v11.py`

---

## 📝 Versiyon Geçmişi

| Versiyon | Tarih | Değişiklikler |
|----------|-------|---------------|
| **v11.0** | 2026-08-11 | AI destekli hibrit mimari, 5 katman, 4 strateji, ML regime, Optuna |
| v10.9 | 2026-06 | HybridBot (DCA + Trading + Opportunistic), Docker, Telegram |
| v10.8 | 2026-05 | SuperTrend + DCA, basic risk management |
| v10.7 | 2026-04 | İlk DCA + Trading hibrit |

---

## ⚖️ Yasal Uyarı

> **BU YAZILIM FİNANSAL TAVSİYE DEĞİLDİR.**
> 
> Kripto para piyasaları yüksek volatilite ve risk içerir. Bu bot **eğitim ve araştırma amaçlı** geliştirilmiştir. Gerçek para ile kullanmadan önce:
> 1. Testnet ortamında kapsamlı test yapın
> 2. Risk parametrelerini (`hard_stop_pct`, `max_single_trade_pct`, `max_open_positions`) kendi risk toleransınıza göre ayarlayın
> 3. Sadece kaybedebileceğiniz parayla işlem yapın
> 3. Bot performansını sürekli izleyin ve gerektiğinde müdahale edin
> 
> **Yazar sorumluluk kabul etmez.**

---

## 📞 İletişim

- **Proje Sahibi**: ProphetX
- **Proje**: HackerSuiteAI (HSA) entegrasyonu planlanıyor
- **Vizyon**: "AI Siber Asker" — Tam otonom siber güvenlik + trading orkestrasyonu

---

**📄 Rapor Tarihi**: 2026-08-11 22:45  
**📁 Dosya**: `/home/prophetx/project/binance_bot/v11/PROJE_RAPORU_v11.md`  
**🔖 Versiyon**: v11.0 Hybrid (SmartBot)  

---

*Bu rapor, projenin tüm teknik detaylarını, mimarisini, kullanımını ve AI destekli karar mekanizmalarını kapsamlı şekilde belgelemek amacıyla hazırlanmıştır. Gelecekteki geliştirme, bakım ve yeni takım üyeleri için referans kaynağı olarak hizmet edecektir.*