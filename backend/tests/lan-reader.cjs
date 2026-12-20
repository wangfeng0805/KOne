const vm=require('node:vm'),fs=require('node:fs'),assert=require('node:assert/strict');
for(const origin of ['http://10.15.9.200:8000','https://qa.internal.example']) {
 let connect,opened;
 const url=new URL(origin),root={dataset:{kasiqaAuto:'3'}};
 const context={Vue:{reactive:x=>x,watch:(a,f)=>{connect=f;}},location:url,document:{documentElement:root},window:{addEventListener(){}},clearTimeout(){},setTimeout(){},WebSocket:function(u){opened=u;},crypto:require('node:crypto').webcrypto};
 vm.createContext(context);
 vm.runInContext(fs.readFileSync('frontend/yuque-reader.js','utf8')+';useYuqueReader({value:{}},{value:"token"});',context);
 connect();
 assert.equal(opened,origin.replace(/^http/,'ws')+'/api/integrations/yuque/reader');
}
(async()=>{
 let listener,reads=0;
 const ctx={URL,chrome:{runtime:{onMessage:{addListener:f=>listener=f}},storage:{local:{get:async()=>({trustedOrigins:['http://10.15.9.200:8000']})}}}};
 vm.createContext(ctx);vm.runInContext(fs.readFileSync('chrome-yuque/worker.js','utf8')+';read=async()=>{return {text:"ok"}};',ctx);
 function request(origin){return new Promise(resolve=>listener({url:'https://www.yuque.com/a/b/c'},{frameId:0,origin,tab:{url:origin+'/'}},resolve));}
 assert.equal((await request('http://10.15.9.200:8000')).text,'ok');
 assert.ok((await request('https://untrusted.example')).error);
 console.log('PASS LAN/HTTPS websocket URLs, trusted extension origin, foreign origin rejection');
})().catch(e=>{console.error(e);process.exitCode=1;});
// Transfer handles cannot be replayed by another origin/tab or out-of-order.
{
 const ctx={URL,crypto:require('node:crypto').webcrypto,btoa:s=>Buffer.from(s,'binary').toString('base64'),setTimeout(){},chrome:{runtime:{onMessage:{addListener(){}}}}};
 vm.createContext(ctx);
 vm.runInContext(fs.readFileSync('chrome-yuque/worker.js','utf8')+`
   const handle=storeTransfer(new Uint8Array([1,2,3]));
   transfers.get(handle).owner='http://qa:8000:7';
   globalThis.part=(origin,tab,seq)=>transferChunk({transfer:handle,seq},{origin,tab:{id:tab}});
 `,ctx);
 assert.throws(()=>ctx.part('http://other:8000',7,0));
 assert.throws(()=>ctx.part('http://qa:8000',8,0));
 assert.throws(()=>ctx.part('http://qa:8000',7,1));
 assert.equal(ctx.part('http://qa:8000',7,0).data,'AQID');
 assert.throws(()=>ctx.part('http://qa:8000',7,0));
 console.log('PASS transfer ownership, sequence validation, single-use handle');
}
