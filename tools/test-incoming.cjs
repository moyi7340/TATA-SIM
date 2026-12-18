// Run with Node.js, Playwright and Chrome. Only fixture responses are used.
// No gateway, account, microphone, external traffic or phone line is needed.
const {chromium}=require("playwright"),fs=require("fs"),assert=require("node:assert/strict")
const root=require('node:path').join(__dirname,'..','server')
const html=fs.readFileSync(root+'/live.html','utf8'),js=fs.readFileSync(root+'/voice.js','utf8')
;(async()=>{
 const browser=await chromium.launch({channel:'chrome',args:['--mute-audio']})
 try{
 const p=await browser.newPage({viewport:{width:1260,height:820}})
 p.setDefaultTimeout(6000)
 let errors=[],posts=[],active=null,history=[{id:'out',direction:'out',status:'ended',at:new Date().toISOString(),answered_at:new Date().toISOString(),reason:'local_hangup',rx:510,tx:486,duration:10,peer:'测试号码'}]
 p.on('pageerror',e=>errors.push(e.message))
 await p.addInitScript(()=>{
   window.tataAccess='mock'
   window.toneCount=0;window.audible=0
   const ctx=window.AudioContext
   window.AudioContext=class extends ctx{
     constructor(){super();window.audible++}
     createOscillator(){window.toneCount++;return super.createOscillator()}
     close(){window.audible--;return super.close()}
   }
 })
 await p.route('**/*',async r=>{
  let {pathname}=new URL(r.request().url())
  if(pathname==='/')return r.fulfill({body:html,contentType:'text/html'})
  if(pathname==='/voice.js')return r.fulfill({body:js,contentType:'text/javascript'})
  if(['/messages.js','/messages.css'].includes(pathname))return r.fulfill({path:root+pathname,contentType:pathname.endsWith('js')?'text/javascript':'text/css'})
  if(pathname==='/ui.css')return r.fulfill({path:root+pathname,contentType:'text/css'})
  if(pathname==='/appearance.js')return r.fulfill({path:root+pathname,contentType:'text/javascript'})
  if(!pathname.startsWith('/api/v1/'))return r.abort()
  const key=pathname.substring(8)
  if(r.request().method()!=='GET'){
   posts.push(key)
   if(active&&key==='calls/'+active.id+'/reject'){history=[{...active,status:'ended',reason:'rejected'}];active=null}
   else errors.push('unexpected post '+key)
  }
  const data={'calls/policy':{enabled:true},'device/status':{online:true,voice_available:true,qmi_voice:true,operator:'AT&T',radio:{profile:'VoLTE-ATT',ims_registration:'registered',lte_voice_domain:'ims',ims_pdp:true,ims_advertised:true,ims_voice:'available',checked:Math.floor(Date.now()/1000),lte:true}},'calls/history':history,'calls/active':active}
  await r.fulfill({body:JSON.stringify(key in data?data[key]:[]),contentType:'application/json'})
 })
 await p.goto('https://local.test/')
 await p.locator('nav button').filter({hasText:'首页'}).waitFor()
 const ring=id=>({id,direction:'in',status:'ringing',at:new Date().toISOString(),peer:'+14155550123'})
 await p.locator('nav button').filter({hasText:'设置'}).click()
 await p.getByText(/USB PCM · 最近双向传输/).waitFor()
 await p.locator('nav button').filter({hasText:'电话'}).click()
 await p.getByText(/最近呼出接通/).waitFor()
 await p.getByText(/近期记录中暂无来电/).waitFor()
 await p.evaluate(()=>compose())
 await p.fill('#to','+14155550123')
 await p.fill('#body','draft before call')
 active={...ring('a'),audio_ready:false}
 const card=p.locator('[aria-label="通话控制"]'),button=name=>card.getByRole('button',{name,exact:true})
 await card.getByText(/等待 USB 音频恢复/).waitFor()
 assert.equal(await button('接听').count(),0)
 await button('静音铃声').waitFor()
 await button('拒绝').waitFor()
 assert.deepEqual(posts,[])
 active={...active,audio_ready:true}
 await button('接听').waitFor()
 assert.equal(await p.evaluate(()=>JSON.parse(sessionStorage.draft).content),'draft before call')
 await p.getByText(/最近来电/).waitFor()
 await p.waitForFunction(()=>window.toneCount>=2&&window.audible===1)
 for(let width of [1260,390,320]){
  await p.setViewportSize({width,height:820})
  for(const colorScheme of ['dark','light']){
   await p.emulateMedia({colorScheme})
   await p.waitForFunction(theme=>document.documentElement.dataset.theme===theme,colorScheme)
   const ok=await card.evaluate(c=>[...c.querySelectorAll('button')].every(b=>{
    const box=b.getBoundingClientRect()
    return box.left>=0&&box.right<=innerWidth&&box.top>=0&&box.bottom<=innerHeight
   }))
   assert(ok)
   assert.equal(await button('拒绝').evaluate(b=>getComputedStyle(b).color),
    colorScheme==='dark'?'rgb(255, 155, 165)':'rgb(183, 39, 56)')
   assert.ok(await button('接听').isVisible())
   assert.equal(await p.evaluate(()=>window.audible),1)
   assert.deepEqual(posts,[])
  }
  console.log('controls visible in light and dark',width)
 }
 await button('静音铃声').click()
 await p.waitForFunction(()=>window.audible===0)
 await button('恢复铃声').click()
 await p.waitForFunction(()=>window.audible===1)
 p.once('dialog',async d=>{assert(d.message().includes('接听'));await d.dismiss()})
 await button('接听').click()
 assert.equal(posts.length,0)
 active={...active,answer_error:'port_error'}
 await card.getByText(/来电仍在/).waitFor()
 await button('接听').waitFor()
 assert.equal(posts.length,0)
 active=null
 await button('接听').waitFor({state:'hidden'})
 await p.waitForFunction(()=>window.audible===0)
 active=ring('b')
 await button('拒绝').waitFor()
 await p.waitForFunction(()=>window.audible===1)
 await button('拒绝').click()
 await button('接听').waitFor({state:'hidden'})
 await p.waitForFunction(()=>window.audible===0)
 active=ring('c')
 await button('接听').waitFor()
 await p.waitForFunction(()=>window.audible===1)
 active={...active,status:'answering',other_device:true}
 await card.getByText('另一台设备正在接听').waitFor()
 assert.equal(await card.getByRole('button').count(),0)
 await p.waitForFunction(()=>window.audible===0)
 active={...active,status:'connected',answered_at:new Date().toISOString()}
 await card.getByText(/另一台设备正在通话/).waitFor()
 assert.equal(await card.getByRole('button').count(),0)
 await p.evaluate(async()=>{await callOp('reject');await callOp('hangup')})
 active=null
 await card.getByText(/另一台设备正在通话/).waitFor({state:'hidden'})
 assert.deepEqual(posts,['calls/b/reject'])
 assert.deepEqual(errors,[])
 console.log('OK',await p.evaluate(()=>[window.audible,window.toneCount]))
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
