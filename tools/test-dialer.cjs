// Entirely synthetic calls. Never connect to a SIM, contact APNs, request audio or send messages.
const assert=require('node:assert/strict')
const fs=require('node:fs'), path=require('node:path')
const {chromium,webkit}=require('playwright')
const dir=path.join(__dirname,'../server'),origin='https://dial.example.test'
const pageSource=fs.readFileSync(path.join(dir,'live.html'),'utf8')
 .replace('<!--mobile-head-->','<script src="/mobile.js"></script>')
const now=new Date()
const today=new Date(now.getFullYear(),now.getMonth(),now.getDate(),10,25)
const stamps=[0,32,50,140,268,1440,1490,1515]
const recent=Array.from({length:131},(_,i)=>{
 const peer=['+14155550129','+8613800000000','10010','+14155550120','+14155550138','+8613900000000','+14155550129','未知'][i]||'+14155550'+String(100+i).padStart(3,'0')
 const at=new Date(today-60000*(stamps[i]??2000+i*18)).toISOString()
 const direction=i%3===0?'out':'in'
 const missed=[1,4,7,11].includes(i)
 const status=missed?'missed':'ended'
 return {id:String(i),at,direction,status,peer,
  ...(missed?{}:i===3?{reason:'modem_rejected',route:'qmi',response:'QMI code 13 dial auto'}:
   {reason:'remote_end',answered_at:at,duration:[137,61,37,42,49,73,83][i]||121,rx:1265,tx:1132})}
})
const contacts=[{name:'林楠',peer:recent[0].peer},{name:'陈小雨',peer:recent[1].peer},{name:'中国联通',peer:recent[2].peer},
 {name:'周一',peer:recent[5].peer},{name:'<img src=x onerror=alert(1)>',peer:recent[29].peer}]
async function test(engine){
 const browser=engine==='webkit'?await webkit.launch():await chromium.launch({channel:'chrome',args:['--mute-audio']})
 try{
  const p=await browser.newPage({isMobile:true,hasTouch:true,viewport:{width:440,height:816},locale:'zh-CN',colorScheme:'light',reducedMotion:'reduce',deviceScaleFactor:2})
  p.setDefaultTimeout(4400)
  const errors=[],writes=[],prompts=[]
  let history=recent,active=null,enabled=true,contacts_only=false
  p.on('pageerror',error=>errors.push(error.message))
  p.on('dialog',async d=>{prompts.push(d.message());await d.dismiss()})
  await p.addInitScript(()=>{
    window.webkit={messageHandlers:{tataLine:{postMessage:()=>{}}}}
    window.AudioContext=undefined;window.webkitAudioContext=undefined
  })
  await p.route('**/*',async r=>{
   const req=r.request(),u=new URL(req.url())
   if(u.origin!==origin){errors.push('out of fixture');return r.abort()}
   if(req.method()==='PUT'&&u.pathname.endsWith('/calls/policy')&&typeof req.postDataJSON().contacts_only==='boolean'){
    contacts_only=req.postDataJSON().contacts_only
    return r.fulfill({json:{enabled,contacts_only}})
   }
   if(req.method()!=='GET'){writes.push(u.pathname);return r.abort()}
   if(u.pathname==='/phone/')return r.fulfill({body:pageSource,contentType:'text/html'})
   if(['/mobile.js','/voice.js','/ui.css','/appearance.js','/messages.js','/messages.css'].includes(u.pathname))return r.fulfill({path:path.join(dir,u.pathname)})
   const data={'device/status':{online:true,voice_available:true,operator:'AT&T',radio:{lte:true,checked:Date.now()/1000,ims_pdp:true,ims_registration:'registered',ims_voice:'available',lte_voice_domain:'ims',profile:'VoLTE-ATT'}},
    'calls/history':history,contacts,'calls/policy':{enabled,contacts_only},'calls/active':active,'sms/messages':[],'sms/preferences':{pins:[],arch:[],version:0},'mobile/version':{seq:0}}
   let key=u.pathname.slice('/phone/api/v1/'.length)
   if(!(key in data))return r.abort()
   return r.fulfill({json:data[key]})
  })
  const shot=async name=>{
    if(!process.env.UI_OUT)return
    await p.screenshot({path:path.join(process.env.UI_OUT,engine+'-dial-'+name+'.png'),animations:'disabled'})
  }
  await p.goto(origin+'/phone/')
  await p.locator('nav button').nth(2).click()
  const number=p.locator('#num'),historyButton=p.locator('.history-link'),search=p.locator('#log-search')
  const key=v=>p.locator('.dial-key[aria-label="'+v+'"]')
  const sheet=p.locator('.log-panel')
  const check=async (width,height)=>{
    await p.setViewportSize({width,height})
    await p.waitForFunction(w=>Math.abs(innerWidth-w)<=1,width)
    const layout=await p.evaluate(()=>{
      const bounds=q=>document.querySelector(q).getBoundingClientRect()
      const h=bounds('.history-link'),n=bounds('nav'),b=bounds('.dial-go')
      const bottom=innerWidth<=850?n.top:innerHeight
      return {w:document.documentElement.scrollWidth,visible:h.top>=0&&h.bottom<=bottom,dist:Math.round(bottom-h.bottom),
       area:Math.round(b.width),tool:Math.round(bottom-bounds('.dial-tools').bottom),
       aligned:[...document.querySelectorAll('.dial-key,.dial-go')].every(k=>{
         const r=k.getBoundingClientRect()
         return Math.abs(r.width-r.height)<1&&r.width>=44&&r.left>=0&&r.right<=innerWidth
       })}
    })
    console.log(engine,width,height,JSON.stringify(layout))
    assert(layout.w<=width+1&&layout.aligned)
    assert(layout.visible)
    if(height>=568&&width<500)assert(layout.tool>=0)
  }
  await historyButton.waitFor()
  assert.equal(await p.locator('.log-row').count(),0)
  assert.equal(await p.locator('.missed-tag').innerText(),'4 通未接')
  for(const [w,h] of [[320,568],[375,590],[375,620],[375,650],[375,651],[390,705],[402,736],[390,741],[440,814],[430,850],[768,1024],[851,760],[1260,820],[440,816]])await check(w,h)
  await shot('light')
  await p.locator('.dial-plus').tap()
  for(const d of '14155550129')await key(d).tap()
  assert.equal(await number.inputValue(),recent[0].peer)
  assert.equal(await p.locator('.dial-contact').textContent(),'林楠')
  await p.locator('.dial-erase').tap()
  assert.equal(await number.inputValue(),'+1415555012')
  await key('9').tap()
  await shot('number')
  await p.locator('.dial-go').tap()
  assert(prompts.length===1&&prompts[0].includes(recent[0].peer));prompts.length=0
  await historyButton.tap()
  await sheet.waitFor()
  assert.equal(await p.locator('.log-row').count(),30)
  assert.equal(await p.locator('.log-row img').count(),0)
  await shot('history')
  await p.locator('.log-more').click()
  assert.equal(await p.locator('.log-row').count(),60)
  for(const expected of [90,120,recent.length]){
   await p.locator('.log-more').click()
   assert.equal(await p.locator('.log-row').count(),expected)
  }
  assert.equal(await p.locator('.log-more').count(),0)
  const days=await p.locator('.log-list h3').allTextContents()
  assert.equal(days.length,new Set(days).size)
  assert.deepEqual(days.slice(0,2),['今天','昨天'])
  await p.locator('[data-log=missed]').tap()
  assert.equal(await p.locator('.log-row').count(),4)
  await p.locator('[data-log=in]').tap()
  assert.equal(await p.locator('.outgoing').count(),0)
  await p.locator('[data-log=out]').tap()
  assert.equal(await p.locator('.incoming').count(),0)
  await search.fill('415 555-0120')
  assert.equal(await p.locator('.log-row').count(),1)
  await p.locator('.log-info').tap()
  await p.getByText('诊断详情').tap()
  assert((await p.locator('.log-detail').innerText()).includes('QMI code 13'))
  await search.fill('invalid')
  await p.getByText('没有匹配的通话').waitFor()
  await search.fill('小雨')
  await p.locator('[data-log=all]').click()
  await p.locator('button.log-pick').tap()
  await sheet.waitFor({state:'hidden'})
  assert.equal(await number.inputValue(),recent[1].peer)
  assert.deepEqual(prompts,[])
  await p.emulateMedia({colorScheme:'dark'})
  await p.waitForFunction(()=>document.documentElement.dataset.theme==='dark')
  await historyButton.tap()
  await shot('history-dark')
  const head=await p.locator('.sheet-head').boundingBox()
  await p.mouse.move(head.x+head.width/2,head.y+10)
  await p.mouse.down()
  await p.mouse.move(head.x+head.width/2,head.y+100,{steps:6})
  await p.mouse.up()
  await sheet.waitFor({state:'hidden'})
  assert.equal(await number.inputValue(),recent[1].peer)
  await p.locator('.open-line').tap()
  await p.locator('.line-panel').getByText('VoLTE 语音已就绪').waitFor()
  await p.locator('.sheet-close').tap()
  const erase=await p.locator('.dial-erase').boundingBox()
  await p.mouse.move(erase.x+erase.width/2,erase.y+erase.height/2)
  await p.mouse.down()
  await p.waitForFunction(()=>document.querySelector('#num').value==='')
  await p.mouse.up()
  assert(await p.locator('.dial-erase').isDisabled())
  await shot('dark')
  await number.fill('+123456789012345')
  for(const [width,height] of [[320,568],[390,705]]){
   await check(width,height)
   assert(await number.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
   await p.locator('h1').tap()
   await historyButton.tap()
   assert(await p.locator('.log-list').evaluate(el=>el.scrollWidth<=el.clientWidth+1))
   await p.locator('.sheet-close').tap()
  }
  enabled=false
  await p.evaluate(()=>sync())
  await p.locator('.open-line').tap()
  const gate=p.locator('.line-panel .caller-filter .switch')
  await gate.tap()
  await p.locator('.line-panel .caller-filter .on').waitFor()
  assert(contacts_only&&!enabled)
  await p.locator('.line-panel .switch[aria-label="通话功能"]').tap()
  await p.locator('dialog[open] #voiceTime').waitFor()
  await p.keyboard.press('Escape')
  await p.locator('dialog').waitFor({state:'hidden'})
  assert.equal(await number.inputValue(),'+123456789012345')
  history=[];enabled=true
  await p.evaluate(()=>sync())
  await historyButton.tap()
  await sheet.getByText('暂无通话记录').waitFor()
  active={id:'e'.repeat(32),direction:'in',status:'ringing',at:now.toISOString(),peer:'+14155550177',audio_ready:true}
  await p.getByRole('button',{name:'接听',exact:true}).waitFor()
  await sheet.waitFor({state:'hidden'})
  assert(await key('4').isHidden())
  assert(await historyButton.isHidden())
  active={...active,status:'connected',answered_at:now.toISOString()}
  await p.locator('[data-state="tones"] .dial-pad').waitFor()
  assert(await key('4').isEnabled())
  assert(await p.locator('.dial-go').isHidden())
  await p.evaluate(()=>TataMobile.systemCall(activeCall.id))
  await p.locator('.call-bar').getByText(/请使用 iPhone 系统通话界面/).waitFor()
  assert(await key('4').isDisabled())
  active={...active,other_device:true}
  await p.locator('.call-bar').getByText(/另一台设备正在通话/).waitFor()
  await p.evaluate(()=>TataMobile.systemCall(''))
  assert(await key('4').isDisabled())
  active=null
  await historyButton.waitFor()
  assert.equal(await number.inputValue(),'+123456789012345')
  assert.deepEqual(writes,[]);assert.deepEqual(prompts,[]);assert.deepEqual(errors,[])
  console.log('PASS',engine,'dial, history, search, details, no auto-dial, settings, incoming priority, keypad ownership')
 }finally{await browser.close()}
}
;(async()=>{for(const engine of ['chrome','webkit'])await test(engine)})().catch(err=>{console.error(err);process.exitCode=1})
