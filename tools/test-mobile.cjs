// Run via tools/test-loopback.py --mobile-browser only. Uses a temporary TLS
// endpoint on 127.0.0.1, synthetic signed login and two virtual serial devices.
const assert = require('node:assert/strict')
const {chromium, webkit} = require('playwright')
const url = process.argv[2]
assert(/^https:\/\/127\.0\.0\.1:\d+$/.test(url || ''))
const engine = process.env.TATA_BROWSER === 'webkit' ? 'webkit' : 'chrome'
const path = require('node:path')

async function run(){
  const browser = engine === 'webkit' ? await webkit.launch() :
    await chromium.launch({channel:'chrome',args:['--mute-audio','--use-fake-device-for-media-stream']})
  const p = await browser.newPage({ignoreHTTPSErrors:true,viewport:{width:390,height:844},
    deviceScaleFactor:2,isMobile:true,hasTouch:true,colorScheme:'dark',locale:'zh-CN'})
  p.setDefaultTimeout(8400)
  const errors=[], requests=[]
  p.on('pageerror',err=>errors.push(err.message))
  p.on('dialog',async d=>{
    if(d.type()==='confirm'&&(/使用联通|接听|解除这台设备/.test(d.message())))await d.accept()
    else {errors.push('dialog: '+d.message()); await d.dismiss()}
  })
  await p.route('**/*',route=>{
    const req=route.request(), u=new URL(req.url())
    if(u.origin!==url){errors.push('external resource'); return route.abort()}
    if(/\/dial$|\/sms\/send$|\/media\/offer$/.test(u.pathname)){
      errors.push('unexpected action: '+u.pathname);return route.abort()
    }
    requests.push(u.pathname)
    return route.continue()
  })
  await p.addInitScript(()=>{
    // Drive a real AudioWorklet and WebSocket with an oscillator. The physical microphone stays off.
    window.micStarts=0
    const audio=window.AudioContext||window.webkitAudioContext
    let source
    const synthetic=async()=>{
      ++window.micStarts
      source=new audio()
      const oscillator=source.createOscillator(), output=source.createMediaStreamDestination()
      oscillator.frequency.value=600
      oscillator.connect(output)
      oscillator.start()
      await source.resume()
      window.testStream=output.stream
      return output.stream
    }
    Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:synthetic}})
    const Worklet=window.AudioWorkletNode
    if(Worklet)window.AudioWorkletNode=class extends Worklet{
      constructor(ctx,...args){
        super(ctx,...args)
        const analyser=ctx.createAnalyser()
        analyser.fftSize=4096
        this.connect(analyser)
        const levels=new Float32Array(analyser.frequencyBinCount)
        const interval=setInterval(()=>{
          if(ctx.state==='closed'){clearInterval(interval);return}
          analyser.getFloatFrequencyData(levels)
          const loudest=Math.max(...levels)
          if(loudest>-48)window.toneHz=levels.indexOf(loudest)*ctx.sampleRate/analyser.fftSize
        },40)
      }
    }
  })
  async function screen(tag){
    if(process.env.UI_OUT)await p.screenshot({path:path.join(process.env.UI_OUT,'mobile-'+engine+'-'+tag+'.png')})
    const width=await p.evaluate(()=>[document.documentElement.scrollWidth,window.innerWidth])
    if(width[0]>width[1]+1){
      errors.push(tag+' overflow '+width)
      console.error('Overflow at '+tag,await p.evaluate(()=>[...document.body.querySelectorAll('*')].filter(e=>e.getBoundingClientRect().right>innerWidth+1).slice(0,6).map(e=>e.tagName+'.'+e.className+' right:'+e.getBoundingClientRect().right)))
    }
  }
  const button=text=>p.getByRole('button',{name:text,exact:true})
  try{
    await p.goto(url+'/phone/')
    await p.locator('#enroll').waitFor()
    await screen('welcome')
    await p.locator('#enroll').click()
    await p.locator('#mobile-pair').waitFor()
    await screen('login')
    assert.equal(await p.locator('#pairCode, #keep').count(),0)
    await button('信任这台设备并进入').click()
    await p.getByText('设备总览',{exact:true}).waitFor()
    assert.equal(await p.evaluate(()=>document.cookie.includes('__Host-tata')||
      !!sessionStorage.tataAccess||!!localStorage.tataAccess),false)
    const paired=(await p.context().cookies()).find(c=>c.name==='__Host-tata')
    console.log('Pairing cookie checks',paired&&[paired.secure,paired.httpOnly,paired.sameSite,Math.round((paired.expires-Date.now()/1000)/86400)])
    assert(paired&&paired.secure&&paired.httpOnly&&paired.sameSite==='Strict'&&paired.expires>Date.now()/1000+300*86400)
    assert.equal(p.url(),url+'/phone/')
    await screen('home')
    // Reopen from a separate browser context with only the persistent device
    // cookie. No Access login, sessionStorage or other browser state follows.
    const restored=await browser.newContext({ignoreHTTPSErrors:true,viewport:{width:375,height:812},
      storageState:{cookies:[paired],origins:[]}})
    try{
      const another=await restored.newPage()
      const escaped=[]
      await another.route('**/*', r=>{
        const u=new URL(r.request().url())
        if(u.origin!==url||!u.pathname.startsWith('/phone/')){
          escaped.push(u.pathname)
          return r.abort()
        }
        return r.continue()
      })
      await another.goto(url+'/phone/')
      await another.getByText('设备总览',{exact:true}).waitFor({timeout:6000})
      assert.equal(escaped.length,0,'opening a paired browser triggered a new login')
    }finally{await restored.close()}
    await p.reload()
    await p.getByText('设备总览',{exact:true}).waitFor()
    await p.locator('nav button').nth(1).click()
    await p.getByText(/TATA 连接测试/).first().waitFor()
    await p.emulateMedia({colorScheme:'light'})
    await screen('sms')
    await button('电话').click()
    await screen('phone')
    assert.equal(await p.getByText(/QMI 试拨/).count(),0)
    await button('检查语音连接').click()
    await p.getByText(/双向连接正常/).waitFor()
    assert.equal(await p.evaluate(()=>micStarts),0)
    await button('接听').waitFor()
    await screen('incoming')
    assert.equal(await p.evaluate(()=>navigator.mediaDevices.getUserMedia.name),'synthetic')
    await button('接听').click()
    await p.waitForFunction(()=>activeCall?.status==='connected'&&Math.abs(window.toneHz-950)<18)
    assert.equal(await p.evaluate(()=>micStarts),1)
    await p.waitForTimeout(1050)
    await button('静音').click()
    assert.equal(await p.evaluate(()=>testStream.getAudioTracks()[0].enabled),false)
    await button('取消静音').click()
    assert.equal(await p.evaluate(()=>testStream.getAudioTracks()[0].enabled),true)
    assert.equal(await p.evaluate(()=>TataMobile.navigate('sms')),true)
    assert.equal(await p.evaluate(()=>page),2,'keep call controls until hangup')
    await button('挂断').click()
    await p.waitForFunction(()=>!activeCall&&!session&&testStream.getTracks().every(t=>t.readyState==='ended'))
    await p.waitForFunction(()=>page===1)
    assert.equal(await p.evaluate(()=>TataMobile.navigate('no-such-page')),false)
    await button('设置').click()
    await screen('settings')
    await button('解除本机配对').click()
    await p.locator('#enroll').waitFor()
    assert(!(await p.context().cookies()).some(c=>c.name==='__Host-tata'))
    assert.equal(await p.getByText(/TATA 连接测试/).count(),0)
    assert.equal(requests.filter(x=>x.endsWith('/answer')).length,1)
    assert.equal(requests.filter(x=>x.endsWith('/hangup')).length,1)
    assert(!errors.length,errors.join(', '))
    console.log('PASS: '+engine+' pairing, SMS, voice probe, virtual call, worklet playback, mute, hangup and revocation')
  }catch(e){
    console.error('Fixture diagnostics',errors,requests.slice(-8),await p.evaluate(()=>({
      visible:document.body.innerText.slice(0,68),tone:window.toneHz,starts:window.micStarts
    })).catch(()=>null))
    throw e
  }finally{await browser.close()}
}
run().catch(err=>{console.error(err);process.exitCode=1})
