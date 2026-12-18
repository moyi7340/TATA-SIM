// Message UI shared by the paired WebView, Safari and the Mac client.
// No recipient, message text, or draft is placed in a URL or in localStorage.
window.Texting=(()=>{
  'use strict'
  const main=$('main'), phoneSize=matchMedia('(max-width:850px)')
  const paths={
    search:'<circle cx="10" cy="10" r="6.7"/><path d="m15 15 5.7 5.7"/>',
    more:'<circle cx="12" cy="12" r="9.3"/><path stroke-width="3" d="M7.5 12h.03M12 12h.03M16.5 12h.03"/>',
    person:'<g fill="currentColor" stroke="none"><circle cx="12" cy="8" r="4.2"/><path d="M3 21v-1c0-7.9 18-7.9 18 0v1z"/></g>',
    up:'<path d="M12 20V4m-7 7 7-7 7 7" stroke-width="2.8"/>',
    plus:'<path d="M12 4v16M4 12h16"/>',
    pin:'<path d="m14 3 7 7-2 1-2.5-.5-4 4 .5 3-1 2L4.5 12l2-1 3 .5 4-4L13 5zM3 21l5-5"/>',
    archive:'<path d="M4 8v11q0 2 2 2h12q2 0 2-2V8M3 4h18v4H3zM10 12h4"/>',
    mark:'<path d="m3 12 5 5L20 5M13 17l2 2 7-8"/>',
    forward:'<path d="m14 4 8 8-8 8v-5c-5 0-9 1-12 5 1-9 5-11 12-11z"/>',
    add:'<circle cx="12" cy="12" r="9.4"/><path d="M12 7v10M7 12h10"/>',
    down:'<path d="M6 9l6 6 6-6"/>',
    alert:'<circle cx="12" cy="12" r="9"/><path d="M12 7v6m0 4v.1"/>',
    network:'<path d="M4 8c4-4 12-4 16 0M7 12c3-3 7-3 10 0m-7 4q2-2 4 0M12 20h.01"/>'
  }
  const icon=name=>paths[name]?'<svg aria-hidden="true" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.9" viewBox="0 0 24 24">'+paths[name]+'</svg>':I(name)
  const command=(action,svg,label,extra='',data='')=>'<button type="button" class="msg-icon '+extra+'" data-action="'+action+'" aria-label="'+E(label)+'" title="'+E(label)+'" '+data+'>'+icon(svg)+'</button>'
  const clean=value=>String(value??'').replace(/[\s()（）.\u200e\u200f\u2010\u2011-]/g,'')
  const address=value=>/^\+?[0-9]{3,15}$/.test(clean(value))
  const texts={received:'已收到',queued:'排队中',sending:'发送中',submitted:'已提交 · 未确认送达',failed:'发送失败',unknown:'发送状态未知'}
  const compactDate=value=>{
    const d=new Date(value), now=new Date(), last=new Date()
    last.setDate(last.getDate()-1)
    if(d.toDateString()===now.toDateString())return callTime(value)
    if(d.toDateString()===last.toDateString())return '昨天'
    return d.toLocaleDateString('zh-CN',{month:'numeric',day:'numeric',year:d.getFullYear()===now.getFullYear()?undefined:'numeric'})
  }
  function avatar(number){
    const who=c.find(contact=>contact.peer===number),name=who?.name?.trim()||''
    const hash=Array.from(number).reduce((k,ch)=>(k*31+ch.codePointAt(0))>>>0,0)
    const service=/^[0-9]{3,7}$/.test(number)
    let label=''
    if(name){
      const words=name.split(/\s+/)
      label=words.length>1?[...words[0]][0]+[...words.at(-1)][0]:[...name].slice(0,/^[A-Za-z]/.test(name)?1:2).join('')
    }
    const style=name?hash%6:service?'service':'anon'
    return '<span class="msg-avatar av-'+style+'" aria-hidden="true">'+(photoHTML(who)||(label?E(label.toUpperCase()):icon(service?'message-square-text':'person')))+'</span>'
  }

  // Count actual septets and UTF-16 code units. A two-unit character may not
  // straddle the concatenation header between two carrier segments.
  const standard=new Set(Array.from('@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !"#¤%&\'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà'))
  const escaped=new Set(Array.from('\f^{}\\[~]|€'))
  function measure(body){
    const chars=Array.from(body)
    const gsm=chars.every(ch=>standard.has(ch)||escaped.has(ch))
    const sizes=chars.map(ch=>gsm?(escaped.has(ch)?2:1):ch.length)
    const units=sizes.reduce((n,v)=>n+v,0)
    const single=gsm?160:70,multi=gsm?153:67
    let parts=body?1:0,used=0
    if(units>single){
      for(const n of sizes){
        if(used+n>multi){parts++;used=0}
        used+=n
      }
    }
    return {parts,units,length:chars.length,encoding:gsm?'GSM-7':'UCS-2'}
  }
  const pending=new Set()
  let drafts=new Map(),newDraft=null,more=[],finished=false,loading=false,epoch=0
  let selected='',target='',held=null,swipe=null,pointerTimer,skipClick=false,readTimer=0,readError=0
  let freshOpen=false,previousScroll=0,contactTicket='',prefsVersion=-1
  const saving=new Set()
  function readStore(key,otherwise){
    try{return JSON.parse(sessionStorage.getItem(key))||otherwise}catch{return otherwise}
  }
  function writeStore(key,value){
    try{if(value)sessionStorage.setItem(key,JSON.stringify(value));else sessionStorage.removeItem(key)}catch{}
  }
  const restored=readStore('messageDrafts',[])
  if(Array.isArray(restored))for(const entry of restored){
    if(Array.isArray(entry)&&typeof entry[0]==='string'&&typeof entry[1]?.content==='string')drafts.set(entry[0],entry[1])
  }
  newDraft=readStore('draft',null)
  function forget(){
    leave()
    epoch++;drafts.clear();pending.clear();more=[];newDraft=null
    held=null;swipe=null;contactTicket='';readError=0
    saving.clear();pins=[];arch=[];prefsVersion=-1
    selected='';target='';previousScroll=0;freshOpen=false;finished=false;loading=false
    writeStore('draft',null);writeStore('messageDrafts',null)
    clearTimeout(readTimer);clearTimeout(pointerTimer)
    if(main.querySelector('.msg-app'))main.replaceChildren()
    if(D.querySelector('.msg-sheet')){D.close();D.replaceChildren()}
  }
  function saveBox(isNew,to,content){
    const old=isNew?newDraft:drafts.get(to)
    const credit=old?.to===to&&old.content===content?old.key:null
    const record={to,content,key:credit||crypto.randomUUID()}
    if(isNew){
      newDraft=to||content?record:null
      writeStore('draft',newDraft)
    }else{
      if(content)drafts.set(to,record);else drafts.delete(to)
      writeStore('messageDrafts',drafts.size?[...drafts]:null)
    }
    return record
  }
  function remember(){
    const field=$('#body'),to=$('#to')
    if(field&&to)saveBox(true,to.value,field.value)
    if(D.open)D.close()
    toast('草稿已保存')
  }
  const all=()=>{
    if(!more.length)return m
    const ids=new Set(m.map(x=>x.id))
    return [...m,...more.filter(x=>!ids.has(x.id))]
  }
  function applyPreferences(prefs){
    if(!prefs||!Array.isArray(prefs.pins)||!Array.isArray(prefs.arch)||prefs.version<prefsVersion)return
    pins=prefs.pins;arch=prefs.arch;prefsVersion=prefs.version
  }
  function reconcile(latest,prefs){
    applyPreferences(prefs)
    // New arrivals can push an item beyond the first page. Keep the boundary
    // intact for people who already fetched earlier history.
    if(latest.length<500){more=[];finished=false;return}
    if(!more.length&&!finished)return
    const ids=new Set(latest.map(x=>x.id))
    const cutoff=latest.at(-1).created
    more=[...m,...more].filter(x=>!ids.has(x.id)&&x.created<cutoff)
  }
  const hiddenCode=x=>x.code?String(x.content||'').split(x.code).join('••••••'):String(x.content||'')
  function conversations(){
    const q=search.trim().toLocaleLowerCase()
    const groups=new Map()
    for(const sms of all()){
      const who=sms.peer
      if(arch.includes(who)!==(filter===3))continue
      if(!groups.has(who))groups.set(who,{who,unread:0,preview:null})
      const g=groups.get(who)
      if(!sms.read&&sms.direction==='in')g.unread++
      if(g.preview||filter===2&&(!sms.code||sms.incomplete))continue
      if(q&&![nameOf(who),who,sms.content].some(v=>String(v||'').toLocaleLowerCase().includes(q))&&
          !(/^\+?\d+$/.test(clean(q))&&clean(who).includes(clean(q))))continue
      g.preview=sms
    }
    if(!filter)for(const who of drafts.keys()){
      if(!groups.has(who)&&!arch.includes(who)&&(!q||(who+nameOf(who)).toLowerCase().includes(q)))groups.set(who,{who,unread:0,preview:null,draftOnly:true})
    }
    return [...groups.values()].filter(g=>(g.preview||g.draftOnly)&&(filter!==1||g.unread>0))
  }
  const mention=who=>' data-peer="'+E(who)+'"'
  function conversationRow({who,preview:x,unread}){
    const draft=!search&&drafts.get(who)?.content
    const fail=x?.status==='failed'||x?.status==='unknown'
    const snippet=draft?'<strong>草稿</strong> '+E(draft):x?(x.direction==='out'?(fail?'<strong>'+E(texts[x.status])+'</strong> ':'我：'):'')+E(hiddenCode(x)):''
    const archived=arch.includes(who)
    return '<div class="msg-row"'+mention(who)+'>'+
      '<div class="msg-row-tools" inert><button data-action="pin">'+icon('pin')+(pins.includes(who)?'取消置顶':'置顶')+'</button><button data-action="archive">'+icon('archive')+(archived?'还原':'归档')+'</button></div>'+
      '<button type="button" class="msg-row-hit'+(page===7&&peer===who?' msg-selected':'')+'" data-action="thread" data-anchor="'+E(x&&(search||filter===2)?x.id:'')+'"'+
      (unread?' aria-description="'+unread+' 条未读"':'')+'>'+
      '<span class="msg-dot'+(unread?' is-new':'')+'"></span>'+avatar(who)+
      '<span class="msg-row-copy"><span class="msg-row-top"><b>'+E(nameOf(who))+'</b><time>'+E(x?compactDate(x.at):'')+'</time>'+icon('chevron-right')+'</span>'+
      '<span class="msg-row-bottom"><span class="msg-snippet" dir="auto">'+snippet+'</span>'+(unread>1?'<span class="msg-count">'+unread+'</span>':'')+'</span></span></button></div>'
  }
  function listHTML(){
    const groups=conversations(),pinned=groups.filter(g=>pins.includes(g.who)&&!filter&&!search)
    let result=''
    if(pinned.length)result='<div class="msg-pins" aria-label="置顶会话">'+pinned.map(({who,unread})=>
      '<button data-action="thread"'+mention(who)+'><span class="pin-face">'+avatar(who)+(unread?'<span class="msg-count">'+unread+'</span>':'')+'</span><span>'+E(nameOf(who))+'</span></button>'
    ).join('')+'</div>'
    const normal=groups.filter(g=>!pinned.includes(g))
    result+=normal.map(conversationRow).join('')
    if(!groups.length)result+='<div class="msg-empty">'+icon(search?'search':'message-circle')+'<b>'+E(search?'没有匹配的短信':['暂无短信','没有未读短信','暂无验证码','暂无归档会话'][filter])+'</b>'+
      (!search&&!filter?'<button data-action="compose">写一条短信</button>':'')+'</div>'
    if(!finished&&m.length>=500)result+='<button class="msg-load" data-action="older" '+(loading?'disabled':'')+'>'+(loading?'正在读取…':'加载更早的短信')+'</button>'
    return result
  }
  function listRefresh(){
    const rows=$('#msg-rows')
    if(!rows)return
    rows.innerHTML=listHTML()
    const n=$('.msg-filter')
    if(n)for(const b of n.querySelectorAll('button')){
      b.setAttribute('aria-pressed',String(Number(b.dataset.index)===filter))
    }
    const off=$('.msg-offline')
    if(off)off.hidden=online&&s.online
    const a=$('#msg-search')
    if(a&&a.value!==search)a.value=search
  }
  function inbox(){
    return '<section class="msg-inbox" aria-label="短信会话"><div class="msg-inbox-head">'+
      '<div class="msg-title"><h1>短信</h1>'+command('options','more','短信选项')+command('compose','square-pen','新建短信','msg-write')+'</div>'+
      '<div class="msg-find">'+icon('search')+'<input type="search" aria-label="搜索短信" id="msg-search" autocomplete="off" placeholder="搜索联系人、号码或短信" value="'+E(search)+'"></div>'+
      '<div class="msg-filter" role="group" aria-label="筛选短信">'+['全部','未读','验证码','归档'].map((label,i)=>'<button data-action="filter" data-index="'+i+'">'+label+'</button>').join('')+'</div>'+
      '<div class="msg-offline" hidden>当前离线，可查看已加载的短信</div></div>'+
      '<div id="msg-rows" class="msg-scroll"></div></section>'
  }
  function composer(isNew,body=''){
    return '<div class="msg-composer">'+
      '<div class="msg-compose-row">'+command(isNew?'phrases':'extras','plus',isNew?'快捷短语':'更多输入选项','msg-more')+
      '<div class="msg-field"><textarea rows="1" maxlength="1600" aria-label="短信内容" id="'+(isNew?'body':'reply-text')+'" dir="auto" enterkeyhint="enter" placeholder="短信 · 中国联通">'+E(body)+'</textarea>'+
      '<button class="msg-go" type="button" data-action="send" aria-label="发送短信" disabled>'+icon('up')+'</button></div></div>'+
      '<small aria-live="polite" class="msg-cost" id="'+(isNew?'estimate':'reply-estimate')+'"></small></div>'
  }
  function threadTop(){
    const unread=all().filter(x=>x.peer!==peer&&!x.read&&x.direction==='in').length
    const count=unread?'<span class="msg-count">'+(unread>99?'99+':unread)+'</span>':''
    return '<button type="button" class="msg-icon msg-back" data-action="back" aria-label="返回短信'+(unread?'，还有 '+unread+' 条未读':'')+'">'+
      icon('chevron-left')+count+'</button><button class="msg-person" data-action="contact">'+avatar(peer)+
      '<span>'+E(nameOf(peer))+icon('chevron-right')+'</span></button>'+
      (address(peer)?command('dial','phone','填入拨号盘'):'<span class="msg-spacer"></span>')
  }
  function thread(){
    return '<section class="msg-thread" aria-label="短信对话"><div class="msg-top">'+threadTop()+'</div>'+
      '<div class="msg-stream"><div id="msg-history" role="log" aria-label="会话内容" aria-live="polite" aria-relevant="additions" class="msg-scroll"></div>'+
      '<button class="msg-jump" data-action="jump" hidden aria-label="查看最新消息">'+icon('down')+'</button></div>'+
      (address(peer)?composer(false,drafts.get(peer)?.content||''):'<div class="msg-unavailable">此发件人无法接收短信</div>')+'</section>'
  }
  function line(x,tail,latest){
    const out=x.direction==='out',fail=['failed','unknown'].includes(x.status)
    const code=x.code&&!x.incomplete&&!out?'<button data-action="code" class="msg-code">'+icon('copy')+'复制验证码</button>':''
    const status=x.incomplete?'分段接收中':out&&(latest||x.status!=='submitted')?texts[x.status]||'状态待确认':''
    return '<div class="msg-event '+(out?'from-me':'from-them')+(tail?' tail':'')+'" data-mid="'+E(x.id)+'">'+
      '<button type="button" class="msg-balloon" dir="auto" data-action="message" aria-haspopup="dialog" aria-description="查看短信详情及操作">'+E(x.content||'')+'</button>'+code+
      (status?'<span class="msg-status'+(fail?' failed':'')+'">'+(fail?icon('alert'):'')+E(status)+'</span>':'')+'</div>'
  }
  function timeline(items){
    let html=''
    if(!finished&&m.length>=500)html+='<button class="msg-load" data-action="older" '+(loading?'disabled':'')+'>加载更早的短信</button>'
    if(!items.length)return html+'<div class="msg-empty">'+avatar(peer)+'<b>'+E(nameOf(peer))+'</b><span>通过中国联通发送短信</span></div>'
    const separated=(a,b)=>!a||!b||Date.parse(b.at)-Date.parse(a.at)>5*60000||new Date(a.at).toDateString()!==new Date(b.at).toDateString()
    const lastOut=items.findLastIndex(x=>x.direction==='out')
    for(let i=0;i<items.length;i++){
      const sms=items[i],next=items[i+1]
      if(separated(items[i-1],sms))html+='<div class="msg-stamp">'+E(callDay(sms.at))+' '+E(callTime(sms.at))+'</div>'
      html+=line(sms,separated(sms,next)||next.direction!==sms.direction,i===lastOut)
    }
    return html
  }
  function atBottom(scroll){return scroll.scrollHeight-scroll.scrollTop-scroll.clientHeight<42}
  function end(){
    const list=$('#msg-history')
    if(list){list.scrollTop=list.scrollHeight;$('.msg-jump').hidden=true;queueRead()}
  }
  let lastHistory=''
  function threadRefresh(){
    const list=$('#msg-history')
    if(!list)return
    const former=lastHistory
    const items=all().filter(x=>x.peer===peer).reverse()
    const signature=JSON.stringify([finished,loading,m.length>=500,items.map(x=>[x.id,x.status,x.content,x.incomplete,x.code])])
    const jump=$('.msg-jump')
    if(signature!==former||freshOpen){
      const stick=freshOpen||atBottom(list)
      const first=stick?null:[...list.querySelectorAll('.msg-event')].find(el=>el.getBoundingClientRect().bottom>=list.getBoundingClientRect().top)
      const before=first?.getBoundingClientRect().top
      const newest=list.lastElementChild?.dataset.mid
      lastHistory=signature
      list.innerHTML=timeline(items)
      const item=target&&[...list.querySelectorAll('.msg-event')].find(el=>el.dataset.mid===target)
      if(item){
        list.scrollTop+=item.getBoundingClientRect().top-list.getBoundingClientRect().top-list.clientHeight/2+item.offsetHeight/2
        item.classList.add('msg-hit')
        jump.hidden=atBottom(list)
      }else if(stick)end()
      else {
        const anchor=first&&[...list.querySelectorAll('.msg-event')].find(el=>el.dataset.mid===first.dataset.mid)
        if(anchor)list.scrollTop+=anchor.getBoundingClientRect().top-before
        if(newest&&newest!==items.at(-1)?.id)jump.hidden=false
      }
      target='';freshOpen=false
    }
    queueRead()
    const edit=$('.msg-thread .msg-composer')
    if(edit)updateEditor(edit)
  }
  function leave(){
    if($('#msg-rows')?.clientHeight)previousScroll=$('#msg-rows').scrollTop
    selected='';target='';lastHistory='';freshOpen=false
    clearTimeout(readTimer)
    document.documentElement.classList.remove('msg-lock','msg-chat-mode','msg-keyboard','msg-compact')
  }
  function render(){
    const root=document.documentElement
    root.classList.add('msg-lock')
    root.classList.toggle('msg-chat-mode',page===7)
    viewport()
    if(!$('.msg-app')){
      main.innerHTML='<div class="msg-app">'+inbox()+'<div class="msg-detail"></div></div>'
      listRefresh()
      $('#msg-rows').scrollTop=previousScroll
    }else listRefresh()
    const detail=$('.msg-detail')
    if(page===7){
      if(selected!==peer||!$('.msg-thread')){
        selected=peer;lastHistory='';freshOpen=true
        detail.innerHTML=thread()
        const list=$('#msg-history')
        list.addEventListener('scroll',()=>{
          if(atBottom(list))$('.msg-jump')?.setAttribute('hidden','')
          queueRead()
        },{passive:true})
      }else $('.msg-top').innerHTML=threadTop()
      threadRefresh()
    }else{
      selected='';freshOpen=false;lastHistory=''
      detail.innerHTML='<div class="msg-placeholder">'+icon('message-circle')+'<h2>选择一段会话</h2><button data-action="compose">新建短信</button></div>'
    }
    updateCompose()
  }
  function updateCompose(){
    if(D.open&&D.querySelector('.msg-composer')){
      viewport()
      updateEditor(D.querySelector('.msg-composer'))
      contactList()
    }
  }
  function queueRead(){
    clearTimeout(readTimer)
    readTimer=setTimeout(()=>{
      if(page!==7||!token||!online||document.hidden||D.open||Date.now()<readError)return
      const list=$('#msg-history')
      if(!list||!list.clientHeight)return
      const view=list.getBoundingClientRect()
      const ids=new Set([...list.querySelectorAll('.msg-event')].filter(el=>{
        const rect=el.getBoundingClientRect()
        return rect.bottom>view.top+4&&rect.top<view.bottom-4
      }).map(el=>el.dataset.mid))
      mark(all().filter(x=>x.peer===peer&&ids.has(x.id)))
    },280)
  }
  async function mark(messages,explicit=false){
    const ids=messages.filter(x=>x.direction==='in'&&!x.read&&!pending.has(x.id)).map(x=>x.id)
    if(!ids.length){if(explicit)toast('没有未读短信');return}
    const stamp=epoch
    for(const id of ids)pending.add(id)
    try{
      for(let start=0;start<ids.length;start+=500){
        if(stamp!==epoch||!token)return
        const batch=ids.slice(start,start+500)
        await api('sms/read',{ids:batch})
        if(stamp!==epoch)return
        for(const x of all())if(batch.includes(x.id))x.read=true
      }
      if(stamp!==epoch)return
      if(explicit)toast('已标为已读')
      if(page===1||page===7)window.render()
    }catch{
      readError=Date.now()+12000
      if(explicit)toast('未能同步已读状态，请稍后再试')
    }finally{for(const id of ids)pending.delete(id)}
  }
  async function earlier(){
    if(loading||!token||!online||finished)return
    const last=all().at(-1),time=last?.created??Date.parse(last?.at)/1000
    if(!Number.isFinite(time))return
    const stamp=epoch
    loading=true
    listRefresh();threadRefresh()
    try{
      const batch=await api('sms/messages?limit=500&before='+encodeURIComponent(time))
      if(stamp!==epoch)return
      const seen=new Set(all().map(x=>x.id))
      const fresh=batch.filter(x=>!seen.has(x.id))
      more.push(...fresh)
      finished=batch.length<500||!fresh.length
    }catch{toast('暂时无法加载更早的短信')}
    finally{if(stamp===epoch){loading=false;listRefresh();threadRefresh()}}
  }
  function open(number,anchor=''){
    if(!token||!number)return
    if(D.open)D.close()
    if(page!==1&&page!==7){search='';filter=0}
    peer=number;page=7;target=anchor;freshOpen=true
    window.render()
  }
  function back(){
    if(page!==7)return
    $('#reply-text')?.blur()
    page=1;window.render()
    if($('#msg-rows'))$('#msg-rows').scrollTop=previousScroll
  }
  async function toggle(who,archive){
    const list=archive?arch:pins
    const pos=list.indexOf(who)
    const sample=all().find(x=>x.peer===who)
    if(!sample)return toast('请先收发一条短信')
    if(!online||!token)return toast('当前离线，请联网后再试')
    if(saving.has(who))return
    saving.add(who)
    const stamp=epoch
    try{
      const prefs=await api('sms/preferences',{id:sample.id,kind:archive?'arch':'pins',enabled:pos<0})
      if(stamp!==epoch||!token)return
      applyPreferences(prefs)
      if(archive&&page===7&&who===peer)back()
      else window.render()
      toast(archive?(pos>=0?'已移出归档':'已归档'):(pos>=0?'已取消置顶':'已置顶'))
    }catch{
      if(stamp===epoch&&token)toast('未确认保存，请检查连接')
    }finally{saving.delete(who)}
  }
  async function copy(value,isCode=false){
    try{await navigator.clipboard.writeText(value);toast(isCode?'验证码已复制':'已复制')}
    catch{
      sheet('复制内容','<textarea class="msg-select" aria-label="可复制的内容" readonly>'+E(value)+'</textarea>')
      D.querySelector('textarea').select()
    }
  }
  function updateEditor(box){
    if(!box)return
    const field=box.querySelector('textarea'),text=field.value
    const to=box.closest('.msg-new')?$('#to').value:peer
    const cost=measure(text)
    const button=box.querySelector('.msg-go'),note=box.querySelector('.msg-cost')
    const history=$('#msg-history'),stick=history&&atBottom(history)
    const disabled=sending||!address(to)||!text.trim()||cost.parts>10||!online||!s.online
    field.readOnly=!!sending
    button.disabled=disabled
    field.style.height='auto'
    field.style.height=Math.min(field.scrollHeight,136)+'px'
    field.style.overflowY=field.scrollHeight>136?'auto':'hidden'
    note.textContent=sending?'正在提交…':!online||!s.online?'当前离线，暂时无法发送':
      cost.parts>10?'超过 10 段，请缩短内容':text?cost.length+' 字 · '+cost.parts+' 段'+(cost.parts>1?' · 将分段计费':''):''
    note.classList.toggle('msg-error',cost.parts>10||!online||!s.online)
    if(stick)history.scrollTop=history.scrollHeight
  }
  function capture(box){
    const fresh=!!box.closest('.msg-new')
    const result=saveBox(fresh,fresh?$('#to').value:peer,box.querySelector('textarea').value)
    updateEditor(box)
    if(!fresh&&!phoneSize.matches)listRefresh()
    return result
  }
  async function send(box){
    if(!box||sending||!token)return
    const isNew=!!box.closest('.msg-new')
    const rec=capture(box),recipient=clean(rec.to),content=rec.content
    if(!online||!s.online)return toast('当前离线，暂时无法发送')
    if(!address(recipient)||!content.trim())return toast('请检查号码和短信内容')
    const cost=measure(content)
    if(cost.parts>10)return toast('短信不能超过 10 段')
    const person=nameOf(recipient)
    const label=person===recipient?recipient:person+'（'+recipient+'）'
    if(!confirm('确认使用中国联通实体 SIM 发送至 '+label+'？\n'+cost.encoding+' · '+cost.length+' 字 · 预计 '+cost.parts+' 段。可能产生国际或漫游费用。'))return
    if(!token||!box.isConnected||sending)return
    const stamp=epoch
    sending=true
    updateEditor(box)
    if(isNew)$('#to').readOnly=true
    try{
      const item=await api('sms/send',{recipient,content},'POST',rec.key)
      if(stamp!==epoch||!token)return
      const same=(isNew?newDraft:drafts.get(rec.to))?.key===rec.key
      const visible=box.isConnected&&(!isNew||D.open)
      if(same){
        saveBox(isNew,isNew?'':rec.to,'')
        if(visible)box.querySelector('textarea').value=''
      }
      if(isNew&&visible)D.close()
      if(item?.peer&&!m.some(x=>x.id===item.id))m.unshift(item)
      if(isNew&&visible&&!activeCall)open(item.peer||recipient)
      else if(page===7&&peer===recipient){threadRefresh();end()}
      toast(item?.status==='queued'?'已加入发送队列':texts[item?.status]||'请核对发送记录')
      await sync()
    }catch(e){
      if(stamp===epoch&&token)alert('未确认提交，请先核对会话，避免重复计费。'+e.message)
    }finally{
      sending=false
      if($('#to'))$('#to').readOnly=false
      document.querySelectorAll('.msg-composer').forEach(updateEditor)
    }
  }
  function sheet(label,html,kind=''){
    if(D.open)D.close()
    contactTicket=''
    D.removeAttribute('aria-labelledby')
    D.innerHTML='<section class="msg-sheet '+kind+'"><div class="sheet-head">'+
      '<h2 id="msg-heading" tabindex="-1" autofocus>'+E(label)+'</h2>'+command('close','x','关闭','sheet-close')+'</div>'+html+'</section>'
    viewport()
    showPhoneSheet('msg-heading')
  }
  const option=(act,svg,title,extra='')=>'<button class="msg-action '+extra+'" data-action="'+act+'">'+icon(svg)+'<span>'+E(title)+'</span></button>'
  function options(){
    const hasUnread=all().some(x=>!x.read&&x.direction==='in')
    sheet('短信选项','<div class="msg-menu">'+(hasUnread?option('read','mark',m.length>=500&&!finished?'将已加载短信标为已读':'全部标为已读'):'')+
      option('otp','scan-line','查看验证码')+option('archived','archive','查看归档')+
      (newDraft?option('compose','square-pen','继续编辑草稿')+option('discard','trash-2','丢弃新短信草稿','red'):'')+
      '<div class="msg-theme">外观'+TataAppearance.quick()+'</div></div>')
  }
  function details(who){
    if(!who)return
    const saved=c.find(x=>x.peer===who)
    const subtitle=saved?'<span>'+E(who)+'</span>':''
    sheet('会话信息','<div class="msg-identity"'+mention(who)+'>'+avatar(who)+'<b>'+E(nameOf(who))+'</b>'+subtitle+'</div>'+
      '<div class="msg-menu"'+mention(who)+'>'+
      (address(who)?option('dial','phone','填入拨号盘')+option('save','user-plus',saved?'编辑联系人':'添加到联系人'):'')+
      option('number','copy',address(who)?'复制号码':'复制发件人')+
      option('pin','pin',pins.includes(who)?'取消置顶':'置顶会话')+
      option('archive','archive',arch.includes(who)?'移出归档':'归档会话')+'</div>')
  }
  function detailOf(x){
    const retry=x.direction==='out'&&['failed','unknown'].includes(x.status)
    const locked=['queued','sending'].includes(x.status)
    sheet('短信详情','<div class="msg-menu" data-mid="'+E(x.id)+'">'+
      '<div class="msg-sample" dir="auto">'+E(x.content||'')+'</div><p>'+E(fmt(x.at))+' · '+E(texts[x.status]||'状态待确认')+'</p>'+
      (retry?option('edit','pencil','核实后重新编辑'):'')+
      (x.code&&!x.incomplete?option('code','scan-line','复制验证码'):'')+
      option('copy','copy','复制内容')+option('forward','forward','转发')+
      (!locked?option('delete','trash-2','删除短信','red'):'')+'</div>')
  }
  async function remove(x){
    if(!x||x.status==='queued'||x.status==='sending')return
    if(!confirm('从网关删除这条短信？所有已配对设备都会同步删除，原有备份中可能仍保留。'))return
    try{
      await api('sms/messages/'+encodeURIComponent(x.id),null,'DELETE')
      m=m.filter(v=>v.id!==x.id);more=more.filter(v=>v.id!==x.id)
      D.close();window.render();await sync()
    }catch{toast('删除未确认，请重新检查会话')}
  }
  function contactList(){
    const list=$('#msg-suggestions')
    if(!list||!$('#to'))return
    const q=$('#to').value.trim().toLocaleLowerCase()
    const people=c.filter(v=>!q||v.name.toLocaleLowerCase().includes(q)||v.peer.includes(clean(q)||q))
    const recent=[...new Set(m.map(v=>v.peer))].filter(n=>address(n)&&!c.some(v=>v.peer===n)&&(!q||n.includes(clean(q)||q))).slice(0,8)
    const group=(title,items)=>items.length?'<h3>'+title+'</h3>'+items.map(who=>'<button data-action="choose"'+mention(who)+'>'+avatar(who)+
      '<span><b>'+E(nameOf(who))+'</b>'+(nameOf(who)!==who?'<small>'+E(who)+'</small>':'')+'</span></button>').join(''):''
    list.innerHTML=group('联系人',people.map(x=>x.peer))+group('最近联系',recent)
    if(!list.innerHTML)list.innerHTML='<p class="msg-prompt">'+(address(q)?'通过中国联通发送短信':!q?'请在上方输入收件号码':'没有匹配的联系人')+'</p>'
  }
  function composeTo(number='',forward){
    if(!token||sending)return
    if(forward!==undefined){
      if(newDraft?.content&&!confirm('使用转发内容替换正在编辑的新短信草稿？'))return
      saveBox(true,'',forward)
    }else if(number&&number!==newDraft?.to){
      if(newDraft?.content&&!confirm('切换收件人并清空新短信草稿？'))return
      saveBox(true,number,'')
    }
    const to=newDraft?.to||''
    const native=window.webkit?.messageHandlers?.tataLine&&window.tataContactPicker===true
    sheet(forward!==undefined?'转发短信':'新短信','<div class="msg-to"><label for="to">收件人</label>'+
      '<input type="text" autocomplete="off" id="to" value="'+E(to)+'" placeholder="姓名或号码">'+
      (native?command('picker','add','从 iPhone 通讯录选择'):'')+
      '</div><div id="msg-suggestions" class="msg-scroll"></div>'+composer(true,newDraft?.content||''),'msg-new')
    contactList()
    updateEditor(D.querySelector('.msg-composer'))
    if(!to)$('#to').focus({preventScroll:true})
    else $('#body').focus({preventScroll:true})
  }
  function pickedNumber(ticket,number){
    if(!contactTicket||contactTicket!==ticket)return
    contactTicket=''
    if(!token||!D.open||!D.querySelector('.msg-new #to')||activeCall||sending)return
    if(!address(number)){
      const tip=$('#msg-suggestions')
      tip.innerHTML='<p class="msg-prompt" role="status">这个号码含有分机号或格式不支持，请重新选择。</p>'
      return
    }
    chooseRecipient(number)
  }
  function chooseRecipient(who){
    if(!$('#to')||!D.open||!address(who)||sending)return
    contactTicket=''
    $('#to').value=clean(who)
    contactList();capture(D.querySelector('.msg-composer'))
    $('#body').focus({preventScroll:true})
  }
  function fillText(text,fresh,replace=false){
    const field=$(fresh?'#body':'#reply-text')
    if(!field||sending)return
    if(replace)field.value=text
    else {
      if(field.value.length+text.length>1600)return toast('内容太长，请先缩短短信')
      field.setRangeText(text,field.selectionStart,field.selectionEnd,'end')
    }
    capture(field.closest('.msg-composer'));field.focus({preventScroll:true})
  }
  function phrases(fresh){
    const html='<div class="msg-phrases"><div><b>快捷短语</b>'+command('clear-phrases','x','收起短语')+'</div>'+
      ['好的，收到了。','我现在不方便接听，稍后回复。','请问您是哪位？','谢谢！'].map(t=>'<button data-action="insert">'+E(t)+'</button>').join('')+'</div>'
    const box=$(fresh?'.msg-new .msg-composer':'.msg-thread .msg-composer')
    if(!box)return
    if(box.querySelector('.msg-phrases'))box.querySelector('.msg-phrases').remove()
    else{
      box.querySelector('textarea').blur()
      box.insertAdjacentHTML('beforeend',html)
    }
    viewport()
  }
  const closeRow=()=>{
    const open=$('.msg-revealed')
    if(open){
      open.classList.remove('msg-revealed')
      open.querySelector('.msg-row-tools').inert=true
    }
  }
  function click(e){
    const b=e.target.closest('[data-action]')
    if(!b||!b.closest('.msg-app,.msg-sheet'))return
    const action=b.dataset.action
    if(skipClick&&e.detail!==0){e.preventDefault();skipClick=false;return}
    if(b.classList.contains('msg-row-hit')&&$('.msg-revealed')){closeRow();return}
    const who=b.closest('[data-peer]')?.dataset.peer||peer
    const mid=b.closest('[data-mid]')?.dataset.mid
    const x=mid?all().find(v=>v.id===mid):null
    const close=()=>{if(D.open)D.close();closeRow()}
    switch(action){
      case 'thread':
        previousScroll=$('#msg-rows')?.scrollTop||0
        open(who,b.dataset.anchor)
        break
      case 'back':back();break
      case 'compose':close();composeTo();break
      case 'discard':
        if(!sending&&newDraft&&confirm('丢弃这条尚未发送的新短信草稿？')){
          saveBox(true,'','');close();toast('已丢弃草稿')
        }
        break
      case 'contact':details(who);break
      case 'filter':filter=Number(b.dataset.index);listRefresh();$('#msg-rows').scrollTop=0;break
      case 'options':options();break
      case 'otp':close();go(5);break
      case 'read':close();mark(all(),true);break
      case 'archived':close();filter=3;listRefresh();break
      case 'older':earlier();break
      case 'close':close();break
      case 'archive':case 'pin':close();toggle(who,action==='archive');break
      case 'number':close();copy(who);break
      case 'save':{
        close()
        const id=c.findIndex(v=>v.peer===who)
        contact(id)
        if(id<0)$('#cp').value=who
        break
      }
      case 'dial':
        if(activeCall||voiceBusy)return toast('线路正在使用')
        if(address(who)){
          close();go(2);dialInput(clean(who))
        }
        break
      case 'jump':end();break
      case 'message':if(x)detailOf(x);break
      case 'copy':if(x){close();copy(x.content)}break
      case 'code':if(x?.code){close();copy(x.code,true)}break
      case 'forward':if(x)composeTo('',x.content);break
      case 'edit':
        if(x&&confirm('原短信可能已经提交。请先核实，重新发送可能重复计费。是否放回输入框编辑？')){
          if($('#reply-text')?.value&&!confirm('替换当前草稿？'))return
          close();fillText(x.content,false,true)
        }
        break
      case 'delete':if(x)remove(x);break
      case 'send':send(b.closest('.msg-composer'));break
      case 'choose':chooseRecipient(who);break
      case 'picker':
        if(e.isTrusted&&D.open&&token&&!activeCall&&!sending&&b.closest('.msg-new')){
          contactTicket=crypto.randomUUID()
          window.webkit?.messageHandlers?.tataLine?.postMessage({kind:'selectNumber',ticket:contactTicket})
        }
        break
      case 'phrases':case 'extras':phrases(action==='phrases');break
      case 'clear-phrases':b.closest('.msg-phrases')?.remove();break
      case 'insert':{
        const fresh=!!b.closest('.msg-new'),text=b.textContent
        b.closest('.msg-phrases').remove()
        fillText(text,fresh)
        break
      }
    }
  }
  function input(event){
    const el=event.target
    if(el.id==='msg-search'){
      search=el.value;listRefresh();$('#msg-rows').scrollTop=0
    }else if(el.id==='to'&&el.closest('.msg-new')){
      contactTicket=''
      contactList();capture(D.querySelector('.msg-composer'))
    }else if(el.matches('.msg-composer textarea')){
      capture(el.closest('.msg-composer'))
    }
  }
  function press(e){
    const item=e.target.closest('.msg-row-hit,.msg-pins button,.msg-balloon')
    if(e.button!==0||!e.isPrimary||D.open||!$('.msg-app'))return
    skipClick=false
    clearTimeout(pointerTimer)
    const row=item?.closest('.msg-row')
    const edge=e.clientX<28&&page===7&&phoneSize.matches
    if(row||edge)swipe={id:e.pointerId,x:e.clientX,y:e.clientY,row,edge}
    if(!item)return
    held={x:e.clientX,y:e.clientY}
    pointerTimer=setTimeout(()=>{
      if(!held||!item.isConnected||D.open||activeCall)return
      const mid=item.closest('[data-mid]')?.dataset.mid
      const x=mid?all().find(v=>v.id===mid):null
      held=null;swipe=null;skipClick=true
      if(x)detailOf(x);else details(item.closest('[data-peer]')?.dataset.peer)
    },480)
  }
  function release(e){
    clearTimeout(pointerTimer);held=null
    const sw=swipe;swipe=null
    if(!sw||sw.id!==e.pointerId||e.type!=='pointerup'||D.open)return
    const dx=e.clientX-sw.x,dy=e.clientY-sw.y
    if(Math.abs(dx)<48||Math.abs(dx)<Math.abs(dy)*1.5)return
    skipClick=true;closeRow()
    if(sw.edge&&dx>62)back()
    else if(sw.row&&dx<0){
      sw.row.classList.add('msg-revealed')
      sw.row.querySelector('.msg-row-tools').inert=false
    }
  }
  function viewport(){
    if(!document.documentElement.classList.contains('msg-lock')&&!D.querySelector('.msg-new'))return
    const v=window.visualViewport,root=document.documentElement
    const list=$('#msg-history'),stick=list&&atBottom(list)
    root.style.setProperty('--chat-h',Math.round(v?.height||innerHeight)+'px')
    root.style.setProperty('--chat-y',Math.max(0,Math.round(v?.offsetTop||0))+'px')
    root.classList.toggle('msg-keyboard',!!v&&innerHeight-v.height>100)
    root.classList.toggle('msg-compact',(v?.height||innerHeight)<410)
    if(stick&&list)list.scrollTop=list.scrollHeight
  }
  for(const el of [main,D]){
    el.addEventListener('click',click)
    el.addEventListener('input',input)
    el.addEventListener('keydown',e=>{
      if(e.isComposing)return
      if(e.key==='Enter'&&(e.metaKey||e.ctrlKey)&&e.target.matches('.msg-composer textarea')){
        e.preventDefault();send(e.target.closest('.msg-composer'))
      }else if(e.key==='Escape'&&!D.open&&page===7){
        e.preventDefault();back()
      }
    })
  }
  main.addEventListener('pointerdown',press)
  main.addEventListener('pointermove',e=>{
    if(held&&Math.hypot(e.clientX-held.x,e.clientY-held.y)>9){clearTimeout(pointerTimer);held=null}
  })
  main.addEventListener('contextmenu',e=>{
    const b=e.target.closest('.msg-row-hit,.msg-pins button,.msg-balloon')
    if(!b)return
    e.preventDefault()
    clearTimeout(pointerTimer)
    if(D.open)return
    const mid=b.closest('[data-mid]')?.dataset.mid
    if(!mid)details(b.closest('[data-peer]').dataset.peer)
    else {
      const x=all().find(v=>v.id===mid)
      if(x)detailOf(x)
    }
  })
  for(const type of ['pointerup','pointercancel'])window.addEventListener(type,release,true)
  window.addEventListener('pointerdown',()=>{skipClick=false},true)
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)queueRead()})
  window.addEventListener('resize',viewport)
  window.visualViewport?.addEventListener('resize',viewport)
  window.visualViewport?.addEventListener('scroll',viewport)
  D.addEventListener('close',()=>{
    if(D.open)return
    contactTicket=''
    if(D.querySelector('.msg-sheet'))D.replaceChildren()
    if(page===7)queueRead()
    if(!$('.msg-app'))document.documentElement.classList.remove('msg-keyboard','msg-compact')
  })
  D.addEventListener('click',e=>{
    if(e.target!==D||!D.querySelector('.msg-sheet'))return
    const r=D.getBoundingClientRect()
    if(e.clientY<r.top||e.clientY>r.bottom||e.clientX<r.left||e.clientX>r.right)D.close()
  })
  return {render,leave,open,forget,remember,reconcile,composeTo,updateCompose,copy,pickedNumber,measure,hasDrafts:()=>drafts.size>0||!!newDraft}
})()

function compose(unused=false,number=''){Texting.composeTo(number)}
function draftSave(){Texting.remember()}
function openSMS(id){const item=m.find(x=>x.id===id);if(item)Texting.open(item.peer,id)}
function chat(number){Texting.open(number)}

// Only the cropped square is submitted with the contact.
function photoHTML(person){
  return person?.photo?.startsWith('data:image/jpeg;base64,')?
    '<img alt="" style="width:100%;height:100%;border-radius:50%;object-fit:cover" src="'+E(person.photo)+'">':''
}
function setupPortrait(person){
  const panel=document.createElement('section')
  panel.className='portrait'
  panel.innerHTML='<div class="face"></div><input type="file" accept="image/*" hidden><div class="adjust" hidden><canvas width="256" height="256" aria-label="拖动照片调整位置"></canvas><small>拖动照片调整位置，滑动下方调节大小</small><input aria-label="缩放头像" type="range" min="1" max="5" step=".01" value="1"><button type="button">居中重置</button></div><div class="photoButtons"><button type="button">选择照片</button><button type="button">移除头像</button></div><small role="status"></small>'
  D.querySelector('label').before(panel)
  const [reset,pick,remove]=panel.querySelectorAll('button')
  const [file,zoom]=panel.querySelectorAll('input')
  const face=panel.querySelector('.face'),crop=panel.querySelector('.adjust'),canvas=panel.querySelector('canvas'),ctx=canvas.getContext('2d'),note=panel.querySelector('[role=status]')
  let source=null,x=0,y=0,scale=1,drag=null,changed=false,busy=false
  face.innerHTML=photoHTML(person)
  face.hidden=remove.hidden=!person.photo
  pick.onclick=()=>file.click()
  function draw(){
    const w=source.naturalWidth*scale,h=source.naturalHeight*scale
    x=Math.max(256-w,Math.min(0,x));y=Math.max(256-h,Math.min(0,y))
    ctx.fillStyle='#fff';ctx.fillRect(0,0,256,256)
    ctx.drawImage(source,x,y,w,h)
  }
  reset.onclick=()=>{
    zoom.value=1
    scale=256/Math.min(source.naturalWidth,source.naturalHeight)
    x=128-source.naturalWidth*scale/2;y=128-source.naturalHeight*scale/2
    draw()
  }
  file.onchange=async()=>{
    const f=file.files[0];file.value=''
    if(!f||busy)return
    if(f.size>25*1024*1024){note.textContent='请选择 25 MB 以内的照片';return}
    const img=new Image(),url=URL.createObjectURL(f)
    busy=pick.disabled=remove.disabled=true;note.textContent='正在读取…'
    try{
      img.src=url;await img.decode()
      if(!panel.isConnected||!D.open)return
      if(!img.naturalHeight||!img.naturalWidth||f.type==='image/svg+xml')throw Error()
      source=img;reset.onclick();changed=true
      face.hidden=true;crop.hidden=remove.hidden=false;note.textContent=''
      pick.textContent='重选照片'
      D.scrollTop=0
    }catch{note.textContent='无法读取，请换一张照片'}
    finally{URL.revokeObjectURL(url);busy=pick.disabled=remove.disabled=false}
  }
  zoom.oninput=()=>{
    const next=Number(zoom.value)*256/Math.min(source.naturalWidth,source.naturalHeight)
    x=128+(x-128)*next/scale;y=128+(y-128)*next/scale;scale=next;draw()
  }
  canvas.onpointerdown=e=>{
    if(!e.isPrimary)return
    canvas.setPointerCapture(e.pointerId)
    drag={id:e.pointerId,x,y,a:e.clientX,b:e.clientY}
  }
  canvas.onpointermove=e=>{
    if(!drag||drag.id!==e.pointerId)return
    const ratio=256/canvas.getBoundingClientRect().width
    x=drag.x+(e.clientX-drag.a)*ratio;y=drag.y+(e.clientY-drag.b)*ratio;draw()
  }
  canvas.onlostpointercapture=()=>{drag=null}
  remove.onclick=()=>{
    source=null;changed=true;face.hidden=crop.hidden=remove.hidden=true
    note.textContent='保存联系人后移除头像';pick.textContent='选择照片'
  }
  panel.value=()=>{
    if(busy)throw Error('照片正在读取，请稍候')
    if(!changed)return {}
    if(!source)return {photo:''}
    let photo=canvas.toDataURL('image/jpeg',.85)
    if(photo.length>90000)photo=canvas.toDataURL('image/jpeg',.65)
    if(photo.length>90000)throw Error('图片过大，请换一张照片')
    return {photo}
  }
}
