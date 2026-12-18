"""Optional private forwarding to the pre-existing, owner-configured chat."""
import os,time
from pathlib import Path
import httpx
from store import mock,sql,tx,lock,get

config=os.getenv('TELEGRAM_CONFIG') if not mock else None

def credentials():
    lines=Path(config).read_text().splitlines()
    vals=dict(line.split('=',1) for line in lines if '=' in line)
    if not vals.get('BOT_TOKEN') or not vals.get('CHAT_ID'): raise ValueError('telegram config')
    return vals['BOT_TOKEN'],vals['CHAT_ID']

def queue_message(msg):
    if config and not msg.get('muted'):
        sql('insert or ignore into forwarding(id) values(?)',msg['id'])

def deliver_one(post):
    with lock:
        row=sql('select * from forwarding where due<=? order by rowid limit 1',time.time()).fetchone()
        if row is None:return False
        msg=get(row['id'])
    success=not msg or msg.get('deleted')
    if not success:
        try:
            token,chat=credentials()
            body=f"📩 新短信\n\n来自：{msg['peer']}\n时间：{msg['at']}\n\n{msg['content']}"
            response=post('https://api.telegram.org/bot'+token+'/sendMessage',data={'chat_id':chat,'text':body[:4000]},timeout=20)
            success=response.status_code==200 and response.json().get('ok') is True
        except Exception:success=False
    with tx():
        if success:sql('delete from forwarding where id=?',row['id'])
        else:sql('update forwarding set attempts=attempts+1,due=? where id=?',time.time()+min(900,15*2**min(row['attempts'],6)),row['id'])
    return True

def run(stop):
    if not config:return
    with httpx.Client(trust_env=False) as client:
        while not stop.wait(1):
            try:deliver_one(client.post)
            except Exception:stop.wait(5)
