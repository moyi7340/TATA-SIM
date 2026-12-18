"""Exercise the real inbound gateway with virtual AT/PCM devices and local WebRTC.

Run in a separate process with the server dependencies. No SIM, microphone,
paired client, public ICE server or pre-existing database is used.
"""
import asyncio
import hashlib
import math
import os
import pty
import select
import struct
import sys
import tempfile
import threading
import time
import tty
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import av
import httpx
from aiortc import AudioStreamTrack, RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from cryptography.fernet import Fernet

SERVER = Path(__file__).resolve().parents[1] / 'server'
SIM = '12345678901234567890'
CALLER = '+14155550123'


def tone(hz):
    # Whole cycles per 20 ms frame. Use a different frequency in each direction.
    return struct.pack('<160h', *(int(7500 * math.sin(2 * math.pi * hz * n / 8000))
                                  for n in range(160)))


def has_tone(data, hz):
    samples = struct.unpack('<160h', data[:320])
    # Independent of phase shifts introduced by Opus and resampling.
    omega = 2 * math.pi * hz / 8000
    power = sum(sum(v * f(omega * n) for n, v in enumerate(samples)) ** 2
                for f in (math.sin, math.cos))
    return power > (160 * 600) ** 2


class Mic(AudioStreamTrack):
    pts = 0
    start = None

    async def recv(self):
        if self.start is None:
            self.start = time.monotonic()
        await asyncio.sleep(max(0, self.start + self.pts / 8000 - time.monotonic()))
        frame = av.AudioFrame(format='s16', layout='mono', samples=160)
        frame.planes[0].update(tone(600))
        frame.pts, frame.sample_rate, frame.time_base = self.pts, 8000, Fraction(1, 8000)
        self.pts += 160
        return frame


class ModemFixture:
    def __init__(self):
        self.at, self.at_slave = pty.openpty()
        self.pcm, self.pcm_slave = pty.openpty()
        for fd in (self.at_slave, self.pcm_slave):
            tty.setraw(fd)
        self.done = threading.Event()
        self.commands = []
        self.calls = []
        self.stream = False
        self.received = 0
        self.thread = threading.Thread(target=self.work, daemon=True)

    def emit(self, line):
        os.write(self.at, ('\r\n' + line + '\r\n').encode())

    def ring(self):
        self.calls = ['+CLCC: 1,1,4,0,0,"' + CALLER + '",145']
        # SIM7600 state-only path. There is no RING or +CLIP in this test.
        assert 'AT+CLCC=1' in self.commands
        self.emit(self.calls[0])

    def reply(self, cmd):
        self.commands.append(cmd)
        replies = {
            'AT+CGMM': 'SIMCOM_SIM7600NA-H',
            'AT+CICCID': '+ICCID: ' + SIM,
            'AT+CSQ': '+CSQ: 20,99',
            'AT+CEREG?': '+CEREG: 0,5',
            'AT+COPS?': '+COPS: 0,0,"Local test",7',
            'AT+CPCMREG=?': '+CPCMREG: (0,1)',
            'AT+CPCMFRM?': '+CPCMFRM: 0',
            'AT+CGDCONT?': '+CGDCONT: 2,"IPV4V6","ims"',
            'AT+CGACT?': '+CGACT: 2,1',
            'AT+CLCC?': '+CLCC: 1',
            'AT+CLCC': '\r\n'.join(self.calls),
        }
        if cmd == 'ATA':
            self.calls = ['+CLCC: 1,1,0,0,0,"' + CALLER + '",145']
        if cmd == 'AT+CHUP':
            self.calls = []
        if cmd.startswith('AT+CPCMREG=') and not cmd.endswith('?'):
            self.stream = cmd.endswith('=1')
        self.emit(replies.get(cmd, '') + '\r\nOK')

    def work(self):
        buf = audio = b''
        next_frame = 0
        while not self.done.is_set():
            ready, _, _ = select.select([self.at, self.pcm], [], [], .004)
            if self.at in ready:
                buf += os.read(self.at, 2048)
                while b'\r' in buf:
                    cmd, buf = buf.split(b'\r', 1)
                    self.reply(cmd.decode())
            if self.pcm in ready:
                audio += os.read(self.pcm, 4096)
                while len(audio) >= 320:
                    self.received += int(has_tone(audio, 600))
                    audio = audio[320:]
            now = time.monotonic()
            if self.stream and now >= next_frame:
                os.write(self.pcm, tone(950))
                next_frame = max(now, next_frame) + .02

    def close(self):
        self.done.set()
        self.thread.join(1)
        for fd in (self.at, self.at_slave, self.pcm, self.pcm_slave):
            os.close(fd)


async def wait_for(poll, condition, description, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = await poll()
        if condition(value):
            return value
        await asyncio.sleep(.06)
    raise TimeoutError(description)


async def run(modem, data_dir):
    key = data_dir / 'key'
    key.write_bytes(Fernet.generate_key())
    # Point the real worker exclusively at the two newly created terminals.
    for name in ('TELEGRAM_CONFIG', 'APNS_KEY', 'TATA_CLOUD_CONFIG'):
        os.environ.pop(name, None)
    os.environ.update(MODE='serial', DATA_DIR=str(data_dir), KEY_FILE=str(key),
                      AT_PORT=os.ttyname(modem.at_slave), PCM_PORT=os.ttyname(modem.pcm_slave),
                      SIM_HASH=hashlib.sha256(SIM.encode()).hexdigest())
    sys.path.insert(0, str(SERVER))
    import main as server
    assert server.root == data_dir.resolve() and not server.telegram_bridge.config
    assert not server.mock
    modem.thread.start()
    pair_code = server.uid()
    with server.tx():
        server.sql('insert into pairing values(?,?)', server.digest(pair_code), time.time()+60)
    transport = httpx.ASGITransport(app=server.app, client=('127.0.0.1', 30900))
    async with server.lifespan(server.app), httpx.AsyncClient(
        transport=transport, base_url='http://127.0.0.1/api/v1/', trust_env=False
    ) as client:
        async def api(path, method='GET', body=None):
            res = await client.request(method, path, json=body,
                                       headers={'Idempotency-Key': server.uid()})
            if res.status_code != 200:
                raise RuntimeError(path, res.status_code, res.json().get('code'))
            return res.json()

        pair = await api('auth/pair', 'POST', {'code': pair_code, 'name': 'Loopback test'})
        client.headers['Authorization'] = 'Bearer ' + pair['token']
        await wait_for(lambda: api('device/status'), lambda x: x['online'] and x['voice_available'],
                       'virtual audio and AT readiness')
        policy = await api('calls/policy')
        await api('calls/policy', 'PUT', {'enabled': True, 'expected_version': policy['version']})
        if '--mobile-browser' in sys.argv:
            from mobile_loopback import browser_check
            await browser_check(server, data_dir, modem)
            assert modem.commands.count('ATA')==modem.commands.count('AT+CHUP')==1
            assert not any(c.startswith(('ATD','AT+CMGS')) for c in modem.commands)
            return
        modem.ring()
        active = lambda: api('calls/active')
        call = await wait_for(active, lambda x: x and x['status']=='ringing', 'incoming ring')
        assert call['peer']==CALLER and call['audio_ready']
        assert 'AT+CHUP' not in modem.commands and 'ATA' not in modem.commands
        if '--mobile' in sys.argv or '--callkit' in sys.argv:
            from mobile_loopback import answer_over_socket
            await answer_over_socket(server, data_dir, modem, call, tone, has_tone, wait_for, native='--callkit' in sys.argv)
        else:
            await answer(client, api, modem, active, call)
        assert modem.commands.count('ATA')==modem.commands.count('AT+CHUP')==1
        assert not any(c.startswith(('ATD', 'AT+CMGS')) for c in modem.commands)


async def answer(client, api, modem, active, call):
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    pc.addTrack(Mic())
    reader = None
    received = 0

    @pc.on('track')
    def on_track(track):
        async def receive():
            nonlocal received
            resample = av.AudioResampler(format='s16', layout='mono', rate=8000, frame_size=160)
            while True:
                for frame in resample.resample(await track.recv()):
                    received += int(has_tone(bytes(frame.planes[0]), 950))
        nonlocal reader
        reader = asyncio.create_task(receive())

    try:
        await pc.setLocalDescription(await pc.createOffer())
        offer = pc.localDescription.sdp
        reply = await api('calls/media/offer', 'POST', {'sdp': offer})
        for sdp in (offer, reply['sdp']):
            addresses = [s.split()[4] for s in sdp.splitlines() if s.startswith('a=candidate:')]
            assert addresses and set(addresses)=={'127.0.0.1'}, addresses
        await pc.setRemoteDescription(RTCSessionDescription(type='answer', sdp=reply['sdp']))
        await wait_for(lambda: api('calls/media/'+reply['id']), lambda r: r['ready'], 'local WebRTC')
        base = 'calls/' + call['id'] + '/'
        unconfirmed = await client.post(base+'answer', json={'session': reply['id']})
        assert unconfirmed.status_code==409 and unconfirmed.json()['code']=='CONFIRM_REQUIRED'
        assert 'ATA' not in modem.commands and 'AT+CHUP' not in modem.commands
        await api(base+'answer', 'POST', {'session': reply['id'], 'confirmed': True})
        await wait_for(active, lambda r: r and r['status']=='connected', 'answer')
        await wait_for(active, lambda r: r and r['rx']>25 and r['tx']>12
                       and received>=12 and modem.received>=12, 'separate 600 and 950 Hz tones')
        print('Detected virtual audio frames: 600 Hz to modem', modem.received,
              '950 Hz to client', received)
        await api(base+'hangup','POST',{})
        await wait_for(active, lambda r: r is None, 'call released')
        record = (await api('calls/history'))[0]
        assert record['id']==call['id'] and record['direction']=='in'
        assert record['status']=='ended' and record['reason']=='local_hangup'
        assert record['answered_at'] and record['rx']>25 and record['tx']>12
        assert not modem.stream
        print('PASS: incoming, confirmation, answer, two-way audio, hangup, history')
    finally:
        if reader:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        await pc.close()
        await asyncio.sleep(.55)


if __name__=='__main__':
    if not __debug__:
        raise SystemExit('Run without Python optimization to keep all checks active')
    with tempfile.TemporaryDirectory(prefix='tata-audio-') as folder, \
         patch('aioice.ice.get_host_addresses', return_value=['127.0.0.1']):
        fixture = ModemFixture()
        try:
            asyncio.run(run(fixture, Path(folder)))
        finally:
            fixture.close()

