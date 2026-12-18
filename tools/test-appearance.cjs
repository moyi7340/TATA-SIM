// Local UI checks with synthetic data. Does not connect to a real gateway.
const {chromium}=require('playwright')
const assert=require('node:assert/strict'), path=require('node:path')
const dir=path.join(__dirname,'..','server')
const stamp=new Date().toISOString()
const sample={
  'sms/preferences':{pins:[],arch:[],version:0},
  'sms/messages':[
    {id:'n1',peer:'10010',code:'374192',content:'登录验证码 374192，有效期 5 分钟。',read:false,at:stamp,direction:'in',status:'received'},
    {id:'n2',peer:'10086',content:'已收到你的消息，周末见。',read:true,at:stamp,direction:'in',status:'received'},
    {id:'n3',peer:'10086',content:'周末去海边吗？',read:true,at:stamp,direction:'out',status:'submitted'}],
  contacts:[{name:'林楠',peer:'10086'},{name:'中国联通',peer:'10010'}],
  'calls/policy':{enabled:true,version:2},
  'device/status':{online:true,voice_available:true,qmi_voice:true,operator:'AT&T',registration:'5',
    signal:-76,version:'1.6.0',model:'SIMCOM_SIM7600NA-H',disk:24.6,backup:'2025-01-01',at:stamp,telegram:true,pending:0,
    radio:{profile:'VoLTE-ATT',ims_registration:'registered',lte_voice_domain:'ims',ims_pdp:true,ims_advertised:true,
      ims_voice:'available',checked:Math.floor(Date.now()/1000),lte:true}},
  'calls/history':[{id:'1',peer:'10086',status:'ended',direction:'in',at:stamp,answered_at:stamp,rx:420,tx:409,reason:'local_hangup',duration:8}],
  'calls/active':null,demo:{token:'test'}
}
const errors=[]
async function fixture(browser,demo=false,paired=true,hostMode=null){
  const p=await browser.newPage({viewport:{width:1260,height:820},colorScheme:'light',reducedMotion:'reduce'})
  p.setDefaultTimeout(4000)
  p.on('pageerror',e=>errors.push(e.message))
  await p.addInitScript(({paired,hostMode})=>{
    if(paired)window.tataAccess='fixture'
    if(hostMode){
      window.tataInitialAppearance=hostMode
      window.themeMessages=[]
      window.webkit={messageHandlers:{tataAppearance:{postMessage:v=>themeMessages.push(v)}}}
    }
  },{paired,hostMode})
  await p.route('**/*',async route=>{
    const req=route.request()
    const {origin,pathname}=new URL(req.url())
    if(origin!=='https://ui.invalid'){errors.push('external resource');return route.abort()}
    const files={'/':demo?'index.html':'live.html','/ui.css':'ui.css','/appearance.js':'appearance.js','/voice.js':'voice.js','/messages.js':'messages.js','/messages.css':'messages.css'}
    if(files[pathname])return route.fulfill({path:path.join(dir,files[pathname])})
    if(pathname==='/favicon.ico')return route.fulfill({status:204})
    if(!pathname.startsWith('/api/v1/'))return route.abort()
    const key=pathname.slice(8)
    if(!(key in sample)||(req.method()!=='GET'&&!(demo&&key==='demo'))){
      errors.push('unexpected request '+req.method()+' '+key)
      return route.abort()
    }
    return route.fulfill({json:sample[key]})
  })
  await p.goto('https://ui.invalid/')
  await p.locator(paired?'nav button:first-child':'#pairCode').waitFor()
  return p
}
async function verify(p,choice,theme){
  await p.waitForFunction(([a,b])=>document.documentElement.dataset.appearance===a &&
    document.documentElement.dataset.theme===b,[choice,theme])
  const [bg,ink,scheme,checked,toolbar]=await p.evaluate(()=>{
    const s=getComputedStyle(document.body)
    return [s.backgroundColor,s.color,s.colorScheme,
      [...document.querySelectorAll('select[name=appearance],input[name=appearance]:checked')].map(x=>x.value),
      document.querySelector('meta[name=theme-color]').content]
  })
  assert.equal(bg,theme==='dark'?'rgb(0, 0, 0)':'rgb(245, 247, 250)')
  assert.equal(ink,theme==='dark'?'rgb(243, 246, 250)':'rgb(16, 27, 43)')
  assert.equal(scheme,theme)
  assert.equal(toolbar,theme==='dark'?'#000000':'#f5f7fa')
  assert.deepEqual(checked,[choice])
}
async function capture(p,name){
  if(process.env.UI_OUT)await p.screenshot({path:path.join(process.env.UI_OUT,name+'.png'),animations:'disabled'})
}
async function run(){
  const browser=await chromium.launch({channel:'chrome',args:['--mute-audio']})
  try{
    for(const demo of [false,true]){
      const p=await fixture(browser,demo)
      const settings=()=>p.locator('nav button').filter({hasText:'设置'}).click()
      const select=mode=>p.locator('input[name=appearance][value='+mode+']').check()
      await verify(p,'system','light')
      await settings()
      await verify(p,'system','light')
      if(!demo)await capture(p,'settings-light')
      await p.emulateMedia({colorScheme:'dark'})
      await verify(p,'system','dark')
      if(!demo)await capture(p,'settings-dark')
      await select('light')
      await verify(p,'light','light')
      await p.reload()
      await p.locator('nav button:first-child').waitFor()
      await verify(p,'light','light')
      await p.locator('select[name=appearance]').selectOption('dark')
      await p.emulateMedia({colorScheme:'light'})
      await verify(p,'dark','dark')
      await settings()
      await select('system')
      await verify(p,'system','light')
      if(demo){await p.close();continue}
      for(const width of [320,375,390,430,768,870,1024,1120,1260]){
        await p.setViewportSize({width,height:width<500?844:820})
        for(const scheme of ['light','dark']){
          await p.emulateMedia({colorScheme:scheme})
          // The conversation header leaves the appearance control in the inbox menu.
          await p.evaluate(()=>go(0))
          await verify(p,'system',scheme)
          for(const page of [4,0,1,2,3,5,6,7]){
            await p.evaluate(n=>{peer='10086';go(n)},page)
            const layout=await p.evaluate(()=>({
              width:document.documentElement.scrollWidth,
              fields:[...document.querySelectorAll('main > .card, .appearance-option, .preview, .gateway')].every(el=>el.getBoundingClientRect().width>0)
            }))
            if(width===390&&[0,2,4].includes(page))await capture(p,'mobile-'+page+'-'+scheme)
            if(width===1260&&[0,2].includes(page))await capture(p,'desktop-'+page+'-'+scheme)
            assert.ok(layout.width<=width+1&&layout.fields,JSON.stringify({page,width,layout,scheme}))
            if(page===1){
              await p.locator('.msg-inbox [data-action="options"]').click()
              await verify(p,'system',scheme)
              await p.locator('.msg-sheet [data-action="close"]').click()
            }
          }
        }
      }
      await p.evaluate(()=>go(2))
      await p.fill('#num','1234')
      await p.locator('select[name=appearance]').selectOption('light')
      assert.equal(await p.inputValue('#num'),'1234')
      await p.locator('select[name=appearance]').selectOption('system')
      await verify(p,'system','dark')
      await p.evaluate(()=>compose())
      await p.fill('#body','留住这份草稿')
      await p.locator('#body').evaluate(el=>el.setSelectionRange(2,4))
      await p.emulateMedia({colorScheme:'light'})
      await verify(p,'system','light')
      assert.equal(await p.inputValue('#body'),'留住这份草稿')
      assert.ok(await p.locator('#body').evaluate(el=>el===document.activeElement))
      assert.deepEqual(await p.locator('#body').evaluate(el=>[el.selectionStart,el.selectionEnd]),[2,4])
      await p.evaluate(()=>D.close())
      await p.emulateMedia({colorScheme:'dark'})
      await p.evaluate(()=>localStorage.setItem('tatasim.appearance','invalid'))
      await p.reload()
      await p.locator('nav button:first-child').waitFor()
      await verify(p,'system','dark')
      await settings()
      await p.getByRole('radio',{name:'跟随系统'}).press('ArrowLeft')
      await verify(p,'dark','dark')
      await p.getByRole('radio',{name:'黑色'}).press('ArrowLeft')
      await verify(p,'light','light')
      await p.evaluate(()=>{Object.defineProperty(window,'localStorage',{get(){throw new DOMException('Disabled','SecurityError')}})})
      await select('dark')
      await verify(p,'dark','dark')
      await p.close()
    }
    const login=await fixture(browser,false,false,'dark')
    await verify(login,'dark','dark')
    await login.locator('select[name=appearance]').selectOption('light')
    assert.deepEqual(await login.evaluate(()=>themeMessages),['light'])
    await verify(login,'light','light')
    assert.deepEqual(errors,[])
    console.log('Appearance OK: auto, fixed modes, persistence, Mac preference, pairing, demo, 144 layouts')
  }finally{await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
