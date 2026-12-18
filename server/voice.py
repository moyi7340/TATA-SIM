"""The existing modem worker is the sole AT writer, including call controls."""
import os,time,re
from collections import deque
from store import tx,save,get,sql,now,lock,uid,items
from fastapi import HTTPException
import media,qmi_client,alerts
from modem import CLCC,Rejected

clock=time.monotonic
INCOMING=(4,5)

def caller_key(peer):
    n=re.sub(r'[ ()-]','',peer or '')
    if not re.fullmatch(r'\+?[0-9]{3,15}',n):return None
    if n.startswith('00'):n='+'+n[2:]
    if re.fullmatch(r'(?:\+?86)?1[3-9][0-9]{9}',n):return '+86'+n[-11:]
    if re.fullmatch(r'(?:\+?1)?[2-9][0-9]{2}[2-9][0-9]{6}',n):return '+1'+n[-10:]
    if re.fullmatch(r'0[1-9][0-9]{8,10}',n):return '+86'+n[1:]
    return n

def known_caller(peer):
    key=caller_key(peer)
    return bool(key and any(not person.get('deleted') and caller_key(person.get('peer'))==key
                            for person in items('contact',-1)))

def fail(code):raise HTTPException(409,code)
def normalize(s):
    s=re.sub(r'[ ()-]','',s)
    if not re.fullmatch(r'\+?[1-9][0-9]{6,14}|0[0-9]{7,14}',s):raise HTTPException(422,'INVALID_NUMBER')
    if re.fullmatch(r'(?:\+?(?:86|1))?(?:911|112|110|119|120|999|000|122)',s):fail('EMERGENCY')
    return s

class Calls:
    def __init__(self):
        self.call=None
        self.direct=None
        self.link=None
        self.tones=deque(maxlen=8)
        self.available=False
        self.pcm_path=None
        self.next_audio_check=0
        self.answer_error=None
        self.next_check=0
        self.busy=False
        self.last_dial=-1000
        self.end_reason=None
        self.info={}
        self.connected=None
        self.pending_id=None
        self.next_idle=0
        self.ring_until=0
        self.incoming_slot=None
        self.last_media=0

    def setup(self,modem):
        self.available=False
        self.pcm_path=os.getenv('PCM_PORT')
        if not self.pcm_path:return
        self.info={}
        for command in ['AT+CPCMREG=?','AT+CPCMFRM?','AT+VOLTESETTING?','AT+IMSREGDB?','AT+CLIP=1']:
            try:self.info[command]=modem.at(command,3)
            except Rejected:self.info[command]=[]
        # Also wake on MT state changes when there is no RING or caller ID.
        # Keep polling even when automatic reporting is enabled.
        try:
            modem.at('AT+CLCC=1',3)
            reports=any(re.fullmatch(r'\+CLCC:\s*1',s) for s in modem.at('AT+CLCC?',3))
        except Rejected:reports=False
        print('Call state reports:', 'enabled' if reports else 'polling only',flush=True)
        self.available=bool(self.info['AT+CPCMREG=?']) and os.path.exists(self.pcm_path)
        self.next_audio_check=clock()+2
        self.next_idle=0
        self.ims_status(modem)
        # The worker runs tick immediately after setup. Apply the call policy
        # there, even if a call arrived while the serial port was reopening.
        print('USB call controls:', 'ready' if self.available else 'unavailable',flush=True)

    def refresh_audio(self,m,t):
        # The USB audio device can appear after the AT port on reconnect.
        if not self.pcm_path or t<self.next_audio_check:return
        present=os.path.exists(self.pcm_path)
        if present and not self.info.get('AT+CPCMREG=?'):
            try:self.info['AT+CPCMREG=?']=m.at('AT+CPCMREG=?',3)
            except Rejected:pass
        self.next_audio_check=t+(10 if present and not self.info.get('AT+CPCMREG=?') else 2)
        ready=present and bool(self.info.get('AT+CPCMREG=?'))
        if ready!=self.available:
            self.available=ready
            print('USB call controls:', 'ready' if ready else 'unavailable',flush=True)

    def ims_status(self,m):
        try:
            lines=m.at('AT+CGDCONT?',4)
            cid=next((r[1] for line in lines if (r:=re.match(r'\+CGDCONT: *([0-9]+),"[^"]+","ims"',line,re.I))),None)
            if not cid:return 'unknown'
            active=any(x.replace(' ','')=='+CGACT:'+cid+',1' for x in m.at('AT+CGACT?',3))
            status='active' if active else 'inactive'
            if self.info.get('ims')!=status:print('IMS context:',status,flush=True)
            self.info['ims']=status
            return status
        except Rejected:return 'unknown'

    def diagnose(self,m,stage,error):
        msg=re.sub(r'[^a-zA-Z0-9:,. +_-]','',str(error))
        if stage.startswith('qmi'):
            self.call.update(failure_step=stage,response=msg[:60] if re.fullmatch(r'QMI [A-Za-z0-9 ]{1,55}',msg) else 'QMI unavailable')
            return
        msg=re.sub(r'[0-9]{4,}','...',msg[:80])
        try:
            cause=next((x for x in m.at('AT+CEER',3) if x.startswith('+CEER:')),'unknown')
            cause=re.sub(r'[0-9]{4,}','...',cause[:100])
        except Exception:cause='unknown'
        print('Call failure',stage,msg,cause,flush=True)
        self.call['failure_step']=stage
        self.call['response']=msg
        self.call['cause']=cause

    def lines(self,m):
        result={}
        for line in m.at('AT+CLCC',2):
            match=CLCC.match(line)
            if not match:continue
            slot,direction,status,number,kind=match.groups()
            slot,status=int(slot),int(status)
            # A change during the query can yield multiple rows for one slot.
            if status==6:
                result.pop(slot,None)
                continue
            if status in INCOMING and direction!='1':continue
            number=number or '未知'
            if kind=='145' and number.isdigit():number='+'+number
            result[slot]=(status,number,slot)
        return list(result.values())

    def listing(self,m):
        rows=self.lines(m)
        if self.incoming_slot is not None:
            for row in rows:
                if row[2]==self.incoming_slot:return row
            return None
        if rows:return next((r for r in rows if r[0] not in INCOMING),rows[0])
        return None

    def same_incoming(self,line):
        return (line and line[0] in INCOMING and line[2]==self.incoming_slot and
                (self.call['peer']=='未知' or line[1]=='未知' or self.call['peer']==line[1]))

    def snapshot(self,viewer=None):
        with lock:
            if not self.call:return None
            result=dict(self.call,rx=self.link.rx if self.link else 0,tx=self.link.tx if self.link else 0)
            if self.call['status']=='ringing':
                result.update(audio_ready=self.available,answer_error=self.answer_error)
            elif viewer and self.link and self.link.owner!=viewer:
                result['other_device']=True
            return result

    def transition(self,status,**fields):
        x=self.call
        x.update(status=status,version=x['version']+1,updated_at=now(),**fields)
        save('call',x,'call.'+status)

    def begin(self,peer,incoming=False):
        self.started=clock()
        self.answer_error=None
        self.connected=None
        self.next_check=0
        self.end_reason=None
        self.call=dict(id=uid(),peer=peer,direction='in' if incoming else 'out',version=0)
        self.transition('ringing' if incoming else 'preparing')

    def bind(self,session,owner):
        bridge=media.sessions.get(session)
        if not bridge or bridge.owner!=owner or bridge.claimed or not bridge.ready():fail('MEDIA_NOT_READY')
        bridge.claimed=True
        self.link=bridge
        self.last_media=clock()

    def dial(self,number,session,owner,key,route="at"):
        number=normalize(number)
        if route not in ('at','qmi'):fail('INVALID_ROUTE')
        if route=='qmi' and not os.path.exists(qmi_client.SOCKET):fail('QMI_OFFLINE')
        if self.call or self.busy:fail('LINE_BUSY')
        if clock()-self.last_dial<5:fail('RATE_LIMIT')
        if sql('select 1 from requests where key=?',key).fetchone():fail('ALREADY_REQUESTED')
        self.bind(session,owner)
        self.begin(number)
        self.call['route']=route
        self.last_dial=clock()
        sql('insert into requests values(?,?,?)',key,'call',self.call['id'])
        return self.snapshot()

    def action(self,id,op,session,owner,tone=None):
        if not self.call or self.call['id']!=id:fail('CALL_ENDED')
        if op=='answer':
            if self.call['status']!='ringing' or self.end_reason:fail('NOT_RINGING')
            if not self.available:fail('VOICE_UNVERIFIED')
            self.bind(session,owner)
            self.answer_error=None
            self.transition('answering')
        elif op=='reject':
            # A decline can arrive after another device has already claimed audio.
            if self.call['status']!='ringing' or self.end_reason:fail('NOT_RINGING')
            self.end_reason='rejected'
        elif op=='hangup':
            if self.call['status']=='ringing' or not self.link or self.link.owner!=owner:
                fail('NOT_CALL_OWNER')
            self.end_reason='local_hangup'
        elif op=='dtmf':
            if self.call['status']!='connected' or not self.link or self.link.owner!=owner or not re.fullmatch('[0-9*#]',tone or ''):fail('INVALID_TONE')
            self.tones.append(tone)
        else:fail('INVALID_ACTION')
        return self.snapshot()

    def close_direct(self):
        direct,self.direct=self.direct,None
        return direct.close() if direct else False

    def finish(self,reason):
        missed=None
        self.close_direct()
        if self.link:self.link.stop()
        with tx():
            if self.call:
                status='blocked' if reason=='policy_disabled' else ('missed' if self.call['status']=='ringing' and reason=='remote_end' else 'ended')
                self.transition(status,reason=reason,ended_at=now(),duration=int(clock()-self.connected) if self.connected else 0,
                                rx=self.link.rx if self.link else 0,tx=self.link.tx if self.link else 0)
                if status=='missed':missed=self.call['id']
            self.call=None
            self.incoming_slot=None
            self.next_idle=0
            self.ring_until=0
            self.link=None
            self.tones.clear()
            self.end_reason=None
            self.connected=None

        if missed:alerts.emit('missed',missed)

    def hangup(self,m):
        if self.close_direct():return
        state=self.call['status'] if self.call else None
        if state=='preparing':return  # This client has not sent a dial command.
        for _ in range(3):
            # CHUP acts on the line. A slot can already belong to a new
            # incoming call when an earlier outbound attempt is cancelled.
            try:rows=self.lines(m)
            except (Rejected,TimeoutError):
                if not self.connected:raise
                # A failed list query must not prevent release of a live call.
                rows=[]
            if state in ('ringing','answering'):
                if len(rows)!=1 or not self.same_incoming(rows[0]):return
            elif rows and all(r[0] in INCOMING for r in rows):
                if state!='connecting' or len(rows)!=1 or not self.same_incoming(rows[0]):return
            try:m.at('AT+CHUP',3)
            except Rejected:pass
            remaining=self.listing(m)
            if not remaining or (remaining[0] in INCOMING and self.incoming_slot is None):return
            time.sleep(.15)
        raise RuntimeError('hangup failed')

    def end(self,m,reason,hang=True):
        if hang:self.hangup(m)
        if self.connected:
            try:m.at('AT+CPCMREG=0',2)
            except Rejected:pass
        self.finish(reason)
        m.ring=False

    def disconnect(self,m,reason):
        """Leave an unanswered call on the modem while the port recovers."""
        if not self.call:return
        if self.call['status']=='ringing' and not self.end_reason:
            if reason=='modem_fault' and m and clock()-self.started<60:
                self.next_check=0
                return
            return self.finish(reason)
        try:
            if m:self.end(m,reason)
            else:self.finish(reason)
        except Exception:self.finish(reason)

    def tick(self,m,policy):
        t=clock()
        if not self.call or self.call['status']=='ringing':
            self.refresh_audio(m,t)
        if not self.call:
            if not (self.pcm_path or self.available or m.ring or t<self.ring_until):return
            if not m.ring and t<self.next_idle:return
            if m.ring:
                if t>=self.ring_until:print('Incoming call indication',flush=True)
                self.ring_until=t+3
            self.next_idle=t+(.2 if t<self.ring_until else 3)
            m.ring=False
            rows=self.lines(m)
            if not rows:
                self.pending_id=None
                return
            line=next((r for r in rows if r[0] in INCOMING),None)
            if not line:
                if not self.call:self.hangup(m)
                return
            with tx():
                if self.call:return
                rule=policy()
                enabled=rule['enabled']
                filtered=rule.get('contacts_only',False) and not known_caller(line[1])
                if filtered and line[1]=='未知':
                    # Caller ID can follow the first RING. Wait silently for it.
                    if not self.pending_id or self.pending_id[0]!=line[2]:
                        self.pending_id=(line[2],t)
                    if t-self.pending_id[1]<1.5:
                        self.next_idle=t+.2
                        return
                self.pending_id=None
                if not filtered:
                    self.begin(line[1],True)
                    self.incoming_slot=line[2]
            if filtered:
                # Never publish a ringing event or expose a pending CallKit call.
                current=self.lines(m)
                if len(current)!=1 or current[0]!=line:
                    self.next_idle=t+.2
                    return
                try:m.at('AT+CHUP',3)
                except Rejected:
                    self.next_idle=t+.5
                    return
                with tx():
                    save('call',dict(peer=line[1],direction='in',status='blocked',
                         reason='contacts_only',version=1,updated_at=now()),'call.blocked')
                return
            print('Incoming call:', 'ringing' if enabled else 'policy disabled',flush=True)
            if not enabled:self.end(m,'policy_disabled')
            else:alerts.emit('incoming',self.call['id'])
            return
        m.ring=False
        with tx():
            allowed=policy()['enabled']
            owner_ok=not self.link or bool(sql('select 1 from clients where id=?',self.link.owner).fetchone())
            state=self.call['status']
        if self.end_reason:return self.end(m,self.end_reason,state!='preparing')
        if not owner_ok:return self.end(m,'revoked',state!='preparing')
        if not allowed and state!='connected':return self.end(m,'policy_disabled',state!='preparing')
        if self.link:
            if self.link.ready():self.last_media=t
            if self.link.fault or t-self.last_media>7:return self.end(m,self.link.fault or 'media_lost',state!='preparing')
        if state in ('preparing','answering'):
            try:
                stage='sim'
                m.check_sim()
                stage='audio_port'
                self.link.prepare()
                stage='call_list'
                rows=self.lines(m)
                if state=='answering':
                    if len(rows)!=1 or not self.same_incoming(rows[0]):return self.end(m,'remote_end',False)
                elif rows:return self.end(m,'busy',False)
                with tx():
                    if not policy()['enabled'] or self.end_reason or not self.link.ready():
                        self.end_reason='cancelled'
                        return
                    self.transition('dialing' if state=='preparing' else 'connecting')
                stage='dial' if state=='preparing' else 'answer'
                if state=='preparing' and self.call.get('route')=='qmi':
                    stage='qmi_dial'
                    self.direct=qmi_client.Session()
                    self.direct.dial(self.call['peer'])
                else:
                    m.at('ATD'+self.call['peer']+';' if state=='preparing' else 'ATA',7)
                self.attempt=clock()
                self.next_check=self.attempt+.2
            except Rejected as error:
                self.diagnose(m,stage,error)
                not_started=stage in ('sim','audio_port','call_list') or (stage=='qmi_dial' and str(error).startswith(('QMI busy','QMI code ','QMI offline','QMI interface','QMI invalid')))
                self.end(m,'modem_rejected',not not_started)
            except OSError as error:
                if stage=='audio_port' and state=='answering':
                    # No ATA was issued. Keep ringing and require a new tap
                    # after the port recovers, never answer automatically.
                    self.link.stop()
                    with tx():
                        self.link=None
                        self.answer_error='port_error'
                        self.next_check=self.next_audio_check=0
                        self.transition('ringing')
                    return
                self.diagnose(m,stage,type(error).__name__)
                self.end(m,'port_error',stage not in ('sim','audio_port','call_list'))
            return
        if not self.connected and t-self.started>65:return self.end(m,'timeout')
        if self.connected and (t-self.connected>3600 or t-max(self.connected,self.link.last_pcm)>4):
            return self.end(m,'limit' if t-self.connected>3600 else 'no_pcm')
        if self.tones:
            try:m.at('AT+VTS='+self.tones.popleft(),2)
            except Rejected:pass
        if t<self.next_check:return
        self.next_check=t+.6
        try:
            line=self.direct.status(self.call['peer']) if self.direct else self.listing(m)
        except Rejected as exc:
            if not self.direct:raise
            self.diagnose(m,'qmi_state',exc)
            return self.end(m,'remote_end' if self.connected else 'modem_rejected')
        if not line:
            if state in ('dialing','connecting') and t-self.attempt<2:return
            if not self.connected and state!='ringing':
                if self.direct:self.diagnose(m,'qmi_state','QMI no active call')
                else:self.diagnose(m,'setup','NO CARRIER')
            return self.end(m,'remote_end',False)
        if state=='ringing':
            if not self.same_incoming(line):return self.end(m,'remote_end',False)
            if self.call['peer']=='未知' and line[1]!='未知':
                with tx():self.transition('ringing',peer=line[1])
            return
        if line[0] in INCOMING:
            # A just-answered call may still show as ringing for a moment.
            # Never hold an unrelated caller behind the old session timer.
            if state=='connecting' and self.same_incoming(line) and t-self.attempt<2:return
            return self.end(m,'remote_end',False)
        if line[0]==3 and state=='dialing':
            with tx():self.transition('alerting')
        if line[0]==0 and not self.connected:
            self.connected=clock()
            try:
                if any('CPCMFRM: 1' in x for x in self.info.get('AT+CPCMFRM?',[])):m.at('AT+CPCMFRM=0',2)
                m.at('AT+CPCMREG=1',3)
                self.link.start()
            except Rejected:return self.end(m,'pcm_rejected')
            with tx():self.transition('connected',answered_at=now())
calls=Calls()
