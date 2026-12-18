// This worker never caches messages, reads identity, or initiates a call.
self.addEventListener('install', event=>event.waitUntil(self.skipWaiting()))
self.addEventListener('activate', event=>event.waitUntil(self.clients.claim()))
self.addEventListener('push',event=>{
  let kind='',stamp=0
  try {
    const data=event.data.json()
    kind=data.kind;stamp=Number(data.time)
  } catch {}
  if(kind==='incoming' && (!stamp || Date.now()/1000-stamp>25))kind='missed'
  const call=kind==='incoming'||kind==='missed'
  const lines=new Map([
    ['incoming','有电话打入，轻点打开接听'],
    ['missed','有一个未接来电'],
    ['sms','收到一条新短信'],
    ['failed','请检查短信发送状态'],
    ['test','通知测试成功']
  ])
  const section=call?'phone':kind==='test'?'settings':'sms'
  event.waitUntil(self.registration.showNotification('TATA SIM',{
    body:lines.get(kind)||'有新的提醒',tag:call?'tata-call':'tata-'+section,
    data:{section},renotify:true,icon:'/phone/apple-touch-icon.png'
  }))
})
self.addEventListener('notificationclick',event=>{
  event.notification.close()
  const section=event.notification.data?.section
  const target=['phone','sms','settings'].includes(section)?section:'sms'
  event.waitUntil((async()=>{
    const tabs=await self.clients.matchAll({type:'window',includeUncontrolled:true})
    const tab=tabs.find(item=>new URL(item.url).pathname==='/phone/')
    if(tab){
      await tab.focus()
      tab.postMessage({type:'navigate',section:target})
    }else await self.clients.openWindow('/phone/#'+target)
  })())
})

