# SMART BOT STRATEJİ BELGESİ v11.0
## "Küçük Bütçe, Büyük Zeka, Sıfır Batma Riski"

---

### 🎯 VİZYON
**Aylık $50-150** düzenli aportla, **kendi kendini finanse eden**, **hiçbir tek trade ile batmayan**, **piyasa koşullarına uyum sağlayan** akıllı bir ticaret robotu.

**Hedef:** 18-24 ay içinde aylık aport artık **gereksiz hale gelsin** (bot kendi karından büyüsün).

---

### 🧠 KARAKTER: "KURNAZ TİCARETÇİ"
- **Açgözlü değil, sabırlı** — fırsat bekler, zorlamaz
- **Kayıpla razı değil, kayıp kabul etmez** — erken keser, kârını korur
- **Ego yok** — yanlış olduğunda hemen認め, yön değiştirir
- **Piyasa ile argüman etmez** — piyasa her zaman haklıdır
- **Bileşik faiz dini** — her kâr bir sonraki trade'in sermayesi olur

---

### 🏗️ MİMARİ: 5 KATMANLI GÜVENLİK

```
┌─────────────────────────────────────────────────────────────┐
│  KATMAN 5: AI DANIŞMAN (Regim + Parametre + Ensemble)       │  ← "Beyin"
├─────────────────────────────────────────────────────────────┤
│  KATMAN 4: STRATEJİ MOTORU (DCA + Trend + MeanRev + Break) │  ← "Kollar"
├─────────────────────────────────────────────────────────────┤
│  KATMAN 3: RİSK MÜHENDİSLİĞİ (Kelly + Vol + Corr + Heat)   │  ← "Kalkan"
├─────────────────────────────────────────────────────────────┤
│  KATMAN 2: PORTFÖY YÖNETİCİSİ (Compound + Rebalance)       │  ← "Kalpp"
├─────────────────────────────────────────────────────────────┤
│  KATMAN 1: GÜVENLİK DEVRELERİ (Circuit Breakers + Kill)    │  ← "Kanıta"
└─────────────────────────────────────────────────────────────┘
```

---

### 📊 KATMAN 1: GÜVENLİK DEVRELERİ (ZORUNLU, AŞILMAZ)

| Devre | Tetikleyici | Aksiyon |
|-------|-------------|---------|
| **Günlük Loss Limit** | Günlük PnL ≤ -2% | Tüm yeni pozisyonlar DURDUR, açıklar koruma stop'a |
| **Haftalık Loss Limit** | Haftalık PnL ≤ -5% | Trading modülü KAPAT, sadece DCA çalışır |
| **Aylık Loss Limit** | Aylık PnL ≤ -10% | BOT TAMAMEN DURUR, manuel onayla başlar |
| **Max Drawdown** | Peak'ten ≥ -15% | Pozisyon boyutları %50'ye düşürülür |
| **Correlation Shock** | Açık pozisyonlar corr > 0.8 | Yeni pozisyon YASAK, var olanlar azaltılır |
| **Volatility Spike** | ATR 3x ortalama | Stop'lar genişletilir, pozisyon %50 azaltılır |
| **Black Swan** | Anlık ≥ -8% tek mum | Tüm pozisyonlar MARKET SAT (panic button) |
| **API/Conn Fail** | 3 ardışık hata | Döngü durur, 5 dk bekle, yeniden dene |

**Kural:** Bu devreler **AI'dan, stratejiden, kullanıcıdan BAĞIMSIZDIR**. Kod seviyesinde hard-coded.

---

### 📈 KATMAN 2: PORTFÖY YÖNETİCİSİ

#### Sermaye Bölüşümü (Dinamik)
```
Toplam Sermaye = USDT Nakit + Açık Pozisyon Değeri + DCA Birikimi
```

| Havuz | Amaç | Maks % | Yönetim |
|-------|------|--------|---------|
| **Nakit Rezerv** | Fırsat + Güvenlik | 20-30% | Asla < 15% |
| **DCA Havuzu** | Düzenli birikim | 40-50% | Aylık aport buraya |
| **Trading Havuzu** | Aktif kar yapma | 20-30% | Kelly ile hesaplanır |
| **Kâr Havuzu** | Compound + Çekim | 10%+ | Aylık %50 compound, %50 güvenli |

#### Bileşik Büyüme Motoru
- **Günlük:** Kar/zarar hesapla → risk bütçesini güncelle
- **Haftalık:** Performans analizi → strateji ağırlıklarını ayarla
- **Aylık:** 
  - Kârın %50'si **Trading Havuzuna** (büyüme)
  - Kârın %30'u **DCA Havuzuna** (güvence)
  - Kârın %20'si **Çekilebilir/Nakit** (yaşam gideri / güvenlik)

#### Kelly Criterion Pozisyon Hesabı
```
f* = (bp - q) / b
b = kazanç/stop oranı (örn: 2.0 = %4 kâr / %2 stop)
p = win rate (backtest + live geçmişinden)
q = 1 - p

GÜVENLİ KELLY: f = f* × 0.25 (yarım Kelly bile riskli, 1/4 Kelly kullan)
Maks pozisyon = min(Kelly, max_single_trade_pct, available_capital)
```

---

### 🎯 KATMAN 3: RİSK MÜHENDİSLİĞİ

#### Dinamik Pozisyon Büyüklüğü
```python
base_size = equity × kelly_fraction × regime_multiplier × volatility_adj

regime_multiplier:
  - STRONG_TREND:    1.0   (tam risk)
  - WEAK_TREND:      0.7
  - SIDEWAYS:        0.5   (mean reversion için)
  - HIGH_VOL:        0.4
  - CRASH_RECOVERY:  0.3

volatility_adj = atr_20d_avg / atr_current  (vol düşükse büyüt, yüksekse küçült)
```

#### Portföy Isısı (Portfolio Heat)
```
Heat = Σ (pozisyon_değeri × atr_pct × corr_factor) / equity
- Heat > 60% → yeni pozisyon YASAK
- Heat > 80% → mevcut pozisyonları azalt
```

#### Korelasyon Yönetimi
- Açık pozisyonlar arası **30 günlük rolling korelasyon** hesapla
- Yeni pozisyon açarken: `max(0, 1 - corr_with_existing)` çarpanı uygula
- BTC/ETH korelasyonu > 0.85 → ikisinden sadece birine izin ver

#### Stop Yönetimi (Akıllı)
| Stop Türü | Hesaplama | Özellik |
|-----------|-----------|---------|
| **Hard Stop** | entry × (1 - atr_mult × atr_pct) | Katlanmaz, anlık koruma |
| **Trailing Stop** | peak × (1 - trail_pct) | Kâr kilitler, trend takip eder |
| **Time Stop** | max_hold_days geçince | Yanlış trade'i zamanla keser |
| **Regime Stop** | Rejim değişince | Trend biterse anlık çık |

---

### 🤖 KATMAN 4: STRATEJİ MOTORU (4 ALT MOTOR)

#### 1. SMART DCA (Akıllı Birikim) — %40-50 Sermaye
```
Normal DCA: Her X günde $Y al
SMART DCA:
  - Sadece trend YUKARI veya SIDEWAYS iken al (Ichimoku Cloud > Price)
  - Dip algılama: RSI < 40 + Volume < avg → miktar 1.5x
  - Tepe kaçınma: RSI > 70 + Price > Cloud → o periyot atlanır
  - Mikro zamanlama: 4h mum kapanışı + funding rate negatif ise al
```
**Coinler:** BTC, ETH, SOL, BNB, ARB, OP (max 6, likidite > $500M)

#### 2. TREND FOLLOWER (Trend Takip) — %30-40 Trading Havuzu
```
Strateji: SuperTrend(10,3) + EMA(200) filtresi + ADX > 25
Giriş: SuperTrend flip UP + Close > EMA200 + ADX > 25
Çıkış: SuperTrend flip DOWN VEYA Trailing hit VEYA Time stop (30g)
Pozisyon: Pyramiding — her %5 kârdra %25 ekleme (max 3 kat)
```

#### 3. MEAN REVERSION (Ortalama Dönüş) — %20-30 Trading Havuzu
```
Sadece SIDEWAYS rejimde aktif
Giriş: RSI(14) < 30 + BB alt band + Volume surge + Funding < 0
Çıkış: RSI > 60 VEYA BB orta band VEYA Time stop (10g)
Pozisyon: Tek giriş, tek çıkış (scalping tarzı)
```

#### 4. BREAKOUT HUNTER (Kırılım Avcısı) — %10-20 Trading Havuzu
```
Hacimli kırılım: 20g Donchian üstü kırılım + Volume > 2x avg
Giriş: Kapanış kırılım + retest bekle (opsiyonel)
Çıkış: %15 kâr VEYA %5 stop VEYA 15 gün
Pozisyon: Küçük, agresif (lottery ticket)
```

---

### 🧠 KATMAN 5: AI DANIŞMAN (HİBRİT KARAR)

#### Regim Sınıflandırıcı (LightGBM - Hafif, Hızlı)
```
Özellikler (4h mumlar, 200 bar):
  - Trend: EMA slope, ADX, SuperTrend state, Higher Highs/Lows
  - Volatilite: ATR%, BB width, Keltner width
  - Momentum: RSI, MACD histogram, ROC
  - Hacim: Volume trend, OBV slope, CVD
  - Micro: Funding rate, OI change, Basis, Liq levels

Çıktılar (4 sınıf + olasılık):
  0: BEAR_TREND      (kısa pozisyon / nakit)
  1: SIDEWAYS_LOW_VOL (mean rev / DCA)
  2: SIDEWAYS_HIGH_VOL (bekle / küçük breakout)
  3: BULL_TREND       (uzun pozisyon / pyramid)

Eğitim: Walk-forward, her 30 günde bir yeniden eğit (rolling window)
```

#### Parametre Optimizatörü (Optuna - Günlük)
```
Hedef: Sharpe > 1.5, MaxDD < 15%, Calmar > 1.0
Parametreler:
  - SuperTrend: period(7-14), mult(2.0-4.0)
  - Trailing: 5%-12%
  - DCA interval: 3-14 gün
  - RSI thresholds: buy(25-40), sell(60-75)
  - Position multipliers per regime

Yöntem: TPE sampler, 50 trial/gün, pruning enabled
Kaydet: En iyi 5 config → shadow test → canlıya al
```

#### Ensemble Sinyal Birleştirici
```
final_signal = Σ (strategy_signal_i × weight_i × confidence_i × regime_fit_i)

Ağırlıklar (dinamik, performansa göre):
  - DCA:          0.20 (sabir, her zaman aktif)
  - Trend:        0.35 (bull trendde 0.50)
  - MeanRev:      0.25 (sideways'de 0.40)
  - Breakout:     0.10 (vol spike'de 0.20)
  - AI_Regime:    0.10 (her zaman)

Karar: 
  - Score > 0.6  → GÜÇLÜ AL
  - Score 0.2-0.6 → ZAYIF AL ( yarı pozisyon)
  - Score -0.2-0.2 → BEKLE
  - Score < -0.2 → SAT / KAÇ
```

---

### 💰 BÜTÇE VE BÜYÜME PLANI

#### Senaryo: Aylık $100 Aport, Başlangıç $500

| Ay | Toplam Sermaye | Beklenen Getiri | Birikim | Not |
|----|----------------|-----------------|---------|-----|
| 1-3 | $500-800 | %3-5/ay | $300-600 | Öğrenme, küçük pozisyonlar |
| 4-6 | $1,100-1,700 | %5-8/ay | $600-900 | Rejim modeli oturur |
| 7-12 | $2,500-5,000 | %8-12/ay | $1,500+ | Compound etkilenir |
| 13-18 | $6,000-12,000 | %10-15/ay | $3,000+ | Aport artık opsiyonel |
| 19-24 | $15,000+ | %12-18/ay | $5,000+ | **Kendi kendini finanse eder** |

**Kritik Eşikler:**
- $2,000: Trading havuzu %30'a çıkar, DCA %40'a düşer
- $5,000: Mean rev + Breakout modülleri tam aktif
- $10,000: Multi-timeframe (1h + 4h + 1d) ensemble

---

### 🛡️ "BATMAZ" GARANTİSİ — NEDEN ÇALIŞIR

1. **Tek trade riski ≤ 0.5% sermaye** (Kelly/4 + volatilite adj)
2. **Günlük max kayıp %2** → 50 gün üst üste yanılmazsa batmaz
3. **Aylık max kayıp %10** → Yılın 1 kötü ayı surviver
4. **Nakit rezerv %20** → Her dip fırsatı yakalar
5. **DCA asla durmaz** → Zaman çok güçlüdür, ortalama maliyet düşer
6. **Rejim filtresi** → Bear trendde uzun pozisyon YOK
7. **AI öğrenir** → Her ay parametreler iyileşir
8. **Compound** — Kâr kâr doğurur, exponansiyel büyüme

---

### 📋 YAPILACAKLAR (IMPLEMENTATION ORDER)

1. **risk_engine.py** — Katman 1-3 (Güvenlik + Risk + Portföy)
2. **regime_classifier.py** — Katman 5.1 (LightGBM model)
3. **param_optimizer.py** — Katman 5.2 (Optuna entegrasyonu)
4. **strategies/** — Katman 4 (4 alt motor modüler)
5. **ai_advisor.py** — Katman 5.3 (Ensemble karar)
6. **portfolio_manager.py** — Katman 2 (Compound + Rebalance)
7. **main_v11.py** — Tümünü birleştiren ana bot
8. **backtest_walkforward.py** — Doğrulama
9. **Docker/Monitoring** — Production hazırlık

---

### ⚙️ TEKNİK YIĞIN (STACK)

| Bileşen | Teknoloji | Neden |
|---------|-----------|-------|
| ML Model | LightGBM | Hızlı, hafif, CPU'da çalışır, online learning |
| Optimizasyon | Optuna | TPE sampler, pruning, persistence |
| Veri | pandas + numpy | Mevcut altyapı |
| API | python-binance + tenacity | Mevcut |
| State | JSON + portalocker | Mevcut, atomik |
| Log | structlog + rotating | Production-grade |
| Config | Pydantic + YAML | Tip güvenliği, validation |
| Test | pytest + hypothesis | Property-based testing |

---

### 🎯 BAŞARI KRİTERLERİ (KPI)

| Metrik | Hedef | Ölçüm |
|--------|-------|-------|
| **Max Drawdown** | < 15% | Günlük peak-to-trough |
| **Sharpe Ratio** | > 1.5 | 90 gün rolling, risk-free=0 |
| **Calmar Ratio** | > 1.0 | Yıllık getiri / MaxDD |
| **Win Rate** | > 55% | Tüm trade'ler |
| **Profit Factor** | > 1.8 | Gross profit / Gross loss |
| **Avg Hold Time** | 5-15 gün | Trend: uzun, MeanRev: kısa |
| **Uptime** | > 99.5% | Docker healthcheck |
| **Aport Bağımlılığı** | 0. Ay 18 | Kâr ≥ Aport |

---

*"Piyasa para transferidir: sabırszların kesinlikle, sabırlıların cebine."*
— Bu bot **sabırlı, disiplinli, kurnaz** olacak.