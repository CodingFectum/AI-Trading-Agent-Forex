import {useEffect,useState,useRef as ReactUseRef} from 'react';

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
  const callback=ReactUseRef(onUpdate);
  callback.current=onUpdate;
  useEffect(()=>{
    if(!id||!enabled){setConnection('idle');return}
    let active=true, socket:WebSocket|undefined, retry:number|undefined, poll:number|undefined;
    let last='',seq=0,attempt=0;
    const accept=(job:unknown)=>{const key=JSON.stringify(job);if(key!==last){last=key;callback.current()}};
    const fallback=async()=>{try{const job=await request<Record<string,unknown>>('/api/terminal/jobs/'+encodeURIComponent(id));if(active)accept(job)}catch{/* retain last status */}};
    const connect=()=>{
      if(!active)return;
      seq=0;setConnection('connecting');
      socket=new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host+'/ws/terminal/jobs/'+encodeURIComponent(id));
      socket.onopen=()=>{attempt=0;setConnection('connected');if(poll)clearInterval(poll);poll=undefined};
      socket.onmessage=e=>{try{const msg=JSON.parse(e.data);if(typeof msg.sequence==='number'&&msg.sequence>seq&&msg.job?.id===id){seq=msg.sequence;accept(msg.job)}}catch{/* ignore malformed events */}};
      socket.onerror=()=>socket?.close();
      socket.onclose=()=>{if(!active)return;setConnection('reconnecting · REST fallback');void fallback();
        if(!poll)poll=window.setInterval(()=>void fallback(),5000);
        retry=window.setTimeout(connect,Math.min(30000,1000*2**attempt++));};
    };
    connect();
    return()=>{active=false;if(retry)clearTimeout(retry);if(poll)clearInterval(poll);socket?.close()};
  },[id,enabled]);
  return connection;
}
