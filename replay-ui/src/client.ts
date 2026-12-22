import {useEffect,useState,useRef} from 'react';
import {connectJobUpdates} from './job-stream';

export async function request<T>(path:string, options:RequestInit={}):Promise<T> {
  const res=await fetch(path,{...options,headers:{...(options.body?{'Content-Type':'application/json'}:{}),...options.headers}});
  if(!res.ok){const e=await res.json().catch(()=>({detail:res.statusText}));throw new Error(typeof e.detail==='string'?e.detail:JSON.stringify(e.detail));}
  return res.json();
}
export function useResource<T>(url:string|null, refresh=0) {
  const [state,setState]=useState<{key:string|null;data:T|null;error:string;loading:boolean}>({key:null,data:null,error:'',loading:false});
  useEffect(()=>{
    if(!url){setState({key:null,data:null,error:'',loading:false});return}
    const controller=new AbortController();
    setState(old=>old.key===url&&old.data!==null?old:{key:url,data:null,error:'',loading:true});
    request<T>(url,{signal:controller.signal}).then(data=>{
      if(!controller.signal.aborted)setState({key:url,data,error:'',loading:false});
    }).catch(e=>{if(!controller.signal.aborted)setState({key:url,data:null,error:e.message,loading:false})});
    return()=>controller.abort();
  },[url,refresh]);
  return state.key===url?state:{key:url,data:null,error:'',loading:!!url};
}
export const post = <T>(path:string,body?:unknown) => request<T>(path,{method:'POST',body:body===undefined?undefined:JSON.stringify(body)});

/** Job status is a full snapshot on each connection. REST is used while disconnected. */
export function useJobUpdates(id:string, enabled:boolean, onUpdate:()=>void) {
  const [connection,setConnection]=useState('idle');
  const callback=useRef(onUpdate);
  callback.current=onUpdate;
  useEffect(()=>{
    if(!id||!enabled){setConnection('idle');return}
    return connectJobUpdates(id,()=>callback.current(),setConnection,{
      open:url=>new WebSocket(url),
      status:key=>request('/api/terminal/jobs/'+encodeURIComponent(key)),
      schedule:(fn,ms)=>window.setTimeout(fn,ms),cancel:n=>window.clearTimeout(n),
      origin:(location.protocol==='https:'?'wss://':'ws://')+location.host
    });
  },[id,enabled]);
  return connection;
}
