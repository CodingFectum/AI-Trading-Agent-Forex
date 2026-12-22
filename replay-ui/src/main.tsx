import React, {useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import './style.css';

type Candle = {time:number; open:number; high:number; low:number; close:number};
type Position = {symbol:string; side:string; lots:number; entry:number; stop:number; target:number};
type Snapshot = {clock:number|null; equity:number; cash:number; margin:number; max_drawdown:number; trades:number; wins:number; return_pct:number; win_rate:number|null; profit_factor:number|null; positions:Position[]; charts:Record<string,Candle[]>; error?:string};
type Run = {id:string; status:string; speed?:number; snapshot:Partial<Snapshot>; error?:string;
  ai_status?:{status:string; symbol?:string; attempt?:number; model?:string; elapsed_seconds?:number; error?:string}|null};
type Dataset = {symbol:string; start:number; end:number; candles:number};
type MarketAnalysis = {market_state:string; expected_direction:string; setup_conditions:string; entry_trigger:string; invalidation:string};
type EventRow = {status?:string; failure_kind?:string; error?:string; attempt?:number; elapsed_seconds?:number; model?:string; analysis?:MarketAnalysis|null; outlook?:string; seq:number; time?:number; entry_time?:number; exit_time?:number; symbol?:string; action?:string; reason?:string; pnl?:number; equity?:number; drawdown?:number; side?:string};
const money = (n?:number) => n == null ? '—' : n.toLocaleString('en-US',{style:'currency',currency:'USD',maximumFractionDigits:2});
const date = (n?:number|null) => n == null ? '—' : new Date(n).toISOString().replace('T',' ').slice(0,16)+' UTC';
async function api<T>(path:string, body?:unknown):Promise<T> {
  const r = await fetch(path, body === undefined ? undefined : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  if (!r.ok) {const e = await r.json().catch(()=>({detail:r.statusText})); throw new Error(typeof e.detail==='string'?e.detail:JSON.stringify(e.detail));}
  return r.json();
}
function Candles({bars}:{bars:Candle[]}) {
  if (!bars.length) return <div className="empty">Start a replay to view candles</div>;
  const w=900,h=300,p=16, lo=Math.min(...bars.map(b=>b.low)),hi=Math.max(...bars.map(b=>b.high)), span=hi-lo||1;
  const y=(v:number)=>h-p-(v-lo)/span*(h-2*p), step=(w-76)/bars.length;
  return <svg viewBox={`0 0 ${w} ${h}`} role="img" aria-label="Closed price candles">
    {Array.from({length:5},(_,i)=>{const v=lo+span*i/4;return <g key={i}><line x1="0" x2={w-68} y1={y(v)} y2={y(v)} stroke="#273445"/><text x={w-62} y={y(v)+4} fill="#94a3b8" fontSize="12">{v.toFixed(v<10?5:2)}</text></g>})}
    {bars.map((b,i)=>{const x=step*(i+.5),c=b.close>=b.open?'#36d6a1':'#f17783';return <g key={b.time}><line x1={x} x2={x} y1={y(b.high)} y2={y(b.low)} stroke={c}/><rect x={x-Math.max(1,step*.32)} y={Math.min(y(b.open),y(b.close))} width={Math.max(2,step*.64)} height={Math.max(1,Math.abs(y(b.open)-y(b.close)))} fill={c}/></g>})}
  </svg>;
}
function Equity({rows}:{rows:EventRow[]}) {
  const vals=rows.map(r=>r.equity).filter((v):v is number=>v!==undefined);
  if(vals.length<2) return <div className="empty">Equity appears as the replay progresses</div>;
  const lo=vals.reduce((a,b)=>Math.min(a,b),Infinity), hi=vals.reduce((a,b)=>Math.max(a,b),-Infinity), d=hi-lo||1;
  const stride=Math.max(1,Math.ceil(vals.length/1000));
  const sampled=vals.filter((_,i)=>i%stride===0);
  if(sampled[sampled.length-1]!==vals[vals.length-1])sampled.push(vals[vals.length-1]);
  const points=sampled.map((v,i)=>`${i/Math.max(1,sampled.length-1)*800},${130-(v-lo)/d*115}`).join(' ');
  return <svg viewBox="0 0 800 140" role="img" aria-label="Portfolio equity"><polyline points={points} fill="none" stroke="#57a7ff" strokeWidth="2" vectorEffect="non-scaling-stroke"/></svg>;
}
function AnalysisDetails({analysis}:{analysis?:MarketAnalysis|null}) {
  if (!analysis) return null;
  const fields: [keyof MarketAnalysis,string][] = [
    ['market_state','Market state'], ['expected_direction','Expected direction'],
    ['setup_conditions','Setup conditions'], ['entry_trigger','Entry trigger'], ['invalidation','Invalidation']
  ];
  return <details className="analysis"><summary>AI market analysis</summary>
    <dl>{fields.map(([key,label])=><React.Fragment key={key}><dt>{label}</dt><dd>{analysis[key]}</dd></React.Fragment>)}</dl>
  </details>;
}
function App() {
  const [data,setData]=useState<Dataset[]>([]), [selected,setSelected]=useState<string[]>([]), [pair,setPair]=useState('');
  const [tf,setTf]=useState('15m'),[mode,setMode]=useState('hybrid'),[model,setModel]=useState('qwen3:4b'),[speed,setSpeed]=useState(0);
  const [risk,setRisk]=useState('0.5'),[max,setMax]=useState('3'),[cash,setCash]=useState('10000');
  const [leverage,setLeverage]=useState('100'),[commission,setCommission]=useState('0');
  const [sessions,setSessions]=useState<Record<string,unknown>>({});
  const [aiTimeout,setAiTimeout]=useState('30'),[aiRetries,setAiRetries]=useState('1');
  const [start,setStart]=useState(''),[end,setEnd]=useState(''),[run,setRun]=useState<Run|null>(null);
  const [history,setHistory]=useState<{id:string;status:string}[]>([]),[equity,setEquity]=useState<EventRow[]>([]),[trades,setTrades]=useState<EventRow[]>([]),[decisions,setDecisions]=useState<EventRow[]>([]),[aiEvents,setAiEvents]=useState<EventRow[]>([]);
  const [error,setError]=useState(''),[busy,setBusy]=useState(false);
  const cursors=useRef<Record<string,number>>({equity:0,trade:0,decision:0,ai:0});
  const refresh=()=>api<{id:string;status:string}[]>('/api/runs').then(setHistory).catch(()=>{});
  useEffect(()=>{api<{datasets:Dataset[]}>('/api/datasets').then(r=>{setData(r.datasets);setSelected(r.datasets.map(d=>d.symbol));setPair(r.datasets[0]?.symbol||'')}).catch(e=>setError(e.message));refresh()},[]);
  const id=run?.id;
  useEffect(()=>{
    if(!id)return;
    let active=true;
    cursors.current={equity:0,trade:0,decision:0,ai:0};setEquity([]);setTrades([]);setDecisions([]);setAiEvents([]);
    const collecting=new Set<string>();
    const collect=async(kind:string,set:React.Dispatch<React.SetStateAction<EventRow[]>>)=>{
      if(collecting.has(kind))return;
      collecting.add(kind);
      try {
        while(active) {
          const rows=await api<EventRow[]>(`/api/runs/${id}/events?kind=${kind}&after=${cursors.current[kind]}&limit=1000`);
          if(!active||!rows.length)break;
          cursors.current[kind]=rows[rows.length-1].seq;
          set(old=>(kind==='decision'||kind==='ai')?[...old,...rows].slice(-500):[...old,...rows]);
          if(rows.length<1000)break;
        }
      } catch { /* next poll retries */ } finally {collecting.delete(kind)}
    };
    const poll=()=>{void collect('equity',setEquity);void collect('trade',setTrades);void collect('decision',setDecisions);void collect('ai',setAiEvents)};
    let ws:WebSocket|undefined;
    try {
      ws=new WebSocket(`${location.protocol==='https:'?'wss':'ws'}://${location.host}/ws/runs/${id}`);
      ws.onmessage=e=>{if(active)setRun(JSON.parse(e.data))};
      ws.onerror=()=>{};
    } catch { /* REST fallback */ }
    const timer=window.setInterval(()=>{poll();void api<Run>(`/api/runs/${id}`).then(r=>{if(active)setRun(r)}).catch(()=>{})},2000);
    poll();return()=>{active=false;clearInterval(timer);ws?.close()};
  },[id]);
  const startRun=async()=>{
    setBusy(true);setError('');
    try {
      const r=await api<Run>('/api/runs',{symbols:selected,timeframe:tf,mode,model,speed,
        cash:Number(cash),risk:Number(risk)/100,max_positions:Number(max),leverage:Number(leverage),commission_per_lot:Number(commission),
        ai_timeout:Number(aiTimeout),ai_retries:Number(aiRetries),
        sessions:Object.fromEntries(Object.entries(sessions).filter(([symbol])=>selected.includes(symbol))),
        start:start?Date.parse(start+'T00:00:00Z'):null,end:end?Date.parse(end+'T00:00:00Z')+86400000:null});
      setRun(r);setPair(selected[0]||'');refresh();
    }catch(e){setError((e as Error).message)}finally{setBusy(false)}
  };
  const control=async(action:string, v?:number)=>{
    if(!id)return;
    try{setRun(await api<Run>(`/api/runs/${id}/control`,{action,speed:v}));if(action==='speed'&&v!==undefined)setSpeed(v)}catch(e){setError((e as Error).message)}
  };
  const open=async(rid:string)=>{try{setRun(await api<Run>(`/api/runs/${rid}`))}catch(e){setError((e as Error).message)}};
  const snap=run?.snapshot, charts=snap?.charts||{}, pairList=Object.keys(charts);
  const live=run && ['loading','running','paused'].includes(run.status);
  const activePair=pairList.includes(pair)?pair:pairList[0]||pair;
  return <main>
    <header><div><div className="eyebrow">RESEARCH TERMINAL</div><h1>Market Replay</h1></div><span className="badge">Simulation only</span></header>
    <section className="panel settings"><h2>Replay setup</h2>
      <div className="pairs">{data.length?data.map(d=><label key={d.symbol}><input type="checkbox" checked={selected.includes(d.symbol)} onChange={e=>setSelected(old=>e.target.checked?[...old,d.symbol]:old.filter(s=>s!==d.symbol))}/>{d.symbol}</label>):<span className="muted">No datasets yet. Import M1 CSV files using the replay CLI.</span>}</div>
      <div className="fields">
        <label>Timeframe<select value={tf} onChange={e=>setTf(e.target.value)}>{['1m','5m','15m','30m','1h','4h','1d'].map(x=><option key={x}>{x}</option>)}</select></label>
        <label>Decision mode<select value={mode} onChange={e=>setMode(e.target.value)}><option value="rules">Rules</option><option value="hybrid">Hybrid Ollama</option><option value="llm">Ollama every candle</option></select></label>
        {mode!=='rules'&&<><label>Ollama model<input value={model} onChange={e=>setModel(e.target.value)}/></label>
          <label>AI timeout (s)<input type="number" min="5" max="120" value={aiTimeout} onChange={e=>setAiTimeout(e.target.value)}/></label>
          <label>AI retries<input type="number" min="0" max="2" value={aiRetries} onChange={e=>setAiRetries(e.target.value)}/></label></>}
        <label>Start UTC<input type="date" value={start} onChange={e=>setStart(e.target.value)}/></label>
        <label>End UTC<input type="date" value={end} onChange={e=>setEnd(e.target.value)}/></label>
        <label>Balance USD<input type="number" min="1" value={cash} onChange={e=>setCash(e.target.value)}/></label>
        <label>Risk %<input type="number" min=".01" max="5" step=".1" value={risk} onChange={e=>setRisk(e.target.value)}/></label>
        <label>Leverage<input type="number" min="1" max="1000" value={leverage} onChange={e=>setLeverage(e.target.value)}/></label>
        <label>Commission / lot / side USD<input type="number" min="0" step=".1" value={commission} onChange={e=>setCommission(e.target.value)}/></label>
        <label>Max positions<input type="number" min="1" max="5" value={max} onChange={e=>setMax(e.target.value)}/></label>
      </div>
      <details><summary>Broker session configuration (optional JSON)</summary>
        <input type="file" accept=".json,application/json" onChange={async e=>{
          const file=e.target.files?.[0]; if(!file)return;
          try {const parsed=JSON.parse(await file.text()); if(!parsed||typeof parsed!=='object'||Array.isArray(parsed))throw new Error('Expected a symbol-to-calendar object');
            setSessions(parsed);setError('');} catch(err){setError((err as Error).message)}
        }}/>
        <button className="secondary" onClick={()=>setSessions({})}>Clear</button>
        <span className="muted">{Object.keys(sessions).length} configured</span>
      </details>
      <div className="actions"><button disabled={!!live||busy||!selected.length} onClick={startRun}>Start replay</button><span className="muted">M1 data · UTC boundaries · next-minute fills</span></div>
    </section>
    {error&&<div className="error">{error}</div>}
    <section className="panel"><div className="bar"><h2>Playback</h2><span className="badge">{run?.status||'Idle'}</span></div>
      <div className="actions"><button disabled={!live} onClick={()=>control(run?.status==='paused'?'resume':'pause')}>{run?.status==='paused'?'Resume':'Pause'}</button>
        <button className="secondary" disabled={!live} onClick={()=>control('step')}>Step 1m</button>
        <button className="secondary" disabled={!live} onClick={()=>control('stop')}>Stop</button>
        <select aria-label="Playback speed" value={run?.speed??speed} onChange={e=>{const v=Number(e.target.value);setSpeed(v);if(live)void control('speed',v)}}>{[[0,'Max'],[1,'1 min/s'],[10,'10 min/s'],[100,'100 min/s'],[1000,'1000 min/s']].map(([v,l])=><option key={v} value={v}>{l}</option>)}</select>
        <span className="muted">{date(snap?.clock)}</span>
      </div>
      {run?.ai_status&&<p className="muted">Ollama · {run.ai_status.symbol} · {run.ai_status.status}
        {run.ai_status.error&&` (${run.ai_status.error}; fallback if retries exhausted)`}</p>}
      {!!aiEvents.length&&<details><summary>Recent Ollama events</summary>
        {aiEvents.slice(-20).reverse().map(e=><p className="muted" key={e.seq}>
          {date(e.time)} · {e.symbol} · {e.status} {e.failure_kind||''} {e.error||''}
          {e.elapsed_seconds!==undefined&&` · ${e.elapsed_seconds}s`}</p>)}
      </details>}
      {run?.error&&<div className="error">{run.error}</div>}
      <div className="stats">{[['Equity',money(snap?.equity)],['Cash',money(snap?.cash)],['Drawdown',snap?.max_drawdown==null?'—':(snap.max_drawdown*100).toFixed(2)+'%'],['Closed trades',snap?.trades??'—'],['Margin',money(snap?.margin)],['Return',snap?.return_pct==null?'—':snap.return_pct.toFixed(2)+'%'],['Win rate',snap?.win_rate==null?'—':(snap.win_rate*100).toFixed(1)+'%'],['Profit factor',snap?.profit_factor?.toFixed(2)??'—']].map(([k,v])=><div key={k}><small>{k}</small><strong>{v}</strong></div>)}</div>
    </section>
    <section className="panel"><div className="bar"><h2>Price chart</h2><select value={activePair} onChange={e=>setPair(e.target.value)}>{(pairList.length?pairList:data.map(d=>d.symbol)).map(s=><option key={s}>{s}</option>)}</select></div><Candles bars={charts[activePair]||[]}/></section>
    <section className="panel"><h2>Portfolio equity</h2><Equity rows={equity}/></section>
    <section className="panel"><h2>Open positions</h2><div className="table"><table><thead><tr>{['Symbol','Side','Lots','Entry','Stop','Target'].map(x=><th key={x}>{x}</th>)}</tr></thead><tbody>{(snap?.positions||[]).map(p=><tr key={p.symbol}><td>{p.symbol}</td><td>{p.side}</td><td>{p.lots}</td><td>{p.entry.toFixed(5)}</td><td>{p.stop.toFixed(5)}</td><td>{p.target.toFixed(5)}</td></tr>)}</tbody></table>{!snap?.positions?.length&&<div className="empty">No open positions</div>}</div></section>
    <section className="panel"><h2>Trade journal</h2><div className="table"><table><thead><tr>{['Exit time','Symbol','Side','P&L','Reason'].map(x=><th key={x}>{x}</th>)}</tr></thead><tbody>{trades.slice(-100).reverse().map(r=><tr key={r.seq}><td>{date(r.exit_time)}</td><td>{r.symbol}</td><td>{r.side}</td><td>{money(r.pnl)}</td><td>{r.reason}</td></tr>)}</tbody></table></div></section>
    <section className="panel"><h2>Recent decisions</h2><div className="table"><table><thead><tr>{['Time','Symbol','Action','Reason'].map(x=><th key={x}>{x}</th>)}</tr></thead><tbody>{decisions.slice(-50).reverse().map(r=><tr key={r.seq}><td>{date(r.time)}</td><td>{r.symbol}</td><td>{r.action}</td><td>{r.reason}<AnalysisDetails analysis={r.analysis}/></td></tr>)}</tbody></table></div></section>
    <section className="panel"><div className="bar"><h2>Saved runs</h2><button className="secondary" onClick={refresh}>Refresh</button></div><div className="history">{history.map(r=><button className="secondary" key={r.id} disabled={!!live&&id!==r.id} onClick={()=>open(r.id)}>{r.id.slice(0,8)} · {r.status}</button>)}</div></section>
  </main>;
}
createRoot(document.getElementById('root')!).render(<App/>);
