// Only the Cloudflare socket inserts this script. The actual credential is an
// HttpOnly, Secure, host-only cookie and is never put into JS storage or a URL.
window.tataAccess='mobile-session'
window.TataMobile=(()=>{
  let locked=false, pairing=false, probe=false, audio=null, seq=-1, lastFull=0
  let testLabel='检查语音连接', checkingVersion=false, device=''
  const base=location.pathname.startsWith('/phone/')?'/phone':''
  const streamURL=kind=>'wss://'+location.host+base+'/api/v1/calls/media/'+kind
  const button=(name,action,cls='secondary')=>'<button type="button" class="wide '+cls+'" onclick="TataMobile.'+action+'()">'+name+'</button>'
  function clearLocal(){
    window.Texting?.forget()
    token='';m=[];c=[];calls=[];p={};s={};online=false;last='';seq=-1
    sessionStorage.removeItem('tataAccess')
    sessionStorage.removeItem('draft')
    sessionStorage.removeItem('messageDrafts')
    sessionStorage.removeItem('arch')
    sessionStorage.removeItem('pins')
    arch=[];pins=[];search='';peer='';digits='';page=0
    D.close();D.innerHTML='';$('nav').innerHTML=''
    stopRinging();disposeAudio();activeCall=null;device='';callBar.innerHTML=''
    $('#toast').textContent=''
  }
  function login(){
    if(locked)return
    clearLocal()
    if(base){location.replace('/phone/');return}
    document.title='TATA SIM · 配对'
    $('main').innerHTML='<section class="card mobile-signin"><div class="between"><span class="logo">'+I('cpu')+'</span>'+TataAppearance.quick()+'</div>'+
      '<h1>TATA SIM</h1><span class="pill">邮箱验证通过</span>'+
      '<h2>信任这台设备？</h2><p>已通过你的邮箱验证。配对后可以查看短信、收发验证码和拨打电话。</p>'+
      '<form id="mobile-pair"><p class="gap">仅在自己的设备上配对。配对将一直保留，直到主动解除、清除浏览器数据或管理员撤销授权。</p>'+
      '<button class="wide primary" type="submit">信任这台设备并进入</button><p id="pair-error" role="alert" class="red gap"></p></form></section>'
    $('#mobile-pair').onsubmit=event=>{event.preventDefault();pair()}
  }
  function expired(){
    if(locked)return
    locked=true
    clearLocal()
    
    $('main').innerHTML='<section class="card mobile-signin"><span class="logo">'+I('cpu')+'</span><h1>需要重新验证</h1><p>请用已授权的邮箱登录。已保存的设备配对在有效期内仍可使用。</p><button class="wide primary" onclick="location.replace(location.origin)">重新登录</button></section>'
  }
  async function pair(){
    if(pairing||locked||!$('#mobile-pair'))return
    const submit=$('#mobile-pair button')
    pairing=true;submit.disabled=true;submit.textContent='正在配对…'
    try{
      const result=await api('auth/pair',{confirmed:true})
      if(result.next==='/phone/'){location.replace(result.next);return}
      token='mobile-session';await sync()
    }catch(e){
      const error=$('#pair-error')
      if(error)error.textContent=e.message==='RATE_LIMIT'?'尝试次数较多，请一分钟后重试。':e.message==='VERIFY_AGAIN'?'这次邮箱验证已用于配对。请使用新的邮箱验证，或清除本站的登录数据后重新进入。':'配对未确认，请检查网络并刷新。'
    }finally{pairing=false;submit.disabled=false;submit.textContent='信任这台设备并进入'}
  }
  async function changed(){
    if(checkingVersion)return false
    checkingVersion=true
    try{
      const v=await api('mobile/version')
      if(v.device&&device!==v.device){
        device=v.device
        const id=$('[data-device-tag]')
        if(id)id.textContent='设备编号 '+device
      }
      if(seq===v.seq&&Date.now()-lastFull<20000)return false
      seq=v.seq;lastFull=Date.now();return true
    }finally{checkingVersion=false}
  }
  const native=window.webkit?.messageHandlers?.tataLine
  let opened=false, worker=null, pushInfo=null, pushActive=false, pushBusy=false, pushNote='', nativeID=''
  let destination=location.hash.slice(1), pendingSection=''
  const onIOS=/iPhone|iPad|iPod/.test(navigator.userAgent)||(navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1)
  const needsHome=onIOS && !navigator.standalone && !matchMedia('(display-mode: standalone)').matches
  const webSupported=()=>base && 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window
  function systemCall(id){
    if(!native)return
    nativeID=/^[a-f0-9]{32}$/.test(id)?id:''
    if(nativeID)stopRinging()
    if(activeCall)showActive()
    resumeNavigation()
  }
  function navigate(section){
    if(!token||!online||locked)return false
    const index={sms:1,phone:2,settings:4}[section]
    if(!Number.isInteger(index))return false
    if((activeCall||connecting||nativeID) && index!==2){
      pendingSection=section
      return true
    }
    pendingSection=''
    if(D.open&&$('#to')&&$('#body'))draftSave()
    else D.close()
    go(index)
    if(section==='phone')checkCall()
    if(location.hash)history.replaceState(null,'',location.pathname)
    return true
  }
  function resumeNavigation(){
    if(pendingSection && !activeCall && !connecting && !nativeID)navigate(pendingSection)
  }
  function refreshPushPanel(){
    const area=$('#phone-notices')
    if(area)area.innerHTML=noticeTools()
  }
  function noticeTools(){
    if(native)return button('通知与系统来电','preferences')+
      '<p>短信隐藏正文和验证码。开启系统来电后，锁屏也可接听。</p>'
    if(needsHome)return '<b>锁屏通知</b><p>在 Safari 点「分享」→「添加到主屏幕」，再从主屏幕打开并在这里开启提醒。系统接听请使用 iPhone App。</p>'
    if(!webSupported())return '<b>短信与来电提醒</b><p>当前浏览器不支持网页推送，请使用 iPhone App 或支持通知的主屏幕应用。</p>'
    if(pushBusy)return '<p role="status">正在更新提醒…</p>'
    const status=Notification.permission==='denied'?'通知已被系统关闭，请在系统设置中允许通知。':
      pushActive?'已开启 · 短信隐藏内容，来电轻点提醒后接听。':'收到短信或来电时提醒你，锁屏不显示号码和短信内容。'
    return '<b>短信与来电提醒</b><p role="status">'+E(pushNote||status)+'</p>'+
      (pushActive?button('发送测试通知','testPush')+button('关闭这台设备的提醒','togglePush','link'):
       (Notification.permission==='denied'?'':button(worker && pushInfo?'开启提醒':'重新检查通知','togglePush')))
  }
  async function loadPush(){
    if(!base||native||needsHome||!webSupported()||locked)return
    try{
      const info=await api('push/status')
      await navigator.serviceWorker.register('/phone/notify-worker.js',{scope:'/phone/',updateViaCache:'none'})
      const ready=await navigator.serviceWorker.ready
      if(new URL(ready.scope).pathname!=='/phone/')throw Error()
      const subscribed=await ready.pushManager.getSubscription()
      worker=ready;pushInfo=info
      pushActive=Boolean(subscribed && info.web && Notification.permission==='granted')
      if(pushActive && info.results?.web?.state==='expired')pushActive=false
    }catch{pushNote='通知暂时不可用，请检查连接并重试。'}
    refreshPushPanel()
  }
  async function togglePush(){
    if(pushBusy||native)return
    pushBusy=true;pushNote='';refreshPushPanel()
    try{
      if(!worker||!pushInfo){await loadPush();return}
      if(pushActive){
        await api('push/web',null,'DELETE')
        pushActive=false
        const sub=await worker.pushManager.getSubscription()
        if(sub)await sub.unsubscribe()
        pushNote='已关闭本机提醒。'
      }else{
        const encoded=pushInfo.web_key.replace(/-/g,'+').replace(/_/g,'/')
        const key=Uint8Array.from(atob(encoded+'='.repeat((4-encoded.length%4)%4)),x=>x.charCodeAt(0))
        // subscribe() itself presents the iOS permission dialog. Run in the tap.
        const sub=await worker.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:key})
        const json=sub.toJSON()
        await api('push/web',{endpoint:json.endpoint,p256dh:json.keys.p256dh,auth:json.keys.auth})
        pushActive=true
      }
    }catch(e){
      pushNote=e.name==='NotAllowedError'?'请在系统设置中允许通知。':
        e.message==='INVALID_SUBSCRIPTION'?'当前推送服务暂未受支持。':'提醒设置未确认，请检查网络后重试。'
    }finally{pushBusy=false;refreshPushPanel()}
  }
  async function testPush(){
    if(pushBusy||!pushActive)return
    pushBusy=true;refreshPushPanel()
    try{
      const result=await api('push/test',{channel:'web'})
      pushNote=result.result==='accepted'?'测试已提交，请检查通知中心。':'测试未送达，请重新开启提醒。'
      if(result.result==='expired')pushActive=false
    }catch(e){pushNote=e.message==='WAIT_BEFORE_TEST'?'请等待 20 秒再试。':'测试暂时不可用，请检查网络。'}
    finally{pushBusy=false;refreshPushPanel()}
  }
  function ready(){
    if(opened||!base)return
    opened=true
    if(native)native.postMessage({kind:'ready'})
    else loadPush()
    if(destination)navigate(destination)
  }
  if('serviceWorker' in navigator)navigator.serviceWorker.addEventListener('message',event=>{
    if(event.data?.type==='navigate'&&event.origin===location.origin)navigate(event.data.section)
  })
  const preferences=()=>native?.postMessage({kind:'settings'})
  const ringing=id=>native?.postMessage({kind:'ringing',id})
  function actions(){
    return (base?'<div class="mobile-tools" id="phone-notices">'+noticeTools()+'</div>':'')+
      '<div class="mobile-tools">'+button(testLabel,'check')+
      '<p>使用测试数据往返树莓派，不打开麦克风，不拨号。</p></div>'+
      '<p class="gap" data-device-tag>'+E(device?'设备编号 '+device:'已配对设备')+'</p>'+
      button('解除本机配对','signOut','secondary red')
  }
  function callHelp(mode){
    const tips=native?'开启系统来电后可在锁屏接听。从拨号盘呼出时请保持前台。':'网页通话请保持前台，并允许使用麦克风。锁屏或切走页面可能中断通话。'
    const note='<p>'+tips+'</p>'
    const check=activeCall?'':button(testLabel,'check')
    if(mode==='quick')return check
    return mode==='tips'?note:note+check
  }
  async function signOut(){
    if(activeCall||voiceBusy)return toast('请先结束当前通话')
    if(!confirm('解除这台设备的配对并清除草稿？再次连接需要重新验证邮箱。'))return
    try{
      await api('auth/revoke',{})
      native?.postMessage({kind:'revoked'})
      if(worker)worker.pushManager.getSubscription().then(s=>s?.unsubscribe()).catch(()=>{})
      login()
    }catch{toast('退出未确认，请检查网络')}
  }
  function updateTest(label){
    testLabel=label
    for(const b of document.querySelectorAll('button[onclick="TataMobile.check()"]')){
      b.textContent=label;b.disabled=probe
    }
  }
  async function check(){
    if(probe||voiceBusy||activeCall)return
    probe=true;updateTest('正在检测…')
    let ws
    try{
      if(!window.AudioWorkletNode||!navigator.mediaDevices?.getUserMedia)throw Error('请改用支持麦克风的 Safari')
      const duration=await new Promise((resolve,reject)=>{
        let sent=0, tick=0, frame
        const times=[]
        ws=new WebSocket(streamURL('check'));ws.binaryType='arraybuffer'
        const limit=setTimeout(()=>{ws.close();reject(Error('语音连接超时，请检查网络'))},9000)
        function send(){
          frame=crypto.getRandomValues(new Uint8Array(320));tick=performance.now()
          ws.send(frame)
        }
        ws.onopen=send
        ws.onmessage=e=>{
          if(!(e.data instanceof ArrayBuffer)||e.data.byteLength!==320||new Uint8Array(e.data).some((v,i)=>v!==frame[i])){
            clearTimeout(limit);reject(Error('音频测试数据不匹配'));return
          }
          times.push(performance.now()-tick)
          if(++sent<8){send();return}
          clearTimeout(limit);resolve(Math.round(times.sort((a,b)=>a-b)[4]))
        }
        ws.onclose=()=>{clearTimeout(limit);if(sent<8)reject(Error('语音连接中断，请刷新后再试'))}
      })
      testLabel='双向连接正常 · '+duration+' ms'
      toast('测试通过，不产生通话费用')
    }catch(e){testLabel='重新检查语音连接';toast(e.message)}
    finally{probe=false;ws?.close();updateTest(testLabel)}
  }

  function closeAudio(){
    const a=audio
    audio=null
    if(!a)return
    clearTimeout(a.timeout)
    if(a.socket){a.socket.onclose=null;a.socket.close()}
    if(a.node){a.node.port.onmessage=null;a.node.disconnect()}
    a.source?.disconnect()
    for(const t of a.input?.getTracks()||[])t.stop()
    a.wake?.release().catch(()=>{})
    a.context.close().catch(()=>{})
  }
  async function openAudio(){
    closeAudio()
    const Context=window.AudioContext||window.webkitAudioContext
    if(!Context||!window.AudioWorkletNode||!navigator.mediaDevices?.getUserMedia)throw Error('请使用支持麦克风的 Safari')
    const a=audio={context:new Context({latencyHint:'interactive'}),rx:0,tx:0}
    const start=a.context.resume()
    const microphone=navigator.mediaDevices.getUserMedia({
      audio:{channelCount:1,echoCancellation:true,noiseSuppression:true,autoGainControl:true},video:false
    }).then(input=>{
      if(audio!==a){input.getTracks().forEach(t=>t.stop());throw Error('已取消语音连接')}
      a.input=input
    })
    await Promise.all([start,microphone,a.context.audioWorklet.addModule(base+'/phone-audio.js?v=190')])
    if(audio!==a)throw Error('语音连接已取消')
    mic=a.input
    a.source=a.context.createMediaStreamSource(mic)
    a.node=new AudioWorkletNode(a.context,'tata-telephone',{numberOfInputs:1,numberOfOutputs:1,outputChannelCount:[1]})
    const low=a.context.createBiquadFilter()
    low.type='lowpass';low.frequency.value=3500;low.Q.value=-3
    a.source.connect(low).connect(a.node).connect(a.context.destination)
    await new Promise((resolve,reject)=>{
      const socket=a.socket=new WebSocket(streamURL('stream'))
      socket.binaryType='arraybuffer'
      a.timeout=setTimeout(()=>reject(Error('语音连接超时，请先运行语音检测')),10000)
      socket.onclose=()=>{
        if(audio!==a)return
        if(!a.ready){reject(Error('语音通道未建立，请确认登录和通话开关'));return}
        if(activeCall)toast('语音连接已断开')
        closeAudio()
      }
      socket.onmessage=e=>{
        if(audio!==a)return
        if(typeof e.data==='string'){
          try{
            const v=JSON.parse(e.data)
            if(!/^[a-f0-9]{32}$/.test(v.id)||v.encoding!=='pcm_s16le'||v.rate!==8000||v.samples!==160)throw Error()
            session=v.id
          }catch{reject(Error('手机语音格式不匹配'))}
        }else if(e.data.byteLength===320){
          a.node.port.postMessage(e.data,[e.data]);a.rx++
          if(!a.ready&&session&&a.rx>=4&&a.tx>=4&&a.context.state==='running'){
            a.ready=true;clearTimeout(a.timeout);resolve()
          }
        }
      }
      a.node.port.onmessage=e=>{
        if(audio===a&&socket.readyState===WebSocket.OPEN&&socket.bufferedAmount<3840){
          socket.send(e.data);a.tx++
        }
      }
    })
    for(let i=0;i<18;i++){
      if(audio!==a)break
      if((await api('calls/media/'+session)).ready){
        if(navigator.wakeLock)navigator.wakeLock.request('screen').then(w=>{if(audio===a)a.wake=w;else w.release()}).catch(()=>{})
        return
      }
      await sleepVoice(120)
    }
    throw Error('未确认双向语音，已取消拨号')
  }
  document.addEventListener('visibilitychange',()=>{
    if(!document.hidden&&!locked&&token){
      if(audio?.context.state==='suspended')audio.context.resume().catch(()=>{})
      sync();checkCall()
    }
  })
  window.addEventListener('pageshow',event=>{if(event.persisted)location.reload()})
  return {ready,navigate,resumeNavigation,get nativeID(){return nativeID},systemCall,ringing,preferences,togglePush,testPush,base,login,expired,pair,check,actions,callHelp,signOut,openAudio,closeAudio,changed,get locked(){return locked}}
})()
