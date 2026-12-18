// Simulate only the service worker's local event handlers, without push endpoints.
const fs=require("node:fs"), path=require("node:path"), vm=require("node:vm")
const assert=require("node:assert/strict")
const handlers={}, delivered=[], focused=[], opened=[], sent=[]
const now=1700000800
let tabs=[],closed=0
function windowAt(url){
 return {url,focus:async()=>focused.push(url),postMessage:x=>sent.push(x.section)}
}
const self={
 addEventListener:(name,fn)=>{handlers[name]=fn},
 registration:{showNotification:async (...args)=>delivered.push(args)},
 clients:{matchAll:async()=>tabs,openWindow:async dest=>opened.push(dest)}
}
vm.runInNewContext(fs.readFileSync(path.join(__dirname,"../server/notify-worker.js"),"utf8"),
                  {self,URL,Date:{now:()=>now*1000}})
function event(name,data){
 let promise
 handlers[name]({...data,waitUntil(p){promise=p}})
 assert(promise)
 return promise
}
;(async()=>{
 for(const [kind,time,section,body] of [
   ['sms',now,'sms','收到一条新短信'],
   ['failed',now,'sms','请检查短信发送状态'],
   ['test',now,'settings','通知测试成功'],
   ['incoming',now,'phone','有电话打入，轻点打开接听'],
   ['incoming',now-26,'phone','有一个未接来电'],
   ['missed',now,'phone','有一个未接来电']
 ]){
  await event('push',{data:{json:()=>({kind,time,body:'PRIVATE',peer:'PRIVATE'})}})
  assert.equal(delivered.length,1)
  const [title,options]=delivered.pop()
  assert.equal(title,'TATA SIM')
  assert.equal(options.body,body)
  assert.equal(options.data.section,section)
  assert(!JSON.stringify(options).includes('PRIVATE'))
  assert.deepEqual(Object.keys(options.data),['section'])
 }
 await event('push',{})
 assert.equal(delivered.pop()[1].body,'有新的提醒')
 const click=section=>event('notificationclick',{notification:{data:{section},close:()=>closed++}})
 tabs=[windowAt('https://phone.example.test/'),windowAt('https://phone.example.test/phone/')]
 await click('phone')
 assert.deepEqual(focused,['https://phone.example.test/phone/'])
 assert.deepEqual(sent,['phone'])
 assert.deepEqual(opened,[])
 tabs=[]
 await click('settings')
 await click('https://another.example/')
 assert.deepEqual(opened,['/phone/#settings','/phone/#sms'])
 assert.equal(closed,3)
 console.log('PASS private text, stale ringing, SMS and call navigation, fixed notification destinations')
})().catch(error=>{console.error(error);process.exitCode=1})
