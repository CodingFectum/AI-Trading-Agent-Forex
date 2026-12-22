import test from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';

const server = await createServer({server:{middlewareMode:true},optimizeDeps:{noDiscovery:true,include:[]},appType:'custom'});
const {CandleChart,Status,Table,Notice,featureGroup} = await server.ssrLoadModule('/src/components.tsx');
test.after(async()=>{await server.close()});

test('empty chart and accessible chart with backend candles',()=>{
  const empty=renderToStaticMarkup(React.createElement(CandleChart,{bars:[],features:[],onFeature:()=>{},onCandle:()=>{}}));
  assert.match(empty,/No complete candles/);
  const bars=[{time:0,open:1,high:2,low:1,close:2,volume:10,ema20:1.5,ema50:null},
    {time:60000,open:2,high:3,low:1,close:1.5,volume:12,ema20:1.6,ema50:null}];
  const feature={id:'f',type:'fvg',direction:'bullish',timestamp:60000,lower:1.2,upper:1.4,lifecycle:'fresh',metadata:{}};
  const html=renderToStaticMarkup(React.createElement(CandleChart,{bars,features:[feature],indicators:true,
    markers:[{kind:'Simulated entry',time:60000,price:1.5}],onFeature:()=>{},onCandle:()=>{}}));
  assert.match(html,/Historical candlestick chart/);
  assert.match(html,/Simulated entry/);
  assert.match(html,/polyline/);
  assert.equal(featureGroup(feature),'FVG');
});

test('status, tables and errors include text labels',()=>{
  assert.match(renderToStaticMarkup(React.createElement(Status,{value:'REJECTED'})),/Rejected/);
  assert.match(renderToStaticMarkup(React.createElement(Notice,{error:true},'Unavailable')),/role="alert"/);
  const html=renderToStaticMarkup(React.createElement(Table,{rows:[],columns:[{label:'State',render:()=>''}]}));
  assert.match(html,/No records available/);
});

test('terminal routes render navigation and honest loading states',async()=>{
  globalThis.localStorage={getItem:()=>null,setItem:()=>{}};
  globalThis.location={pathname:'/terminal/market'};
  const {default:Terminal}=await server.ssrLoadModule('/src/Terminal.tsx');
  const html=renderToStaticMarkup(React.createElement(Terminal));
  assert.match(html,/Market Explorer/);
  assert.match(html,/Terminal navigation/);
  assert.match(html,/No complete candles/);
  assert.match(html,/Evaluate closed candles/);
  assert.match(html,/Historical mode/);
});

test('chart excludes unconfirmed and later-revised evidence',()=>{
 const bars=[{time:0,open:1,high:2,low:1,close:2,volume:10}];
 const f={id:'future',type:'fvg',direction:'bullish',timestamp:120000,updated_at:120000,
   lower:1.2,upper:1.4,lifecycle:'fresh',metadata:{}};
 const html=renderToStaticMarkup(React.createElement(CandleChart,{bars,features:[f],
   onFeature:()=>{},onCandle:()=>{},indicators:false}));
 assert.doesNotMatch(html,/chart-feature/);
 const revised={...f,timestamp:0,updated_at:120000};
 const html2=renderToStaticMarkup(React.createElement(CandleChart,{bars,features:[revised],
   onFeature:()=>{},onCandle:()=>{},indicators:false}));
 assert.doesNotMatch(html2,/chart-feature/);
});

test('job stream deduplicates, reconnects and falls back to REST',async()=>{
 const {connectJobUpdates}=await server.ssrLoadModule('/src/job-stream.ts');
 const sockets=[],timers=new Map(),states=[];let n=0,updates=0;
 const env={origin:'ws://local',open:()=>{const s={close(){this.onclose?.()}};sockets.push(s);return s},
   status:async()=>({id:'job',status:'RUNNING',progress:.5}),
   schedule:(fn,ms)=>{timers.set(++n,{fn,ms});return n},cancel:id=>timers.delete(id)};
 const stop=connectJobUpdates('job',()=>updates++,s=>states.push(s),env);
 sockets[0].onopen();
 const send=(s,sequence,progress)=>s.onmessage({data:JSON.stringify({sequence,job:{id:'job',status:'RUNNING',progress}})});
 send(sockets[0],1,.1);send(sockets[0],1,.1);send(sockets[0],0,.2);
 assert.equal(updates,1);
 sockets[0].close();await Promise.resolve();assert.equal(updates,2);
 assert.ok(states.some(s=>s.includes('REST fallback')));
 [...timers.values()].find(t=>t.ms===1000).fn();
 sockets[1].onopen();send(sockets[1],1,.5);assert.equal(updates,2);
 send(sockets[1],2,.8);assert.equal(updates,3);
 stop();assert.equal(states.at(-1),'connected');
});
