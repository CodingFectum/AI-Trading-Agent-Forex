import React,{useEffect,useMemo,useState} from 'react';
import {post,useResource} from './client';
import {LineChart,Metrics,Notice,Panel,Status,Table,Inspector} from './components';
import type {Json} from './types';

type Dataset={id:string;quality:Record<string,{start:number;end_exclusive:number;rows:number}>;provenance:{source:string;price_basis:string}};
type Job={id:string;name:string;status:string;progress:number;error?:string;preset?:string};
type BrokerProfile={available:boolean;detail?:string;instruments?:Record<string,Record<string,number>>;
 session?:{timezone:string;open:string;close:string;closed_dates:string}};
const PRESET='bos_h4_m15_m5_v1';
const day=86400000;
const iso=(n:number)=>new Date(n).toISOString().slice(0,10);
const utc=(s:string)=>Date.parse(s+'T00:00:00Z');
const money=(n:unknown)=>typeof n==='number'?n.toLocaleString('en-US',{style:'currency',currency:'USD'}):'—';
const pct=(n:unknown)=>typeof n==='number'?(n*100).toFixed(2)+'%':'—';
const fields=[['tick_size','Tick size'],['contract_size','Contract size'],['min_volume','Min lot'],
 ['max_volume','Max lot'],['volume_step','Lot step'],['leverage','Leverage'],['spread','Spread · price units'],
 ['commission_per_lot','Commission / lot / side'],['long_swap_per_lot','Long swap / lot / UTC day'],
 ['short_swap_per_lot','Short swap / lot / UTC day']] as const;
const blank=()=>Object.fromEntries(fields.map(([k])=>[k,''])) as Record<string,string>;

export function SimpleResearch(){
 const datasets=useResource<Dataset[]>('/api/research/datasets');
 const catalog=useResource<{symbol:string;start:number;end:number}[]>('/api/terminal/catalog');
 const profile=useResource<BrokerProfile>('/api/terminal/broker-profile');
 const [revision,refresh]=useState(0);
 const jobs=useResource<Job[]>('/api/terminal/experiments',revision);
 const [dataset,setDataset]=useState(''),[symbols,setSymbols]=useState<string[]>([]);
 const [start,setStart]=useState(''),[end,setEnd]=useState('');
 const [specs,setSpecs]=useState<Record<string,Record<string,string>>>({});
 const [zone,setZone]=useState(''),[open,setOpen]=useState(''),[close,setClose]=useState(''),[holidays,setHolidays]=useState('');
 const [verified,setVerified]=useState(false),[risk,setRisk]=useState('0.5'),[balance,setBalance]=useState('10000');
 const [name,setName]=useState('BOS · H4 / M15 / M5');
 const [source,setSource]=useState(''),[registerSymbols,setRegisterSymbols]=useState<string[]>([]),[bid,setBid]=useState(false);
 const [message,setMessage]=useState(''),[busy,setBusy]=useState(false),[selected,setSelected]=useState(''),[detail,setDetail]=useState<unknown>(null);
 useEffect(()=>{
  const p=profile.data;if(!p?.available)return;
  const values:Record<string,Record<string,string>>={};
  for(const [symbol,fields] of Object.entries(p.instruments||{}))
   values[symbol]=Object.fromEntries(Object.entries(fields).map(([key,value])=>[key,String(value)]));
  setSpecs(values);
  if(p.session){setZone(p.session.timezone);setOpen(p.session.open);setClose(p.session.close);setHolidays(p.session.closed_dates)}
  setVerified(false);
 },[profile.data]);
 const ds=datasets.data?.find(d=>d.id===dataset);
 const selectedJob=jobs.data?.find(j=>j.id===selected);
 const view=useResource<Json>(selected&&selectedJob?.status==='COMPLETED'?'/api/terminal/experiments/'+selected:null,revision);
 useEffect(()=>{if(!dataset&&datasets.data?.length)setDataset(datasets.data[0].id)},[datasets.data,dataset]);
 useEffect(()=>{
  if(!ds)return;
  const syms=Object.keys(ds.quality);setSymbols(syms);
  const begin=Math.max(...syms.map(s=>ds.quality[s].start));
  const finish=Math.min(...syms.map(s=>ds.quality[s].end_exclusive));
  if(finish>begin){setStart(iso(Math.max(Math.ceil(begin/day)*day,Math.floor(finish/day)*day-365*day)));setEnd(iso(finish))}
  setVerified(false);
 },[ds]);
 useEffect(()=>{
  if(!jobs.data?.some(j=>['VALIDATING','RUNNING'].includes(j.status)))return;
  const timer=window.setInterval(()=>refresh(v=>v+1),3000);return()=>clearInterval(timer);
 },[jobs.data]);
 const toggle=(arr:string[],s:string)=>arr.includes(s)?arr.filter(x=>x!==s):[...arr,s];
 const range=useMemo(()=>ds&&symbols.length?{
  start:Math.max(...symbols.map(s=>ds.quality[s].start)),
  end:Math.min(...symbols.map(s=>ds.quality[s].end_exclusive))
 }:null,[ds,symbols]);
 const days=(utc(end)-utc(start))/day;
 const validDates=!!range&&Number.isFinite(days)&&days>=30&&utc(start)>=range.start&&utc(end)<=range.end;
 const validSpecs=symbols.length>0&&symbols.every(s=>fields.every(([k])=>{
  const v=specs[s]?.[k];return v!==undefined&&v.trim()!==''&&Number.isFinite(Number(v))&&
   (k.includes('swap')||k.includes('commission')&&Number(v)>=0||k==='spread'&&Number(v)>=0||Number(v)>0);
 })&&/^[A-Z]{6}$/.test(s));
 const canRun=!!ds&&ds.provenance.price_basis==='bid'&&validDates&&validSpecs&&verified&&!!zone&&!!open&&!!close&&
  Number(risk)>0&&Number(risk)<=2&&Number(balance)>0&&!!name.trim()&&!busy;
 const register=async()=>{
  setBusy(true);setMessage('');
  try{
   const r=await post<{id:string}>('/api/research/datasets',{symbols:registerSymbols,provenance:{source:source.trim(),price_basis:'bid'}});
   refresh(v=>v+1);
   setDataset(r.id);window.location.reload();
  }catch(e){setMessage((e as Error).message)}finally{setBusy(false)}
 };
 const run=async()=>{
  if(!canRun)return;setBusy(true);setMessage('');
  try{
   const instruments:Json={};
   for(const s of symbols){
    const v=Object.fromEntries(fields.map(([k])=>[k,Number(specs[s][k])]));
    instruments[s]={...v,symbol:s,base:s.slice(0,3),quote:s.slice(3),pip_size:s.endsWith('JPY')?.01:.0001,
     account_currency:'USD',verified:true,source:'User-confirmed broker specifications; costs and calendar as entered',
     session_calendar:'broker'};
   }
   const a=utc(start),b=utc(end),span=b-a;
   const x=Math.floor((a+span*.6)/day)*day,y=Math.floor((a+span*.8)/day)*day;
   const weekly=Object.fromEntries(['mon','tue','wed','thu','fri'].map(d=>[d,[[open,close]]]));
   const spec={name,description:'Fixed BOS H4 → M15 → M5 · simulation only',dataset_id:dataset,symbols,
    timeframes:['15m'],instruments,calendars:{broker:{name:'User-confirmed broker schedule',timezone:zone,
     weekly,rollover:'00:00',closed_dates:holidays.split(',').map(s=>s.trim()).filter(Boolean)}},
    candidates:[{id:'bos_v1',preset:PRESET,strategies:{market_structure_breakout:{enabled:true}},
     risk:{starting_balance:Number(balance),risk_fraction:Number(risk)/100},execution:{slippage:0,slippage_ticks:2}}],
    windows:[{train:[a,x],validation:[x,y],test:[y,b]}],warmup_days:90,cost_multipliers:[1,2]};
   const job=await post<{id:string}>('/api/research/experiments',spec);
   await post('/api/research/experiments/'+job.id+'/start');
   setSelected(job.id);refresh(v=>v+1);setMessage('Simulation queued. You can leave this page and return to its results.');
  }catch(e){setMessage((e as Error).message)}finally{setBusy(false)}
 };
 const cancel=async(id:string)=>{try{await post('/api/research/experiments/'+id+'/cancel');refresh(v=>v+1)}catch(e){setMessage((e as Error).message)}};
 const report=view.data?.report?.selected_window;
 const summary=view.data?.report;
 const split=summary?.selection?.[0]?.evaluations?.[0];
 const byPair=Object.entries(summary?.groups?.symbol||{}) as [string,Json][];
 const presets=(jobs.data||[]).filter(j=>j.preset===PRESET);
 return <div className="simple-research">
  <div className="research-hero"><div><div className="kicker">RESEARCH WORKSPACE</div><h2>Strategy simulator</h2>
   <p>Configure a historical portfolio test, follow its progress and inspect the trades.</p></div>
   <span className="status info"><i/>Simulation only</span></div>
  <a className="advanced-link" href="/terminal/advanced">Open advanced research →</a>
  {message&&<Notice>{message}</Notice>}
  <div className="simple-grid">
   <Panel title="01 · Market data">
    {datasets.error&&<Notice error>{datasets.error}</Notice>}
    <label className="control">Registered dataset<select value={dataset} onChange={e=>setDataset(e.target.value)}>
     <option value="">Select dataset</option>{datasets.data?.map(d=><option key={d.id} value={d.id}>
      {Object.keys(d.quality).join(', ')} · {d.id.slice(0,8)}</option>)}</select></label>
    {!datasets.data?.length&&<Notice>Register imported M1 candles below to begin.</Notice>}
    {ds&&<><div className="simple-chips">{Object.keys(ds.quality).map(s=><label className="check" key={s}>
     <input type="checkbox" checked={symbols.includes(s)} onChange={()=>{setSymbols(v=>toggle(v,s));setVerified(false)}}/>{s}</label>)}</div>
     <p className="muted">{range&&range.end>range.start? 'Common coverage · '+iso(range.start)+' – '+iso(range.end)+' UTC':'Selected pairs have no common coverage.'}</p>
     {ds.provenance.price_basis!=='bid'&&<Notice error>Bid-price data is required.</Notice>}</>}
    <div className="simple-fields"><label className="control">Start UTC<input type="date" value={start} onChange={e=>setStart(e.target.value)}/></label>
     <label className="control">End UTC · exclusive<input type="date" value={end} onChange={e=>setEnd(e.target.value)}/></label></div>
    {!validDates&&ds&&<Notice error>Choose at least 30 days inside the common coverage.</Notice>}
    {validDates&&days<365&&<Notice>Less than one year of data. Results are exploratory.</Notice>}
    <details><summary>Register imported candles</summary>
     <p className="muted">Select pairs already imported into the replay database.</p>
     <div className="simple-chips">{catalog.data?.map(c=><label className="check" key={c.symbol}><input type="checkbox"
      checked={registerSymbols.includes(c.symbol)} onChange={()=>setRegisterSymbols(v=>toggle(v,c.symbol))}/>{c.symbol}</label>)}</div>
     <label className="control">Data source<input value={source} onChange={e=>setSource(e.target.value)} placeholder="e.g. HistData"/></label>
     <label className="check"><input type="checkbox" checked={bid} onChange={e=>setBid(e.target.checked)}/>Confirmed bid-price candles</label>
     <button disabled={!source.trim()||!bid||!registerSymbols.length||busy} onClick={()=>void register()}>Register dataset</button>
    </details>
   </Panel>
   <Panel title="02 · Strategy">
    <div className="preset-card"><span className="kicker">FIXED PRESET</span><h3>BOS continuation</h3>
     <p>H4 structure direction, M15 displacement break, M5 close beyond the setup extreme.</p>
     <div className="simple-chips"><span className="status info">H4 context</span><span className="status info">M15 setup</span>
     <span className="status info">M5 entry</span><span className="status">3R target</span></div></div>
    <label className="control">Experiment name<input value={name} onChange={e=>setName(e.target.value)}/></label>
    <div className="simple-fields"><label className="control">Starting balance · USD<input type="number" min="1" value={balance} onChange={e=>setBalance(e.target.value)}/></label>
     <label className="control">Risk per trade · %<input type="number" min=".01" max="2" step=".1" value={risk} onChange={e=>setRisk(e.target.value)}/></label></div>
    <p className="muted">Fixed rules. Portfolio limits remain active. The last 20% is reserved for evaluation.</p>
   </Panel>
  </div>
  <Panel title="03 · Broker assumptions">
   {profile.data?.available&&<Notice>Local broker profile loaded. Review the values and confirm them before running.</Notice>}
   {profile.error&&<Notice error>{profile.error}</Notice>}
   <p className="muted">Enter current specifications for each pair. Historical costs may differ. All pairs must share the schedule below.</p>
   {!symbols.length&&<Notice>Select instruments first.</Notice>}
   {symbols.map(s=><details key={s}><summary>{s} · {fields.every(([k])=>specs[s]?.[k]?.trim())?'Entered':'Needs specifications'}</summary>
    <div className="simple-fields">{fields.map(([k,label])=><label className="control" key={k}>{label}
     <input type="number" step="any" value={specs[s]?.[k]??''} onChange={e=>{setSpecs(old=>({...old,[s]:{...(old[s]||blank()),[k]:e.target.value}}));setVerified(false)}}/></label>)}</div>
   </details>)}
   <div className="simple-fields"><label className="control">Broker IANA timezone<input placeholder="e.g. Europe/Helsinki" value={zone} onChange={e=>{setZone(e.target.value);setVerified(false)}}/></label>
    <label className="control">Mon–Fri open<input type="time" value={open} onChange={e=>{setOpen(e.target.value);setVerified(false)}}/></label>
    <label className="control">Mon–Fri close<input placeholder="24:00 or 23:59" value={close} onChange={e=>{setClose(e.target.value);setVerified(false)}}/></label>
    <label className="control">Closed dates · YYYY-MM-DD, comma separated<input value={holidays} onChange={e=>{setHolidays(e.target.value);setVerified(false)}}/></label></div>
   <p className="muted">Execution assumes 2 ticks of slippage per side. Swap is charged per UTC day; historical rates and triple swaps are not reconstructed. Use Advanced research for more complex calendars.</p>
   <label className="check"><input type="checkbox" checked={verified} onChange={e=>setVerified(e.target.checked)}/>
    I verified the specifications, costs and shared session schedule for this simulation.</label>
   <div className="simple-actions"><button disabled={!canRun} onClick={()=>void run()}>{busy?'Submitting…':'Run historical simulation'}</button>
    <span className="muted">No broker orders are sent.</span></div>
  </Panel>
  <Panel title="Simulation history">
   {jobs.error&&<Notice error>{jobs.error}</Notice>}
   <Table rows={presets} columns={[{label:'Experiment',render:j=>j.name},{label:'Status',render:j=><Status value={j.status}/>},
    {label:'Progress',render:j=>Math.round(j.progress*100)+'%'},{label:'',render:j=><div className="simple-chips">
     <button className="subtle" onClick={()=>setSelected(j.id)}>View</button>
     {['VALIDATING','RUNNING','CREATED'].includes(j.status)&&<button className="subtle" onClick={()=>void cancel(j.id)}>Cancel</button>}</div>}]}/>
  </Panel>
  {selectedJob?.error&&<Notice error>{selectedJob.error}</Notice>}
  {view.error&&<Notice error>{view.error}</Notice>}
  {report&&<Panel title="Out-of-sample results">
   <p className="muted">Final 20% of the selected period · portfolio simulation · USD</p>
   <Metrics items={[[ 'Net P&L',money(report.metrics?.closed_net_pnl)],['Trades',report.metrics?.trades??'—'],
    ['Win rate',pct(report.metrics?.win_rate)],['Drawdown',pct(report.metrics?.max_drawdown)],
    ['Profit factor',report.metrics?.profit_factor?.toFixed(2)??'—']]}/>
   <LineChart points={report.equity||[]} label="Portfolio equity"/>
   {report.metrics?.trades<30&&<Notice>Small sample · fewer than 30 closed trades in the evaluation period.</Notice>}
   <h3>Performance by pair</h3>
   <Table rows={byPair} empty="No closed trades by pair." columns={[
    {label:'Pair',render:([s])=>s},{label:'Trades',render:([,m])=>m.trades},
    {label:'Net P&L',render:([,m])=>money(m.closed_net_pnl)},
    {label:'Win rate',render:([,m])=>pct(m.win_rate)},
    {label:'Profit factor',render:([,m])=>m.profit_factor?.toFixed(2)??'—'}]}/>
   {split&&<><h3>Earlier periods</h3><Metrics items={[
    ['Training · net P&L',money(split.train?.closed_net_pnl),split.train?.trades+' trades'],
    ['Validation · net P&L',money(split.validation?.closed_net_pnl),split.validation?.trades+' trades']]}/></>}
   <p className="muted">Pair results share portfolio limits. Each pair curve is descriptive realized P&L.</p>
   <h3>Trades · select to inspect</h3><Table rows={report.trades||[]} onSelect={setDetail} columns={[
    {label:'Pair',render:(t:Json)=>t.symbol},{label:'Side',render:(t:Json)=>t.side},
    {label:'Opened UTC',render:(t:Json)=>t.opened_at?new Date(t.opened_at).toISOString().slice(0,16):'—'},
    {label:'Net',render:(t:Json)=>money(t.net)}]}/>
   <p className="muted">Showing up to 200 trades. Full records are available in the research report.</p>
   {detail!=null&&<Inspector item={detail as Json} onClose={()=>setDetail(null)}/>}
  </Panel>}
 </div>;
}
