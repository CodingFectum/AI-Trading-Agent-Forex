import React,{useState} from 'react';
import {useResource} from './client';
import {Metrics,Notice,Panel,Status,Table} from './components';
import {date,number,title,type Experiment,type Json} from './types';

export type TraceSeed={kind:'setup'|'signal'|'order'|'trade';id:string};
const q=(values:Record<string,string|number>)=>new URLSearchParams(Object.entries(values).map(([k,v])=>[k,String(v)])).toString();
const utc=(s:string)=>s?Date.parse(s+'Z')||0:0;

export function HistoricalRecords({experiments,experiment,setExperiment,windowIndex,setWindow,onTrace}:{
 experiments:Experiment[];experiment:string;setExperiment:(id:string)=>void;windowIndex:number;setWindow:(n:number)=>void;
 onTrace:(seed:TraceSeed)=>void}){
 const [strategy,setStrategy]=useState(''),[state,setState]=useState(''),[start,setStart]=useState(''),[end,setEnd]=useState('');
 const [offset,setOffset]=useState(0);
 const view=useResource<Json>(experiment?'/api/terminal/experiments/'+encodeURIComponent(experiment)+'?window='+windowIndex:null);
 const url=experiment?'/api/terminal/experiments/'+encodeURIComponent(experiment)+'/observations?'+q({
  window:windowIndex,strategy,state,start:utc(start),end:utc(end),offset}):null;
 const rows=useResource<Json>(url);
 const reset=()=>setOffset(0);
 const strategies=(view.data?.spec?.candidates||[]).flatMap((c:Json)=>Object.keys(c.strategies||{})) as string[];
 return <Panel title="Recorded research observations">
  <p className="muted">Completed simulation windows only. Counts refer to distinct recorded setup IDs within the selected filters. Full Phase 3 setup transitions are not stored.</p>
  <div className="toolbar">
   <label className="control">Experiment<select value={experiment} onChange={e=>{setExperiment(e.target.value);reset()}}>
    <option value="">Select completed report</option>{experiments.filter(e=>e.status==='COMPLETED').map(e=><option key={e.id} value={e.id}>{e.name||e.id}</option>)}</select></label>
   <label className="control">Window<select value={windowIndex} onChange={e=>{setWindow(Number(e.target.value));reset()}}>
    {(view.data?.report?.windows||[]).map((_:Json,i:number)=><option key={i} value={i}>Window {i+1}</option>)}</select></label>
   <label className="control">Strategy<select value={strategy} onChange={e=>{setStrategy(e.target.value);reset()}}>
    <option value="">All strategies</option>{[...new Set(strategies)].map(s=><option key={s} value={s}>{title(s)}</option>)}</select></label>
   <label className="control">Signal state<select value={state} onChange={e=>{setState(e.target.value);reset()}}>
    {['','DETECTED','WATCH','QUALIFIED','ACTIVE','TRIGGERED','EXPIRED','INVALIDATED','REJECTED','CANCELLED'].map(s=><option key={s} value={s}>{s||'All states'}</option>)}</select></label>
   {([['From',start,setStart],['Through',end,setEnd]] as const).map(([label,value,set])=><label key={label} className="control">{label} UTC
    <input type="datetime-local" value={value} onChange={e=>{set(e.target.value);reset()}}/></label>)}
  </div>
  {rows.error&&<Notice error>{rows.error}</Notice>}{rows.loading&&<Notice>Loading observations…</Notice>}
  {rows.data&&<>
   <Metrics items={ [['Observed setup IDs',number(rows.data.setup_count,0)],['Signal observations',number(rows.data.signal_count,0)]] }/>
   <h3>Setup references</h3><Table rows={rows.data.setups||[]} onSelect={(r:Json)=>onTrace({kind:'setup',id:r.setup_id})} columns={[
    {label:'Strategy',render:(r:Json)=>title(r.strategy_id||'unknown')},{label:'First',render:(r:Json)=>date(r.first_observed)},
    {label:'Last',render:(r:Json)=>date(r.last_observed)},{label:'Observations',render:(r:Json)=>r.observations}]}/>
   <h3>Signal observations</h3><Table rows={rows.data.signals||[]} onSelect={(r:Json)=>onTrace({kind:'signal',id:r.signal_id})} columns={[
    {label:'Time',render:(r:Json)=>date(r.time)},{label:'Symbol',render:(r:Json)=>r.symbol},
    {label:'State',render:(r:Json)=><Status value={r.status}/>},{label:'Score',render:(r:Json)=>number(r.quality_score,1)}]}/>
   <div className="toolbar"><button className="subtle" disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-100))}>Previous</button>
    <span>{offset} / {rows.data.signal_count}</span><button className="subtle" disabled={offset+100>=rows.data.signal_count} onClick={()=>setOffset(offset+100)}>Next</button></div>
  </>}
 </Panel>
}

export function TracePanel({experiment,windowIndex,seed,onTrace,onClose}:{
 experiment:string;windowIndex:number;seed:TraceSeed;onTrace:(s:TraceSeed)=>void;onClose:()=>void}){
 const trace=useResource<Json>('/api/terminal/experiments/'+encodeURIComponent(experiment)+'/trace?'+q({
  window:windowIndex,kind:seed.kind,record_id:seed.id}));
 const data=trace.data;
 return <section className="terminal-panel" id="record-trace">
  <div className="panel-head"><h2>Simulation record trace</h2><button className="subtle" onClick={onClose}>Close trace</button></div>
  {trace.loading&&<Notice>Loading linked records…</Notice>}{trace.error&&<Notice error>{trace.error}</Notice>}
  {data&&<>
   <p className="muted">Experiment {experiment} · window {windowIndex+1} · links use recorded identifiers</p>
   {Object.entries(data.ids||{}).map(([kind,ids])=><div className="toolbar" key={kind}><strong>{title(kind)}</strong>
    {(ids as string[]).map(id=><button className="subtle" key={id} onClick={()=>onTrace({kind:kind as TraceSeed['kind'],id})}>{id.slice(0,12)}</button>)}</div>)}
   {!!data.missing?.length&&<Notice>Unavailable in this report · {data.missing.join(', ')}</Notice>}
   <p className="muted">{data.note}</p>
   <h3>Recorded event sequence</h3>
   <Table rows={[...(data.events||[]).map((e:Json)=>({time:e.timestamp,kind:e.kind,detail:e.details})),
    ...(data.ledger||[]).map((e:Json)=>({time:e.timestamp,kind:'Ledger · '+e.kind,detail:e.reason||e.amount})),
    ...(data.signals||[]).map((e:Json)=>({time:e.time,kind:'Signal · '+e.status,detail:e.explanation})),
    ...(data.decisions||[]).map((e:Json)=>({time:e.time,kind:'Eligibility · '+e.strategy_id,detail:e.eligibility}))
   ].sort((a,b)=>a.time-b.time)} columns={[
    {label:'Time · UTC',render:(r:Json)=>date(r.time)},{label:'Event',render:(r:Json)=>r.kind},
    {label:'Reason / details',render:(r:Json)=>typeof r.detail==='string'?r.detail:JSON.stringify(r.detail)}]}/>
   {(['decisions','signals','orders','trades','events','ledger'] as const).map(k=><details key={k} open={k==='events'}>
    <summary>{title(k)} · {(data[k]||[]).length}</summary>
    <pre className="json-block">{JSON.stringify(data[k]||[],null,2)}</pre></details>)}
  </>}
 </section>
}
