const {chromium}=require('playwright'),assert=require('assert'),path=require('path')
process.chdir(path.resolve(__dirname,".."))
;(async()=>{
let b=await chromium.launch({channel:'chrome'})
try{
let p=await b.newPage({viewport:{width:390,height:710},isMobile:true,hasTouch:true})
p.setDefaultTimeout(3500)
let person={name:'小林',peer:'10010',id:'a'.repeat(64)}
await p.addInitScript(()=>window.tataAccess='fixture')
p.on('pageerror',console.error)
await p.route('**/*',async r=>{
let q=r.request(),u=new URL(q.url()),f=u.pathname.slice(1)||'live.html'
if(!f.startsWith('api/'))return r.fulfill({path:path.resolve('server',f)})
let k=f.slice(7)
if(k==='contacts'&&q.method()==='POST')person={...person,...q.postDataJSON()}
await r.fulfill({json:({'contacts':[person],'device/status':{online:true},'calls/policy':{},'calls/active':null,'sms/preferences':{arch:[],pins:[],version:0}})[k]||[]})
})
await p.goto('https://test.invalid/')
await p.locator('nav button').nth(3).tap()
await p.evaluate(()=>contact(0))
await p.setInputFiles('input[type=file]','ios/Assets.xcassets/AppIcon.appiconset/icon.png')
await p.locator('canvas').waitFor()
await p.locator('input[type=range]').fill('2')
let a=await p.evaluate(()=>document.querySelector('canvas').toDataURL())
let rect=await p.locator('canvas').boundingBox()
await p.mouse.move(rect.x+60,rect.y+60);await p.mouse.down();await p.mouse.move(rect.x+99,rect.y+80);await p.mouse.up()
assert(a!==await p.evaluate(()=>document.querySelector('canvas').toDataURL()))
await p.evaluate(()=>saveContact())
assert(person.photo.startsWith('data:image/jpeg'))
await p.reload();await p.locator('nav button').nth(3).tap();await p.locator('.avatar img').waitFor()
await p.evaluate(()=>contact(0));await p.getByText('移除头像').tap();await p.evaluate(()=>saveContact());assert.equal(person.photo,'')
console.log('PASS portrait')
}finally{await b.close()}
})()
