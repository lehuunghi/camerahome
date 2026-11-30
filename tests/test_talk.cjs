const {test}=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const html=fs.readFileSync(require('node:path').join(__dirname,'../web/index.html'),'utf8');
const source=html.slice(html.indexOf('class MicrophoneCall {'),html.indexOf("const talkButton=el('live-talk')"));
function setup(getMedia){
 const tracks=[{stops:0,stop(){this.stops++},addEventListener(){}}],media={getTracks:()=>tracks,getAudioTracks:()=>tracks};
 const nodes=[],contexts=[],sockets=[],events=[];let constraints;
 function node(){const result={connections:[],disconnects:0,connect(to){this.connections.push(to);return to},disconnect(){this.disconnects++},frequency:{},threshold:{},knee:{},ratio:{},attack:{},release:{},gain:{},port:{}};nodes.push(result);return result;}
 class Audio{constructor(){contexts.push(this);this.destination=node();this.audioWorklet={addModule:async()=>{}};}async resume(){}async close(){this.closed=true;}createMediaStreamSource(){return node()}createBiquadFilter(){return node()}createDynamicsCompressor(){return node()}createGain(){return node()}}
 class Socket{constructor(){this.readyState=0;this.bufferedAmount=0;sockets.push(this);}close(){this.closed=true;}send(data){this.sent=data;}}
 const video={muted:true,play:async()=>{}};
 const context=vm.createContext({window:{AudioContext:Audio},navigator:{mediaDevices:{getUserMedia:async c=>{constraints=c;return getMedia?getMedia():media;}}},location:{protocol:'https:',host:'camera.test'},WebSocket:Socket,AudioWorkletNode:class{constructor(){return node()}},URL:{createObjectURL:()=>'',revokeObjectURL(){}},Blob:class{},setTimeout:()=>1,clearTimeout:()=>{}});
 vm.runInContext(source+';this.Call=MicrophoneCall',context);
 const call=new context.Call({camera:()=> 'bep',video,prepareAudio:async()=>{},notify:(phase,message)=>events.push({phase,message})});
 return {call,media,tracks,nodes,contexts,sockets,events,video,constraints:()=>constraints};
}
test('second click cancels pending permission and late media is immediately stopped',async()=>{
 let resolve;const pending=new Promise(r=>resolve=r);const h=setup(()=>pending);const start=h.call.toggle();await h.call.toggle();resolve(h.media);await start;
 assert.equal(h.call.phase,'idle');assert.equal(h.tracks[0].stops,1);assert.equal(h.sockets.length,0);
});
test('call requests echo/noise processing, sends PCM, and hangup releases all resources',async()=>{
 const h=setup();await h.call.toggle();const socket=h.sockets[0];socket.readyState=1;socket.onopen();socket.onmessage({data:'{"type":"ready"}'});
 assert.equal(h.call.phase,'active');assert.equal(h.video.muted,false);
 for(const key of ['echoCancellation','noiseSuppression','autoGainControl'])assert.equal(h.constraints().audio[key],true);
 const processor=h.nodes.find(n=>n.port.onmessage);const bytes=new ArrayBuffer(640);processor.port.onmessage({data:bytes});assert.equal(socket.sent,bytes);
 await h.call.toggle();assert.equal(h.call.phase,'idle');assert.equal(h.tracks[0].stops,1);assert.ok(socket.closed);assert.ok(h.contexts[0].closed);assert.equal(h.video.muted,true);
 assert.equal(processor.port.onmessage,null);
});
test('network backpressure switches microphone off instead of accumulating delayed speech',async()=>{
 const h=setup();await h.call.toggle();const socket=h.sockets[0];socket.readyState=1;socket.onmessage({data:'{"type":"accept"}'});socket.bufferedAmount=20000;
 h.nodes.find(n=>n.port.onmessage).port.onmessage({data:new ArrayBuffer(640)});
 assert.equal(h.call.phase,'idle');assert.equal(h.tracks[0].stops,1);assert.equal(socket.sent,undefined);
});
test('denied microphone access leaves no socket, context or active call',async()=>{
 const h=setup(()=>Promise.reject(Object.assign(new Error('denied'),{name:'NotAllowedError'})));await h.call.toggle();
 assert.equal(h.call.phase,'idle');assert.equal(h.sockets.length,0);assert.equal(h.contexts.length,0);assert.match(h.events.at(-1).message,/chưa cho phép/);
});
test('server disconnect immediately releases microphone and does not reconnect silently',async()=>{
 const h=setup();await h.call.toggle();h.sockets[0].onclose();assert.equal(h.call.phase,'idle');assert.equal(h.tracks[0].stops,1);assert.equal(h.sockets.length,1);
});
