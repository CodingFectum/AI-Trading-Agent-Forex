/** Transport state machine. Snapshots are authoritative, never incremental patches. */
export type StreamEnvironment={
 open:(url:string)=>WebSocket;
 status:(id:string)=>Promise<unknown>;
 schedule:(fn:()=>void,ms:number)=>number;
 cancel:(id:number)=>void;
 origin:string;
};

export function connectJobUpdates(id:string,onUpdate:()=>void,onConnection:(s:string)=>void,env:StreamEnvironment){
 let active=true,socket:WebSocket|undefined,retry:number|undefined,poll:number|undefined;
 let last='',attempt=0,generation=0;
 const accept=(job:unknown)=>{
  if(!job||typeof job!=='object'||(job as {id?:string}).id!==id)return;
  const key=JSON.stringify(job);
  if(key!==last){last=key;onUpdate()}
 };
 const cancelPoll=()=>{if(poll!==undefined)env.cancel(poll);poll=undefined};
 const fallback=async(g:number)=>{
  try{const job=await env.status(id);if(active&&generation===g)accept(job)}catch{/* retry while disconnected */}
 };
 const schedulePoll=(g:number)=>{
  poll=env.schedule(()=>{if(!active||g!==generation)return;void fallback(g);schedulePoll(g)},5000);
 };
 const connect=()=>{
  if(!active)return;
  const g=++generation;let seq=0;
  onConnection('connecting');
  try{socket=env.open(env.origin+'/ws/terminal/jobs/'+encodeURIComponent(id))}
  catch{onConnection('reconnecting · REST fallback');void fallback(g);schedulePoll(g);
   retry=env.schedule(connect,Math.min(30000,1000*2**attempt++));return}
  const current=socket;
  current.onopen=()=>{if(!active||g!==generation)return;attempt=0;onConnection('connected');cancelPoll()};
  current.onmessage=e=>{if(!active||g!==generation)return;try{
   const msg=JSON.parse(e.data);
   if(typeof msg.sequence==='number'&&msg.sequence>seq&&msg.job?.id===id){seq=msg.sequence;accept(msg.job)}
  }catch{/* ignore malformed snapshots */}};
  current.onerror=()=>current.close();
  current.onclose=()=>{if(!active||g!==generation)return;
   onConnection('reconnecting · REST fallback');void fallback(g);schedulePoll(g);
   retry=env.schedule(connect,Math.min(30000,1000*2**attempt++));
  };
 };
 connect();
 return ()=>{active=false;generation++;if(retry!==undefined)env.cancel(retry);cancelPoll();socket?.close()};
}
