import React,{useEffect,useMemo,useState} from 'react';
import LegacyReplay from './LegacyReplay';
import {SimpleResearch} from './SimpleResearch';
import {HistoricalRecords,TracePanel,type TraceSeed} from './records-ui';
import {request,post,useResource,useJobUpdates} from './client';
import {CandleChart,Inspector,LineChart,Metrics,Notice,Panel,Status,Table,featureGroup} from './components';
import {date,duration,labels,number,timeframes,title,type Analysis,type Candle,type Dataset,type Experiment,type ExperimentView,type Feature,type Json,type Signal,type Strategy} from './types';

const pages=[
 ['overview','Overview','◫'],['market','Market Explorer','⌁'],['intelligence','Market Intelligence','◇'],
 ['strategies','Strategy Monitor','▤'],['signals','Signal Center','◎'],['execution','Trade & Execution','⇄'],
 ['portfolio','Portfolio & Risk','▥'],['research','Research Lab','⚗'],['compare','Experiment Comparison','▦'],
 ['ai','AI Research Assistant','✧'],['advanced','Advanced Research','⚙'],['timeline','Event Timeline','◷'],['health','System Health','⌘'],['settings','Settings','⚙']
] as const;
const pageFromPath=()=>location.pathname==='/replay'?'replay':location.pathname.split('/')[2]||'overview';
const groups=['Structure','Liquidity','FVG','Zones','Regime'] as const;
const fmt=(v:unknown)=>v==null?'—':typeof v==='number'?number(v,5):String(v);
const candleClose=(b:Candle,tf:string)=>b.close_time??b.time+duration[tf];
const utcInput=(ms:number|null)=>ms==null?'':new Date(ms).toISOString().slice(0,16);
const query=(p:Record<string,string|number|undefined>)=>new URLSearchParams(Object.entries(p).filter(([,v])=>v!==undefined).map(([k,v])=>[k,String(v)])).toString();
function ResourceState({loading,error,children}:{loading:boolean;error:string;children:React.ReactNode}){
 return loading?<Notice>Loading data…</Notice>:error?<Notice error>{error}</Notice>:<>{children}</>;
}
function Select({label,value,onChange,options}:{label:string;value:string;onChange:(s:string)=>void;options:[string,string][]}){
 return <label className="control">{label}<select value={value} onChange={e=>onChange(e.target.value)}>
 {options.map(([v,l])=><option value={v} key={v}>{l}</option>)}</select></label>;
}
function JsonBlock({value}:{value:unknown}){return <pre className="json-block">{JSON.stringify(value,null,2)}</pre>}
function ExperimentPicker({experiments,id,setId}:{experiments:Experiment[];id:string;setId:(s:string)=>void}){
 return <Select label="Research experiment" value={id} onChange={setId}
 options={[['','Select completed experiment'],...experiments.map(e=>[e.id,`${e.name||e.id.slice(0,8)} · ${e.status}`] as [string,string])]}/>;
}
function StrategyTable({rows,onInspect}:{rows:Strategy[];onInspect:(s:Strategy)=>void}){
 return <Table rows={rows} onSelect={onInspect} columns={[
  {label:'Strategy',render:r=>title(r.strategy_id)},{label:'Status',render:r=><Status value={r.status}/>},
  {label:'Direction',render:r=><Status value={r.direction}/>},{label:'Entry',render:r=>fmt(r.preferred_entry)},
  {label:'Stop',render:r=>fmt(r.stop_loss)},{label:'R:R',render:r=>fmt(r.expected_risk_reward)}
 ]}/>;
}
function SignalTable({rows,onInspect}:{rows:Signal[];onInspect:(s:Signal)=>void}){
 return <Table rows={rows} onSelect={onInspect} columns={[
  {label:'Signal',render:r=>r.signal_id.slice(0,10)},{label:'Instrument',render:r=>r.symbol},
  {label:'Direction',render:r=><Status value={r.direction}/>},{label:'State',render:r=><Status value={r.status}/>},
  {label:'Priority',render:r=>title(r.classification)},{label:'Evidence score',render:r=>number(r.quality_score,1)}
 ]}/>;
}
function Distribution({bins,label}:{bins:Json[];label:string}){
 if(!bins.length)return <div className="empty-state">No {label.toLowerCase()} observations.</div>;
 const max=Math.max(1,...bins.map(b=>b.count));
 return <><svg viewBox="0 0 600 145" role="img" aria-label={label}>
  {bins.map((b,i)=><rect key={i} x={i*600/bins.length+2} y={125-b.count/max*115}
   width={Math.max(1,600/bins.length-4)} height={b.count/max*115} fill="var(--accent)">
   <title>{`${number(b.lower,4)} to ${number(b.upper,4)} · ${b.count} trades`}</title></rect>)}
 </svg><div className="chart-caption"><span>{number(bins[0].lower,4)}</span><span>{number(bins.at(-1)?.upper,4)}</span></div></>
}

function QuantileRanges({rows}:{rows:{label:string;values:number[]}[]}){
 const valid=rows.filter(r=>r.values?.length===3&&r.values.every(Number.isFinite));
 if(!valid.length)return null;
 const lo=Math.min(0,...valid.flatMap(r=>r.values)),hi=Math.max(0,...valid.flatMap(r=>r.values));
 const x=(n:number)=>130+(n-lo)/(hi-lo||1)*380;
 return <svg viewBox="0 0 600 100" role="img" aria-label="Monte Carlo percentile ranges">
  {valid.map((r,i)=><g key={r.label}><text x="2" y={25+i*42} fill="var(--muted)" fontSize="13">{r.label}</text>
   <line x1={x(r.values[0])} x2={x(r.values[2])} y1={20+i*42} y2={20+i*42} stroke="var(--accent)" strokeWidth="4"/>
   <circle cx={x(r.values[1])} cy={20+i*42} r="5" fill="var(--accent)"/>
   <title>{r.label}: {r.values.map(v=>number(v*100,2)+'%').join(' / ')}</title></g>)}
 </svg>;
}

function ResearchDiagnostics({report,windowIndex}:{report:Json;windowIndex:number}){
 const groups=report.groups||{}, regime=Object.entries(groups.regime||{}) as [string,Json][];
 const selection=(report.selection||[]) as Json[];
 const stress=Object.entries(report.windows?.[windowIndex]?.cost_stress||{}) as [string,Json][];
 const mc=report.robustness?.monte_carlo?.[windowIndex];
 return <Panel title="Research robustness">
  <p className="muted">Stored Phase 6 results. Training and validation inform selection. Out-of-sample results are for evaluation only.</p>
  <h3>Out-of-sample regime breakdown</h3><Table rows={regime} columns={[
   {label:'Regime',render:([k])=>title(k)},{label:'Trades',render:([,v])=>fmt(v.trades)},
   {label:'Net P&L',render:([,v])=>fmt(v.net_pnl)},{label:'Expectancy',render:([,v])=>fmt(v.expectancy)}]}/>
  <h3>Candidate sensitivity · training / validation</h3>
  <Table rows={selection.flatMap(s=>(s.evaluations||[]).map((e:Json)=>({window:s.window,...e})))} columns={[
   {label:'Window',render:(r:Json)=>r.window+1},{label:'Candidate',render:(r:Json)=>r.id},
   {label:'Train P&L',render:(r:Json)=>fmt(r.train?.closed_net_pnl)},
   {label:'Validation P&L',render:(r:Json)=>fmt(r.validation?.closed_net_pnl)},
   {label:'Validation trades',render:(r:Json)=>fmt(r.validation?.trades)}]}/>
  <h3>Selected window · out-of-sample cost stress</h3><Table rows={stress} columns={[
   {label:'Cost multiplier',render:([k])=>k},{label:'Net P&L',render:([,v])=>fmt(v.closed_net_pnl)},
   {label:'Drawdown',render:([,v])=>v.max_drawdown==null?'—':number(v.max_drawdown*100)+'%'}]}/>
  <h3>Monte Carlo and uncertainty</h3>
  {!mc?.available&&<Notice>{mc?.reason||'No Monte Carlo result recorded for this window.'}</Notice>}
  {mc?.available&&<><p className="muted">2.5th, median and 97.5th percentiles · conditional resampling</p>
   <QuantileRanges rows={[{label:'Return',values:mc.return_quantiles},{label:'Drawdown',values:mc.drawdown_quantiles}]}/>
   <JsonBlock value={mc}/></>}
  <JsonBlock value={{bootstrap:report.windows?.[windowIndex]?.metrics?.bootstrap,
   multiple_testing:report.multiple_testing,statistical_tests:report.statistical_tests}}/>
  <h3>Strategy return correlation</h3>
  {report.return_correlations?.available?<Table
   rows={Object.entries(report.return_correlations.correlation||{}) as [string,Json][]}
   columns={[{label:'Candidate',render:([k])=>k},...Object.keys(report.return_correlations.correlation||{}).map(k=>({
    label:k,render:([,v]:[string,Json])=>fmt(v[k])}))]}/> :
   <Notice>{report.return_correlations?.reason||'No aligned correlation series recorded.'}</Notice>}
  <p className="muted">Small samples and dependent trades limit inference. A research label does not establish future performance.</p>
 </Panel>
}

function QualityPanel({symbol,asOf,experiments}:{symbol:string;asOf:number;experiments:Experiment[]}){
 const [experiment,setExperiment]=useState(''),[run,setRun]=useState('');
 const key=symbol&&asOf?query({symbol,start:Math.max(0,asOf-7*86400000),end:asOf,experiment:experiment||undefined}):'';
 const result=useResource<Json>(run&&run===key?'/api/terminal/quality?'+key:null);
 return <Panel title="Data quality and specifications">
  <div className="toolbar"><ExperimentPicker experiments={experiments} id={experiment} setId={v=>{setExperiment(v);setRun('')}}/>
   <button disabled={!key} onClick={()=>setRun(key)}>Audit last 7 days</button></div>
  <p className="muted">Raw replay data. An experiment supplies caller-verified specifications and calendar configuration when available.</p>
  {result.loading&&<Notice>Auditing observed minutes…</Notice>}{result.error&&<Notice error>{result.error}</Notice>}
  {result.data&&<><Metrics items={ [['Observed M1',number(result.data.rows,0)],
   ['Gap intervals',number(result.data.gap_intervals,0)],['Last observed',result.data.to_utc||'—'],
   ['Missing scheduled minutes',number(result.data.calendar?.missing_scheduled_minutes,0)]] }/>
   <JsonBlock value={result.data}/></>}
 </Panel>
}

function PortfolioRecords({experiment,windowIndex,onTrace}:{experiment:string;windowIndex:number;onTrace:(s:TraceSeed)=>void}){
 const p=useResource<Json>(experiment?'/api/terminal/experiments/'+encodeURIComponent(experiment)+'/portfolio?window='+windowIndex:null);
 return <Panel title="End-of-window positions and risk decisions">
  {p.loading&&<Notice>Loading simulation records…</Notice>}{p.error&&<Notice error>{p.error}</Notice>}
  {p.data&&<>
   <h3>Open simulated positions</h3><Table rows={p.data.open_trades||[]} onSelect={(t:Json)=>onTrace({kind:'trade',id:t.trade_id})}
    columns={[{label:'Instrument',render:(t:Json)=>t.symbol},{label:'Open volume',render:(t:Json)=>fmt(t.open_volume)},
     {label:'Initial risk',render:(t:Json)=>fmt(t.initial_risk)},{label:'Unrealized',render:(t:Json)=>fmt(t.unrealized)}]}/>
   <h3>Pending orders</h3><Table rows={p.data.pending_orders||[]} onSelect={(o:Json)=>onTrace({kind:'order',id:o.id})}
    columns={[{label:'Order',render:(o:Json)=>o.id},{label:'Symbol',render:(o:Json)=>o.proposal?.symbol},{label:'Side',render:(o:Json)=>fmt(o.proposal?.side)},{label:'Remaining lots',render:(o:Json)=>fmt(o.remaining_volume)},{label:'State',render:(o:Json)=><Status value={o.state}/>}]} />
   <h3>Risk decisions and sizing</h3><Table rows={p.data.risk_events||[]} onSelect={(e:Json)=>e.order_id?onTrace({kind:'order',id:e.order_id}):onTrace({kind:'signal',id:e.signal_id})}
    columns={[{label:'Time',render:(e:Json)=>date(e.timestamp)},{label:'Event',render:(e:Json)=>e.kind},
      {label:'Details',render:(e:Json)=>JSON.stringify(e.details)}]}/>
   <h3>Exposure by instrument · entry basis</h3>
   <p className="muted">{p.data.exposure?.basis}</p>
   <Table rows={Object.entries(p.data.exposure?.instruments||{}) as [string,Json][]} columns={[
    {label:'Instrument',render:([k])=>k},{label:'Buy lots',render:([,v])=>fmt(v.buy_lots)},
    {label:'Sell lots',render:([,v])=>fmt(v.sell_lots)},{label:'Initial risk',render:([,v])=>fmt(v.initial_risk)}]}/>
   <h3>Currency legs · native units</h3><Table rows={Object.entries(p.data.exposure?.currencies||{}) as [string,Json][]} columns={[
    {label:'Currency',render:([k])=>k},{label:'Long units',render:([,v])=>fmt(v.long_units)},
    {label:'Short units',render:([,v])=>fmt(v.short_units)}]}/>
   <h3>Configured correlation groups</h3><JsonBlock value={p.data.exposure?.correlation_groups}/>
   <h3>Available limit utilization</h3><JsonBlock value={p.data.exposure?.utilization}/>
   <h3>Instrument specifications</h3><JsonBlock value={p.data.specifications}/>
   <Notice>Unavailable in persisted reports · {(p.data.unavailable||[]).join('; ')}. No exposure values are inferred.</Notice>
  </>}
 </Panel>
}

function ExperimentEditor({draft,setDraft}:{draft:string;setDraft:(s:string)=>void}){
 const datasets=useResource<{id:string;quality:Record<string,Json>}[]>('/api/terminal/datasets');
 const strategies=useResource<{id:string;enabled:boolean}[]>('/api/terminal/strategies');
 let spec:Json|null=null;try{spec=JSON.parse(draft)}catch{/* raw editor may be incomplete */}
 const update=(fn:(s:Json)=>void)=>{if(!spec)return;const next=structuredClone(spec);fn(next);setDraft(JSON.stringify(next,null,2))};
 const dataset=datasets.data?.find(d=>d.id===spec?.dataset_id);
 const toggle=(arr:string[],v:string)=>arr.includes(v)?arr.filter(x=>x!==v):[...arr,v];
 const dt=(v:number|undefined)=>v==null?'':new Date(v).toISOString().slice(0,16);
 return <div className="editor">
  {!spec&&<Notice error>Complete the JSON below to enable form controls.</Notice>}
  {spec&&<>
   <label className="control">Experiment name<input value={spec.name||''} onChange={e=>update(s=>{s.name=e.target.value})}/></label>
   <Select label="Dataset version" value={spec.dataset_id||''} onChange={v=>update(s=>{s.dataset_id=v;s.symbols=[]})}
    options={[['','Select registered dataset'],...(datasets.data||[]).map(d=>[d.id,d.id.slice(0,16)] as [string,string])]}/>
   {datasets.error&&<Notice error>{datasets.error}</Notice>}
   <div className="toolbar">{Object.keys(dataset?.quality||{}).map(symbol=><label className="check" key={symbol}><input type="checkbox"
    checked={(spec?.symbols||[]).includes(symbol)} onChange={()=>update(s=>{s.symbols=toggle(s.symbols||[],symbol)})}/>{symbol}</label>)}</div>
   <div className="toolbar">{timeframes.map(t=><label className="check" key={t}><input type="checkbox" checked={(spec?.timeframes||[]).includes(t)}
    onChange={()=>update(s=>{s.timeframes=toggle(s.timeframes||[],t)})}/>{labels[t]}</label>)}</div>
   {(spec.windows||[]).map((w:Json,i:number)=><div className="toolbar" key={i}>
    {(['train','validation','test'] as const).flatMap(part=>[0,1].map(n=><label className="control" key={part+n}>
     Window {i+1} · {part} {n?'end':'start'} UTC<input type="datetime-local" value={dt(w[part]?.[n])} onChange={e=>update(s=>{
      s.windows[i][part][n]=Date.parse(e.target.value+'Z')||0})}/></label>))}
    <button className="subtle" onClick={()=>update(s=>{s.windows.splice(i,1)})}>Remove window</button>
   </div>)}
   <button className="subtle" onClick={()=>update(s=>{s.windows.push({train:[0,0],validation:[0,0],test:[0,0]})})}>Add split window</button>
   <h3>Candidate strategies</h3>
   {(spec.candidates||[]).map((c:Json,i:number)=><div className="confirm" key={i}>
    <label className="control">Candidate ID<input value={c.id||''} onChange={e=>update(s=>{s.candidates[i].id=e.target.value})}/></label>
    <div className="toolbar">{(strategies.data||[]).map(st=><label className="check" key={st.id}><input type="checkbox"
     checked={!!c.strategies?.[st.id]} onChange={e=>update(s=>{if(e.target.checked)s.candidates[i].strategies[st.id]={enabled:true};
      else delete s.candidates[i].strategies[st.id]})}/>{title(st.id)}</label>)}</div>
    <button className="subtle" onClick={()=>update(s=>{s.candidates.splice(i,1)})}>Remove candidate</button>
   </div>)}
   <button className="subtle" onClick={()=>update(s=>{s.candidates.push({id:'',strategies:{},risk:{},execution:{},signal:{},exits:{}})})}>Add candidate</button>
  </>}
  <label className="control">Full configuration JSON · verify instrument specifications, costs, calendars and risk limits
   <textarea rows={15} value={draft} onChange={e=>setDraft(e.target.value)}/></label>
 </div>
}

function ResearchPanel({experiments,id,setId,view,setWindow,windowIndex,onRefresh,inspect,mode}:{
 experiments:Experiment[];id:string;setId:(s:string)=>void;view:ExperimentView|null;setWindow:(n:number)=>void;windowIndex:number;
 onRefresh:()=>void;inspect:(x:Json)=>void;mode:string}){
 const [message,setMessage]=useState(''),[busy,setBusy]=useState(false),[editing,setEditing]=useState(false);
 const [draft,setDraft]=useState(''),[confirm,setConfirm]=useState(false);
 const act=async(action:string)=>{setBusy(true);setMessage('');try{
   if(action==='create'){const spec=JSON.parse(draft);const r=await post<{id:string}>('/api/research/experiments',spec);setId(r.id);setEditing(false);setConfirm(false);}
   else if(action==='annotations'){const r=await post<Json>(`/api/research/experiments/${id}/annotations`,{model:'qwen3:4b'});inspect(r);setConfirm(false);}
   else {await post(`/api/research/experiments/${id}/${action}`);setConfirm(false);}
   onRefresh();
 }catch(e){setMessage((e as Error).message)}finally{setBusy(false)}};
 const edit=()=>{const s=view?.spec?{...view.spec}:{name:'',description:'',dataset_id:'',symbols:[],timeframes:['15m'],instruments:{},calendars:{},candidates:[],windows:[]};
   delete (s as Json).software;delete (s as Json).research_history;(s as Json).name='';setDraft(JSON.stringify(s,null,2));setEditing(true)};
 const r=view?.report, w=r?.selected_window;
 return <>
 <Panel title={mode==='ai'?'AI research notes':'Experiment workspace'}>
  <div className="toolbar"><ExperimentPicker experiments={experiments} id={id} setId={n=>{setId(n);setWindow(0)}}/>
   <button className="subtle" onClick={edit}>New experiment</button></div>
  {message&&<Notice error>{message}</Notice>}
  {view&&<><div className="toolbar"><Status value={view.status}/><span className="muted">{view.id}</span>
   {view.status==='CREATED'&&<button onClick={()=>setConfirm(true)}>Start experiment</button>}
   {['CREATED','RUNNING','VALIDATING'].includes(view.status)&&<button className="subtle" onClick={()=>void act('cancel')}>Cancel job</button>}
   {mode==='ai'&&view.status==='COMPLETED'&&<button onClick={()=>setConfirm(true)}>Request AI annotation</button>}</div>
   <p className="muted">Progress {number(view.progress*100,0)}% {view.error||''}</p></>}
  {confirm&&<div className="confirm" role="alertdialog" aria-label="Confirm action">
   <p>{mode==='ai'?'Send completed result summaries to local Ollama?':'Start a simulation-only research job? This may take a long time.'}</p>
   <button disabled={busy} onClick={()=>void act(mode==='ai'?'annotations':'start')}>Confirm</button> <button className="subtle" onClick={()=>setConfirm(false)}>Cancel</button></div>}
  {editing&&<div className="editor"><ExperimentEditor draft={draft} setDraft={setDraft}/>
    <button disabled={busy} onClick={()=>void act('create')}>Create immutable experiment</button> <button className="subtle" onClick={()=>setEditing(false)}>Close</button></div>}
  {!view&&!editing&&<div className="empty-state">Select a saved experiment or create one using verified assumptions.</div>}
  {mode==='ai'&&<Notice>AI annotations reference completed results only. AI cannot change orders, risk or experiment records.</Notice>}
 </Panel>
 {r&&<>
 <Panel title="Out-of-sample summary"><Metrics items={[
  ['Net P&L',number(r.aggregate?.net_pnl),'Independent windows'],['Trades',number(r.aggregate?.trades,0)],
  ['Max drawdown',r.aggregate?.max_drawdown==null?'—':number(r.aggregate.max_drawdown*100)+'%'],
  ['Qualification',<Status value={r.qualification}/>,'Research assessment']
 ]}/></Panel>
 <Panel title="Walk-forward windows"><Select label="Evaluation window" value={String(windowIndex)} onChange={n=>setWindow(Number(n))}
 options={(r.windows||[]).map((x:Json,i:number)=>[String(i),`Window ${i+1} · ${date(x.window?.test?.[0])}`])}/>
  <Table rows={r.windows||[]} columns={[
   {label:'Train',render:(x:Json)=>date(x.window?.train?.[0])},{label:'Validation',render:(x:Json)=>date(x.window?.validation?.[0])},
   {label:'OOS start',render:(x:Json)=>date(x.window?.test?.[0])},{label:'Selected',render:(x:Json)=>x.selected||'None'},
   {label:'OOS P&L',render:(x:Json)=>fmt(x.metrics?.closed_net_pnl)}
  ]}/></Panel>
 {w&&<Panel title="Selected window · simulated equity"><LineChart label="Equity" points={w.equity||[]}/>
  <Metrics items={ [['Profit factor',fmt(w.metrics?.profit_factor)],['Expectancy',fmt(w.metrics?.expectancy)],
  ['Win rate',w.metrics?.win_rate==null?'—':number(w.metrics.win_rate*100)+'%'],['Ledger reconciled',w.reconciled?'Yes':'No']] }/>
 </Panel>}
 {w?.analytics&&<Panel title="Window analytics">
  <p className="muted">Experiment {view?.id} · window {windowIndex+1} · out-of-sample simulation</p>
  <h3>Balance</h3><LineChart label="Balance" points={w.analytics.balance||[]}/>
  <h3>Drawdown fraction</h3><LineChart label="Drawdown" points={w.analytics.drawdown||[]}/>
  <h3>Trade P&L distribution</h3><Distribution label="Trade P&L" bins={w.analytics.pnl_histogram||[]}/>
  <h3>R multiple distribution</h3><Distribution label="R multiple" bins={w.analytics.r_histogram||[]}/>
  <h3>Holding duration · milliseconds</h3><Distribution label="Holding duration" bins={w.analytics.duration_histogram||[]}/>
  <h3>Daily and monthly returns · fraction</h3><LineChart label="Daily returns" points={w.analytics.returns?.daily||[]}/>
  <LineChart label="Monthly returns" points={w.analytics.returns?.monthly||[]}/>
 </Panel>}
 {mode!=='ai'&&<ResearchDiagnostics report={r} windowIndex={windowIndex}/>}
 {mode==='research'&&<Panel title="Robustness and limitations"><JsonBlock value={{cost_stress:r.windows?.[windowIndex]?.cost_stress,
  monte_carlo:r.robustness?.monte_carlo?.[windowIndex],multiple_testing:r.multiple_testing,limitations:r.limitations}}/></Panel>}
 {mode==='compare'&&<Panel title="Candidate performance"><JsonBlock value={r.comparison_summary}/></Panel>}
 </>}
 </>;
}

function Comparison({experiments,inspect}:{experiments:Experiment[];inspect:(r:unknown)=>void}){
 const [ids,setIds]=useState<string[]>([]);
 const result=useResource<Json>(ids.length>=2?'/api/terminal/compare?ids='+encodeURIComponent(ids.join(',')):null);
 const done=experiments.filter(e=>e.status==='COMPLETED');
 return <Panel title="Compare completed experiments">
  <p className="muted">Select two to five reports. Differences in assumptions affect comparability.</p>
  <div className="toolbar">{done.map(e=><label className="check" key={e.id}><input type="checkbox" checked={ids.includes(e.id)}
   disabled={!ids.includes(e.id)&&ids.length>=5} onChange={()=>setIds(x=>x.includes(e.id)?x.filter(y=>y!==e.id):[...x,e.id])}/>{e.name||e.id.slice(0,8)}</label>)}</div>
  <ResourceState loading={result.loading} error={result.error}>
   {result.data&&<>{result.data.differences.length>0&&<Notice error>Different assumptions: {result.data.differences.join(', ')}. Interpret comparisons with care.</Notice>}
    <Table rows={result.data.reports||[]} onSelect={inspect} columns={[
     {label:'Experiment',render:(r:Json)=>r.name},{label:'Dataset',render:(r:Json)=>r.dataset_id?.slice(0,10)},
     {label:'OOS net P&L',render:(r:Json)=>fmt(r.aggregate?.net_pnl)},{label:'Trades',render:(r:Json)=>fmt(r.aggregate?.trades)},
     {label:'Qualification',render:(r:Json)=><Status value={r.qualification}/>}
    ]}/></>}
  </ResourceState>
 </Panel>;
}

class Boundary extends React.Component<{children:React.ReactNode},{error:string}> {
 state={error:''};
 static getDerivedStateFromError(e:Error){return {error:e.message}}
 render(){return this.state.error?<Notice error>Unable to render this view. <button onClick={()=>this.setState({error:''})}>Retry</button></Notice>:this.props.children}
}

function Terminal(){
 const [page,setPage]=useState(pageFromPath);
 const [menu,setMenu]=useState(false);
 const [theme,setTheme]=useState(()=>localStorage.getItem('terminal-theme')||'dark');
 const [symbol,setSymbol]=useState(''),[tf,setTf]=useState('15m');
 const [cursor,setCursor]=useState<number|null>(null),[before,setBefore]=useState<number|undefined>();
 const [tick,setTick]=useState(()=>localStorage.getItem('terminal-tick')||'');
 const [calendarExp,setCalendarExp]=useState(''),[strategyState,setStrategyState]=useState('all'),[from,setFrom]=useState(''),[through,setThrough]=useState('');
 const [lookback,setLookback]=useState(10080),[evaluate,setEvaluate]=useState('');
 const [layers,setLayers]=useState<string[]>([...groups]),[ema,setEma]=useState(true);
 const [playing,setPlaying]=useState(false),[speed,setSpeed]=useState('1000');
 const [playEnd,setPlayEnd]=useState<number|undefined>(),[zoom,setZoom]=useState('150'),[layerType,setLayerType]=useState('all');
 const [item,setItem]=useState<unknown>(null),[filter,setFilter]=useState('all');
 const [exp,setExpRaw]=useState(''),[windowIndex,setWindow]=useState(0),[offset,setOffset]=useState(0),[refresh,setRefresh]=useState(0);
 const setExp=(id:string)=>{setExpRaw(id);setTraceSeed(null)};
 const [checkAI,setCheckAI]=useState(false);
 const [traceSeed,setTraceSeed]=useState<TraceSeed|null>(null);
 const openTrace=(seed:TraceSeed)=>{setTraceSeed(seed);window.setTimeout(()=>document.getElementById('record-trace')?.scrollIntoView({behavior:'smooth'}),50)};
 const catalog=useResource<Dataset[]>('/api/terminal/catalog');
 const experiments=useResource<Experiment[]>('/api/terminal/experiments',refresh);
 const selected=catalog.data?.find(x=>x.symbol===symbol);
 const asOf=cursor??selected?.end??0;
 const candleUrl=symbol&&asOf?'/api/terminal/candles?'+query({symbol,timeframe:tf,as_of:playing&&playEnd?playEnd:asOf,limit:Number(zoom),before,experiment:calendarExp||undefined}):null;
 const chart=useResource<{candles:Candle[];next_before:number|null}>(candleUrl);
 const markerUrl=exp&&experiments.data?.some(e=>e.id===exp&&e.status==='COMPLETED')&&chart.data?.candles.length?'/api/terminal/experiments/'+encodeURIComponent(exp)+'/markers?'+query({
  symbol,start:chart.data.candles[0].time,end:Math.min(asOf,candleClose(chart.data.candles.at(-1)!,tf)),window:windowIndex}):null;
 const markers=useResource<{markers:Json[];total:number}>(markerUrl);
 const analysisKey=symbol&&asOf?query({symbol,timeframe:tf,as_of:asOf,lookback,tick_size:tick&&Number(tick)>0?Number(tick):undefined,experiment:calendarExp||undefined}):'';
 const analysis=useResource<Analysis>(evaluate&&evaluate===analysisKey?'/api/terminal/analysis?'+analysisKey:null);
 const view=useResource<ExperimentView>(exp?'/api/terminal/experiments/'+encodeURIComponent(exp)+'?'+query({window:windowIndex,offset}):null,refresh);
 const jobActive=!!exp&&['CREATED','VALIDATING','RUNNING'].includes(view.data?.status||'');
 const jobConnection=useJobUpdates(exp,jobActive,()=>setRefresh(n=>n+1));
 const health=useResource<Record<string,Json>>(page==='health'?'/api/terminal/health?check_ai='+checkAI:null,refresh);
 const changePage=(p:string)=>{history.pushState({},'',p==='replay'?'/replay':'/terminal/'+p);setPage(p);setMenu(false);setItem(null);setTraceSeed(null);setFilter('all');setPlaying(false)};
 useEffect(()=>{const pop=()=>{setPage(pageFromPath());setItem(null);setPlaying(false)};window.addEventListener('popstate',pop);return()=>window.removeEventListener('popstate',pop)},[]);
 useEffect(()=>{if(!symbol&&catalog.data?.length)setSymbol(catalog.data[0].symbol)},[catalog.data,symbol]);
 useEffect(()=>{localStorage.setItem('terminal-theme',theme)},[theme]);
 useEffect(()=>{localStorage.setItem('terminal-tick',tick)},[tick]);
 useEffect(()=>{
  if(!playing||!chart.data?.candles.length)return;
  const bars=chart.data.candles;
  const timer=window.setTimeout(()=>{
   const i=cursor==null?-1:bars.findIndex(b=>candleClose(b,tf)===cursor);
   const next=bars[i+1];
   if(!next){setPlaying(false);return}
   setCursor(candleClose(next,tf));
  },Number(speed));
  return()=>clearTimeout(timer);
 },[playing,chart.data,cursor,tf,speed]);
 const resetMarket=()=>{setPlayEnd(undefined);setCursor(null);setBefore(undefined);setEvaluate('');setPlaying(false);setItem(null)};
 const chooseSymbol=(s:string)=>{setSymbol(s);resetMarket()};
 const chooseTf=(s:string)=>{setTf(s);resetMarket()};
 const inspect=(r:unknown)=>setItem(r);
 const inspectEvidence=(r:Strategy|Signal)=>{
  const ids='evidence_ids' in r?r.evidence_ids:[...r.supporting_evidence_ids,...r.conflicting_evidence_ids];
  const all=Object.values(a?.timeframes||{}).flatMap(t=>t.features);
  setItem({record:r,evidence:ids.map(id=>all.find(f=>f.id===id)||{id,state:'Not in returned snapshot'})});
 };
 const inspectTrade=async(r:Json)=>{try{
  const detail=await request<Json>('/api/terminal/experiments/'+encodeURIComponent(exp)+'/trades/'+encodeURIComponent(r.trade_id)+'?window='+windowIndex);
  inspect(detail);
 }catch(e){inspect({error:(e as Error).message})}};
 const a=analysis.data, w=view.data?.report?.selected_window;
 const features=a?.timeframes[tf]?.features||[];
 const toggle=(g:string)=>setLayers(x=>x.includes(g)?x.filter(v=>v!==g):[...x,g]);
 const controls=<div className="toolbar">
  <Select label="Instrument" value={symbol} onChange={chooseSymbol} options={[[ '', 'Select instrument'],...(catalog.data||[]).map(x=>[x.symbol,x.symbol] as [string,string])]}/>
  <Select label="Timeframe" value={tf} onChange={chooseTf} options={timeframes.map(t=>[t,labels[t]])}/>
  <label className="control">Observation time · UTC<input type="datetime-local" value={utcInput(cursor??null)}
   onChange={e=>{const n=Date.parse(e.target.value+'Z');setCursor(Number.isFinite(n)?n:null);setBefore(undefined);setEvaluate('');setPlaying(false)}}/></label>
  <Select label="Calendar source" value={calendarExp} onChange={v=>{setCalendarExp(v);resetMarket()}}
   options={[['','Strict UTC'],...(experiments.data||[]).map(e=>[e.id,e.name||e.id] as [string,string])]}/>
  <button className="subtle" onClick={resetMarket}>Latest</button>
 </div>;
 const runAnalysis=<div className="toolbar">
  <label className="control">Tick size · verified instrument<input type="number" min="0" step="any" placeholder="Optional for signals" value={tick} onChange={e=>setTick(e.target.value)}/></label>
  <Select label="Lookback" value={String(lookback)} onChange={s=>{setLookback(Number(s));setEvaluate('')}}
   options={[['10080','7 days'],['43200','30 days'],['129600','90 days']]}/>
  <button disabled={!analysisKey||(!!tick&&!(Number(tick)>0))} onClick={()=>setEvaluate(analysisKey)}>Evaluate closed candles</button>
 </div>;
 const analysisState=<>{runAnalysis}<ResourceState loading={analysis.loading} error={analysis.error}>
  {!a&&<Notice>Evaluate a historical cutoff to load authoritative engine outputs. Long lookbacks can take minutes.</Notice>}
  {a&&<p className="muted">Historical evaluation · {date(a.as_of)} · {a.lookback_minutes.toLocaleString()} M1 minutes requested</p>}
 </ResourceState></>;
 const chartPanel=<Panel title="Historical price chart" action={<Status value="historical"/>}>
  <div className="toolbar chart-tools">
   {groups.map(g=><label className="check" key={g}><input type="checkbox" checked={layers.includes(g)} onChange={()=>toggle(g)}/>{g}</label>)}
   <label className="check"><input type="checkbox" checked={ema} onChange={e=>setEma(e.target.checked)}/>EMA 20 / 50</label>
   <Select label="Zoom" value={zoom} onChange={v=>{setZoom(v);setBefore(undefined);setPlaying(false)}} options={[['50','50 candles'],['150','150 candles'],['300','300 candles']]}/>
   <Select label="Evidence type" value={layerType} onChange={setLayerType} options={[['all','All types'],...Array.from(new Set(features.map(f=>f.type))).map(t=>[t,title(t)] as [string,string])]}/>
  </div>
  <ExperimentPicker experiments={(experiments.data||[]).filter(e=>e.status==='COMPLETED')} id={exp} setId={v=>{setExp(v);setWindow(0)}}/>
  {exp&&<Select label="Marker window" value={String(windowIndex)} onChange={v=>setWindow(Number(v))}
   options={((view.data?.report?.windows||[]) as Json[]).map((_,i)=>[String(i),'Window '+(i+1)])}/>}
  {markers.error&&<Notice error>{markers.error}</Notice>}
  <ResourceState loading={chart.loading} error={chart.error}>
   <CandleChart bars={(chart.data?.candles||[]).filter(b=>!playing||cursor==null||candleClose(b,tf)<=cursor)}
    features={features.filter(f=>layers.includes(featureGroup(f))&&(layerType==='all'||f.type===layerType))}
    markers={markers.data?.markers||[]} onMarker={m=>openTrace({kind:m.kind==='Signal observation'?'signal':'trade',id:m.id})} stepMs={duration[tf]} indicators={ema} onFeature={inspect} onCandle={b=>{setCursor(candleClose(b,tf));setBefore(undefined);setEvaluate('');setPlaying(false);inspect(b)}}/>
  </ResourceState>
  <div className="toolbar"><button className="subtle" disabled={!chart.data?.next_before} onClick={()=>{setCursor(chart.data?.next_before??null);setBefore(undefined);setEvaluate('');setPlaying(false)}}>Earlier candles</button>
   <button className="subtle" onClick={()=>{
    if(playing){setPlaying(false);return}
    const bars=chart.data?.candles||[];if(!bars.length)return;
    setPlayEnd(asOf);setCursor(candleClose(bars[0],tf));setEvaluate('');setPlaying(true);
   }}>{playing?'Pause':'Play loaded candles'}</button>
   <Select label="Playback interval" value={speed} onChange={setSpeed} options={[['1000','1 second'],['250','0.25 seconds']]}/>
   <button className="subtle" onClick={resetMarket}>Reset</button></div>
  <p className="muted">Overlays appear after evaluation. Changing the cutoff clears the evaluation. Playback only navigates loaded candles.</p>
 </Panel>;
 const historicalRecords=<HistoricalRecords experiments={experiments.data||[]} experiment={exp}
   setExperiment={v=>{setExp(v);setWindow(0)}} windowIndex={windowIndex}
   setWindow={n=>{setWindow(n);setTraceSeed(null)}} onTrace={openTrace}/>;
 const titleText=page==='replay'?'Legacy Replay':pages.find(p=>p[0]===page)?.[1]||'Overview';
 let body:React.ReactNode;
 switch(page){
 case 'market': body=<>{controls}{chartPanel}<Panel title="Evidence evaluation">{analysisState}</Panel></>;break;
 case 'intelligence': body=<>{controls}<Panel title="Multi-timeframe intelligence">{analysisState}
  {a&&<><p>Alignment <Status value={a.alignment}/></p>
   <Table rows={Object.entries(a.timeframes)} columns={[
    {label:'Timeframe',render:([k])=>labels[k]||k},{label:'Direction',render:([k])=><Status value={a.directions[k]}/>},
    {label:'Regime',render:([,v])=>title(String(v.features.find(f=>f.type==='market_regime'&&f.lifecycle==='active')?.metadata.regime||'unknown'))},
    {label:'Latest structure',render:([,v])=>title(v.features.find(f=>['bos','choch','mss'].includes(f.type))?.type||'unknown')},
    {label:'Last close',render:([,v])=>date(v.last_close)},{label:'Evidence',render:([,v])=>number(v.total_features,0)}
   ]} onSelect={([k,v])=>inspect({timeframe:k,...v})}/>
  </>}</Panel>
  {a&&<Panel title="Confirmed evidence"><Select label="Evidence type" value={filter} onChange={setFilter} options={['all',...new Set(features.map(f=>f.type))].map(t=>[t,t==='all'?'All types':title(t)])}/>
   <Table rows={features.filter(f=>filter==='all'||f.type===filter)} onSelect={inspect} columns={[
    {label:'Type',render:f=>title(f.type)},{label:'Direction',render:f=><Status value={f.direction}/>},
    {label:'Confirmed',render:f=>date(f.timestamp)},{label:'State',render:f=><Status value={f.lifecycle}/>}
   ]}/><p className="muted">Showing up to 500 latest features from {a.timeframes[tf]?.total_features}.</p></Panel>}</>;break;
 case 'strategies': body=<>{controls}<Panel title="Strategy evaluation">{analysisState}
  {a&&<><Select label="Strategy" value={filter} onChange={setFilter} options={[['all','All strategies'],...a.strategy_catalog.map(s=>[s.id,title(s.id)+(s.enabled?'':' · disabled')] as [string,string])]}/>
   <div className="toolbar"><Select label="Setup status" value={strategyState} onChange={setStrategyState}
    options={['all','NO_SETUP','WATCH','INCOMPLETE','COMPLETE','INVALIDATED','EXPIRED'].map(s=>[s,s])}/>
    <label className="control">From UTC<input type="datetime-local" value={from} onChange={e=>setFrom(e.target.value)}/></label>
    <label className="control">Through UTC<input type="datetime-local" value={through} onChange={e=>setThrough(e.target.value)}/></label></div>
   <StrategyTable rows={a.strategies.filter(s=>(filter==='all'||s.strategy_id===filter)&&(strategyState==='all'||s.status===strategyState)
    &&(!from||s.evaluation_timestamp>=Date.parse(from+'Z'))&&(!through||s.evaluation_timestamp<=Date.parse(through+'Z')))} onInspect={inspectEvidence}/>
   {!!a.strategy_errors.length&&<Notice error><JsonBlock value={a.strategy_errors}/></Notice>}</>}</Panel>{historicalRecords}</>;break;
 case 'signals': body=<>{controls}<Panel title="Point-in-time signals">{analysisState}
  {!tick&&<Notice>Enter the verified instrument tick size to evaluate signals.</Notice>}
  {a?.signals&&<><Select label="Signal state" value={filter} onChange={setFilter}
   options={['all',...new Set(a.signals.signals.map(s=>s.status))].map(v=>[v,v==='all'?'All states':title(v)])}/><SignalTable rows={a.signals.signals.filter(s=>filter==='all'||s.status===filter)} onInspect={inspectEvidence}/>
  <h3>Eligibility decisions and transitions</h3><JsonBlock value={{decisions:a.signals.decisions,transitions:a.signals.transitions,overlaps:a.signals.overlaps}}/></>}
  <p className="muted">Evidence score is not a probability of winning. Point-in-time results do not represent persisted signal history.</p>
  </Panel>{historicalRecords}</>;break;
 case 'execution': case 'portfolio': case 'timeline':
  body=<><Panel title="Simulation report source"><ExperimentPicker experiments={experiments.data||[]} id={exp} setId={v=>{setExp(v);setWindow(0);setOffset(0)}}/>
   <ResourceState loading={view.loading} error={view.error}><Notice>Completed research simulations only. No broker orders or live positions are shown.</Notice></ResourceState>
   {view.data?.report&&<Select label="Evaluation window" value={String(windowIndex)} onChange={v=>{setWindow(Number(v));setOffset(0)}}
    options={(view.data.report.windows||[]).map((_:Json,i:number)=>[String(i),'Window '+(i+1)])}/>}
  </Panel>
  {w&&page==='execution'&&<><Panel title="Simulated trades"><Table rows={w.trades||[]} onSelect={r=>openTrace({kind:'trade',id:r.trade_id})} columns={[
   {label:'Trade',render:(x:Json)=>fmt(x.trade_id)},{label:'Symbol',render:(x:Json)=>fmt(x.symbol)},{label:'Direction',render:(x:Json)=>fmt(x.side)},
   {label:'Net P&L',render:(x:Json)=>fmt(x.net)}]}/><p className="muted">Showing up to 200 of {w.trade_count} trades.</p></Panel>
   <Panel title="Order records"><JsonBlock value={w.orders}/></Panel></>}
  {w&&page==='portfolio'&&<Panel title="Simulated account and risk records">
   <Metrics items={ [['Balance',fmt(w.account?.balance)],['Equity',fmt(w.account?.equity)],
    ['Realized P&L',fmt(w.account?.realized)],['Unrealized P&L',fmt(w.account?.unrealized)],
    ['Used margin',fmt(w.account?.used_margin)],['Free margin',fmt(w.account?.free_margin)],
    ['Max drawdown',w.account?.max_drawdown==null?'—':number(w.account.max_drawdown*100)+'%'],
    ['Kill switch',w.risk?.kill_switch==null?'Unknown':w.risk.kill_switch?'Enabled':'Disabled']] }/>
   <h3>Configured risk controls</h3><JsonBlock value={w.risk}/>
   <h3>Execution assumptions</h3><JsonBlock value={w.execution}/>
   <p className="muted">End-of-window simulation accounting. Exposure history is not a live portfolio.</p>
  </Panel>}
  {w&&page==='portfolio'&&<PortfolioRecords experiment={exp} windowIndex={windowIndex} onTrace={openTrace}/>}
  {w&&page==='timeline'&&<Panel title="Simulation event timeline"><Table rows={w.timeline||[]} onSelect={(r:Json)=>r.signal_id?openTrace({kind:'signal',id:r.signal_id}):r.order_id?openTrace({kind:'order',id:r.order_id}):inspect(r)} columns={[
    {label:'Time',render:(x:Json)=>date(x.time)},{label:'Event',render:(x:Json)=>fmt(x.kind)},{label:'Symbol',render:(x:Json)=>fmt(x.symbol)}]}/>
   <div className="toolbar"><button className="subtle" disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-100))}>Previous</button>
    <span>{offset} / {w.timeline_count}</span><button className="subtle" disabled={offset+100>=w.timeline_count} onClick={()=>setOffset(offset+100)}>Next</button></div></Panel>}
  {!w&&<Notice>Select an experiment with a completed report to inspect records.</Notice>}</>;break;
 case 'research': body=<SimpleResearch/>;break;
 case 'advanced': case 'compare': case 'ai':
  body=<><ResourceState loading={experiments.loading} error={experiments.error}>
   {jobActive&&<Notice>Job updates · {jobConnection}</Notice>}
   <ResearchPanel mode={page as 'research'|'compare'|'ai'} experiments={experiments.data||[]} id={exp} setId={v=>{setExp(v);setOffset(0)}}
    view={view.data} setWindow={n=>{setWindow(n);setOffset(0)}} windowIndex={windowIndex} onRefresh={()=>setRefresh(n=>n+1)} inspect={inspect}/>
  </ResourceState>
  {view.error&&<Notice error>{view.error}</Notice>}
  {page==='compare'&&<Comparison experiments={experiments.data||[]} inspect={inspect}/>}</>;break;
 case 'health': body=<Panel title="Subsystem checks" action={<button className="subtle" onClick={()=>{setCheckAI(true);setRefresh(n=>n+1)}}>Check services</button>}>
  <ResourceState loading={health.loading} error={health.error}>
   <Table rows={Object.entries(health.data||{})} columns={[{label:'Subsystem',render:([k])=>k},{label:'Status',render:([,v])=><Status value={v.state}/>},
    {label:'Detail',render:([,v])=>v.detail}]} onSelect={inspect}/>
  </ResourceState><p className="muted">On-demand checks report unknown for engines without a continuous probe.</p></Panel>;
  break;
 case 'settings': body=<Panel title="Terminal preferences"><Select label="Theme" value={theme} onChange={setTheme} options={[['dark','Dark'],['light','Light']]}/>
  <label className="control">Verified tick size<input type="number" min="0" step="any" value={tick} onChange={e=>{setTick(e.target.value);setEvaluate('')}}/></label>
  <p className="muted">Preferences are stored in this browser. Verify tick size against your instrument specifications.</p></Panel>;break;
 case 'replay': body=<LegacyReplay/>;break;
 default: body=<>{controls}<Panel title="Historical market overview">
  <ResourceState loading={catalog.loading} error={catalog.error}>
   <Metrics items={[[ 'Instruments',number(catalog.data?.length,0),'Historical database'],['Latest candle',date(selected?.end?selected.end-60000:null),'M1 open · UTC'],
    ['Stored candles',number(selected?.candles,0),symbol||'No instrument'],['Market context',a?title(a.alignment):'Not evaluated',labels[tf]]]}/>
   {!catalog.data?.length&&<Notice>No historical instruments found. Import candles into the replay database first.</Notice>}
  </ResourceState></Panel>
  <Panel title="Market context">{analysisState}</Panel>
  <QualityPanel symbol={symbol} asOf={asOf} experiments={experiments.data||[]}/>
  <Panel title="Research workspace"><ResourceState loading={experiments.loading} error={experiments.error}>
   <Table rows={experiments.data||[]} columns={[{label:'Experiment',render:e=>e.name},{label:'Status',render:e=><Status value={e.status}/>},
    {label:'Progress',render:e=>number(e.progress*100,0)+'%'}]} onSelect={e=>{setExp(e.id);changePage('research')}}/>
  </ResourceState></Panel></>;
 }
 return <div className={'terminal-shell '+(theme==='light'?'light':'dark')}>
  <aside className={'terminal-sidebar '+(menu?'open':'')}>
   <div className="brand"><span className="brand-icon">⌁</span><div><strong>Trading Terminal</strong><small>TRADING INTELLIGENCE</small></div></div>
   <nav aria-label="Terminal navigation">{pages.map(([p,l,icon],i)=><a key={p} href={'/terminal/'+p} className={(page===p?'selected ':'')+([7,11].includes(i)?'nav-group':'')} onClick={e=>{if(!e.ctrlKey&&!e.metaKey&&!e.shiftKey&&e.button===0){e.preventDefault();changePage(p)}}} aria-current={page===p?'page':undefined}>
    <span aria-hidden="true">{icon}</span>{l}</a>)}
    <a href="/replay" className={page==='replay'?'selected':''} onClick={e=>{if(!e.ctrlKey&&!e.metaKey&&!e.shiftKey&&e.button===0){e.preventDefault();changePage('replay')}}}><span aria-hidden="true">▷</span>Legacy Replay</a>
   </nav>
   <div className="side-foot">Research environment<br/><span>Historical & simulation only</span></div>
  </aside>
  <div className="terminal-content">
   <header className="terminal-header"><button className="menu-button subtle" onClick={()=>setMenu(!menu)} aria-label="Toggle navigation">☰</button>
    <div><div className="kicker">INTELLIGENCE WORKSPACE</div><h1>{titleText}</h1></div>
    <div className="header-label"><span className="status info"><i/>Historical mode</span></div>
   </header>
   <main className="terminal-main"><Boundary key={page}>{body}
    {traceSeed&&exp&&<TracePanel experiment={exp} windowIndex={windowIndex} seed={traceSeed} onTrace={openTrace} onClose={()=>setTraceSeed(null)}/>}
   </Boundary></main>
  </div>
  {item!=null&&<Inspector item={item as Json} onClose={()=>setItem(null)}/>}
 </div>;
}
export default Terminal;
