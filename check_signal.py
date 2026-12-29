from __future__ import annotations
import argparse
import datetime as dt
import json
import sys
import re
import os
import urllib.request
import urllib.error
from pathlib import Path
from zoneinfo import ZoneInfo
from data_sources import fetch_market_snapshot, fetch_candles
from strategy import scan, session_status

ROOT=Path(__file__).resolve().parent
def load_config(): return json.loads((ROOT/'config.json').read_text(encoding='utf-8'))
def load_state(path):
    try: return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError): return {"last_alerts":{}}
def write_state(path,state): path.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf-8')

def send_discord_webhook(message, webhook_url=None):
    url=webhook_url or os.environ.get('DISCORD_WEBHOOK_URL')
    if not url: return False,'DISCORD_WEBHOOK_URL is not set'
    if len(message)>2000: message=message[:1997]+'...'
    payload=json.dumps({'content':message},ensure_ascii=False).encode('utf-8')
    req=urllib.request.Request(url,data=payload,headers={'Content-Type':'application/json','User-Agent':'GoldSignalMonitor/1.0'},method='POST')
    try:
        with urllib.request.urlopen(req,timeout=12) as response:
            code=response.getcode()
            return (True,f'HTTP {code}') if code in (200,204) else (False,f'HTTP {code}')
    except urllib.error.HTTPError as exc: return False,f'HTTP {exc.code}'
    except Exception as exc: return False,type(exc).__name__

def error_hour(now): return heartbeat_hour(now)

def market_summary(s):
    g=s.get('gold2go',{}); fx=s.get('fx') or {}
    feed_time=g.get('time'); age_range=None; zone_unconfirmed=False
    if feed_time:
        try:
            parsed=dt.datetime.fromisoformat(feed_time)
            now=dt.datetime.now(dt.timezone.utc)
            if parsed.tzinfo is None:
                # Feed timestamp omits timezone; show both plausible interpretations.
                zone_unconfirmed=True
                candidates=[parsed.replace(tzinfo=dt.timezone.utc),parsed.replace(tzinfo=dt.timezone(dt.timedelta(hours=7)))]
            else: candidates=[parsed]
            ages=sorted(max(0,round((now-x.astimezone(dt.timezone.utc)).total_seconds()/60,1)) for x in candidates)
            age_range=[ages[0],ages[-1]]
        except (ValueError,OverflowError): pass
    stale=age_range is not None and age_range[0]>15
    return {"spot_usd":s.get('spot_usd'),"spot_source":s.get('candles',{}).get('M5',{}).get('source'),"usd_thb":fx.get('usd_thb'),"usd_thb_source":fx.get('source'),"gold2go_source":g.get('source'),"gold2go_time":feed_time,"gold2go_age_minutes_range":age_range,"gold2go_time_zone_unconfirmed":zone_unconfirmed,"gold2go_stale":stale,"gold_965":g.get('gold_965'),"gold_9999":g.get('gold_9999'),"spread_965_thb":g.get('spread_965'),"spread_9999_thb":g.get('spread_9999'),"gold2go_estimated":g.get('estimated', False),"failures":s.get('failures',{})}

def format_discord(s, signals, demo=False):
    m=market_summary(s); g=s.get('gold2go',{}); fx=s.get('fx') or {}; tag='[ตัวอย่างทดสอบ] ' if demo else ''
    lines=[f"{tag}🟡 **Gold Signal Monitor**",f"XAUUSD/COMEX: ${m['spot_usd']:,.2f}" if m['spot_usd'] else "XAUUSD/COMEX: ไม่มีข้อมูล",f"USD/THB: {fx.get('usd_thb','ไม่ทราบ')} ({fx.get('source','ไม่มีข้อมูล')})"]
    if g.get('gold_965'):
        a=g['gold_965']; b=g['gold_9999']; lines += [f"GOLD2go 96.5%: ซื้อ {a['ask']:,.0f} / ขาย {a['bid']:,.0f} บาท | Spread {g.get('spread_965') if g.get('spread_965') is not None else 'ประมาณการ/ไม่ทราบ'} บาท",f"GOLD2go 99.99%: ซื้อ {b['ask']:,.0f} / ขาย {b['bid']:,.0f} บาท | Spread {g.get('spread_9999') if g.get('spread_9999') is not None else 'ประมาณการ/ไม่ทราบ'} บาท"]
        if m.get('gold2go_stale'): lines.append(f"⚠️ ฟีด GOLD2go เก่ากว่า 15 นาที (ประเมินอายุ {m['gold2go_age_minutes_range'][0]}–{m['gold2go_age_minutes_range'][1]} นาที; เวลาในฟีดไม่ระบุเขตเวลา) กรุณายืนยันราคาในแอปก่อนใช้")
    else: lines.append("GOLD2go: อ่านฟีดไม่ได้; ราคาประมาณการใช้ไม่ได้หาก FX/Spot ขาด")
    if signals:
        for x in signals:
            lines += [f"",f"**{x['side']} | คะแนน {x['score']}**",f"เข้า ${x['entry_usd']:,.2f} | SL ${x['sl_usd']:,.2f}",f"TP1 1:1.5 ${x['tp1_1_5r_usd']:,.2f} | 1:2 ${x['tp1_2r_usd']:,.2f} | TP2 1:3 ${x['tp2_3r_usd']:,.2f}","แท็ก: "+", ".join(k for k,v in x['tags'].items() if v)]
            if x.get('wait_retrace'): lines.append(f"แท่งใหญ่: รอย่อช่วง ${x['retrace_zone_usd'][0]:,.2f}-${x['retrace_zone_usd'][1]:,.2f}")
    else: lines.append("ยังไม่พบสัญญาณที่ผ่านเงื่อนไขครบ")
    lines.append("ข้อมูลกราฟ GC=F เป็น COMEX futures; HVN เป็น proxy จาก volume ของแท่ง ไม่ใช่ order book GOLD2go")
    return "\n".join(lines)

def deduplicate(signals,state,now,cooldown_minutes):
    last=state.setdefault('last_alerts',{}); accepted=[]
    for x in signals:
        key=x['side']; prev=last.get(key); stamp=now.timestamp()
        if prev and stamp-float(prev)<cooldown_minutes*60: continue
        accepted.append(x); last[key]=stamp
    return accepted

def heartbeat_hour(now):
    return now.astimezone(dt.timezone(dt.timedelta(hours=7))).strftime('%Y-%m-%d %H')

def make_heartbeat(snapshot, session, now):
    m=market_summary(snapshot); hhmm=now.astimezone(dt.timezone(dt.timedelta(hours=7))).strftime('%H:%M')
    if m.get('spot_usd') is None or m.get('usd_thb') is None or m.get('gold_965') is None:
        return None
    spread=m.get('spread_965_thb')
    if spread is None: spread='ไม่ทราบ'
    freshness='ฟีดเก่า' if m.get('gold2go_stale') else 'ฟีดสด'
    return f"🟢 {hhmm} น. ({session}) สแกนปกติ ยังไม่มีสัญญาณ | GC ${m['spot_usd']:,.2f} | GOLD2go 96.5% spread {spread} บาท ({freshness})"

def heartbeat_decision(snapshot, signals, active, session, now, state, heartbeat_cfg):
    result={'send_heartbeat':False,'heartbeat_message':None,'heartbeat_status':None}
    if not heartbeat_cfg.get('enabled',True) or not active or not heartbeat_cfg.get('active_sessions_only',True):
        return result
    hour=heartbeat_hour(now); previous=state.get('last_notified_hour') or state.get('last_heartbeat_hour')
    if signals:
        state['last_notified_hour']=hour
        result['heartbeat_status']='signal_already_notified'
        return result
    if previous==hour:
        result['heartbeat_status']='already_notified_this_hour'
        return result
    message=make_heartbeat(snapshot,session,now)
    if message is None:
        result['heartbeat_status']='market_data_error'
        return result
    state['last_heartbeat_hour']=hour
    result.update(send_heartbeat=True,heartbeat_message=message,heartbeat_status='ok')
    return result

def demo_snapshot():
    return {'spot_usd':3646.1,'fx':{'usd_thb':33.97},'gold2go':{'source':'demo','time':dt.datetime.now(dt.timezone.utc).isoformat(),'gold_965':{'bid':58260,'ask':58345},'spread_965':85,'estimated':False},'candles':{'M5':{'source':'demo','rows':[]}},'failures':{}}

def run_backtest(config):
    # A 5-day Yahoo intraday window is the longest commonly available 5m free range.
    candles={tf:fetch_candles(tf,'5d',config)['rows'] for tf in ('H1','M15','M5')}
    fx=0.0
    try: from data_sources import fetch_fx; fx=fetch_fx(config)['usd_thb']
    except Exception: pass
    counts={'BUY':0,'SELL':0}; events=[]; last={'BUY':None,'SELL':None}
    h1=[]; m15=[]; m5=[]
    for row in candles['M5']:
        stamp=dt.datetime.fromisoformat(row['time'])
        m5.append(row)
        h1=[x for x in candles['H1'] if dt.datetime.fromisoformat(x['time'])<=stamp]
        m15=[x for x in candles['M15'] if dt.datetime.fromisoformat(x['time'])<=stamp]
        if len(m5)>180: m5=m5[-180:]
        snap={'candles':{'H1':{'rows':h1[-100:]},'M15':{'rows':m15[-150:]},'M5':{'rows':m5}},'fx':{'usd_thb':fx} if fx else {},'gold2go':{'spread_965':85,'spot_feed':row['close']}}
        for sig in scan(snap,config['strategy']):
            key=sig['side']; ts=stamp.timestamp()
            if last[key] is None or ts-last[key]>=config['strategy']['cooldown_minutes']*60:
                counts[key]+=1; last[key]=ts
                events.append({'time':row['time'],'side':key,'score':sig['score'],'entry_usd':round(sig['entry_usd'],2)})
    return {'bars':{k:len(v) for k,v in candles.items()},'signals_by_side':counts,'total_signals':sum(counts.values()),'sample_signals':events[:12],'note':'Rule replay on last 5 days of free Yahoo intraday data; no fees/slippage modeling; not proof of profitability.'}

def main():
    if hasattr(sys.stdout, 'reconfigure'): sys.stdout.reconfigure(encoding='utf-8')
    p=argparse.ArgumentParser(); p.add_argument('--force',action='store_true'); p.add_argument('--demo-alert',action='store_true'); p.add_argument('--backtest',action='store_true'); p.add_argument('--test-heartbeat',action='store_true'); p.add_argument('--send-discord',action='store_true'); args=p.parse_args()
    c=load_config(); plan=c['plans'][c['active_plan']]
    if args.backtest:
        try: print(json.dumps({'backtest':run_backtest(c)},ensure_ascii=False,indent=2))
        except Exception as e: print(json.dumps({'backtest_error':str(e)},ensure_ascii=False,indent=2)); raise SystemExit(1)
        return
    now=dt.datetime.now(dt.timezone.utc); active,session=session_status(plan,now)
    if args.test_heartbeat:
        # Use a local temporary state only; do not touch the real state.json.
        test_state={}
        test_active,test_session=session_status(plan,now)
        if not test_active:
            # Exercise the active-session path at a deterministic weekday time inside the China morning window.
            now=dt.datetime(2026,12,28,1,15,tzinfo=dt.timezone.utc)
            test_active,test_session=session_status(plan,now)
        snapshot=demo_snapshot()
        first=heartbeat_decision(snapshot,[],test_active,test_session,now,test_state,c.get('heartbeat',{}))
        second=heartbeat_decision(snapshot,[],test_active,test_session,now,test_state,c.get('heartbeat',{}))
        signal_state={}; signal_decision=heartbeat_decision(snapshot,[{'side':'BUY'}],test_active,test_session,now,signal_state,c.get('heartbeat',{}))
        if args.send_discord:
            demo='[ตัวอย่างทดสอบ] '+(first.get('heartbeat_message') or '🟢 08:15 น. (จีนเช้า) สแกนปกติ ยังไม่มีสัญญาณ | GC $3,646.10 | GOLD2go 96.5% spread 85 บาท (ฟีดสด)')
            ok,status=send_discord_webhook(demo)
            if not ok: print(f'Discord webhook failed: {status}',file=sys.stderr); raise SystemExit(1)
        print(json.dumps({'test_heartbeat':first,'duplicate_check':second,'signal_hour_check':signal_decision,'real_state_written':False,'discord_sent':bool(args.send_discord)},ensure_ascii=False,indent=2)); return
    if not active and not args.force and not args.demo_alert:
        print(json.dumps({'session_active':False,'has_signal':False},ensure_ascii=False)); return
    snapshot=fetch_market_snapshot(c); signals=scan(snapshot,c['strategy'])
    if args.demo_alert and not signals:
        # Demo content is clearly labelled and uses live prices, without pretending a strategy trigger exists.
        entry=snapshot.get('spot_usd') or 0; bars=snapshot.get('candles',{}).get('M5',{}).get('rows',[])
        risk=max((bars[-1]['high']-bars[-1]['low']) if bars else 1,0.01)
        demo_signal={'side':'ตัวอย่าง BUY (ไม่ใช่สัญญาณจริง)','entry_usd':entry,'sl_usd':entry-risk,'tp1_1_5r_usd':entry+1.5*risk,'tp1_2r_usd':entry+2*risk,'tp2_3r_usd':entry+3*risk,'score':0,'tags':{'demo':True}}
        msg=format_discord(snapshot,[demo_signal],True)
    else: msg=format_discord(snapshot,signals,args.demo_alert)
    state_path=ROOT/c.get('state_file','state.json'); state=load_state(state_path)
    before=json.dumps(state,sort_keys=True)
    emitted=deduplicate(signals,state,now,c['strategy']['cooldown_minutes'])
    if emitted != signals: msg=format_discord(snapshot,emitted,args.demo_alert)
    hb=heartbeat_decision(snapshot,emitted,active,session,now,state,c.get('heartbeat',{}))
    error_message=None
    if hb['heartbeat_status']=='market_data_error' and active:
        hour=error_hour(now)
        if state.get('last_error_hour')!=hour:
            error_message=f"🔴 {now.astimezone(dt.timezone(dt.timedelta(hours=7))):%H:%M} น. ({session}) ตรวจข้อมูลตลาดไม่สำเร็จ กรุณาตรวจสอบรอบสแกน"
            state['last_error_hour']=hour
    message=(msg if (emitted or args.demo_alert) else hb['heartbeat_message'] if hb['send_heartbeat'] else error_message)
    sent=False
    if args.send_discord and message:
        ok,status=send_discord_webhook(message)
        if not ok: print(f'Discord webhook failed: {status}',file=sys.stderr); raise SystemExit(1)
        sent=True
    if not args.demo_alert and (emitted or hb['send_heartbeat'] or hb['heartbeat_status']=='signal_already_notified' or error_message) and (not args.send_discord or sent): write_state(state_path,state)
    out={'session_active':active,'session':session,'has_signal':bool(emitted),'market_snapshot':market_summary(snapshot),'signals':emitted,'discord_message':msg if emitted else None,'discord_sent':sent,'error_message':error_message,'error_status':hb['heartbeat_status'],**hb}
    print(json.dumps(out,ensure_ascii=False,indent=2))
if __name__=='__main__': main()
