"""Free, low-dependency market data adapters for Gold Signal Monitor."""
from __future__ import annotations
import datetime as dt
import json
import os
import re
import urllib.parse
import urllib.request
from typing import Any

UTC = dt.timezone.utc
HEADERS = {"User-Agent": "Mozilla/5.0 GoldSignalMonitor/1.0", "Accept": "application/json,text/html,*/*"}

def _get(url: str, timeout: int = 12) -> bytes:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read()

def _yahoo_chart(symbol: str, interval: str, range_: str, timeout: int) -> dict[str, Any]:
    url = "https://query1.finance.yahoo.com/v8/finance/chart/" + urllib.parse.quote(symbol, safe="") + "?" + urllib.parse.urlencode({"range": range_, "interval": interval, "includePrePost": "true"})
    payload = json.loads(_get(url, timeout).decode("utf-8"))
    result = (payload.get("chart", {}).get("result") or [None])[0]
    if not result:
        raise RuntimeError((payload.get("chart", {}).get("error") or {}).get("description", "Yahoo ไม่มีข้อมูล"))
    q = result["indicators"]["quote"][0]
    rows = []
    for i, timestamp in enumerate(result.get("timestamp", [])):
        try:
            vals = {k: q.get(k, [])[i] for k in ("open", "high", "low", "close", "volume")}
            if any(vals[k] is None for k in ("open", "high", "low", "close")): continue
            rows.append({"time": dt.datetime.fromtimestamp(timestamp, UTC).isoformat(), **{k: float(v or 0) for k, v in vals.items()}})
        except (IndexError, TypeError, ValueError):
            continue
    if not rows: raise RuntimeError(f"Yahoo {symbol} ส่งแท่งว่าง")
    return {"symbol": symbol, "rows": rows, "currency": result.get("meta", {}).get("currency")}

def fetch_candles(timeframe: str, range_: str = "5d", config: dict | None = None) -> dict[str, Any]:
    config = config or {}; market = config.get("market", {})
    intervals = {"M5": "5m", "M15": "15m", "H1": "60m"}
    interval = intervals[timeframe]
    errors = []
    # TwelveData is an optional fallback; the no-key Yahoo path is tried first.
    for symbol in market.get("gold_symbols", ["GC=F", "XAUUSD=X"]):
        try:
            data = _yahoo_chart(symbol, interval, range_, market.get("request_timeout_seconds", 12))
            data["source"] = "Yahoo Finance chart (ฟรี; COMEX futures หาก GC=F)"
            return data
        except Exception as exc: errors.append(f"Yahoo {symbol}: {exc}")
    key = os.getenv(market.get("twelvedata_api_key_env", "TWELVEDATA_API_KEY"))
    if key:
        for symbol in ("XAU/USD",):
            try:
                url = "https://api.twelvedata.com/time_series?" + urllib.parse.urlencode({"symbol": symbol, "interval": interval, "outputsize": 500, "apikey": key})
                p = json.loads(_get(url, 12)); values = p.get("values") or []
                if not values: raise RuntimeError(p.get("message", "ไม่มีแท่ง"))
                rows = [{"time": dt.datetime.strptime(x["datetime"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC).isoformat(), **{k: float(x[k]) for k in ("open", "high", "low", "close")}, "volume": float(x.get("volume", 0))} for x in reversed(values)]
                return {"symbol": symbol, "rows": rows, "currency": "USD", "source": "TwelveData (คีย์ผู้ใช้)"}
            except Exception as exc: errors.append(f"TwelveData: {exc}")
    raise RuntimeError("ไม่มีแหล่งแท่งเทียนใช้ได้: " + " | ".join(errors))

def fetch_fx(config: dict | None = None) -> dict[str, Any]:
    config = config or {}; errors=[]
    for symbol in config.get("market", {}).get("fx_symbols", ["THB=X", "USDTHB=X"]):
        try:
            data = _yahoo_chart(symbol, "5m", "1d", 12)
            price = data["rows"][-1]["close"]
            if price > 0: return {"usd_thb": price, "source": "Yahoo Finance " + symbol, "time": data["rows"][-1]["time"]}
        except Exception as exc: errors.append(str(exc))
    raise RuntimeError("ดึง USD/THB ไม่สำเร็จ: " + "; ".join(errors))

def fetch_gold2go(config: dict | None = None, spot: float | None = None, usd_thb: float | None = None) -> dict[str, Any]:
    config = config or {}; url = config.get("market", {}).get("gold2go_url", "")
    try:
        html = _get(url, config.get("market", {}).get("request_timeout_seconds", 12)).decode("utf-8", "replace")
        match = re.search(r"var\s+data_gold\s*=\s*'([^']+)'", html)
        if not match: raise RuntimeError("ไม่พบ data_gold ในหน้า InterGOLD")
        payload = json.loads(match.group(1)); obj = payload["results"][0]
        return {"source": "InterGOLD GOLD2go feed", "time": obj.get("createDate"), "gold_965": {"bid": float(obj["bidPrice96"]), "ask": float(obj["offerPrice96"])}, "gold_9999": {"bid": float(obj["bidPrice99"]), "ask": float(obj["offerPrice99"])}, "spread_965": float(obj["offerPrice96"])-float(obj["bidPrice96"]), "spread_9999": float(obj["offerPrice99"])-float(obj["bidPrice99"]), "usd_thb_feed": float(obj.get("usdBuy", 0)) or None, "spot_feed": float(obj.get("AUXBuy", 0)) or None, "estimated": False}
    except Exception as exc:
        if not spot or not usd_thb: return {"source": "InterGOLD feed unavailable", "error": str(exc), "estimated": True}
        # One Thai baht-weight is 15.244 g; troy ounce is 31.1034768 g.
        factor = 15.244 / 31.1034768
        mid965 = spot * usd_thb * factor * .965; mid9999 = spot * usd_thb * factor * .9999
        # Estimated spread is intentionally unavailable: do not invent an executable quote.
        return {"source": "ประมาณการ Spot × USD/THB (ไม่ใช่ราคาเสนอซื้อขาย)", "error": str(exc), "estimated": True, "gold_965": {"bid": mid965, "ask": mid965}, "gold_9999": {"bid": mid9999, "ask": mid9999}, "spread_965": None, "spread_9999": None}

def fetch_market_snapshot(config: dict | None = None) -> dict[str, Any]:
    config = config or {}; failures={}
    candles={}
    for tf in ("H1", "M15", "M5"):
        try: candles[tf]=fetch_candles(tf, "5d", config)
        except Exception as exc: failures[tf]=str(exc)
    fx=None
    try: fx=fetch_fx(config)
    except Exception as exc: failures["USD/THB"]=str(exc)
    last5=candles.get("M5", {}).get("rows", [])
    spot=last5[-1]["close"] if last5 else None
    g2g=fetch_gold2go(config, spot, fx["usd_thb"] if fx else None)
    if g2g.get("error"): failures["GOLD2go"]=g2g["error"]
    return {"candles": candles, "fx": fx, "gold2go": g2g, "failures": failures, "spot_usd": spot}
