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
