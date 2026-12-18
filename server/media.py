"""One local WebRTC audio session per paired client. Never record PCM."""
import asyncio, time, threading, os, ipaddress, re
from collections import deque
from fractions import Fraction
import serial
from store import uid

sessions={}
clock=time.monotonic

def validate_sdp(sdp,peer):
    if len(sdp)>24000 or len(re.findall('^m=',sdp,re.M))!=1 or 'm=audio ' not in sdp:
        raise ValueError('audio only')
    # ICE is LAN-only. Peer-reflexive ICE also works with browser mDNS masking.
    out=[]
    for line in sdp.splitlines():
        if line.startswith('a=candidate:'):
            fields=line.split()
            if len(fields)<8 or fields[2].lower()!='udp' or fields[7]!='host':continue
            if fields[4].endswith('.local'):
                fields[4]=peer
                line=' '.join(fields)
            if fields[4]!=peer:continue
            if not ipaddress.ip_address(peer).is_private:continue
        out.append(line)
    return '\r\n'.join(out)+'\r\n'

class Bridge:
    def __init__(self,owner):
        self.id=uid()
        self.owner=owner
        self.created=clock()
        self.rx=0
        self.tx=0
        self.mic=0
        self.last_pcm=0
        self.last_play=0
        self.fault=None
        self.claimed=False
        self.dead=False
        self.up=deque(maxlen=6)
        self.down=deque(maxlen=6)
        self.end=threading.Event()
        self.worker=None
        self.port=None
        self.pc=None

    def ready(self):
        return not self.dead and self.pc is not None and self.pc.connectionState=='connected' and clock()-self.mic<2 and clock()-self.last_play<2

    def prepare(self):
        self.port=serial.Serial(os.environ['PCM_PORT'],115200,timeout=.12,write_timeout=.2,exclusive=True)
        self.port.reset_input_buffer()

    def start(self):
        self.port.reset_input_buffer()
        self.worker=threading.Thread(target=self.pump,daemon=True)
        self.worker.start()

    def pump(self):
        # Check inbound frame cadence before writing to the configured USB interface.
        buf=bytearray()
        start=None
        validated=False
        try:
            while not self.end.is_set():
                raw=self.port.read(320-len(buf))
                if not raw:continue
                buf.extend(raw)
                if len(buf)<320:continue
                t=clock()
                if start is None:start=t
                self.rx+=1
                self.last_pcm=t
                if not validated and self.rx>=25:
                    rate=(self.rx-1)*320/max(t-start,.001)
                    if not 11000<=rate<=22000:
                        self.fault='pcm_format'
                        return
                    validated=True
                self.down.append(bytes(buf))
                buf.clear()
                if validated:
                    frame=self.up.popleft() if self.up else bytes(320)
                    if self.port.write(frame)!=320:raise IOError()
                    self.tx+=1
        except Exception:self.fault='pcm_io'

    def stop(self):
        self.end.set()
        self.dead=True
        if self.worker:self.worker.join(.45)
        if self.port:self.port.close()
        self.up.clear()
        self.down.clear()

    async def receive(self,track):
        import av
        resample=av.AudioResampler(format='s16',layout='mono',rate=8000,frame_size=160)
        try:
            while not self.dead:
                frame=await track.recv()
                for f in resample.resample(frame):
                    self.mic=clock()
                    if self.worker:self.up.append(bytes(f.planes[0])[:320])
        except Exception:self.fault='media_lost'

    async def negotiate(self,sdp):
        from aiortc import RTCPeerConnection,RTCSessionDescription,RTCConfiguration,AudioStreamTrack
        import av
        pc=self.pc=RTCPeerConnection(RTCConfiguration(iceServers=[]))
        bridge=self
        class Downlink(AudioStreamTrack):
            pts=0
            due=0
            async def recv(self):
                self.due=max(clock(),self.due+.02)
                await asyncio.sleep(max(0,self.due-clock()))
                data=bridge.down.popleft() if bridge.down else bytes(320)
                f=av.AudioFrame(format='s16',layout='mono',samples=160)
                f.planes[0].update(data)
                f.time_base=Fraction(1,8000)
                f.pts=self.pts
                f.sample_rate=8000
                self.pts+=160
                bridge.last_play=clock()
                return f
        @pc.on('track')
        def track_received(track):
            if track.kind=='audio':self.reader=asyncio.create_task(self.receive(track))
        try:
            await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp,type='offer'))
            pc.addTrack(Downlink())
            await pc.setLocalDescription(await pc.createAnswer())
            sessions[self.id]=self
            self.reaper=asyncio.create_task(self.cleanup())
            return dict(id=self.id,sdp=pc.localDescription.sdp,type='answer')
        except BaseException:
            await pc.close()
            raise

    async def cleanup(self):
        try:
            while not self.dead:
                if not self.claimed and (clock()-self.created>25 or self.pc.connectionState in ('failed','closed')):break
                await asyncio.sleep(.5)
        finally:
            sessions.pop(self.id,None)
            await self.pc.close()
