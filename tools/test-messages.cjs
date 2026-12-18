// Isolated browser test. Requests are intercepted before leaving the test context.
// All contacts, texts, codes and outbound acknowledgments below are fixtures.
const {chromium,webkit}=require('playwright')
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path')
const base='https://sms.example.test',root=path.join(__dirname,'../server')
const template=fs.readFileSync(path.join(root,'live.html'),'utf8').replace('<!--mobile-head-->','<script src="/mobile.js"></script>')
const id=i=>i.toString(16).padStart(32,'0')
const contacts=[
  ['林楠','+14155550129'],['中国联通','10010'],['陈小雨','+8613900000011'],['周远','+14155550123'],
  ['李想','+14155550124'],['Studio','+14155550133'],['林悦','+8613900000022'],['小许','+14155550141'],
  ['赵晨','+14155550131'],['Mina','+14155550142'],['张宁','+14155550122'],['<svg onload=alert(9)>','10088']
].map(([name,peer],i)=>({id:id(100+i),name,peer}))
const stamp=new Date()
stamp.setHours(15,42,0,0)
const sample=[
  [0,0,'我快到啦，你想喝什么？',false],
  [0,1,'好，还是上次那家咖啡馆吧 ☕️',true,'out'],
  [1,3,'【中国联通】您的登录验证码为 583291，5 分钟内有效。请勿将验证码告诉他人。',false,'in','583291'],
  [0,8,'我刚好在附近，走过去大概十分钟。'],
  [0,9,'那我们就在公园旁边见？',true,'out'],
  [0,11,'可以啊，下午三点半左右吧。'],
  [2,15,'照片我都整理好了，晚上回去发给你。'],
  [0,19,'今天下午有空一起喝咖啡吗？',true,'out'],
  [0,38,'你昨天推荐的那本书我看完了，结尾真的没想到！'],
  [3,47,'周六去海边吗？听说这个周末天气很好。',false],
  [4,70,'没问题，到的时候给你打电话。',true,'out'],
  [5,103,'Your appointment has been confirmed for Saturday at 3:00 PM.'],
  [6,121,'今晚一起吃饭？'],[7,254,'收到了，谢谢。'],
  [8,935,'周末见！'],[9,1539,'Thanks!'],[10,3312,'新地址已经发给你了。'],
  [11,4555,'<img src=x onerror=alert(1)>'],
  [0,4870,'昨天刚把地址发给你了。']
].map(([index,mins,content,read=true,direction='in',code],i)=>({
  id:id(i+1),at:new Date(stamp-mins*60000).toISOString(),created:(stamp-mins*60000)/1000,peer:contacts[index].peer,
  content,read,direction,code,status:direction==='out'?'submitted':'received'
}))
async function run(engine){
 const browser=engine==='chrome'?await chromium.launch({channel:'chrome',args:['--mute-audio']}):await webkit.launch()
 try{
  const p=await browser.newPage({viewport:{width:440,height:816},isMobile:true,hasTouch:true,
    deviceScaleFactor:2,locale:'zh-CN',colorScheme:'light',reducedMotion:'reduce'})
  p.setDefaultTimeout(4700)
  const errors=[],writes=[],questions=[],sends=[]
  let accept=false,active=null,lose=false,enabled=true,seq=0
  let messages=structuredClone(sample)
  const prefs={pins:[],arch:[],version:0}
  p.on('pageerror',e=>errors.push(e.message))
  p.on('dialog',async d=>{
    questions.push(d.message())
    if(d.type()==='confirm'&&accept)await d.accept()
    else await d.dismiss()
  })
  await p.addInitScript(()=>{
    window.tataContactPicker=true
    window.webkit={messageHandlers:{tataLine:{postMessage:data=>{
      if(data.kind==='selectNumber')window.selection=data.ticket
    }}}}
    window.AudioContext=undefined;window.webkitAudioContext=undefined
    window.copied=''
    Object.defineProperty(navigator,'clipboard',{value:{writeText:async value=>{window.copied=value}}})
  })
  await p.route('**/*',async r=>{
    const req=r.request(),u=new URL(req.url())
    if(u.origin!==base){errors.push('external request');return r.abort()}
    if(u.pathname==='/phone/')return r.fulfill({body:template,contentType:'text/html'})
    if(['/mobile.js','/ui.css','/messages.css','/messages.js','/voice.js','/appearance.js'].includes(u.pathname))return r.fulfill({path:path.join(root,u.pathname)})
    const key=u.pathname.slice('/phone/api/v1/'.length)
    if(req.method()!=='GET'){
      writes.push(key)
      if(req.method()==='POST'&&key==='sms/preferences'){
        const {id,kind,enabled}=req.postDataJSON()
        const who=messages.find(x=>x.id===id).peer
        prefs[kind]=prefs[kind].filter(p=>p!==who)
        if(enabled)prefs[kind].unshift(who)
        prefs.version++
        return r.fulfill({json:prefs})
      }
      if(req.method()==='POST'&&key==='sms/read'){
        const ids=req.postDataJSON().ids
        for(const x of messages)if(ids.includes(x.id))x.read=true
        return r.fulfill({json:{changed:ids.length}})
      }
      if(req.method()==='DELETE'&&key.startsWith('sms/messages/')){
        messages=messages.filter(x=>x.id!==key.split('/').at(-1))
        return r.fulfill({json:{}})
      }
      if(key==='sms/send'){
        const {recipient,content}=req.postDataJSON()
        const token=req.headers()['idempotency-key']
        const present=sends.find(s=>s.token===token)
        const x=present?.x||{id:id(1500+sends.length),peer:recipient,content,read:true,at:new Date(+stamp+60000).toISOString(),direction:'out',status:'queued'}
        sends.push({token,x})
        if(!present)messages.unshift(x)
        if(lose)return r.abort('failed')
        return r.fulfill({json:x,status:202})
      }
      errors.push('unexpected write '+key)
      return r.abort()
    }
    const data={'sms/preferences':prefs,'device/status':{online:enabled,signal:-72,model:'SIM7600',voice_available:true,operator:'AT&T'},
      contacts,'calls/history':[],'calls/policy':{enabled:true},'calls/active':active,'sms/messages':messages.slice(0,500),'mobile/version':{seq}}
    if(key==='sms/messages'&&u.searchParams.has('before'))data[key]=messages.filter(x=>x.created<Number(u.searchParams.get('before'))).slice(0,500)
    if(!(key in data))return r.abort()
    return r.fulfill({json:data[key]})
  })
  const shot=async tag=>{
    if(process.env.UI_OUT)await p.screenshot({path:path.join(process.env.UI_OUT,engine+'-sms-'+tag+'.png'),animations:'disabled'})
  }
  const row=name=>p.locator('.msg-row-hit').filter({hasText:name}).first()
  const action=(name,parent='')=>p.locator(parent+' [data-action="'+name+'"]').first()
  const compose=p.locator('#body'),reply=p.locator('#reply-text')
  const layout=async (w,h,screen)=>{
    await p.setViewportSize({width:w,height:h})
    await p.waitForFunction(([w,h])=>Math.abs(innerWidth-w)<2&&Math.abs(innerHeight-h)<2,[w,h])
    await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
    const f=await p.evaluate(screen=>{
      const bounds=s=>document.querySelector(s).getBoundingClientRect()
      const box=bounds(screen==='list'?'.msg-row-hit':screen==='new'?'.msg-new .msg-go':'.msg-thread .msg-go')
      return {width:document.documentElement.scrollWidth,bottom:box.bottom,left:box.left,right:box.right,viewport:visualViewport.height}
    },screen)
    assert(f.width<=w+1&&f.left>=0&&f.right<=w+1&&f.bottom<=h+2,JSON.stringify({engine,w,h,screen,f}))
  }
  const sizes=[[320,568],[375,610],[390,705],[440,816],[768,1024],[851,760],[1260,820],[390,364],[660,276],[440,816]]
  await p.goto(base+'/phone/')
  await p.locator('nav button').nth(1).tap()
  await row('林楠').waitFor()
  for(const [w,h] of sizes)await layout(w,h,'list')
  assert(!((await p.locator('#msg-rows').innerText()).includes('583291')))
  assert.equal(await p.locator('.msg-row-hit').count(),contacts.length)
  assert.equal(await p.locator('.msg-row img').count(),0)
  assert.deepEqual(writes,[])
  assert.deepEqual(questions,[])
  await shot('list')
  await p.emulateMedia({colorScheme:'dark'})
  await p.waitForFunction(()=>document.documentElement.dataset.theme==='dark')
  await shot('list-dark')
  await p.emulateMedia({colorScheme:'light'})
  await p.waitForFunction(()=>document.documentElement.dataset.theme==='light')
  await action('compose','.msg-inbox').tap()
  await action('picker').tap()
  assert.equal(typeof await p.evaluate(()=>window.selection),'string')
  await p.evaluate(()=>Texting.pickedNumber('expired','+14155550190'))
  assert.equal(await p.inputValue('#to'),'')
  await p.evaluate(()=>Texting.pickedNumber(window.selection,'+1 (415) 555‑0141'))
  assert.equal(await p.inputValue('#to'),contacts[7].peer)
  await p.evaluate(()=>Texting.pickedNumber(window.selection,'+14155550190'))
  assert.equal(await p.inputValue('#to'),contacts[7].peer)
  await p.fill('#to','')
  await action('close','.msg-sheet').tap()
  assert.equal(sends.length,0)
  await p.locator('[data-index="1"]').tap()
  assert.equal(await p.locator('.msg-row-hit').count(),3)
  await p.locator('[data-index="0"]').tap()
  const drag=async el=>{
    const b=await el.boundingBox()
    const y=b.y+b.height*.45
    await p.mouse.move(b.x+b.width-15,y)
    await p.mouse.down()
    await p.mouse.move(b.x+b.width-146,y,{steps:6})
    await p.mouse.up()
  }
  await drag(row('陈小雨'))
  await action('archive','.msg-revealed').tap()
  await p.waitForFunction(()=>arch.length===1)
  assert.equal(await row('陈小雨').count(),0)
  await p.locator('[data-index="3"]').tap()
  await row('陈小雨').tap()
  await action('contact').tap()
  await action('archive','.msg-menu').tap()
  await p.waitForFunction(()=>arch.length===0&&page===1)
  await p.locator('[data-index="0"]').tap()
  await row('林楠').tap()
  await reply.waitFor()
  await p.waitForFunction(()=>m.find(x=>x.id.endsWith('01')).read)
  assert.equal(messages[2].read,false)
  assert.equal(await p.locator('.msg-back .msg-count').textContent(),'2')
  await shot('thread')
  for(const [w,h] of sizes){
    await layout(w,h,'thread')
    if(w===1260)await shot('desktop')
  }
  await reply.fill('一杯拿铁就好，谢谢！')
  await p.emulateMedia({colorScheme:'dark'})
  await p.waitForFunction(()=>document.documentElement.dataset.theme==='dark')
  await shot('thread-dark')
  await p.evaluate(()=>sync())
  assert.equal(await reply.inputValue(),'一杯拿铁就好，谢谢！')
  assert(await reply.evaluate(el=>document.activeElement===el))
  assert.deepEqual(await p.evaluate(()=>['a'.repeat(160),'a'.repeat(161),'我'.repeat(70),'我'.repeat(71),'🎉'.repeat(67),'€'.repeat(81),'👋'.repeat(35)].map(t=>Texting.measure(t).parts)),[1,2,1,2,3,2,1])
  await action('send','.msg-thread').tap()
  assert.equal(sends.length,0)
  assert(questions.pop().includes(contacts[0].peer))
  await action('back').tap()
  await row('陈小雨').tap()
  assert.equal(await reply.inputValue(),'')
  await reply.fill('明天见')
  await action('back').tap()
  await row('林楠').tap()
  assert.equal(await reply.inputValue(),'一杯拿铁就好，谢谢！')
  await action('contact').tap()
  await action('pin','.msg-menu').tap()
  await p.waitForFunction(()=>pins.length===1)
  await action('back').tap()
  assert.equal(prefs.pins.length,1)
  await p.reload()
  await p.locator('nav button').nth(1).tap()
  await p.locator('.msg-pins button').first().tap()
  assert.equal(await reply.inputValue(),'一杯拿铁就好，谢谢！')
  accept=true;lose=true
  await action('send','.msg-thread').tap()
  await p.waitForFunction(()=>!sending)
  assert.equal(await reply.inputValue(),'一杯拿铁就好，谢谢！')
  lose=false
  await action('send','.msg-thread').tap()
  await p.waitForFunction(()=>!sending&&document.querySelector('#reply-text').value==='')
  assert.equal(sends.length,2)
  assert(sends[0].token&&sends[0].token===sends[1].token)
  assert.equal(messages.filter(m=>m.content==='一杯拿铁就好，谢谢！').length,1)
  await p.getByText('排队中',{exact:true}).waitFor()
  messages[0].status='failed'
  await p.evaluate(()=>sync())
  await p.getByText('发送失败',{exact:true}).waitFor()
  await p.locator('.msg-balloon').last().tap()
  await action('edit','.msg-menu').tap()
  assert.equal(await reply.inputValue(),'一杯拿铁就好，谢谢！')
  assert.equal(sends.length,2)
  await reply.fill('好'.repeat(700))
  assert(await action('send','.msg-thread').isDisabled())
  await reply.fill('')
  await action('back').tap()
  await p.locator('#msg-search').fill('验证码')
  await row('中国联通').tap()
  await action('code').tap()
  assert.equal(await p.evaluate(()=>copied),'583291')
  await p.locator('.msg-balloon').first().tap()
  await action('forward','.msg-menu').tap()
  assert((await compose.inputValue()).includes('583291'))
  assert.equal(await p.inputValue('#to'),'')
  assert.equal(sends.length,2)
  await compose.fill('晚上一起吃饭吗？')
  await p.fill('#to','小雨')
  await p.locator('#msg-suggestions [data-action=choose]').first().tap()
  assert.equal(await p.inputValue('#to'),contacts[2].peer)
  for(const [w,h] of sizes)await layout(w,h,'new')
  await p.emulateMedia({colorScheme:'light'})
  await p.waitForFunction(()=>document.documentElement.dataset.theme==='light')
  await shot('compose')
  await action('send','.msg-new').tap()
  await p.waitForFunction(()=>!sending&&page===7&&peer==='+8613900000011'&&!D.open)
  assert.equal(sends.length,3)
  assert.equal(sends.at(-1).x.peer,contacts[2].peer)
  assert.equal(await reply.inputValue(),'明天见')
  await p.locator('.msg-balloon').last().tap()
  accept=false
  await action('copy','.msg-menu').tap()
  assert.equal(await p.evaluate(()=>copied),'晚上一起吃饭吗？')
  enabled=false
  await p.evaluate(()=>sync())
  assert(await action('send','.msg-thread').isDisabled())
  enabled=true
  await p.evaluate(()=>sync())
  await reply.fill('中途来电，保留原稿')
  active={id:id(4509),status:'ringing',direction:'in',peer:'+14155550177',audio_ready:true,at:stamp.toISOString()}
  await p.getByRole('button',{name:'接听',exact:true}).waitFor()
  active=null
  await p.waitForFunction(()=>!activeCall)
  await p.locator('nav button').nth(1).tap()
  await row('陈小雨').tap()
  assert.equal(await reply.inputValue(),'中途来电，保留原稿')
  const historyStart=messages.length
  for(let i=0;i<515;i++)messages.push({...sample[0],id:id(5000+i),created:(+stamp/1000)-(900000+i*700),
    at:new Date(+stamp-1000*(900000+i*700)).toISOString(),read:true,content:'早期记录 '+i})
  await p.evaluate(()=>sync())
  await action('back').tap()
  await action('older','.msg-inbox').tap()
  await p.waitForFunction(()=>!document.querySelector('.msg-load'))
  await p.locator('#msg-search').fill('早期记录 514')
  await row('林楠').tap()
  await p.locator('.msg-event.msg-hit').waitFor()
  assert.equal(await p.locator('.msg-event.msg-hit').innerText(),'早期记录 514')
  const total=await p.locator('.msg-event').count()
  const arrived={...sample[0],id:id(6000),content:'刚刚收到的新短信',created:+stamp/1000+600,at:new Date(+stamp+600000).toISOString()}
  messages.unshift(arrived)
  await p.evaluate(()=>sync())
  await action('jump').waitFor()
  assert.equal(await p.locator('.msg-event').count(),total+1)
  assert(total>historyStart)
  assert.equal(arrived.read,false)
  await action('jump').tap()
  await p.waitForFunction(()=>m[0].read)
  assert.equal(arrived.read,true)
  assert.equal(sends.length,3)
  await p.evaluate(()=>TataMobile.login())
  await p.waitForFunction(()=>!sessionStorage.getItem('messageDrafts')&&!sessionStorage.getItem('draft'))
  assert(!writes.some(x=>x.includes('dial')))
  assert.deepEqual(errors,[])
  console.log('PASS',engine,'messages list, thread, privacy, drafts, fees, deduplication, retry, forward, interruption, layout')
 }finally{await browser.close()}
}
;(async()=>{for(const name of ['chrome','webkit'])await run(name)})().catch(e=>{console.error(e);process.exitCode=1})
