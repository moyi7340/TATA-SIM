"""A local pseudo-terminal fixture. No modem and no carrier traffic."""
import unittest,threading,pty,os,hashlib,select,subprocess,sys,tempfile
from unittest.mock import Mock,patch
from modem import Modem
from pdu import submit
class SerialTest(unittest.TestCase):
    def test_caller_id_during_command_or_poll(self):
        m=Modem.__new__(Modem)
        m.ring=m.scan=False
        m.port=Mock()
        m.port.read_until.side_effect=[b'+CLIP: 1,1\r\n',b'OK\r\n',b'+CLIP: "14155550123",145\r\n',b'+CSQ: 14,99\r\n',b'OK\r\n']
        self.assertEqual(m.at('AT+CLIP?'),['+CLIP: 1,1'])
        self.assertFalse(m.ring)
        self.assertEqual(m.signal(),-85)
        self.assertTrue(m.ring)
        for line in [b'RING',b'+CRING: VOICE',b'+CLIP: "",128',b'+CCWA: "14155550123",145,1',
                     b'+CLCC: 2,1,4,0,0',b'+CLCC: 1, 1, 5, 0, 0, "14155550123",145']:
            m.ring=False
            m.port.in_waiting=1
            def read():
                m.port.in_waiting=0
                return line+b'\r\n'
            m.port.readline.side_effect=read
            m.poll(self.fail)
            self.assertTrue(m.ring)

    def test_automatic_call_reports_separate_from_command_replies(self):
        m=Modem.__new__(Modem)
        m.ring=m.scan=False
        m.port=Mock(in_waiting=0)
        m.port.read_until.side_effect=[
            b'+CLCC: 1\r\n', b'OK\r\n',
            b'+CLCC: 3,0,3,0,0\r\n', b'+CLCC: 2,1,6,0,0\r\n', b'+CSQ: 14,99\r\n', b'OK\r\n',
            b'+CLCC: 2,1,4,0,0,"14155550123",145\r\n', b'+CSQ: 14,99\r\n', b'OK\r\n',
            b'+CLCC: 2,1,4,0,0\r\n', b'OK\r\n']
        self.assertEqual(m.at('AT+CLCC?'),['+CLCC: 1'])
        self.assertEqual(m.signal(),-85)
        self.assertFalse(m.ring)
        self.assertEqual(m.signal(),-85)
        self.assertTrue(m.ring)
        m.ring=False
        self.assertEqual(m.at('AT+CLCC'),['+CLCC: 2,1,4,0,0'])
        self.assertFalse(m.ring)

    def test_stale_call_report_does_not_become_current(self):
        m=Modem.__new__(Modem)
        m.ring=m.scan=False
        m.port=Mock(in_waiting=1)
        def read():
            m.port.in_waiting=0
            return b'+CLCC: 1,1,4,0,0\r\n'
        m.port.readline.side_effect=read
        m.port.read_until.return_value=b'OK\r\n'
        self.assertEqual(m.at('AT+CLCC'),[])
        self.assertTrue(m.ring)
        m.port.write.assert_called_once_with(b'AT+CLCC\r')

    def test_combined_incoming_sms_and_send_prompt(self):
        m=Modem.__new__(Modem)
        m.ring=m.scan=False
        m.port=Mock(in_waiting=0)
        m.port.read_until.return_value=b'\r\n+CMTI: "ME",3\r\n+CLCC: 2,1,4,0,0\r\n> '
        self.assertEqual(m.at('AT+CMGS=10',10,True),[])
        self.assertTrue(m.ring and m.scan)
        m.port.read_until.assert_called_once()

    def test_exchange(self):
        master,slave=pty.openpty()
        stop=threading.Event()
        commands=[]
        text="短信测试"
        x=bytes.fromhex(next(submit("10010",text)))
        pdu=(bytes([0,0])+x[3:10]+bytes(7)+x[10:]).hex()
        def run():
            buf=b''
            while not stop.is_set():
                if not select.select([master],[],[],.1)[0]:continue
                byte=os.read(master,1)
                if byte not in [b'\r',b'\x1a']:buf+=byte;continue
                cmd=buf.decode()
                commands.append(cmd)
                buf=b''
                if cmd.startswith('AT+CMGS='):
                    os.write(master,b'\r\n> ')
                    continue
                result={'AT+CGMM':'SIMCOM_SIM7600NA-H','AT+CICCID':'+ICCID: 12345678901234567890','AT+CSQ':'+CSQ: 14,99','AT+CMGL=4':'+CMGL: 1,0,,20\r\n'+pdu}.get(cmd,'')
                if byte==b'\x1a': result='+CMGS: 42'
                os.write(master,(result+'\r\nOK\r\n').encode())
        thread=threading.Thread(target=run,daemon=True)
        thread.start()
        try:
            with patch.dict(os.environ,{'SIM_HASH':hashlib.sha256(b'12345678901234567890').hexdigest()}):
                m=Modem(os.ttyname(slave))
                self.assertEqual(m.signal(),-85)
                m.poll(lambda _:False)
                self.assertNotIn('AT+CMGD=1',commands)
                m.scan=True
                m.ring=True
                m.poll(self.fail)
                self.assertTrue(m.ring and m.scan)
                self.assertNotIn('AT+CHUP',commands)
                m.ring=False
                m.poll(lambda raw:raw==pdu)
                self.assertIn('AT+CMGD=1',commands)
                self.assertNotIn('AT+CHUP',commands)
                refs=[]
                self.assertEqual(m.send('10010',text,refs.append),'submitted')
                self.assertEqual(refs,['42'])
                m.port.close()
        finally:
            stop.set()
            thread.join(1)
            os.close(master)
            os.close(slave)

    def test_real_mode_fails_closed(self):
        from cryptography.fernet import Fernet
        with tempfile.TemporaryDirectory() as d:
            key=os.path.join(d,'key')
            with open(key,'wb') as f:f.write(Fernet.generate_key())
            script="""import main as a
a.recover()
assert not a.current()['enabled']
assert not a.status()['online']
assert not any(getattr(r,'path','').endswith('/demo') for r in a.app.routes)
try:a.setpolicy(True,15)
except a.HTTPException as e:assert e.detail=='VOICE_UNVERIFIED'
else:raise AssertionError('voice')
"""
            subprocess.run([sys.executable,'-c',script],env=dict(os.environ,MODE='serial',DATA_DIR=d,KEY_FILE=key),check=True)
