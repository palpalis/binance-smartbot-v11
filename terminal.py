import argparse
import sys
import json
import os
import portalocker
from datetime import datetime, timedelta
from binance_client import BinanceConnector

CONFIG_FILE = "config.json"
STATE_FILE = "state.json"

G = "\033[92m"
R = "\033[91m"
Y = "\033[93m"
C = "\033[96m"
B = "\033[1m"
RESET = "\033[0m"
GR = "\033[90m"

def locked_load_state():
    if not os.path.exists(STATE_FILE):
        return {}
    with open(STATE_FILE, 'r') as f:
        portalocker.lock(f, portalocker.LOCK_SH)
        try:
            return json.load(f)
        finally:
            portalocker.unlock(f)

def locked_save_state(state):
    with open(STATE_FILE, 'w') as f:
        portalocker.lock(f, portalocker.LOCK_EX)
        try:
            json.dump(state, f, indent=2)
        finally:
            portalocker.unlock(f)

def get_connector():
    try:
        return BinanceConnector()
    except Exception as e:
        print(f"❌ {R}Binance bağlantısı kurulamadı:{RESET} {e}")
        sys.exit(1)

def do_buy(symbol, amount):
    connector = get_connector()
    price = connector.get_current_price(symbol)
    if not price:
        return
    qty = amount / price
    qty_rounded = connector.round_quantity(symbol, qty)
    if not connector.validate_notional(symbol, qty_rounded, price):
        print(f"❌ {R}Hata:{RESET} {amount} USDT'lik emir, minimum işlem limiti altında.")
        return
    print(f"\n🚀 {B}{C}Manuel Alım İletiliyor...{RESET}")
    print(f"   🔹 Sembol: {symbol}\n   🔹 Hedef Tutar: {amount} USDT\n   🔹 Hesaplanan Miktar: {qty_rounded}")
    order = connector.place_market_order(symbol, "BUY", qty_rounded)
    if order:
        real_price = connector.get_real_price_from_fills(order)
        if real_price is None:
            real_price = price
        print(f"✅ {B}{G}ALIM BAŞARILI!{RESET} 🎉\n   🆔 Sipariş ID: {order.get('orderId')}\n   💵 Gerçek Fiyat: ${real_price:.2f}\n   💰 Net Harcanan: {qty_rounded * real_price:.2f} USDT")
        try:
            state = locked_load_state()
            dca_pos = state.get("dca_positions", {})
            if symbol in dca_pos:
                dca_pos[symbol]['total_qty'] += qty_rounded
                dca_pos[symbol]['total_cost'] += (qty_rounded * real_price)
                dca_pos[symbol]['last_buy_time'] = datetime.now().isoformat()
            else:
                dca_pos[symbol] = {
                    'total_qty': qty_rounded,
                    'total_cost': qty_rounded * real_price,
                    'last_buy_time': datetime.now().isoformat()
                }
            state["dca_positions"] = dca_pos
            locked_save_state(state)
        except Exception as e:
            print(f"⚠️ State güncellenemedi: {e}")

def do_sell(symbol, quantity_str):
    connector = get_connector()
    asset_name = symbol.replace("USDT", "")
    wallet_bal = connector.get_account_balance(asset_name)
    if quantity_str.lower() == "all":
        qty_to_sell = wallet_bal
        print(f"ℹ️  Cüzdandaki tüm {B}{C}{asset_name}{RESET} seçildi: {qty_to_sell}")
    else:
        try:
            qty_to_sell = float(quantity_str)
        except ValueError:
            print(f"❌ {R}Geçersiz miktar.{RESET}")
            return
    qty_rounded = connector.round_quantity(symbol, qty_to_sell)
    price = connector.get_current_price(symbol)
    if qty_rounded <= 0:
        print(f"❌ {R}Satılacak geçerli miktar yok.{RESET} Cüzdan Bakiyesi: {wallet_bal}")
        return
    if price and not connector.validate_notional(symbol, qty_rounded, price):
        print(f"❌ {R}Hata:{RESET} Minimum işlem limiti altında.")
        return
    buy_price = None
    try:
        state = locked_load_state()
        dca_pos = state.get("dca_positions", {})
        if symbol in dca_pos:
            total_cost = dca_pos[symbol]['total_cost']
            total_qty = dca_pos[symbol]['total_qty']
            if total_qty > 0:
                buy_price = total_cost / total_qty
                position_type = "DCA/Manuel Birikim"
    except:
        pass
    if buy_price is None and len(sys.argv) == 1:
        print(f"💡 {Y}DCA pozisyonu bulunamadı.{RESET}")
        maliyet_input = input("   Kâr/Zarar için alış maliyetini girin (Komisyon DAHİL değil, sadece fiyat): ").strip()
        if maliyet_input:
            try:
                buy_price = float(maliyet_input)
                position_type = "Tamamen Manuel Pozisyon"
            except ValueError:
                print(f"⚠️  {R}Geçersiz fiyat, kâr/zarar atlanıyor.{RESET}")
    print(f"\n📉 {B}{Y}Manuel Satış Emri Gönderiliyor...{RESET}")
    order = connector.place_market_order(symbol, "SELL", qty_rounded)
    if order:
        sell_price_real = connector.get_real_price_from_fills(order)
        if sell_price_real is None:
            sell_price_real = price
        gross_revenue = qty_rounded * sell_price_real
        print("\n" + f"{Y}═{RESET}"*50)
        print(f" {B}{G}🧾 SATIŞ RAPORU{RESET} ")
        print(f"{Y}═{RESET}"*50)
        print(f" 📦 Sembol: {B}{C}{symbol}{RESET}")
        print(f" 🔢 Miktar: {qty_rounded} {asset_name}")
        print(f" 💵 Gerçekleşen Satış Fiyatı: ${sell_price_real:.4f}")
        print(f" 💰 Brüt Gelir: {B}{G}{gross_revenue:.2f} USDT{RESET}")
        if buy_price:
            try:
                with open(CONFIG_FILE, 'r') as f:
                    cfg = json.load(f)
                    COMMISSION_RATE = cfg.get("commission_rate", 0.00075)
            except:
                COMMISSION_RATE = 0.00075
            total_cost = qty_rounded * buy_price
            net_buy = total_cost * (1 + COMMISSION_RATE)
            net_sell = gross_revenue * (1 - COMMISSION_RATE)
            pnl = net_sell - net_buy
            pnl_pct = (pnl / net_buy) * 100
            print(f" 🏷️  Alış Maliyeti (fiyat): ${buy_price:.4f}")
            print(f" 💸 Toplam Alış Maliyeti (+komisyon): ${net_buy:.2f}")
            print(f"{Y}--------------------------------------------------{RESET}")
            if pnl >= 0:
                print(f" 📈 NET KÂR: {B}{G}+{pnl:.2f} USDT (+%{pnl_pct:.2f}) 🚀{RESET}")
            else:
                print(f" 📉 NET ZARAR: {B}{R}{pnl:.2f} USDT (%{pnl_pct:.2f}) 💸{RESET}")
            print(f" 🧭 Pozisyon Kaynağı: {position_type}")
        else:
            print(f" ℹ️  Alış maliyeti bilinmediği için Kâr/Zarar hesaplanamadı.")
        print(f"{Y}═{RESET}"*50 + "\n")
        try:
            state = locked_load_state()
            dca_pos = state.get("dca_positions", {})
            if symbol in dca_pos:
                old_qty = dca_pos[symbol]['total_qty']
                old_cost = dca_pos[symbol]['total_cost']
                if old_qty >= qty_rounded:
                    new_qty = old_qty - qty_rounded
                    new_cost = old_cost * (new_qty / old_qty) if old_qty > 0 else 0
                    if new_qty <= 0:
                        del dca_pos[symbol]
                    else:
                        dca_pos[symbol]['total_qty'] = new_qty
                        dca_pos[symbol]['total_cost'] = new_cost
                    state["dca_positions"] = dca_pos
                    locked_save_state(state)
                    print(f"🤖 {B}{Y}[MUTABAKAT]:{RESET} DCA pozisyonu güncellendi.")
        except:
            pass

def show_balance():
    connector = get_connector()
    print("\n" + f"{Y}═{RESET}"*65)
    print(f"💰 {B}{Y}DETAYLI CÜZDAN ENVANTER RAPORU ({connector.env.upper()}){RESET}")
    print(f"{Y}═{RESET}"*65)
    try:
        account = connector.client.get_account()
        total_value = 0.0
        print(f" 🪙  {B}Varlıklar ve Canlı Değerlemeler (≥0.01 USDT):{RESET}\n")
        for bal in account['balances']:
            free = float(bal['free'])
            locked = float(bal['locked'])
            total_qty = free + locked
            if total_qty == 0:
                continue
            asset = bal['asset']
            try:
                if asset == "USDT":
                    est_usdt = total_qty
                else:
                    symbol = f"{asset}USDT"
                    if symbol not in connector.symbol_filters:
                        continue
                    price = connector.get_current_price(symbol)
                    if not price:
                        continue
                    est_usdt = total_qty * price
                if est_usdt < 0.01:
                    continue
                total_value += est_usdt
                if est_usdt < 1.0:
                    color = Y
                else:
                    color = G
                print(f"   🔹 {B}{C}{asset:<6}{RESET} ➔ Serbest: {free:<12.5f} | Kilitli: {locked:<12.5f} ({color}~ {est_usdt:.2f} USDT{RESET})")
            except:
                continue
        print(f"{Y}─{RESET}"*65)
        print(f" 💳 {B}TOPLAM PORTFÖY DEĞERİ:{RESET} {B}{G}{total_value:.2f} USDT{RESET}")
    except Exception as e:
        print(f" ❌ {R}Hata:{RESET} {e}")

    # DCA Birikim Pozisyonları (manuel ve opportunistic alımlar da burada birikir)
    try:
        state = locked_load_state()
        dca_pos = state.get("dca_positions", {})
        if dca_pos:
            print(f"\n📈 {B}DCA / MANUEL / OPPORTUNISTIC BİRİKİM POZİSYONLARI (K/Z Renkli):{RESET}")
            for sym, pos in dca_pos.items():
                qty = pos['total_qty']
                cost = pos['total_cost']
                avg = cost / qty if qty > 0 else 0
                price = connector.get_current_price(sym)
                current = qty * price if price else 0
                pnl = current - cost
                pnl_pct = (pnl / cost) * 100 if cost > 0 else 0
                if pnl > 0:
                    pnl_color = G
                    pnl_symbol = "▲"
                elif pnl < 0:
                    pnl_color = R
                    pnl_symbol = "▼"
                else:
                    pnl_color = Y
                    pnl_symbol = "●"
                print(f"   🔹 {B}{C}{sym}{RESET} → Miktar: {qty:.4f} | Ort. Maliyet: ${avg:.2f} | Güncel: ${current:.2f} | {pnl_color}K/Z: {pnl_symbol} ${pnl:.2f} (%{pnl_pct:.2f}){RESET}")
    except:
        pass

    # Trading Pozisyonları (aktif trading pozisyonları - al-sat yapılanlar)
    try:
        state = locked_load_state()
        trading_pos = state.get("trading_positions", {})
        if trading_pos:
            print(f"\n🔄 {B}AKTİF TRADİNG POZİSYONLARI (Stop-loss aktif):{RESET}")
            for sym, pos in trading_pos.items():
                qty = pos['qty']
                buy_price = pos['buy_price']
                current_price = connector.get_current_price(sym)
                if not current_price:
                    current_price = buy_price
                current_value = qty * current_price
                pnl = current_value - (qty * buy_price)
                pnl_pct = (pnl / (qty * buy_price)) * 100
                if pnl > 0:
                    pnl_color = G
                    pnl_symbol = "▲"
                elif pnl < 0:
                    pnl_color = R
                    pnl_symbol = "▼"
                else:
                    pnl_color = Y
                    pnl_symbol = "●"
                print(f"   🔹 {B}{C}{sym}{RESET} → Miktar: {qty:.4f} | Giriş: ${buy_price:.2f} | Güncel: ${current_price:.2f} | {pnl_color}K/Z: {pnl_symbol} ${pnl:.2f} (%{pnl_pct:.2f}){RESET}")
    except:
        pass

    print(f"{Y}═{RESET}"*65)

def show_dca_countdowns():
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        dca_coins = cfg.get("dca_coins", [])
        if not dca_coins:
            print(f"ℹ️  {Y}DCA coin listesi boş.{RESET}")
            return
        state = locked_load_state()
        dca_positions = state.get("dca_positions", {})
        now = datetime.now()
        print("\n" + f"{Y}═{RESET}"*65)
        print(f"⏰ {B}{Y}BİR SONRAKİ DCA ALIM ZAMANLARI{RESET}")
        print(f"{Y}═{RESET}"*65)
        for coin in dca_coins:
            symbol = coin['symbol']
            interval_days = coin['interval_days']
            pos = dca_positions.get(symbol, {})
            last_buy_str = pos.get('last_buy_time')
            if last_buy_str:
                last_buy = datetime.fromisoformat(last_buy_str)
                next_buy = last_buy + timedelta(days=interval_days)
                if next_buy <= now:
                    kalan = f"{G}Alım zamanı geldi (veya geçti){RESET}"
                else:
                    diff = next_buy - now
                    gun = diff.days
                    saat = diff.seconds // 3600
                    dakika = (diff.seconds % 3600) // 60
                    kalan = f"{Y}{gun} gün, {saat} saat, {dakika} dakika{RESET}"
                print(f"   🔹 {B}{C}{symbol}{RESET} → periyot: {interval_days} gün | son alım: {last_buy.strftime('%Y-%m-%d %H:%M')} | kalan: {kalan}")
            else:
                print(f"   🔹 {B}{C}{symbol}{RESET} → periyot: {interval_days} gün | {G}İlk alım bekliyor (henüz alınmamış){RESET}")
        print(f"{Y}═{RESET}"*65)
    except Exception as e:
        print(f"❌ {R}Sayaçlar alınamadı:{RESET} {e}")

def liquidate_all_to_usdt():
    connector = get_connector()
    print("\n" + f"{R}🚨{RESET}"*25)
    print(f" ⚠️  {B}{R}ACİL LİKİDASYON! TÜM VARLIKLAR USDT'YE ÇEVRİLECEK!{RESET}")
    print(f"{R}🚨{RESET}"*25)
    onay = input(f"   Onaylamak için {B}{R}evet{RESET} yazın: ").strip()
    if onay != "evet":
        print(f"❌ {G}İptal edildi.{RESET}")
        return
    print(f"\n🔄 {B}{Y}Likidasyon başlatılıyor...{RESET}\n")
    try:
        account = connector.client.get_account()
        liquidated = 0
        for bal in account['balances']:
            asset = bal['asset']
            free_qty = float(bal['free'])
            if asset == "USDT" or free_qty <= 0:
                continue
            symbol = f"{asset}USDT"
            if symbol not in connector.symbol_filters:
                continue
            qty_rounded = connector.round_quantity(symbol, free_qty)
            if qty_rounded <= 0:
                continue
            price = connector.get_current_price(symbol)
            if price and not connector.validate_notional(symbol, qty_rounded, price):
                continue
            print(f" 🔥 {B}{R}Likidasyon:{RESET} {asset} satılıyor... Miktar: {qty_rounded}")
            order = connector.place_market_order(symbol, "SELL", qty_rounded)
            if order:
                liquidated += 1
                print(f"    ✅ {G}{asset} eritildi!{RESET} +{qty_rounded * (price or 0):.2f} USDT")
            else:
                print(f"    ❌ {R}{asset} satılamadı!{RESET}")
        try:
            state = locked_load_state()
            state["dca_positions"] = {}
            state["trading_positions"] = {}
            locked_save_state(state)
            print(f"\n🤖 {B}{Y}[MUTABAKAT]:{RESET} Tüm pozisyon hafızası sıfırlandı.")
        except:
            pass
        print(f"\n🎉 {B}{G}LİKİDASYON TAMAMLANDI!{RESET} Toplam {liquidated} varlık nakde çevrildi.")
    except Exception as e:
        print(f"❌ {R}Kritik hata:{RESET} {e}")

def show_price(symbol):
    connector = get_connector()
    price = connector.get_current_price(symbol)
    if price:
        print(f"💹 {B}{C}{symbol}{RESET} Canlı Fiyat: {B}{G}${price:.4f}{RESET}")

def stop_bot():
    try:
        import socket
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.connect("/tmp/trading_bot.sock")
        sock.send(b"stop")
        response = sock.recv(1024)
        print(f"🛑 {B}{R}Bot durduruldu.{RESET} {response.decode()}")
    except:
        try:
            state = locked_load_state()
            state["running"] = False
            locked_save_state(state)
            print(f"🛑 {B}{R}Bota durdurma sinyali gönderildi (state.json).{RESET}")
        except Exception as e:
            print(f"❌ Sinyal gönderilemedi: {e}")

# ------------------- DCA COIN LISTESI -------------------
def list_dca_coins():
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        coins = cfg.get("dca_coins", [])
        if not coins:
            print(f"ℹ️  {Y}DCA coin listesi boş.{RESET}")
        else:
            print(f"\n📋 {B}DCA COİN LİSTESİ:{RESET}")
            for i, coin in enumerate(coins, 1):
                print(f"   {B}{Y}{i}.{RESET} {coin['symbol']} (her {coin['interval_days']} günde {coin['investment_usdt']} USDT)")
    except Exception as e:
        print(f"❌ {R}Liste alınamadı:{RESET} {e}")

def add_dca_coin(symbol, interval_days, investment_usdt):
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        dca_coins = cfg.setdefault("dca_coins", [])
        for coin in dca_coins:
            if coin['symbol'] == symbol:
                print(f"⚠️  '{symbol}' zaten DCA listesinde.")
                return
        dca_coins.append({
            "symbol": symbol,
            "interval_days": interval_days,
            "investment_usdt": investment_usdt
        })
        with open(CONFIG_FILE, 'w') as f:
            json.dump(cfg, f, indent=4)
        print(f"✅ {G}'{symbol}' DCA listesine eklendi (interval={interval_days} gün, miktar={investment_usdt} USDT).{RESET}")
        print(f"⚠️  {Y}Botu yeniden başlatın (docker-compose restart).{RESET}")
    except Exception as e:
        print(f"❌ {R}Ekleme başarısız:{RESET} {e}")

def remove_dca_coin(symbol):
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        dca_coins = cfg.get("dca_coins", [])
        new_list = [c for c in dca_coins if c['symbol'] != symbol]
        if len(new_list) == len(dca_coins):
            print(f"⚠️  '{symbol}' DCA listesinde bulunamadı.")
            return
        cfg["dca_coins"] = new_list
        with open(CONFIG_FILE, 'w') as f:
            json.dump(cfg, f, indent=4)
        print(f"✅ {R}'{symbol}' DCA listesinden çıkarıldı.{RESET}")
        print(f"⚠️  {Y}Botu yeniden başlatın.{RESET}")
    except Exception as e:
        print(f"❌ {R}Çıkarma başarısız:{RESET} {e}")

# ------------------- TRADING COIN LISTESI -------------------
def list_trading_coins():
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        coins = cfg.get("trading_coins", [])
        if not coins:
            print(f"ℹ️  {Y}Trading coin listesi boş.{RESET}")
        else:
            print(f"\n📊 {B}TRADING (FIRSAT) COİN LİSTESİ:{RESET}")
            for i, sym in enumerate(coins, 1):
                print(f"   {B}{Y}{i}.{RESET} {sym}")
    except Exception as e:
        print(f"❌ {R}Liste alınamadı:{RESET} {e}")

def add_trading_coin(symbol):
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        trading_coins = cfg.setdefault("trading_coins", [])
        if symbol in trading_coins:
            print(f"⚠️  '{symbol}' zaten trading listesinde.")
            return
        trading_coins.append(symbol)
        with open(CONFIG_FILE, 'w') as f:
            json.dump(cfg, f, indent=4)
        print(f"✅ {G}'{symbol}' trading listesine eklendi.{RESET}")
        print(f"⚠️  {Y}Botu yeniden başlatın (docker-compose restart).{RESET}")
    except Exception as e:
        print(f"❌ {R}Ekleme başarısız:{RESET} {e}")

def remove_trading_coin(symbol):
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        trading_coins = cfg.get("trading_coins", [])
        if symbol not in trading_coins:
            print(f"⚠️  '{symbol}' trading listesinde bulunamadı.")
            return
        trading_coins.remove(symbol)
        with open(CONFIG_FILE, 'w') as f:
            json.dump(cfg, f, indent=4)
        print(f"✅ {R}'{symbol}' trading listesinden çıkarıldı.{RESET}")
        print(f"⚠️  {Y}Botu yeniden başlatın.{RESET}")
    except Exception as e:
        print(f"❌ {R}Çıkarma başarısız:{RESET} {e}")

# ------------------- OPPORTUNISTIC BUY YÖNETİMİ -------------------
def show_opp_buy_status():
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        opp = cfg.get("opportunistic_buy", {})
        print(f"\n🌟 {B}OPPORTUNISTIC BUY MODÜLÜ DURUMU:{RESET}")
        print(f"   Aktif: {'✅ EVET' if opp.get('enabled', False) else '❌ HAYIR'}")
        print(f"   Sinyal tipi: {opp.get('signal_type', 'supertrend')}")
        print(f"   Max tek alım: %{opp.get('max_single_buy_pct', 1)}")
        print(f"   Max aylık alım: %{opp.get('max_monthly_buy_pct', 5)}")
        print(f"   Cooldown: {opp.get('cooldown_hours', 24)} saat")
        if opp.get('signal_type') == 'rsi_volume':
            print(f"   RSI periyodu: {opp.get('rsi_period', 14)}")
            print(f"   RSI oversold: {opp.get('rsi_oversold', 35)}")
            print(f"   Hacim sıçrama oranı: {opp.get('volume_surge_ratio', 2.0)}")
    except Exception as e:
        print(f"❌ {R}Durum alınamadı:{RESET} {e}")

def toggle_opp_buy():
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        opp = cfg.setdefault("opportunistic_buy", {})
        current = opp.get("enabled", False)
        opp["enabled"] = not current
        with open(CONFIG_FILE, 'w') as f:
            json.dump(cfg, f, indent=4)
        print(f"✅ {G}Opportunistic Buy modülü {'AKTİF' if not current else 'PASİF'} yapıldı.{RESET}")
        print(f"⚠️  {Y}Değişiklik için botu yeniden başlatın (docker-compose restart).{RESET}")
    except Exception as e:
        print(f"❌ {R}İşlem başarısız:{RESET} {e}")

def set_opp_param(param_name, value):
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        opp = cfg.setdefault("opportunistic_buy", {})
        valid_params = ["signal_type", "max_single_buy_pct", "max_monthly_buy_pct", "cooldown_hours", "rsi_period", "rsi_oversold", "volume_surge_ratio"]
        if param_name not in valid_params:
            print(f"❌ {R}Geçersiz parametre.{RESET}")
            return
        if param_name == "signal_type":
            if value not in ["supertrend", "rsi_volume"]:
                print(f"❌ {R}signal_type 'supertrend' veya 'rsi_volume' olmalı.{RESET}")
                return
            opp[param_name] = value
        else:
            opp[param_name] = float(value)
        with open(CONFIG_FILE, 'w') as f:
            json.dump(cfg, f, indent=4)
        print(f"✅ {G}{param_name} = {value} olarak güncellendi.{RESET}")
        print(f"⚠️  {Y}Botu yeniden başlatın.{RESET}")
    except Exception as e:
        print(f"❌ {R}Güncelleme hatası:{RESET} {e}")

# ------------------- MODÜL YÖNETİMİ -------------------
def show_modules_status():
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        modules = cfg.get("modules", {})
        print(f"\n🔌 {B}MODÜL DURUMLARI:{RESET}")
        print(f"   DCA Modülü: {'✅ AKTİF' if modules.get('dca', True) else '❌ PASİF'}")
        print(f"   Trading Modülü: {'✅ AKTİF' if modules.get('trading', True) else '❌ PASİF'}")
    except Exception as e:
        print(f"❌ {R}Durum alınamadı:{RESET} {e}")

def toggle_module(module_name):
    valid = ["dca", "trading"]
    if module_name not in valid:
        print(f"❌ {R}Geçersiz modül. Seçenekler: dca, trading{RESET}")
        return
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        modules = cfg.setdefault("modules", {"dca": True, "trading": True})
        current = modules.get(module_name, True)
        modules[module_name] = not current
        cfg["modules"] = modules
        with open(CONFIG_FILE, 'w') as f:
            json.dump(cfg, f, indent=4)
        print(f"✅ {G}{module_name} modülü {'AKTİF' if not current else 'PASİF'} yapıldı.{RESET}")
        print(f"⚠️  {Y}Değişiklik için botu yeniden başlatın (docker-compose restart).{RESET}")
    except Exception as e:
        print(f"❌ {R}İşlem başarısız:{RESET} {e}")

# ------------------- STRATEJİ VE RİSK -------------------
def show_strategy():
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        strategy = cfg.get("trading_strategy", "supertrend")
        ichimoku_filter = cfg.get("dca_ichimoku_filter", False)
        risk = cfg.get("trading_risk", {})
        print(f"\n⚙️  {B}AKTİF TRADING STRATEJİSİ:{RESET} {C}{strategy.upper()}{RESET}")
        print(f"   {B}DCA Ichimoku filtresi:{RESET} {'✅ AKTİF' if ichimoku_filter else '❌ PASİF'}")
        print(f"   {B}Max işlem oranı:{RESET} %{risk.get('max_single_trade_pct', 2)}")
        print(f"   {B}Max açık pozisyon:{RESET} {risk.get('max_open_positions', 3)}")
        print(f"   {B}Trailing stop:{RESET} %{risk.get('trailing_stop_pct', 8.0)}")
        print(f"   {B}Hard stop:{RESET} %{risk.get('hard_stop_pct', -8.0)}")
    except Exception as e:
        print(f"❌ {R}Strateji bilgisi alınamadı:{RESET} {e}")

def set_strategy(strategy_name):
    valid = ["supertrend", "triple_ma", "ichimoku"]
    if strategy_name.lower() not in valid:
        print(f"❌ {R}Geçersiz strateji. Seçenekler: {', '.join(valid)}{RESET}")
        return
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        cfg["trading_strategy"] = strategy_name.lower()
        with open(CONFIG_FILE, 'w') as f:
            json.dump(cfg, f, indent=4)
        print(f"✅ {G}Trading stratejisi '{strategy_name.upper()}' olarak değiştirildi.{RESET}")
        print(f"⚠️  {Y}Değişikliğin etkili olması için botu yeniden başlatın (docker-compose restart).{RESET}")
    except Exception as e:
        print(f"❌ {R}Strateji değiştirilemedi:{RESET} {e}")

def toggle_ichimoku_filter():
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        current = cfg.get("dca_ichimoku_filter", False)
        cfg["dca_ichimoku_filter"] = not current
        with open(CONFIG_FILE, 'w') as f:
            json.dump(cfg, f, indent=4)
        new_state = "AKTİF" if not current else "PASİF"
        print(f"✅ {G}DCA Ichimoku filtresi {new_state} yapıldı.{RESET}")
        print(f"⚠️  {Y}Botu yeniden başlatın.{RESET}")
    except Exception as e:
        print(f"❌ {R}Filtre değiştirilemedi:{RESET} {e}")

def set_risk_param(param_name, value):
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        risk = cfg.setdefault("trading_risk", {})
        if param_name not in risk:
            print(f"❌ {R}Geçersiz parametre. Seçenekler: max_single_trade_pct, max_open_positions, trailing_stop_pct, hard_stop_pct{RESET}")
            return
        risk[param_name] = float(value)
        cfg["trading_risk"] = risk
        with open(CONFIG_FILE, 'w') as f:
            json.dump(cfg, f, indent=4)
        print(f"✅ {G}{param_name} = {value} olarak güncellendi.{RESET}")
        print(f"⚠️  {Y}Botu yeniden başlatın.{RESET}")
    except Exception as e:
        print(f"❌ {R}Güncelleme hatası:{RESET} {e}")

# ------------------- BOT TAVSİYELERİ -------------------
def bot_advice():
    connector = get_connector()
    usdt_balance = connector.get_account_balance('USDT')
    total_portfolio = 0.0
    try:
        account = connector.client.get_account()
        for bal in account['balances']:
            free = float(bal['free'])
            locked = float(bal['locked'])
            total_qty = free + locked
            if total_qty == 0:
                continue
            asset = bal['asset']
            if asset == "USDT":
                total_portfolio += total_qty
            else:
                symbol = f"{asset}USDT"
                if symbol in connector.symbol_filters:
                    price = connector.get_current_price(symbol)
                    if price:
                        total_portfolio += total_qty * price
    except:
        pass
    state = locked_load_state()
    dca_pos = state.get("dca_positions", {})
    total_dca_invested = sum(p['total_cost'] for p in dca_pos.values())
    total_dca_current = 0.0
    for sym, pos in dca_pos.items():
        price = connector.get_current_price(sym)
        if price:
            total_dca_current += pos['total_qty'] * price
    dca_pnl_pct = ((total_dca_current - total_dca_invested) / total_dca_invested * 100) if total_dca_invested > 0 else 0
    trading_pos = state.get("trading_positions", {})
    print("\n" + f"{Y}═{RESET}"*65)
    print(f"🤖 {B}BOT TAVSİYELERİ{RESET}")
    print(f"{Y}═{RESET}"*65)
    print(f"💰 USDT Bakiyesi: ${usdt_balance:.2f}")
    print(f"📊 Toplam Portföy Değeri: ${total_portfolio:.2f}")
    print(f"📈 DCA/Opp Birikim K/Z: %{dca_pnl_pct:.2f}")
    print(f"🔄 Açık Trading Pozisyonu: {len(trading_pos)}")
    if usdt_balance < 50:
        print(f"⚠️  {Y}USDT bakiyeniz düşük ({usdt_balance:.2f}). DCA alımları için yeterli olmayabilir.{RESET}")
    if dca_pnl_pct < -20:
        print(f"📉 {R}Birikim stratejiniz önemli kayıpta ({dca_pnl_pct:.2f}%). Piyasa düşüşte olabilir. Sabırlı olun.{RESET}")
    elif dca_pnl_pct > 20:
        print(f"🎉 {G}Birikim stratejiniz başarılı! Kâr almayı değerlendirebilirsiniz.{RESET}")
    if len(trading_pos) >= 3:
        print(f"⚠️  {Y}Trading pozisyon sayınız maksimumda. Yeni alım sinyali gelmeyecektir.{RESET}")
    with open(CONFIG_FILE, 'r') as f:
        cfg = json.load(f)
    current_strat = cfg.get("trading_strategy", "supertrend")
    if current_strat == "supertrend":
        print(f"✅ {G}Şu an SuperTrend kullanıyorsunuz. Bu strateji trend piyasalarında iyi çalışır. Range piyasalarında Triple MA daha başarılı olabilir.{RESET}")
    elif current_strat == "triple_ma":
        print(f"✅ {G}Triple MA kullanıyorsunuz. Range piyasalarında başarılıdır. Trend başladığında SuperTrend'e geçmek isteyebilirsiniz.{RESET}")
    elif current_strat == "ichimoku":
        print(f"✅ {G}Ichimoku stratejisi aktiftir. Uzun vadeli trendleri yakalamak için idealdir, ancak sinyalleri daha seyrektir.{RESET}")
    print(f"{Y}═{RESET}"*65)

# ------------------- PARAMETRE LISTELEME -------------------
def list_params():
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        print(f"\n⚙️  {B}AKTİF STRATEJİ: {cfg.get('trading_strategy', 'supertrend')}{RESET}")
        print(f"⚙️  {B}DCA ICHIMOKU FİLTRESİ: {'AKTİF' if cfg.get('dca_ichimoku_filter', False) else 'PASİF'}{RESET}")
        print(f"\n⚙️  {B}SUPERTREND PARAMETRELERİ:{RESET}")
        st = cfg.get('supertrend_params', {})
        print(f"   ATR periyodu: {st.get('atr_period', 10)}")
        print(f"   Çarpan: {st.get('multiplier', 3.0)}")
        print(f"\n⚙️  {B}TRIPLE MA PARAMETRELERİ:{RESET}")
        ma = cfg.get('triple_ma_params', {})
        print(f"   Kısa periyot: {ma.get('short_period', 9)}")
        print(f"   Orta periyot: {ma.get('mid_period', 21)}")
        print(f"   Uzun periyot: {ma.get('long_period', 50)}")
        print(f"\n⚙️  {B}RİSK PARAMETRELERİ:{RESET}")
        risk = cfg.get('trading_risk', {})
        print(f"   Max işlem oranı: %{risk.get('max_single_trade_pct', 2)}")
        print(f"   Max açık pozisyon: {risk.get('max_open_positions', 3)}")
        print(f"   Trailing stop: %{risk.get('trailing_stop_pct', 8.0)}")
        print(f"   Hard stop: %{risk.get('hard_stop_pct', -8.0)}")
        print(f"\n⚙️  {B}DCA COİN LİSTESİ:{RESET}")
        for coin in cfg.get('dca_coins', []):
            print(f"   {coin['symbol']} (her {coin['interval_days']} günde {coin['investment_usdt']} USDT)")
        print(f"\n⚙️  {B}TRADING COİN LİSTESİ:{RESET}")
        for sym in cfg.get('trading_coins', []):
            print(f"   {sym}")
        opp = cfg.get('opportunistic_buy', {})
        print(f"\n🌟 {B}OPPORTUNISTIC BUY:{RESET} {'AKTİF' if opp.get('enabled', False) else 'PASİF'}")
        print(f"   Sinyal tipi: {opp.get('signal_type', 'supertrend')}")
        print(f"   Max tek alım: %{opp.get('max_single_buy_pct', 1)}")
        print(f"   Max aylık alım: %{opp.get('max_monthly_buy_pct', 5)}")
        print(f"   Cooldown: {opp.get('cooldown_hours', 24)} saat")
        modules = cfg.get('modules', {})
        print(f"\n🔌 {B}MODÜL DURUMLARI:{RESET}")
        print(f"   DCA: {'AKTİF' if modules.get('dca', True) else 'PASİF'}")
        print(f"   Trading: {'AKTİF' if modules.get('trading', True) else 'PASİF'}")
        print(f"\n⚙️  {B}BOT AYARLARI:{RESET}")
        bot = cfg.get('bot_settings', {})
        print(f"   Tarama aralığı: {bot.get('scan_interval_seconds', 3600)} saniye")
        print(f"   Otomatik BNB: {'Aktif' if bot.get('auto_bnb_enabled', False) else 'Pasif'}")
    except Exception as e:
        print(f"❌ {R}Ayarlar okunamadı:{RESET} {e}")

def set_param(param, value):
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        keys = param.split('.')
        d = cfg
        for key in keys[:-1]:
            if key.isdigit():
                key = int(key)
            d = d[key]
        last_key = keys[-1]
        if last_key.isdigit():
            last_key = int(last_key)
        if isinstance(d[last_key], bool):
            d[last_key] = value.lower() == 'true'
        elif isinstance(d[last_key], int):
            d[last_key] = int(value)
        elif isinstance(d[last_key], float):
            d[last_key] = float(value)
        else:
            d[last_key] = value
        with open(CONFIG_FILE, 'w') as f:
            json.dump(cfg, f, indent=4)
        print(f"✅ {G}'{param}' = {value} olarak güncellendi.{RESET}")
        print(f"⚠️  {Y}Botu yeniden başlatın.{RESET}")
    except Exception as e:
        print(f"❌ {R}Güncelleme hatası:{RESET} {e}")

# ------------------- ANA MENÜ -------------------
def interactive_menu():
    connector = get_connector()
    while True:
        print("\n" + f"{C}═{RESET}"*50)
        print(f" {B}{C}🤖 SENTINEL HİBRİT - KONTROL PANELİ ({connector.env.upper()}){RESET}")
        print(f"{C}═{RESET}"*50)
        print(f" {B}{Y}1.{RESET} Cüzdan Envanteri ve USDT Değerleri")
        print(f" {B}{Y}2.{RESET} Canlı Fiyat Sorgula")
        print(f" {B}{Y}3.{RESET} 🛒 {B}{G}MANUEL ALIM{RESET} (USDT tutarıyla)")
        print(f" {B}{Y}4.{RESET} 📉 {B}{R}MANUEL SATIŞ{RESET} (Kâr/Zarar Raporlu)")
        print(f" {B}{Y}5.{RESET} 📋 DCA Coin Listesi Yönetimi")
        print(f" {B}{Y}6.{RESET} 📊 Trading Coin Listesi Yönetimi")
        print(f" {B}{Y}7.{RESET} ⚙️  Strateji ve Risk Yönetimi")
        print(f" {B}{Y}8.{RESET} 🚨 ACİL LİKİDASYON (TÜMÜNÜ USDT YAP)")
        print(f" {B}{Y}9.{RESET} 🛑 Botu Durdur")
        print(f" {B}{Y}10.{RESET} ⏰ DCA Sayaçları")
        print(f" {B}{Y}11.{RESET} 🤖 Bot Tavsiyeleri")
        print(f" {B}{Y}12.{RESET} 🌟 Opportunistic Buy Yönetimi")
        print(f" {B}{Y}13.{RESET} 🔌 Modül Yönetimi (Aç/Kapat)")
        print(f" {B}{Y}0.{RESET} Çıkış")
        print(f"{C}─{RESET}"*50)
        choice = input("Seçiminiz (0-13): ").strip()

        if choice == "1":
            show_balance()
        elif choice == "2":
            sym = input("Sembol (örn: BTCUSDT): ").strip().upper()
            if sym: show_price(sym)
        elif choice == "3":
            sym = input("Alınacak Sembol: ").strip().upper()
            try:
                amt = float(input("Kaç USDT'lik alım?: ").strip())
                if sym and amt > 0: do_buy(sym, amt)
            except ValueError:
                print(f"❌ {R}Geçersiz tutar.{RESET}")
        elif choice == "4":
            sym = input("Satılacak Sembol: ").strip().upper()
            qty_str = input("Miktar (hepsi için 'all'): ").strip()
            if sym and qty_str: do_sell(sym, qty_str)
        elif choice == "5":
            while True:
                print(f"\n--- {B}📋 DCA Coin Listesi Yönetimi{RESET} ---")
                print("1. Listele")
                print("2. Coin Ekle")
                print("3. Coin Çıkar")
                print("0. Üst Menü")
                sub = input("Seçim: ").strip()
                if sub == "1":
                    list_dca_coins()
                elif sub == "2":
                    s = input("Coin sembolü (örn: BTCUSDT): ").strip().upper()
                    if s:
                        try:
                            interval = int(input("Kaç günde bir alınsın? (gün): "))
                            amount = float(input("Her seferinde kaç USDT? (USDT): "))
                            add_dca_coin(s, interval, amount)
                        except ValueError:
                            print(f"❌ {R}Geçersiz sayı.{RESET}")
                elif sub == "3":
                    s = input("Çıkarılacak Coin sembolü: ").strip().upper()
                    if s: remove_dca_coin(s)
                elif sub == "0":
                    break
        elif choice == "6":
            while True:
                print(f"\n--- {B}📊 Trading Coin Listesi Yönetimi{RESET} ---")
                print("1. Listele")
                print("2. Coin Ekle")
                print("3. Coin Çıkar")
                print("0. Üst Menü")
                sub = input("Seçim: ").strip()
                if sub == "1":
                    list_trading_coins()
                elif sub == "2":
                    s = input("Coin sembolü (örn: BNBUSDT): ").strip().upper()
                    if s: add_trading_coin(s)
                elif sub == "3":
                    s = input("Çıkarılacak Coin sembolü: ").strip().upper()
                    if s: remove_trading_coin(s)
                elif sub == "0":
                    break
        elif choice == "7":
            while True:
                print(f"\n--- {B}⚙️  Strateji ve Risk Yönetimi{RESET} ---")
                print("1. Mevcut stratejiyi ve risk ayarlarını göster")
                print("2. Trading stratejisini değiştir (supertrend/triple_ma/ichimoku)")
                print("3. DCA Ichimoku filtresini aç/kapat")
                print("4. Risk parametresi güncelle (max işlem, max pozisyon, trailing stop, hard stop)")
                print("0. Üst Menü")
                sub = input("Seçim: ").strip()
                if sub == "1":
                    show_strategy()
                elif sub == "2":
                    print("Mevcut stratejiler: supertrend, triple_ma, ichimoku")
                    new_strat = input("Yeni strateji adı: ").strip().lower()
                    if new_strat:
                        set_strategy(new_strat)
                elif sub == "3":
                    toggle_ichimoku_filter()
                elif sub == "4":
                    print("Parametreler: max_single_trade_pct, max_open_positions, trailing_stop_pct, hard_stop_pct")
                    p = input("Parametre adı: ").strip()
                    if p:
                        v = input("Yeni değer (sayı): ").strip()
                        if v:
                            set_risk_param(p, v)
                elif sub == "0":
                    break
        elif choice == "8":
            liquidate_all_to_usdt()
        elif choice == "9":
            conf = input(f"⚠️  {B}Botu durdurmak istediğinize emin misiniz? (e/h):{RESET} ").strip().lower()
            if conf == 'e': stop_bot()
        elif choice == "10":
            show_dca_countdowns()
        elif choice == "11":
            bot_advice()
        elif choice == "12":
            while True:
                print(f"\n--- {B}🌟 OPPORTUNISTIC BUY YÖNETİMİ{RESET} ---")
                print("1. Durumu göster")
                print("2. Aç/Kapat")
                print("3. Sinyal tipini değiştir (supertrend/rsi_volume)")
                print("4. Max tek alım yüzdesini değiştir")
                print("5. Max aylık alım yüzdesini değiştir")
                print("6. Cooldown saatini değiştir")
                print("7. RSI parametrelerini değiştir (sadece rsi_volume için)")
                print("0. Üst Menü")
                sub = input("Seçim: ").strip()
                if sub == "1":
                    show_opp_buy_status()
                elif sub == "2":
                    toggle_opp_buy()
                elif sub == "3":
                    tip = input("Sinyal tipi (supertrend / rsi_volume): ").strip().lower()
                    if tip: set_opp_param("signal_type", tip)
                elif sub == "4":
                    val = input("Max tek alım yüzdesi (1-5): ").strip()
                    if val: set_opp_param("max_single_buy_pct", val)
                elif sub == "5":
                    val = input("Max aylık alım yüzdesi (2-20): ").strip()
                    if val: set_opp_param("max_monthly_buy_pct", val)
                elif sub == "6":
                    val = input("Cooldown saati (örn: 24): ").strip()
                    if val: set_opp_param("cooldown_hours", val)
                elif sub == "7":
                    rp = input("RSI periyodu (genelde 14): ").strip()
                    if rp: set_opp_param("rsi_period", rp)
                    rs = input("RSI oversold eşiği (20-40): ").strip()
                    if rs: set_opp_param("rsi_oversold", rs)
                    vs = input("Hacim sıçrama oranı (1.5-3.0): ").strip()
                    if vs: set_opp_param("volume_surge_ratio", vs)
                elif sub == "0":
                    break
        elif choice == "13":
            while True:
                print(f"\n--- {B}🔌 MODÜL YÖNETİMİ (AÇ/KAPAT){RESET} ---")
                print("1. Modül durumlarını göster")
                print("2. DCA Modülünü aç/kapat")
                print("3. Trading Modülünü aç/kapat")
                print("0. Üst Menü")
                sub = input("Seçim: ").strip()
                if sub == "1":
                    show_modules_status()
                elif sub == "2":
                    toggle_module("dca")
                elif sub == "3":
                    toggle_module("trading")
                elif sub == "0":
                    break
        elif choice == "0":
            print(f"👋 {B}{G}Güle güle!{RESET}")
            break
        else:
            print(f"❌ {R}Geçersiz seçim.{RESET}")

def main():
    if len(sys.argv) == 1:
        interactive_menu()
        return
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser("balance")
    subparsers.add_parser("stop")
    buy_p = subparsers.add_parser("buy")
    buy_p.add_argument("--symbol", required=True)
    buy_p.add_argument("--amount", type=float, required=True)
    sell_p = subparsers.add_parser("sell")
    sell_p.add_argument("--symbol", required=True)
    sell_p.add_argument("--qty", required=True)
    args = parser.parse_args()
    if args.command == "balance":
        show_balance()
    elif args.command == "stop":
        stop_bot()
    elif args.command == "buy":
        do_buy(args.symbol, args.amount)
    elif args.command == "sell":
        do_sell(args.symbol, args.qty)

if __name__ == "__main__":
    main()
