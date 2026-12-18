let rtc=null,mic=null,session='',activeCall=null,voiceBusy=false,checking=false,digits='',connecting='',silenced=false,previous='',lastCheck=0
const speaker=document.createElement('audio')
speaker.autoplay=true;speaker.playsInline=true;document.body.appendChild(speaker)
const callBar=document.createElement('div')
callBar.className='call-bar'
document.body.appendChild(callBar)
callBar.setAttribute('aria-label','通话控制')
let ringAudio=null,ringTimer=0,mutedRing='',quietUntil=0
function stopRinging(){
 clearInterval(ringTimer);ringTimer=0
 if(ringAudio){ringAudio.close().catch(()=>{});ringAudio=null}
}
function updateRinging(){
 const x=activeCall
 if((x && window.TataMobile?.nativeID===x.id)||!token||!online||!p.enabled||x?.status!=='ringing'||x.id===mutedRing||connecting||Date.now()<quietUntil||Date.now()-lastCheck>4000){
  stopRinging();return
 }
 if(ringTimer)return
 const Audio=window.AudioContext||window.webkitAudioContext
 if(!Audio)return
 try{
  const ctx=ringAudio=new Audio()
  const chime=()=>{
   if(!token||!online||activeCall?.id!==x.id||activeCall?.status!=='ringing'||Date.now()-lastCheck>4000)return stopRinging()
   for(const [delay,hz] of [[0,554],[.24,740]]){
    const at=ctx.currentTime+delay,tone=ctx.createOscillator(),gain=ctx.createGain()
    tone.frequency.value=hz
    gain.gain.setValueAtTime(0,at)
    gain.gain.linearRampToValueAtTime(.075,at+.025)
    gain.gain.exponentialRampToValueAtTime(.0001,at+.43)
    tone.connect(gain);gain.connect(ctx.destination);tone.start(at);tone.stop(at+.45)
   }
  }
  ctx.resume().catch(()=>{})
  chime();ringTimer=setInterval(chime,3000)
 }catch(e){stopRinging()}
}
function toggleRinger(){
 if(activeCall?.status!=='ringing')return
 mutedRing=mutedRing===activeCall.id?'':activeCall.id
 showActive()
}
const phases={preparing:'准备拨号',dialing:'正在拨号',answering:'正在接听',connecting:'等待接通',alerting:'对方响铃',ringing:'中国联通来电',connected:'通话中',missed:'未接来电',blocked:'已拦截',ended:'已结束'}
const reasons={modem_rejected:'模块拒绝呼叫',port_error:'无法打开音频端口',local_hangup:'已挂断',remote_end:'对方结束或线路未接通',media_lost:'音频连接中断',pcm_io:'USB 音频中断',pcm_format:'音频格式不匹配',pcm_rejected:'模块拒绝开启音频',no_pcm:'未检测到 USB 音频',modem_fault:'模块通信异常',policy_disabled:'通话关闭',carrier_or_port:'运营商或音频端口未就绪',timeout:'呼叫超时',limit:'已达通话时限',rejected:'已拒绝',revoked:'授权已撤销',cancelled:'已取消'}
const rtcErrors={NOT_RINGING:'来电已由其他设备处理或已结束',NOT_CALL_OWNER:'请在正在通话的设备上挂断',QMI_OFFLINE:'QMI 接口未就绪',MEDIA_SETUP:'音频协商失败',MEDIA_NOT_READY:'麦克风或网络未就绪',CALLS_DISABLED:'请先开启通话',LINE_BUSY:'线路占用中',RATE_LIMIT:'请稍后再拨',INVALID_NUMBER:'请输入完整号码',VOICE_UNVERIFIED:'音频接口未就绪',EMERGENCY:'请用本地手机拨打紧急电话',NotAllowedError:'请在系统隐私设置中允许 TATA SIM 使用麦克风',NotFoundError:'找不到麦克风',CALL_ENDED:'通话已结束'}
function filterControl(){
 const on=!!p.contacts_only
 return '<div class="between line caller-filter"><div><b>仅允许联系人来电</b><p>'+
  (!online?'状态待确认':on?'已开启 · 陌生及隐藏号码自动拒接':'仅放行 TATA SIM 联系人 · 所有设备')+
  '</p></div><button class="switch '+(on?'on':'')+'" type="button" role="switch" aria-label="仅允许联系人来电" aria-checked="'+on+'" onclick="setCallerFilter(this)" '+(!online?'disabled':'')+'></button></div>'
}
async function setCallerFilter(button){
 const on=button.getAttribute('aria-checked')!=='true'
 if(on&&!c.length&&!confirm('TATA SIM 联系人为空，开启后将拒接所有来电。仍要开启吗？'))return
 button.disabled=true
 try{
  p=await api('calls/policy',{enabled:p.enabled,expected_version:p.version,contacts_only:on},'PUT')
  if(p.contacts_only!==on)throw Error()
  toast(on?'已开启来电过滤':'已关闭来电过滤')
 }catch(e){toast('未能更新，请确认开关状态后重试')}
 await sync()
 if(D.open&&D.querySelector('.caller-filter'))D.querySelector('.caller-filter').outerHTML=filterControl()
}
function controls(){return '<div class="between line"><div><b>通话功能</b><p>'+(!online?'状态待确认':p.enabled?(p.expires_at?'开启至 '+fmt(p.expires_at):'已开启'):'已关闭 · 短信独立运行')+'</p></div>'+B('','callPolicy()','switch '+(online&&p.enabled?'on':''))+'</div>'}
function callPolicy(){
 if(!online)return toast('网关离线')
 if(!s.voice_available&&!p.enabled)return toast('模块或音频端口尚未就绪')
 if(p.enabled){
  if(confirm(activeCall?'确认关闭通话并挂断当前电话？':'关闭通话并静默拒接来电？'))applyPolicy(false)
  return
 }
 if(D.open){D.close();D.removeAttribute('aria-labelledby')}
 modal('开启通话','<p class="gap">使用中国联通实体卡拨打和接听电话，运营商可能收取国际或漫游费用。</p><label>自动关闭</label><select id="voiceTime"><option value="15">15 分钟后</option><option value="30">30 分钟后</option><option value="60">60 分钟后</option><option value="0">手动关闭</option></select>'+B('开启通话','applyPolicy(true)','primary wide'))
}
async function applyPolicy(enabled){
 try{
 let x=await api('calls/policy',{enabled,auto_close_minutes:enabled?Number($('#voiceTime').value)||null:null,expected_version:p.version,hangup_active:!enabled},'PUT')
 p=x;D.close();go(2);await sync()
 }catch(e){D.close();toast(rtcErrors[e.message]||e.message);await sync()}
}
// Keep dialled digits in memory across gateway updates and appearance changes.
const dialGlyph=name=>{
 const paths={
  sim:'<path d="M8 2h9a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V5z"/><rect x="8" y="11" width="8" height="7" rx="1.3"/><path d="M12 11v7M8 14.5h8"/>',
  history:'<path d="M3 4v5h5M3 9a9 9 0 1 1 .68 7.05"/><path d="M12 7v5l3.5 2"/>',
  incoming:'<path d="M19 5 5 19M5 7v12h12"/>',
  outgoing:'<path d="M5 19 19 5M7 5h12v12"/>',
  missed:'<path d="m8.5 3 7 7m0-7-7 7M2 17q10-8 20 0l-2 4-5-2v-3H9v3l-5 2z"/>',
  search:'<circle cx="10.6" cy="10.6" r="6.9"/><path d="m16 16 5 5"/>',
  info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-9v.1"/>',
  plus:'<path d="M12 4v16M4 12h16"/>',
  pulse:'<path d="M2 12h5l3-8 4 16 3-8h5"/>'
 }
 return '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">'+paths[name]+'</svg>'
}
function dialInput(value){
 digits=value.slice(0,24)
 const field=$('#num')
 if(!field)return
 if(field.value!==digits)field.value=digits
 field.dataset.length=digits.length>17?'long':digits.length>13?'medium':'short'
 const contact=c.find(person=>person.peer===digits.replace(/[ ()-]/g,''))
 const label=$('.dial-contact')
 if(label)label.textContent=contact?.name||''
 const erase=$('.dial-erase')
 if(erase)erase.disabled=!digits
 const plus=$('.dial-plus')
 if(plus)plus.disabled=digits.includes('+')||digits.length>=24
}
function keyPress(x){
 if(activeCall?.status==='connected'&&x&&x!=='+'&&!activeCall.other_device&&window.TataMobile?.nativeID!==activeCall.id)
  return callOp('dtmf',{tone:x})
 if(activeCall||voiceBusy||!$('#num'))return
 if(x==='+')return dialInput(digits.startsWith('+')?digits:'+'+digits)
 dialInput(x?digits+x:digits.slice(0,-1))
}
let eraseTimer
function holdErase(event){
 if(!event.isPrimary||event.button!==0)return
 const original=digits
 clearTimeout(eraseTimer)
 eraseTimer=setTimeout(()=>{
  if(token&&page===2&&digits===original&&$('#num')&&!document.hidden&&!D.open&&!activeCall&&!voiceBusy)dialInput('')
 },550)
}
// Moving focus to the delete key blurs the previous control during pointerdown.
// Cancel on window blur, not when focus moves inside the page.
for(const event of ['pointerup','pointercancel','blur','pagehide'])window.addEventListener(event,()=>clearTimeout(eraseTimer),event.startsWith('pointer'))
function restoreDialer(){
 if(!$('#num'))return
 dialInput(digits)
 updateDialState()
}
function updateDialState(){
 const pane=$('.phone-grid')
 if(!pane)return
 const busy=!!(activeCall||connecting||voiceBusy)
 const state=busy?(activeCall?.status==='connected'&&!activeCall.other_device&&window.TataMobile?.nativeID!==activeCall.id?'tones':'busy'):'idle'
 const display=$('.dial-progress')
 if(display){
  const mode=activeCall?.status==='ringing'?'ringing':activeCall?.status==='connected'?'connected':'calling'
  if(display.dataset.mode!==mode)display.dataset.mode=mode
 }
 if(pane.dataset.state===state)return
 pane.dataset.state=state
 const input=$('#num')
 if(input)input.readOnly=busy
 for(const key of pane.querySelectorAll('.dial-key'))key.disabled=state==='busy'
 for(const tool of pane.querySelectorAll('.history-link,.open-line'))tool.disabled=busy
}
function callOutcome(x){
 if(x.status==='blocked'||x.status==='missed')return phases[x.status]
 if(x.status!=='ended')return phases[x.status]||'状态未知'
 if(x.reason==='modem_rejected'&&x.route==='qmi')return 'QMI 未接通'
 if(x.reason==='modem_rejected')return x.failure_step==='answer'?'接听失败 · 模块拒绝':'拨号失败 · 模块拒绝'
 if(x.answered_at&&['local_hangup','remote_end'].includes(x.reason)){
   return '已接通 · '+(x.duration?x.duration+' 秒':'不足 1 秒')
 }
 if(!x.answered_at&&!x.duration&&x.direction==='out'){
   if(x.reason==='remote_end')return '未接通 · 线路结束'
   if(x.reason==='local_hangup'||x.reason==='cancelled')return '已取消拨号'
   return '未接通 · '+(reasons[x.reason]||'原因未知')
 }
 return (reasons[x.reason]||'已结束')+(x.duration?' · '+x.duration+' 秒':'')
}
function qmiDetail(x){
 if(x.route!=='qmi')return ''
 if(x.answered_at&&!x.response)return '拨号接口 QMI Voice'
 const response=x.response||''
 const stage=response.endsWith(' dial auto')?'发起呼叫（模组自动选路）':response.endsWith(' list')?'查询通话列表':x.failure_step==='qmi_dial'?'拨号阶段':'通话状态'
 return 'QMI Voice · '+stage+(/^QMI code 13(?: |$)/.test(response)?' · 模组未找到可用网络。LTE 数据在线时也可能出现此错误。':'')
}
function pastCalls(){
 return calls.filter(x=>(!activeCall||x.id!==activeCall.id)&&!['ringing','preparing','dialing','answering','connecting','alerting','connected'].includes(x.status))
}
function callDay(when){
 const date=new Date(when),today=new Date(),yesterday=new Date()
 yesterday.setDate(today.getDate()-1)
 if(date.toDateString()===today.toDateString())return '今天'
 if(date.toDateString()===yesterday.toDateString())return '昨天'
 return date.toLocaleDateString('zh-CN',{year:date.getFullYear()!==today.getFullYear()?'numeric':undefined,month:'long',day:'numeric'})
}
function callTime(when){
 return new Date(when).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hourCycle:'h23'})
}
function durationText(x){
 const n=Math.max(0,Math.floor(Number(x.duration)||0))
 if(!n)return '不足 1 秒'
 const pieces=[Math.floor(n/60),n%60].map(t=>String(t).padStart(2,'0'))
 return pieces.join(':')
}
function historyLink(){
 const rows=pastCalls(),missed=rows.filter(x=>x.status==='missed').length
 const hint=rows.length?'最近'+(rows[0].direction==='out'?'呼出':'来电')+' · '+callDay(rows[0].at)+' '+callTime(rows[0].at):'暂无通话记录'
 return '<button type="button" class="card history-link" aria-haspopup="dialog" onclick="openHistory()">'+
  '<span class="log-icon">'+dialGlyph('history')+'</span><span class="history-caption"><b>通话记录</b><small>'+E(hint)+'</small></span>'+
  (missed?'<span class="missed-tag">'+missed+' 通未接</span>':'')+I('chevron-right')+'</button>'
}
function callRow(x,i){
 const missed=x.status==='missed',out=x.direction==='out'
 const answered=!!(x.answered_at||x.duration),failed=x.status==='ended'&&!answered&&out
 const kind=missed?'missed':out?'outgoing':'incoming'
 const direction=out?'呼出':'呼入'
 const brief=missed?'未接来电':x.status==='blocked'?'已拦截':x.reason==='rejected'?'已拒绝':
  answered?direction+' · '+durationText(x):failed?direction+' · '+(x.reason==='cancelled'||x.reason==='local_hangup'?'已取消':'未接通'):callOutcome(x)
 const peer=String(x.peer||'未知号码'),name=nameOf(peer)||peer
 const canFill=/^\+?\d{3,15}$/.test(peer.replace(/[ ()-]/g,''))
 const audio=x.answered_at&&Number.isInteger(x.rx)&&Number.isInteger(x.tx)
   ?'USB 音频 · 接收 '+x.rx+' 帧 · 发送 '+x.tx+' 帧':''
 const end=x.answered_at&&['local_hangup','remote_end'].includes(x.reason)
   ?(x.reason==='local_hangup'?'本机挂断':'远端或线路结束通话'):''
 const detail=[audio,end,qmiDetail(x),x.response?'模块返回 '+x.response:'',x.cause?'网络报告（可能为历史值） '+x.cause.replace(/^\+CEER:\s*/,''):''].filter(Boolean).map(E).join('<br>')
 const number=E(peer),label=E(name)
 return '<article class="log-row '+kind+'"><div class="log-line"><button class="log-pick" '+(canFill?'data-pick="'+i+'"':'data-info="'+i+'"')+
  ' aria-label="'+(canFill?'填入拨号盘 ':'查看详情 ')+label+'"><span class="log-icon">'+dialGlyph(kind)+'</span>'+
  '<span class="log-label"><b>'+label+'</b><small>'+E(brief)+'</small></span><time>'+E(callTime(x.at))+'</time></button>'+
  '<button class="log-info" data-info="'+i+'" aria-label="查看 '+label+' 的通话详情" aria-expanded="false" aria-controls="log-detail-'+i+'">'+dialGlyph('info')+'</button></div>'+
  '<div class="log-detail" id="log-detail-'+i+'" hidden><b>'+number+'</b><p>'+E(fmt(x.at))+' · '+direction+' · '+E(callOutcome(x))+'</p>'+
  (detail?'<details><summary>诊断详情</summary>'+detail+'</details>':'')+'</div></article>'
}
function openHistory(){
 if(D.open||activeCall||voiceBusy||!token||page!==2)return
 const history=pastCalls()
 let filter='all',limit=30
 const tabs=[['all','全部'],['missed','未接'],['in','呼入'],['out','呼出']]
 D.innerHTML='<section class="log-panel"><div class="sheet-head"><h2 id="log-title" tabindex="-1" autofocus>通话记录</h2>'+
  '<button aria-label="关闭通话记录" class="sheet-close">'+I('x')+'</button></div>'+
  '<div class="log-search">'+dialGlyph('search')+'<input id="log-search" type="search" autocomplete="off" aria-label="搜索联系人或号码" placeholder="搜索联系人或号码"></div>'+
  '<div class="log-tabs" role="group" aria-label="筛选通话">'+tabs.map(([id,txt])=>'<button data-log="'+id+'">'+txt+'</button>').join('')+
  '</div><div id="log-list" class="log-list" tabindex="0" aria-label="通话记录列表"></div>'+
  '<small class="log-tip">轻点记录填入号码，确认后才会拨出</small></section>'
 const panel=D.querySelector('.log-panel'),list=panel.querySelector('#log-list'),input=panel.querySelector('input')
 function draw(append=false){
  const query=input.value.toLowerCase().replace(/[\s()-]/g,'')
  let total=0,day='',html=''
  if(!append){limit=30;list.scrollTop=0}
  const previous=append?limit-30:0
  for(const [i,x] of history.entries()){
   if(filter!=='all'&&(filter==='missed'?x.status!=='missed':x.direction!==filter))continue
   if(query&&![x.peer,nameOf(x.peer)].some(v=>String(v||'').toLowerCase().replace(/[\s()-]/g,'').includes(query)))continue
   if(++total>limit)break
   const heading=callDay(x.at)
   if(total>previous){
    if(day!==heading)html+='<h3>'+E(heading)+'</h3>'
    html+=callRow(x,i)
   }
   day=heading
  }
  if(total>limit)html+='<button class="log-more link">显示更多</button>'
  if(append){
   list.querySelector('.log-more')?.remove()
   list.insertAdjacentHTML('beforeend',html)
  }else list.innerHTML=html||'<div class="log-empty">'+dialGlyph('history')+'<b>'+(query?'没有匹配的通话':filter==='missed'?'暂无未接来电':'暂无通话记录')+'</b></div>'
  panel.querySelectorAll('[data-log]').forEach(tab=>tab.setAttribute('aria-pressed',String(tab.dataset.log===filter)))
 }
 input.addEventListener('input',()=>draw())
 panel.addEventListener('click',event=>{
  const btn=event.target.closest('button')
  if(!btn)return
  const {log,info,pick}=btn.dataset
  if(btn.classList.contains('sheet-close'))return D.close()
  if(log){filter=log;draw();return}
  if(btn.classList.contains('log-more')){limit+=30;draw(true);return}
  if(info!==undefined){
   const box=list.querySelector('#log-detail-'+info)
   box.hidden=!box.hidden
   btn.closest('.log-line').querySelector('.log-info').setAttribute('aria-expanded',String(!box.hidden))
   if(!box.hidden)box.scrollIntoView({block:'nearest'})
   return
  }
  if(pick!==undefined&&!activeCall&&!voiceBusy&&page===2&&token){
   const number=String(history[Number(pick)]?.peer||'').replace(/[ ()-]/g,'')
   if(!/^\+?\d{3,15}$/.test(number))return
   D.close();dialInput(number);window.scrollTo(0,0)
  }
 })
 draw()
 showPhoneSheet('log-title')
}
function showPhoneSheet(titleID){
 const head=D.querySelector('.sheet-head')
 let startY=null
 const reset=()=>{
  startY=null
  D.style.removeProperty('transform')
 }
 head.addEventListener('pointerdown',e=>{
  if(!e.isPrimary||e.button!==0||e.target.closest('button')||!matchMedia('(max-width:850px)').matches)return
  startY=e.clientY
  head.setPointerCapture(e.pointerId)
 })
 head.addEventListener('pointermove',e=>{
  if(startY!==null&&e.isPrimary)D.style.transform='translateY('+Math.max(0,e.clientY-startY)+'px)'
 })
 head.addEventListener('pointerup',e=>{
  if(startY!==null&&e.isPrimary&&e.clientY-startY>66)D.close()
  reset()
 })
 head.addEventListener('lostpointercapture',reset)
 head.addEventListener('pointercancel',reset)
 D.setAttribute('aria-labelledby',titleID)
 D.showModal()
}
D.addEventListener('close',()=>{
 if(D.open)return
 D.style.removeProperty('transform')
 D.removeAttribute('aria-labelledby')
 if(D.querySelector('.log-panel,.line-panel'))D.replaceChildren()
})
D.addEventListener('click',event=>{
 if(event.target!==D||!D.querySelector('.log-panel,.line-panel'))return
 const b=D.getBoundingClientRect()
 if(event.clientY<b.top||event.clientY>b.bottom||event.clientX<b.left||event.clientX>b.right)D.close()
})
function voiceWarning(r){
 if(!r?.lte||Date.now()/1000-r.checked>150)return ''
 if(/nonvolte/i.test(r.profile))return '当前 LTE 配置未启用 VoLTE'
 if(r.lte_voice_domain==='none')return 'LTE 已联网，模组暂无可用语音路径'
 if(r.ims_pdp===false&&r.ims_voice==='available')return 'IMS 数据连接中断，正在等待状态更新'
 if(r.ims_registration==='not-registered')return 'IMS 未注册，暂时无法使用 VoLTE'
 if(r.ims_voice==='unavailable')return r.ims_registration==='registered'?'IMS 已注册，语音服务不可用':'IMS 语音服务不可用'
 return ''
}
function usbAudioEvidence(){
 if(!s.voice_available)return '不可用'
 const completed=calls.find(x=>x.answered_at&&x.rx>0&&x.tx>0)
 return completed?'USB PCM · 最近双向传输 '+fmt(completed.answered_at):'USB PCM · 等待通话验证'
}
function recentVoice(){
 const incoming=activeCall?.direction==='in'?activeCall:calls.find(x=>x.direction==='in'||x.status==='blocked')
 const outgoing=calls.find(x=>x.direction==='out'&&x.answered_at)
 const received=incoming?'最近来电 '+fmt(incoming.at)+' · '+callOutcome(incoming):'近期记录中暂无来电'
 const dialed=outgoing?'最近呼出接通 '+fmt(outgoing.answered_at):'近期无已接通的外呼'
 return '<p class="gap">'+E(dialed)+'<br>'+E(received)+'</p>'
}
function radioNote(){
 const r=s.radio
 if(!online||!s.online)return '<p class="gap">模块离线，暂时无法拨号。</p>'
 if(!r?.profile||Date.now()/1000-r.checked>150)return '<p class="gap">等待更新语音注册状态。</p>'
 const warning=voiceWarning(r)
 const ready=!warning&&r.lte&&r.ims_registration==='registered'&&r.ims_voice==='available'
 const verified=ready&&r.lte_voice_domain==='ims'&&r.ims_pdp===true
 const domain=({none:'NO_VOICE',ims:'IMS', '1x':'1x','3gpp':'3GPP'})[r.lte_voice_domain]||'待确认'
 const data=r.ims_pdp===true?'已连接':r.ims_pdp===false?'未连接':'待确认'
 const line='IMS 数据'+data+' · LTE 语音域 '+E(domain)
 const label=warning||(verified?'VoLTE 语音已就绪':ready?'IMS 已注册，语音服务可用':'语音注册待验证')
 const disconnected=warning&&r.ims_pdp===false
 const noVoice=r.lte_voice_domain==='none'
 const tip=noVoice?((r.ims_advertised?'网络报告支持 IMS 语音。':'')+(r.ims_registration==='registered'?'IMS 已注册。':'')+'请暂停重拨，等待语音服务可用。'):disconnected?(Number.isInteger(r.ims_pdp_error)?'PDP 错误码 '+r.ims_pdp_error+(r.ims_pdp_error===0?'（原因未细分）':'')+'。':'')+'请暂停重拨。':warning?'请等待语音服务恢复再拨。':ready?(p.enabled?'':'通话已关闭，网关将尝试拒接来电。'):'通话开关只控制拨号和接听权限。'
 return '<div class="code"><b class="'+(warning?'radio-warning':verified?'radio-ready':'')+'">'+label+'</b><p class="gap">'+E(s.operator||'当前网络')+' · '+E(r.profile)+'</p><p>'+line+'</p><small>检测于 '+fmt(r.checked*1000)+'</small>'+recentVoice()+(tip?'<p>'+tip+'</p>':'')+'</div>'
}
function phoneSettings(){
 return controls()+filterControl()+radioNote()+(window.TataMobile?'<div class="dial-advice">'+TataMobile.callHelp('tips')+
   '<p>检查语音连接只传输测试数据，不打开麦克风，也不拨号。</p></div>':s.qmi_voice&&p.enabled&&!activeCall?
   '<div class="gap">'+B('QMI 试拨（自动选路）',"closeLineAndDial()",'wide secondary')+'<p class="gap">由模组选择语音方式，仅拨一次。失败后不会自动重拨。</p></div>':'')
}
function closeLineAndDial(){
 if(D.open)D.close()
 connectCall(false,'qmi')
}
function phoneOptions(){
 if(D.open||activeCall||voiceBusy||!token||page!==2)return
 D.innerHTML='<section class="line-panel"><div class="sheet-head"><h2 id="line-title" tabindex="-1" autofocus>通话设置</h2>'+
  '<button aria-label="关闭通话设置" class="sheet-close" onclick="D.close()">'+I('x')+'</button></div>'+
  '<div class="line-data">'+phoneSettings()+'</div></section>'
 const toggle=D.querySelector('.switch')
 toggle.setAttribute('role','switch')
 toggle.setAttribute('aria-label','通话功能')
 toggle.setAttribute('aria-checked',String(!!(online&&p.enabled)))
 showPhoneSheet('line-title')
}
function phoneView(){
 const off=!online||!s.online
 const status=off?'模块离线':!p.enabled?'通话已关闭':!s.voice_available?'音频未就绪':voiceWarning(s.radio)
 const sim=status||['中国联通',s.operator].filter(Boolean).join(' · ')
 const action=!off&&!p.enabled?'开启通话':'通过中国联通拨号'
 const keys=[...'123456789*0#'].map((key,i)=>{
  const hint=['','ABC','DEF','GHI','JKL','MNO','PQRS','TUV','WXYZ','','',''][i]
  return '<button type="button" class="dial-key" aria-label="'+key+'" onclick="keyPress(\''+key+'\')">'+
   '<span>'+key+'</span>'+(i<9?'<small aria-hidden="true">'+hint+'</small>':'')+'</button>'
 }).join('')
 return '<div class="grid phone-grid"><section class="card dialer" aria-label="拨号盘">'+
  '<div class="dial-progress" aria-hidden="true"><span>'+I('phone')+'</span></div>'+
  '<div class="dial-display"><input id="num" type="tel" dir="ltr" aria-label="拨号号码" placeholder="输入号码" maxlength="24" inputmode="tel" autocomplete="off" value="'+E(digits)+'" oninput="dialInput(this.value)">'+
  '<div class="dial-caption"><span class="dial-contact"></span><span class="dial-carrier '+(status?'dial-warning':'')+'">'+dialGlyph('sim')+E(sim)+'</span></div></div>'+
  '<div class="dial-pad">'+keys+
  '<button type="button" aria-label="输入国际区号加号" class="dial-plus" onclick="keyPress(\'+\')">'+dialGlyph('plus')+'</button>'+
  '<button type="button" class="dial-go" aria-label="'+action+'" title="'+action+'" onclick="'+(p.enabled?'connectCall()':'callPolicy()')+'" '+(off?'disabled':'')+'>'+I('phone')+'</button>'+
  '<button type="button" class="dial-erase" aria-label="删除一位" title="长按清空" onpointerdown="holdErase(event)" onpointerleave="clearTimeout(eraseTimer)" onclick="keyPress(\'\')">'+I('delete')+'</button></div>'+
  '<p class="dial-fees">漫游通话可能收费，紧急电话请用本地手机。</p>'+
  '<p class="tone-hint">通话中可使用数字键发送按键音</p></section>'+
  '<div class="phone-side">'+historyLink()+
  '<div class="dial-tools"><button class="open-line" aria-haspopup="dialog" onclick="phoneOptions()">'+I('settings')+'通话设置</button>'+
  (window.TataMobile?'<span class="dial-test">'+TataMobile.callHelp('quick')+'</span>':'')+'</div>'+
  '<section class="card line-data desktop-line">'+phoneSettings()+'</section></div></div>'
}
function disposeAudio(){
 window.TataMobile?.closeAudio()
 if(mic)mic.getTracks().forEach(t=>t.stop())
 if(rtc)rtc.close()
 rtc=null;mic=null;session='';silenced=false;speaker.srcObject=null
}
const sleepVoice=n=>new Promise(r=>setTimeout(r,n))
async function prepareMedia(){
 if(window.TataMobile)return TataMobile.openAudio()
 if(!navigator.mediaDevices?.getUserMedia||!window.RTCPeerConnection)throw Error('当前客户端不支持麦克风，请更新应用')
 mic=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true},video:false})
 rtc=new RTCPeerConnection({iceServers:[]})
 rtc.ontrack=e=>{speaker.srcObject=new MediaStream([e.track]);speaker.play().catch(()=>toast('请点通话卡片中的播放声音'))}
 rtc.addTrack(mic.getAudioTracks()[0],mic)
 await rtc.setLocalDescription(await rtc.createOffer())
 for(let i=0;i<40&&rtc.iceGatheringState!='complete';i++)await sleepVoice(50)
 let answer=await api('calls/media/offer',{sdp:rtc.localDescription.sdp})
 session=answer.id
 await rtc.setRemoteDescription({sdp:answer.sdp,type:answer.type})
 for(let i=0;i<55;i++){
  if(rtc.connectionState=='connected'&&(await api('calls/media/'+session)).ready)return
  await sleepVoice(150)
 }
 throw Error('音频连接超时，请检查局域网与麦克风')
}
async function connectCall(incoming=false,route='at'){
 if(voiceBusy||!online||!p.enabled||(!incoming&&activeCall))return
 if(incoming&&activeCall?.audio_ready===false)return toast('正在等待 USB 音频恢复')
 let number=digits.replace(/[ ()-]/g,''),id=activeCall?.id
 if(!incoming&&number.startsWith('+1')&&!/^\+1[2-9]\d{2}[2-9]\d{6}$/.test(number))return alert('北美号码请填写 +1 和 10 位号码，检查是否重复输入了 1。')
 if(!incoming&&!/^[+]?[0-9]{7,15}$/.test(number))return toast('请输入完整电话号码，国际号码请带国家代码')
 const warning=voiceWarning(s.radio)
 if(!incoming&&warning&&!confirm(warning+'。仍要继续尝试吗？'))return
 if(!confirm(incoming?'通过中国联通接听？可能产生漫游费用。':(route==='qmi'?'确认通过 QMI 自动选路，使用联通卡试拨一次 ':'确认使用中国联通实体 SIM 呼叫 ')+number+'？可能产生国际及漫游费用。'))return
 voiceBusy=true;connecting='正在检查麦克风与音频连接';showActive()
 try{
  await prepareMedia()
  if(incoming&&activeCall?.id!=id)throw Error('来电已结束')
  activeCall=await api(incoming?'calls/'+id+'/answer':'calls/dial',{session,confirmed:true,number,route})
  lastCheck=Date.now()
 }catch(e){disposeAudio();alert(rtcErrors[e.name]||rtcErrors[e.message]||e.message)}
 finally{voiceBusy=false;connecting='';showActive();render()}
}
async function callOp(op,data={}){
 if(!activeCall||activeCall.other_device)return
 if(op==='reject'){quietUntil=Date.now()+1500;stopRinging()}
 try{await api('calls/'+activeCall.id+'/'+op,data)}catch(e){toast(rtcErrors[e.message]||'未确认挂断，请检查网关')}
 if(op=='hangup'||op=='reject')disposeAudio()
 await checkCall()
}
function toggleMic(){if(!mic)return;silenced=!silenced;mic.getAudioTracks()[0].enabled=!silenced;showActive()}
function showActive(){
 updateDialState()
 let x=activeCall
 updateRinging()
 if(!x&&!connecting){callBar.innerHTML='';return}
 let time=x?.answered_at?Math.max(0,Math.floor((Date.now()-Date.parse(x.answered_at))/1000)):0
 let audio=x?.status=='connected'?' · '+time+' 秒 · '+(x.rx&&x.tx?'双向音频流已建立':'检查 USB 音频中'):''
 if(x?.other_device){
  const status=x.status==='answering'?'另一台设备正在接听':x.status==='connected'?'另一台设备正在通话':'另一台设备正在使用线路'
  callBar.innerHTML='<div class="card"><b>'+E(nameOf(x.peer))+'</b><p>'+status+audio+'</p></div>'
  return
 }
 if(x && window.TataMobile?.nativeID===x.id){
  callBar.innerHTML='<div class="card"><b>'+E(nameOf(x.peer))+'</b><p>'+E(phases[x.status]||'来电')+audio+' · 请使用 iPhone 系统通话界面</p></div>'
  return
 }
 const ringing=x?.status=='ringing'
 if(ringing&&!connecting){
  if(x.audio_ready===false)audio=' · 正在等待 USB 音频恢复'
  else if(x.answer_error==='port_error')audio=' · 音频打开失败，来电仍在，可重新接听'
 }
 const answer=ringing&&x.audio_ready!==false?B('接听','connectCall(true)','primary'):''
 let buttons=connecting?'':(ringing?answer+B(mutedRing===x.id?'恢复铃声':'静音铃声','toggleRinger()','secondary'):mic?B(silenced?'取消静音':'静音','toggleMic()','secondary'):'')+(speaker.srcObject&&speaker.paused?B('播放声音','speaker.play()','link'):'')+B(ringing?'拒绝':'挂断',ringing?"callOp('reject')":"callOp('hangup')",'red secondary')
 callBar.innerHTML='<div class="card"><b>'+E(x?nameOf(x.peer):digits)+'</b><p>'+E(connecting||phases[x?.status]||'连接中')+audio+'</p><div class="row gap">'+buttons+'</div></div>'
}
async function checkCall(){
 if(window.TataMobile&&document.hidden&&!activeCall)return
 if(checking||!token||voiceBusy||(!p.enabled&&!activeCall))return
 checking=true
 try{
  let x=await api('calls/active')
  if(voiceBusy)return
  lastCheck=Date.now()
  let changed=x?.id!=activeCall?.id
  const ended=!x&&activeCall?.id
  if(changed){stopRinging();quietUntil=0;if(activeCall)disposeAudio()}
  if(x?.status=='ringing'&&(changed||activeCall?.status!=='ringing')){
   window.TataMobile?.ringing?.(x.id)
   if(!changed&&session)disposeAudio()
   if(D.open&&$('#to')&&$('#body'))draftSave()
   else D.close()
   go(2)
  }
  activeCall=x;showActive();if(changed)await sync()
  if(ended){window.TataMobile?.resumeNavigation?.();const result=calls.find(v=>v.id===ended);toast(result?callOutcome(result):'通话已结束')}
 }catch(e){if(activeCall&&Date.now()-lastCheck>7500){stopRinging();disposeAudio();toast('与网关失去连接，正在等待挂断确认')}}
 finally{checking=false}
}
setInterval(checkCall,650)
window.addEventListener('pagehide',()=>{stopRinging();if(activeCall&&session&&!activeCall.other_device&&activeCall.status!=='ringing')fetch((window.TataMobile?.base||'')+'/api/v1/calls/'+activeCall.id+'/hangup',{method:'POST',keepalive:true,headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:'{}'}).catch(()=>{});disposeAudio()})
