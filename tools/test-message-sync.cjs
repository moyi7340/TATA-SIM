// Two independent WebViews, two real isolated device cookies, one in-process
// demo gateway. Browser requests never go to a network or a physical modem.
const {spawn}=require('node:child_process')
const {createInterface}=require('node:readline')
const assert=require('node:assert/strict')
const {webkit}=require('playwright')
const path=require('node:path')
const origin='https://phone.example.test'
const backend=String.raw`
import sys,json,threading,base64
from pathlib import Path
from test_cloud import DeviceRoute,gw,scratch,ORIGIN
assert ORIGIN=='https://phone.example.test' and gw.mock
assert gw.root.resolve()==Path(scratch.name).resolve()
gw.recover()
who='+14155550172'
with gw.tx():
    gw.save('contact',dict(name='同步测试',peer=who,blocked=False))
    gw.incoming(who,'第一条模拟短信')
devices=[DeviceRoute(),DeviceRoute()]
for mobile in devices:
    mobile.setUp()
    mobile.enroll()
stop=threading.Event()
worker=threading.Thread(target=gw.worker,args=(stop,),daemon=True)
worker.start()
def serve(q):
    if q.get('cmd')=='receive':
        with gw.tx():
            gw.incoming(who,'一条新的模拟回复')
        return {'ok':True}
    if q.get('cmd')=='check':
        with gw.lock:
            out=[m for m in gw.items('sms') if m.get('peer')==who and m.get('direction')=='out']
            assert len(out)==1 and out[0]['status']=='submitted' and out[0]['segments']==2
            assert gw.sql('select count(*) from queue where id=?',out[0]['id']).fetchone()[0]==1
        return {'ok':True}
    dest=q['path']
    assert dest.startswith('/phone/') and '://' not in dest
    client=devices[q['device']].c
    response=client.request(q['verb'],dest,headers=q['headers'],content=q['data'].encode(),follow_redirects=False)
    headers={k:v for k,v in response.headers.items() if k in ('content-type','content-security-policy','cache-control','x-content-type-options')}
    return dict(status=response.status_code,headers=headers,data=base64.b64encode(response.content).decode())
try:
    for line in sys.stdin:
        q=json.loads(line)
        print(json.dumps(dict(seq=q['seq'],**serve(q))),flush=True)
finally:
    stop.set()
    worker.join(2)
    for mobile in devices:mobile.tearDown()
`

async function test(){
  const python=process.env.PYTHON||path.resolve(__dirname,'../.venv/bin/python')
  const child=spawn(python,['-B','-u','-c',backend],{cwd:__dirname,stdio:['pipe','pipe','inherit']})
  const waiting=new Map(),errors=[]
  let seq=0,closed=false,browser
  function abort(e){
    closed=true
    for(const entry of waiting.values())entry.reject(e)
    waiting.clear()
  }
  child.on('error',abort)
  child.on('exit',()=>abort(Error('Test gateway stopped')))
  createInterface({input:child.stdout}).on('line',line=>{
    if(!line.startsWith('{'))return
    const response=JSON.parse(line)
    waiting.get(response.seq)?.resolve(response)
    waiting.delete(response.seq)
  })
  const send=body=>new Promise((resolve,reject)=>{
    if(closed)return reject(Error('No test gateway'))
    waiting.set(++seq,{resolve,reject})
    child.stdin.write(JSON.stringify({...body,seq})+'\n')
  })
  async function device(n){
    const p=await browser.newPage({viewport:{width:390,height:710},isMobile:true,hasTouch:true,serviceWorkers:'block',locale:'zh-CN'})
    p.setDefaultTimeout(14000)
    p.on('pageerror',e=>errors.push(e.message))
    p.on('dialog',async d=>{
      if(n===0&&d.type()==='confirm'&&d.message().includes('+14155550172')&&d.message().includes('预计 2 段'))return d.accept()
      errors.push('unexpected prompt')
      return d.dismiss()
    })
    await p.addInitScript(()=>{window.webkit={messageHandlers:{tataLine:{postMessage(){}}}}})
    await p.route('**/*',async route=>{
      const req=route.request(),url=new URL(req.url())
      if(url.origin!==origin||!url.pathname.startsWith('/phone/')) {
        errors.push('out-of-scope request')
        return route.abort()
      }
      const headers=Object.fromEntries(Object.entries(req.headers()).filter(([k])=>['content-type','idempotency-key'].includes(k)))
      const r=await send({device:n,path:url.pathname+url.search,verb:req.method(),data:req.postData()||'',headers})
      if(r.status>=400)errors.push([r.status,url.pathname])
      await route.fulfill({status:r.status,headers:r.headers,body:Buffer.from(r.data,'base64')})
    })
    await p.goto(origin+'/phone/')
    await p.locator('nav button').nth(1).tap()
    await p.locator('.msg-row-hit').filter({hasText:'同步测试'}).waitFor()
    return p
  }
  try{
    browser=await webkit.launch()
    const [a,b]=await Promise.all([device(0),device(1)])
    const row=p=>p.locator('.msg-row-hit').filter({hasText:'同步测试'})
    const pinned=p=>p.locator('.msg-pins button').filter({hasText:'同步测试'})
    const menu=async action=>{
      await a.locator('.msg-top [data-action=contact]').tap()
      await a.locator('.msg-menu [data-action='+action+']').tap()
    }
    await row(a).tap()
    await row(b).locator('.is-new').waitFor({state:'detached'})
    await a.fill('#reply-text','这是一条双端测试短信。'.repeat(7))
    await a.locator('.msg-thread .msg-go').tap()
    await a.getByText('已提交 · 未确认送达',{exact:true}).waitFor()
    await row(b).filter({hasText:'双端测试'}).waitFor()
    assert((await send({cmd:'check'})).ok)
    await row(b).tap()
    await b.getByText('已提交 · 未确认送达',{exact:true}).waitFor()
    await b.locator('.msg-back').tap()
    await menu('pin')
    await pinned(b).waitFor()
    await menu('archive')
    await pinned(b).waitFor({state:'detached'})
    await b.locator('.msg-filter button').nth(3).tap()
    await row(b).waitFor()
    await b.locator('.msg-filter button').first().tap()
    assert((await send({cmd:'receive'})).ok)
    await pinned(b).waitFor()
    await pinned(b).tap()
    await b.getByText('一条新的模拟回复',{exact:true}).waitFor()
    assert.deepEqual(errors,[])
    console.log('PASS two WebKit clients, read sync, single two-part send, status, pin, archive, new reply and restore')
  }finally{
    if(browser)await browser.close()
    child.stdin.end()
  }
}
test().catch(e=>{console.error(e);process.exitCode=1})
