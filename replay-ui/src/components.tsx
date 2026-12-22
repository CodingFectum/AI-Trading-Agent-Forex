import React from 'react';
import {date,number,title,type Candle,type Feature,type Signal,type Json} from './types';

export function Status({value}:{value?:string|null}) {
  const v=(value||'unknown').toLowerCase();
  const tone=['bullish','healthy','completed','qualified','active','pass','strong_bullish_trend'].includes(v)?'good':
    ['bearish','failed','rejected','invalidated','unavailable','strong_bearish_trend'].includes(v)?'bad':
    ['watch','stale','partial','degraded','insufficient_data','running','validating'].includes(v)?'warn':
    ['triggered','created','pending','informational'].includes(v)?'info':'neutral';
  return <span className={'status '+tone}><i/>{title(v)}</span>;
}
export function Panel({title:heading,action,children}:{title:string;action?:React.ReactNode;children:React.ReactNode}) {
  return <section className="terminal-panel"><div className="panel-head"><h2>{heading}</h2>{action}</div>{children}</section>;
}
export function Notice({children,error=false}:{children:React.ReactNode;error?:boolean}) {
  return <div role={error?'alert':'status'} className={'notice '+(error?'notice-error':'')}>{children}</div>;
}
export function Metrics({items}:{items:[string,React.ReactNode,string?][]}) {
  return <div className="metric-grid">{items.map(([label,value,context])=><div className="metric" key={label}>
    <small>{label}</small><strong>{value}</strong>{context&&<span>{context}</span>}</div>)}</div>;
}
export function Table<T>({rows,columns,onSelect,empty='No records available.'}:{rows:T[];columns:{label:string;render:(r:T)=>React.ReactNode}[];
  onSelect?:(r:T)=>void;empty?:string}) {
  return <div className="table-scroll"><table><thead><tr>{columns.map(c=><th key={c.label}>{c.label}</th>)}{onSelect&&<th>Details</th>}</tr></thead>
    <tbody>{rows.map((r,i)=><tr key={i}>{columns.map(c=><td key={c.label}>{c.render(r)}</td>)}
      {onSelect&&<td><button className="subtle" onClick={()=>onSelect(r)}>Inspect</button></td>}</tr>)}</tbody></table>
    {!rows.length&&<div className="empty-state">{empty}</div>}</div>;
}
export function Inspector({item,onClose}:{item:Json|Feature|Signal;onClose:()=>void}) {
  return <aside className="inspector" aria-label="Record details"><div className="panel-head"><h2>Evidence inspector</h2>
    <button className="subtle" onClick={onClose}>Close</button></div><pre>{JSON.stringify(item,null,2)}</pre></aside>;
}
export function LineChart({points,label}:{points:[number,number][];label:string}) {
  if(points.length<2)return <div className="empty-state">No {label.toLowerCase()} series available.</div>;
  const vals=points.map(p=>p[1]),lo=Math.min(...vals),hi=Math.max(...vals),span=hi-lo||1;
  const path=points.map((p,i)=>`${i/(points.length-1)*760+12},${155-(p[1]-lo)/span*135}`).join(' ');
  return <div><svg viewBox="0 0 800 180" role="img" aria-label={label}><polyline points={path} fill="none" stroke="var(--accent)" strokeWidth="2"/></svg>
    <div className="chart-caption"><span>{date(points[0][0])}</span><span>{number(lo)} – {number(hi)}</span><span>{date(points.at(-1)?.[0])}</span></div></div>;
}
export const featureGroup=(f:Feature) => {
  if(['market_regime','volatility_regime'].includes(f.type))return 'Regime';
  if(f.type.includes('fvg'))return 'FVG';
  if(['order_block','breaker_block','mitigation_block','supply','demand','premium_discount'].includes(f.type))return 'Zones';
  if(/liquidity|equal|session|previous/.test(f.type))return 'Liquidity';
  if(/swing|^(hh|hl|lh|ll|bos|choch|mss)$/.test(f.type))return 'Structure';
  return 'Other';
};
export function CandleChart({bars,features,onFeature,onCandle,indicators,markers=[],stepMs=60000,onMarker}:{bars:Candle[];features:Feature[];markers?:Json[];stepMs?:number;
  onMarker?:(m:Json)=>void;onFeature:(f:Feature)=>void;onCandle:(c:Candle)=>void;indicators:boolean}) {
  if(!bars.length)return <div className="empty-state">No complete candles at this cutoff.</div>;
  const lastClose=bars.at(-1)!.close_time??bars.at(-1)!.time+stepMs;
  const W=980,H=390,right=94,top=18,bottom=55,plot=W-right;
  const lo=Math.min(...bars.map(b=>b.low)),hi=Math.max(...bars.map(b=>b.high)),span=hi-lo||1;
  const y=(v:number)=>top+(hi-v)/span*(H-top-bottom),step=plot/bars.length;
  const maxVolume=Math.max(1,...bars.map(b=>b.volume));
  const index=(ts:number)=>{let l=0,r=bars.length;while(l<r){const m=(l+r)>>1;if(bars[m].time<ts)l=m+1;else r=m;}return l};
  return <><svg className="candle-chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Historical candlestick chart with confirmed evidence">
    <defs><clipPath id="plot"><rect x="0" y={top} width={plot} height={H-top-bottom}/></clipPath></defs>
    {Array.from({length:6},(_,i)=>{const v=lo+span*i/5;return <g key={i}><line x1="0" x2={plot} y1={y(v)} y2={y(v)} stroke="var(--line)"/>
      <text x={plot+8} y={y(v)+4} fill="var(--muted)" fontSize="12">{number(v,5)}</text></g>})}
    {features.filter(f=>['market_regime','volatility_regime'].includes(f.type)&&f.timestamp<=lastClose
      &&f.updated_at<=lastClose).map(f=>{
      const x=f.timestamp<bars[0].time?0:index(f.timestamp)*step;
      const end=['superseded','invalidated','expired'].includes(f.lifecycle)?Math.min(plot,index(f.updated_at)*step):plot;
      return <g key={f.id} className="chart-feature" onClick={()=>onFeature(f)}>
       <rect x={x} y={f.type==='market_regime'?2:9} width={Math.max(1,end-x)} height="5"
         fill={f.direction==='bullish'?'#32b99a':f.direction==='bearish'?'#e27780':'#8290aa'}/>
       <title>{String(f.metadata?.regime||f.type)}</title></g>
    })}
    <g clipPath="url(#plot)">{features.filter(f=>!['market_regime','volatility_regime'].includes(f.type)
      &&f.timestamp<=lastClose&&f.updated_at<=lastClose
      &&f.upper>=lo&&f.lower<=hi).map(f=>{
      const x=f.timestamp<bars[0].time?0:index(f.timestamp)*step;
      const color=f.lifecycle==='invalidated'?'#e66d79':f.direction==='bullish'?'#32b99a':f.direction==='bearish'?'#e27780':'#8290aa';
      const ended=['invalidated','expired','superseded','broken','rejected'].includes(f.lifecycle)?f.updated_at:undefined;
      const end=ended?Math.min(plot,index(ended)*step):plot;
      const premium=f.type==='premium_discount'&&typeof f.metadata?.midpoint==='number'?f.metadata.midpoint:null;
      return <g key={f.id} onClick={()=>onFeature(f)} className="chart-feature">
        <title>{`${f.type} · ${f.metadata?.level||''} · ${f.lifecycle} · ${date(f.timestamp)}`}</title>
        {premium!==null&&<><rect x={x} y={y(f.upper)} width={Math.max(2,end-x)} height={Math.max(1,y(premium)-y(f.upper))} fill="#e27780" opacity=".10"/>
         <rect x={x} y={y(premium)} width={Math.max(2,end-x)} height={Math.max(1,y(f.lower)-y(premium))} fill="#32b99a" opacity=".10"/>
         <line x1={x} x2={end} y1={y(premium)} y2={y(premium)} stroke="#8290aa" strokeDasharray="3 3"/></>}
        {f.upper===f.lower?<line x1={x} x2={Math.max(x+2,end)} y1={y(f.lower)} y2={y(f.lower)} stroke={color} strokeDasharray="5 4"/>:
          <rect x={x} y={y(f.upper)} width={Math.max(2,end-x)} height={Math.max(2,y(f.lower)-y(f.upper))}
            fill={color} fillOpacity={f.lifecycle==='fresh'?.16:.07} stroke={color} strokeDasharray={f.lifecycle==='invalidated'?'3 4':undefined}/>}
      </g>})}
      {indicators&&(['ema20','ema50'] as const).map((k,j)=><polyline key={k} fill="none"
        stroke={j?'#d6a764':'#74a8ff'} strokeWidth="1.5" points={bars.flatMap((b,i)=>b[k]==null?[]:[`${(i+.5)*step},${y(b[k] as number)}`]).join(' ')}/>)}
      {markers.filter(m=>m.time>=bars[0].time&&m.time<=lastClose).map((m,i)=>{
        const x=(Math.min(bars.length-1,index(m.time))+.5)*step;
        const py=typeof m.price==='number'?Math.max(top+7,Math.min(H-bottom-7,y(m.price))):top+10;
        return <g key={i} className="chart-feature" onClick={()=>onMarker?onMarker(m):onFeature({id:m.id,type:m.kind,metadata:m} as Feature)}>
          <title>{`${m.kind} · ${date(m.time)}`}</title><path d={`M ${x} ${py-6} l 6 6 l -6 6 l -6 -6 Z`}
           fill={m.kind==='Signal observation'?'#d6a764':'#8d9dff'} stroke="var(--bg)"/>
        </g>
      })}
      {bars.map((b,i)=>{const x=(i+.5)*step,c=b.close>=b.open?'#36c6a3':'#ec7582';return <g key={b.time} onClick={()=>onCandle(b)} className="chart-candle">
        <line x1={x} x2={x} y1={y(b.high)} y2={y(b.low)} stroke={c}/>
        <rect x={x-Math.max(.6,step*.31)} y={Math.min(y(b.open),y(b.close))} width={Math.max(1.2,step*.62)}
          height={Math.max(1,Math.abs(y(b.open)-y(b.close)))} fill={c}/></g>})}</g>
    {bars.map((b,i)=><rect key={b.time} x={i*step} y={H-22-b.volume/maxVolume*25} width={Math.max(1,step*.8)} height={b.volume/maxVolume*25} fill="#42658c" opacity=".65"/>)}
    {[0,Math.floor(bars.length/2),bars.length-1].map(i=><text key={i} x={Math.min(plot-110,i*step)} y={H-4} fill="var(--muted)" fontSize="11">{date(bars[i].time).slice(5,16)}</text>)}
  </svg><div className="chart-caption"><span>Click a candle to inspect its close</span><span>Volume below · UTC</span></div></>;
}
