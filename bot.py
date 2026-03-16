import time
import requests
import json
import os
import threading
from datetime import datetime
from flask import Flask, jsonify, render_template_string

# ── Configuración ──────────────────────────────────────────────────────────────
INITIAL_BALANCE    = 10000.0
MAX_POSITION_PCT   = 0.20
MIN_TREND_STRENGTH = 0.4
DAILY_LOSS_LIMIT   = float(os.environ.get("DAILY_LOSS_LIMIT", 5)) / 100
INTERVAL_SECONDS   = 60
PORT               = int(os.environ.get("PORT", 8080))

COINS = [
    {"id": "BTC",   "cgId": "bitcoin"},
    {"id": "ETH",   "cgId": "ethereum"},
    {"id": "BNB",   "cgId": "binancecoin"},
    {"id": "SOL",   "cgId": "solana"},
    {"id": "XRP",   "cgId": "ripple"},
    {"id": "DOGE",  "cgId": "dogecoin"},
    {"id": "ADA",   "cgId": "cardano"},
    {"id": "AVAX",  "cgId": "avalanche-2"},
    {"id": "SHIB",  "cgId": "shiba-inu"},
    {"id": "DOT",   "cgId": "polkadot"},
    {"id": "LINK",  "cgId": "chainlink"},
    {"id": "TRX",   "cgId": "tron"},
    {"id": "MATIC", "cgId": "matic-network"},
    {"id": "TON",   "cgId": "the-open-network"},
    {"id": "LTC",   "cgId": "litecoin"},
    {"id": "UNI",   "cgId": "uniswap"},
    {"id": "ATOM",  "cgId": "cosmos"},
    {"id": "XLM",   "cgId": "stellar"},
    {"id": "BCH",   "cgId": "bitcoin-cash"},
    {"id": "ETC",   "cgId": "ethereum-classic"},
    {"id": "FIL",   "cgId": "filecoin"},
    {"id": "APT",   "cgId": "aptos"},
    {"id": "HBAR",  "cgId": "hedera-hashgraph"},
    {"id": "ARB",   "cgId": "arbitrum"},
    {"id": "VET",   "cgId": "vechain"},
    {"id": "OP",    "cgId": "optimism"},
    {"id": "MKR",   "cgId": "maker"},
    {"id": "GRT",   "cgId": "the-graph"},
    {"id": "AAVE",  "cgId": "aave"},
    {"id": "ALGO",  "cgId": "algorand"},
    {"id": "FTM",   "cgId": "fantom"},
    {"id": "SAND",  "cgId": "the-sandbox"},
    {"id": "MANA",  "cgId": "decentraland"},
    {"id": "AXS",   "cgId": "axie-infinity"},
    {"id": "THETA", "cgId": "theta-token"},
    {"id": "EOS",   "cgId": "eos"},
    {"id": "XTZ",   "cgId": "tezos"},
    {"id": "CAKE",  "cgId": "pancakeswap-token"},
    {"id": "SNX",   "cgId": "synthetix-network-token"},
    {"id": "CRV",   "cgId": "curve-dao-token"},
    {"id": "ZEC",   "cgId": "zcash"},
    {"id": "COMP",  "cgId": "compound-governance-token"},
    {"id": "1INCH", "cgId": "1inch"},
    {"id": "ENJ",   "cgId": "enjincoin"},
    {"id": "BAT",   "cgId": "basic-attention-token"},
    {"id": "CHZ",   "cgId": "chiliz"},
    {"id": "HOT",   "cgId": "holotoken"},
    {"id": "ZIL",   "cgId": "zilliqa"},
    {"id": "ROSE",  "cgId": "oasis-network"},
    {"id": "ONE",   "cgId": "harmony"},
]
CG_IDS = ",".join(c["cgId"] for c in COINS)

# ── Estado global ──────────────────────────────────────────────────────────────
state = {
    "cash": INITIAL_BALANCE,
    "portfolio": {},
    "trade_log": [],
    "price_history": {c["id"]: [] for c in COINS},
    "live_prices": {},
    "daily_start": INITIAL_BALANCE,
    "daily_stopped": False,
    "cycle": 0,
    "last_update": None,
    "bot_log": [],
    "signals": {},
}

def log(msg, level="INFO"):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{now}] [{level}] {msg}", flush=True)
    state["bot_log"].append({"time": datetime.now().strftime("%H:%M:%S"), "msg": msg, "level": level})
    if len(state["bot_log"]) > 150:
        state["bot_log"].pop(0)

def portfolio_value():
    return sum(pos["amount"] * state["live_prices"].get(cid, {}).get("price", 0)
               for cid, pos in state["portfolio"].items())

def total_value():
    return state["cash"] + portfolio_value()

# ── Estrategia ─────────────────────────────────────────────────────────────────
def analyze_signal(prices):
    if len(prices) < 5:
        return "HOLD", "Acumulando datos..."
    current  = prices[-1]
    prev     = prices[-2] if len(prices) >= 2 else current
    ma5      = sum(prices[-min(5, len(prices)):]) / min(5, len(prices))
    ma10     = sum(prices[-min(10, len(prices)):]) / min(10, len(prices))
    momentum      = ((current - prev) / prev) * 100
    trend_vs_ma10 = ((current - ma10) / ma10) * 100
    ma_trend      = ((ma5 - ma10) / ma10) * 100
    bull, bear, reasons = 0, 0, []
    if momentum > 0.1:                      bull += 1; reasons.append(f"Momentum +{momentum:.2f}%")
    if momentum < -0.1:                     bear += 1; reasons.append(f"Momentum {momentum:.2f}%")
    if trend_vs_ma10 > MIN_TREND_STRENGTH:  bull += 2; reasons.append(f"+{trend_vs_ma10:.2f}% sobre MA")
    if trend_vs_ma10 < -MIN_TREND_STRENGTH: bear += 2; reasons.append(f"{trend_vs_ma10:.2f}% bajo MA")
    if ma_trend > 0.05:                     bull += 1; reasons.append("MA corta alcista")
    if ma_trend < -0.05:                    bear += 1; reasons.append("MA corta bajista")
    reason_str = " · ".join(reasons) or "Sin señal clara"
    if bull >= 2: return "BUY",  reason_str
    if bear >= 2: return "SELL", reason_str
    return "HOLD", reason_str

# ── Fetch precios ──────────────────────────────────────────────────────────────
def fetch_prices():
    url = f"https://api.coingecko.com/api/v3/simple/price?ids={CG_IDS}&vs_currencies=usd&include_24hr_change=true"
    try:
        r = requests.get(url, timeout=10)
        r.raise_for_status()
        data = r.json()
        prices = {}
        for coin in COINS:
            d = data.get(coin["cgId"])
            if d:
                prices[coin["id"]] = {"price": d["usd"], "change24h": round(d.get("usd_24h_change", 0), 2)}
        return prices
    except Exception as e:
        log(f"Error precios: {e}", "ERROR")
        return {}

def load_history():
    log("Cargando historial 24h...")
    for i, coin in enumerate(COINS):
        try:
            url = f"https://api.coingecko.com/api/v3/coins/{coin['cgId']}/market_chart?vs_currency=usd&days=1&interval=hourly"
            r = requests.get(url, timeout=10)
            r.raise_for_status()
            prices = [p[1] for p in r.json().get("prices", [])]
            if prices:
                state["price_history"][coin["id"]] = prices
        except Exception as e:
            log(f"{coin['id']} historial error: {e}", "WARN")
        if i < len(COINS) - 1:
            time.sleep(1.2)
    log("Historial listo. Bot operando.")

# ── Ciclo bot ──────────────────────────────────────────────────────────────────
def run_bot_cycle(live_prices):
    state["live_prices"] = live_prices
    state["last_update"] = datetime.now().strftime("%H:%M:%S")
    tv = total_value()
    daily_loss_pct = (tv - state["daily_start"]) / state["daily_start"] * 100
    if daily_loss_pct < -(DAILY_LOSS_LIMIT * 100):
        log(f"LIMITE DIARIO alcanzado ({daily_loss_pct:.2f}%). Bot detenido.", "WARN")
        state["daily_stopped"] = True
        return
    new_signals = {}
    for coin in COINS:
        cid   = coin["id"]
        price = live_prices.get(cid, {}).get("price")
        if not price: continue
        state["price_history"][cid].append(price)
        if len(state["price_history"][cid]) > 80:
            state["price_history"][cid].pop(0)
        signal, reason = analyze_signal(state["price_history"][cid])
        new_signals[cid] = {"signal": signal, "reason": reason}
        if signal == "BUY" and cid not in state["portfolio"] and state["cash"] > 50:
            invest = state["cash"] * MAX_POSITION_PCT
            if invest < 10: continue
            amount = invest / price
            state["cash"] -= invest
            state["portfolio"][cid] = {"amount": amount, "avg_buy": price}
            state["trade_log"].insert(0, {"type": "BUY", "coin": cid, "amount": amount, "price": price, "usd": invest, "reason": reason, "time": datetime.now().strftime("%H:%M:%S")})
            log(f"COMPRA {cid} — ${invest:.2f} a ${price:,.2f} | {reason}", "BUY")
        elif signal == "SELL" and cid in state["portfolio"]:
            pos = state["portfolio"][cid]
            usd_received = pos["amount"] * price
            pnl = (price - pos["avg_buy"]) * pos["amount"]
            state["cash"] += usd_received
            del state["portfolio"][cid]
            state["trade_log"].insert(0, {"type": "SELL", "coin": cid, "amount": pos["amount"], "price": price, "usd": usd_received, "pnl": pnl, "reason": reason, "time": datetime.now().strftime("%H:%M:%S")})
            log(f"VENTA {cid} — ${usd_received:.2f} | P&L: {'+' if pnl>=0 else ''}${pnl:.2f} | {reason}", "SELL")
    state["signals"] = new_signals
    tv = total_value()
    pnl_total = tv - INITIAL_BALANCE
    log(f"Cartera: ${tv:.2f} | Efectivo: ${state['cash']:.2f} | P&L: {'+' if pnl_total>=0 else ''}${pnl_total:.2f} | Posiciones: {list(state['portfolio'].keys()) or 'ninguna'}")

def bot_thread():
    load_history()
    while True:
        if state["daily_stopped"]:
            time.sleep(300)
            continue
        state["cycle"] += 1
        live = fetch_prices()
        if live:
            run_bot_cycle(live)
        time.sleep(INTERVAL_SECONDS)

# ── Flask Dashboard ────────────────────────────────────────────────────────────
app = Flask(__name__)

HTML = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AutoBot IA</title>
<link href="https://fonts.googleapis.com/css2?family=Space+Mono:wght@400;700&family=Syne:wght@700;800&display=swap" rel="stylesheet">
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#050a0e;color:#e0e8ef;font-family:'Space Mono',monospace}
.hdr{background:linear-gradient(90deg,#0a1628,#071020);border-bottom:1px solid #1a2a3a;padding:12px 20px;display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px}
.logo{display:flex;align-items:center;gap:10px}
.icon{width:32px;height:32px;border-radius:8px;background:linear-gradient(135deg,#00e676,#00bcd4);display:flex;align-items:center;justify-content:center;font-size:16px}
.lt{font-family:'Syne',sans-serif;font-weight:800;font-size:15px;letter-spacing:2px;color:#00e676}
.ls{font-size:9px;color:#4a6a7a;letter-spacing:1px}
.hstats{display:flex;gap:18px;flex-wrap:wrap;align-items:center}
.hs{text-align:center}.hsl{font-size:9px;color:#4a6a7a}.hsv{font-family:'Syne',sans-serif;font-weight:700;font-size:15px}
.dot{width:7px;height:7px;border-radius:50%;background:#00e676;box-shadow:0 0 6px #00e676;display:inline-block;margin-right:5px}
.dot.off{background:#ff4444;box-shadow:0 0 6px #ff4444}
.wrap{padding:16px 20px;display:grid;grid-template-columns:1fr 1fr;gap:14px}
@media(max-width:650px){.wrap{grid-template-columns:1fr}.fw{grid-column:1}}
.fw{grid-column:1/-1}
.card{background:rgba(255,255,255,0.03);border:1px solid #1a2a3a;border-radius:10px;padding:14px}
.ct{font-size:10px;color:#4a6a7a;letter-spacing:2px;margin-bottom:10px}
.g4{display:grid;grid-template-columns:repeat(2,1fr);gap:8px}
.mc{background:rgba(255,255,255,0.02);border:1px solid #0d1a24;border-radius:7px;padding:9px}
.ml{font-size:9px;color:#4a6a7a;margin-bottom:3px}.mv{font-size:13px;font-weight:bold;font-family:'Syne',sans-serif}
.g{color:#00e676}.r{color:#ff4444}.b{color:#00bcd4}.o{color:#ffaa00}.gr{color:#6a8a9a}
.tr{padding:9px 11px;border-radius:7px;margin-bottom:7px;border-left:3px solid}
.tr.buy{background:rgba(0,230,118,0.05);border-color:#00e676}
.tr.sp{background:rgba(0,188,212,0.05);border-color:#00bcd4}
.tr.sl{background:rgba(255,68,68,0.05);border-color:#ff4444}
.trh{display:flex;justify-content:space-between;font-size:11px;font-weight:bold;margin-bottom:2px}
.trd{font-size:10px;color:#6a8a9a}
.le{font-size:11px;padding:3px 0;border-bottom:1px solid #0a1a24;line-height:1.5}
.lt2{color:#3a5a6a;margin-right:8px}
.lbuy{color:#00e676}.lsell{color:#00bcd4}.lwarn{color:#ffaa00}.lerr{color:#ff4444}.linfo{color:#6a8a9a}
.sr{display:flex;align-items:center;gap:8px;padding:5px 9px;background:rgba(255,255,255,0.02);border-radius:6px;margin-bottom:4px;border-left:3px solid #2a3a4a}
.sr.buy{border-color:#00e676}.sr.sell{border-color:#ff4444}
.sc{font-size:11px;font-weight:bold;width:44px}.sl2{font-size:10px;width:80px}.sre{font-size:9px;color:#4a6a7a;flex:1}.sp2{font-size:10px;color:#c8d8e8}
.pr{display:flex;justify-content:space-between;padding:7px 9px;background:rgba(255,255,255,0.03);border-radius:6px;margin-bottom:5px;align-items:center}
.foot{font-size:10px;color:#3a5a6a;text-align:center;padding:8px}
</style>
</head>
<body>
<div class="hdr">
  <div class="logo"><div class="icon">⚡</div><div><div class="lt">AUTOBOT IA</div><div class="ls">SERVIDOR 24/7 · PAPER TRADING · 50 MONEDAS</div></div></div>
  <div class="hstats" id="hs">Cargando...</div>
</div>
<div class="wrap">
  <div class="card"><div class="ct">RESUMEN</div><div id="summ"></div></div>
  <div class="card"><div class="ct">POSICIONES ABIERTAS</div><div id="pos"></div></div>
  <div class="card fw"><div class="ct">SEÑALES ACTUALES</div><div id="sigs"></div></div>
  <div class="card fw"><div class="ct">ÚLTIMAS OPERACIONES</div><div id="trades"></div></div>
  <div class="card fw"><div class="ct">LOG DEL BOT</div><div id="lg"></div></div>
</div>
<div class="foot">Actualización automática cada 30s · <span id="ref"></span></div>
<script>
const CC={BTC:"#F7931A",ETH:"#627EEA",SOL:"#9945FF",BNB:"#F0B90B",XRP:"#00AAE4",LINK:"#2A5ADA",DOGE:"#C2A633",ADA:"#0033AD",AVAX:"#E84142",DOT:"#E6007A",MATIC:"#8247E5",LTC:"#BFBBBB",ATOM:"#6F7390",UNI:"#FF007A"};
const fu=n=>'$'+parseFloat(n).toFixed(2).replace(/\B(?=(\d{3})+(?!\d))/g,',');
const pc=n=>parseFloat(n)>=0?'g':'r';
const ps=n=>(parseFloat(n)>=0?'+':'')+fu(n);
async function go(){
  try{
    const d=await(await fetch('/api/state')).json();
    const tv=parseFloat(d.total_value),pnl=tv-10000,pp=(pnl/10000*100).toFixed(2);
    const dp=tv-parseFloat(d.daily_start),dpp=(dp/parseFloat(d.daily_start)*100).toFixed(2);
    document.getElementById('hs').innerHTML=`
      <div class="hs"><div class="hsl">CARTERA</div><div class="hsv">${fu(tv)}</div></div>
      <div class="hs"><div class="hsl">P&L TOTAL</div><div class="hsv ${pc(pnl)}">${ps(pnl)} (${pp}%)</div></div>
      <div class="hs"><div class="hsl">P&L HOY</div><div class="hsv ${pc(dp)}">${ps(dp)} (${dpp}%)</div></div>
      <div class="hs"><div class="hsl">EFECTIVO</div><div class="hsv">${fu(d.cash)}</div></div>
      <div class="hs"><div class="hsl">ESTADO</div><div class="hsv ${d.daily_stopped?'r':'g'}"><span class="dot ${d.daily_stopped?'off':''}"></span>${d.daily_stopped?'DETENIDO':'ACTIVO'}</div></div>
      <div class="hs"><div class="hsl">CICLO</div><div class="hsv gr">#${d.cycle}</div></div>`;
    document.getElementById('summ').innerHTML=`<div class="g4">
      ${[['VALOR TOTAL',fu(tv),''],['EFECTIVO',fu(d.cash),''],['EN POSICIONES',fu(d.portfolio_value),'b'],['OPERACIONES',d.trade_count,'o'],['P&L TOTAL',ps(pnl),pc(pnl)],['P&L HOY',ps(dp),pc(dp)],['LÍMITE DIARIO',d.daily_loss_limit+'%','o'],['ACTUALIZADO',d.last_update||'--','gr']].map(([l,v,c])=>`<div class="mc"><div class="ml">${l}</div><div class="mv ${c}">${v}</div></div>`).join('')}
    </div>`;
    const pe=Object.entries(d.portfolio);
    document.getElementById('pos').innerHTML=pe.length===0?'<div class="gr" style="font-size:12px">Sin posiciones abiertas</div>':pe.map(([id,pos])=>{
      const lp=d.live_prices[id]?.price||0,val=pos.amount*lp,pn=(lp-pos.avg_buy)*pos.amount;
      return`<div class="pr"><div><span style="color:${CC[id]||'#aaa'};font-weight:bold;font-size:12px">${id}</span><br><span style="font-size:10px;color:#6a8a9a">${pos.amount.toFixed(6)} · ${fu(pos.avg_buy)}</span></div><div style="text-align:right"><div style="font-size:13px">${fu(val)}</div><div class="${pc(pn)}" style="font-size:11px">${ps(pn)}</div></div></div>`;
    }).join('');
    document.getElementById('sigs').innerHTML=Object.entries(d.signals).map(([id,sig])=>{
      const lp=d.live_prices[id]?.price,c=CC[id]||'#aaa';
      const cls=sig.signal==='BUY'?'buy':sig.signal==='SELL'?'sell':'';
      const sc=sig.signal==='BUY'?'#00e676':sig.signal==='SELL'?'#ff4444':'#6a8a9a';
      const sl=sig.signal==='BUY'?'▲ COMPRAR':sig.signal==='SELL'?'▼ VENDER':'— HOLD';
      return`<div class="sr ${cls}"><span class="sc" style="color:${c}">${id}</span><span class="sl2" style="color:${sc}">${sl}</span><span class="sre">${sig.reason}</span>${lp?`<span class="sp2">${fu(lp)}</span>`:''}`;
    }).join('')||'<div class="gr" style="font-size:12px">Sin señales aún</div>';
    document.getElementById('trades').innerHTML=d.trade_log.length===0?'<div class="gr" style="font-size:12px">Sin operaciones todavía</div>':d.trade_log.slice(0,10).map(t=>{
      const ib=t.type==='BUY',pn=t.pnl,cls=ib?'buy':pn>=0?'sp':'sl',hc=ib?'#00e676':pn>=0?'#00bcd4':'#ff9800';
      return`<div class="tr ${cls}"><div class="trh"><span style="color:${hc}">${ib?'▲ COMPRA':'▼ VENTA'} · ${t.coin}</span><span>${fu(t.usd)} ${pn!=null?`<span class="${pc(pn)}">${ps(pn)}</span>`:''} <span style="color:#4a6a7a">${t.time}</span></span></div><div class="trd">${t.amount.toFixed(6)} ${t.coin} · ${fu(t.price)} · ${t.reason}</div></div>`;
    }).join('');
    const lc={BUY:'lbuy',SELL:'lsell',WARN:'lwarn',ERROR:'lerr',INFO:'linfo'};
    document.getElementById('lg').innerHTML=d.bot_log.slice(-25).reverse().map(e=>`<div class="le"><span class="lt2">${e.time}</span><span class="${lc[e.level]||'linfo'}">${e.msg}</span></div>`).join('')||'<div class="gr" style="font-size:12px">Sin entradas</div>';
    document.getElementById('ref').textContent='Última actualización: '+new Date().toLocaleTimeString('es-ES');
  }catch(e){console.error(e)}
}
go();setInterval(go,30000);
</script>
</body>
</html>"""

@app.route("/")
def dashboard():
    return render_template_string(HTML)

@app.route("/api/state")
def api_state():
    pv = portfolio_value()
    return jsonify({
        "cash": round(state["cash"], 2),
        "portfolio": state["portfolio"],
        "portfolio_value": round(pv, 2),
        "total_value": round(state["cash"] + pv, 2),
        "daily_start": round(state["daily_start"], 2),
        "daily_stopped": state["daily_stopped"],
        "cycle": state["cycle"],
        "last_update": state["last_update"],
        "trade_log": state["trade_log"][:30],
        "trade_count": len(state["trade_log"]),
        "live_prices": state["live_prices"],
        "signals": state["signals"],
        "bot_log": state["bot_log"][-50:],
        "daily_loss_limit": int(DAILY_LOSS_LIMIT * 100),
    })

if __name__ == "__main__":
    threading.Thread(target=bot_thread, daemon=True).start()
    app.run(host="0.0.0.0", port=PORT)

