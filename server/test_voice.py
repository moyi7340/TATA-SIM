import os,tempfile,unittest,time,threading,pty,select
from unittest.mock import Mock,patch
from types import SimpleNamespace
if 'DATA_DIR' not in os.environ:
    demo=tempfile.TemporaryDirectory()
    os.environ.update(MODE='demo',DATA_DIR=demo.name)
import voice,media
from store import sql,tx,uid,get

class Device:
    def __init__(self):self.commands=[];self.current=[]
    def at(self,cmd,*_):
        self.commands.append(cmd)
        if cmd=='AT+CLCC':return self.current
        if cmd=='AT+CHUP':self.current=[]
        return ['OK']
    def check_sim(self):pass
    ring=False

class VoiceTests(unittest.TestCase):
    def setUp(self):
        emit=patch.object(voice.alerts,'emit')
        self.notify=emit.start()
        self.addCleanup(emit.stop)
        self.calls=voice.Calls()
        self.calls.available=True
        self.modem=Device()
        self.user=uid()
        self.link=Mock(owner=self.user,claimed=False,rx=4,tx=3,last_pcm=0,fault=None)
        self.link.ready.return_value=True
        self.sid=uid()
        media.sessions[self.sid]=self.link
        with tx():sql('insert into clients values(?,?,?,null)',uid(),self.user,'test')
    def tearDown(self):
        media.sessions.pop(self.sid,None)
        with tx():sql('delete from clients where id=?',self.user)
    def tick(self,on=True):
        self.calls.next_check=0
        self.calls.tick(self.modem,lambda:dict(enabled=on))
    def test_filter_private_and_contact(self):
        rule=lambda:dict(enabled=True,contacts_only=True)
        self.modem.current=['+CLCC: 1,1,4,0,0']
        def ring():
            self.modem.ring=True
            self.calls.tick(self.modem,rule)
        ring()
        self.assertNotIn('AT+CHUP',self.modem.commands)
        self.calls.pending_id=(1,voice.clock()-2)
        ring()
        self.assertIn('AT+CHUP',self.modem.commands)
        self.assertIsNone(self.calls.snapshot())
        self.assertEqual(voice.items('call',1)[0]['status'],'blocked')
        self.modem.current=['+CLCC: 1,1,4,0,0,"8613800000000",145']
        with patch.object(voice,'items',return_value=[dict(peer='13800000000',deleted=True)]):
            ring()
        self.assertEqual(self.modem.commands.count('AT+CHUP'),2)
        self.notify.assert_not_called()
        self.modem.current=['+CLCC: 1,1,4,0,0,"14155550129",145']
        with patch.object(voice,'items',return_value=[dict(peer='(415) 555-0129')]):
            ring()
        self.assertEqual(self.calls.snapshot()['status'],'ringing')
        self.notify.assert_called_once()
        self.assertEqual(voice.caller_key('+8613800000000'),voice.caller_key('13800000000'))
        self.assertNotEqual(voice.caller_key('+4414155550129'),voice.caller_key('4155550129'))
    def test_single_push_despite_repeated_ring(self):
        self.modem.current=['+CLCC: 1,1,4,0,0']
        self.tick()
        key=self.calls.call['id']
        for _ in range(5):
            self.modem.ring=True
            self.tick()
        self.notify.assert_called_once_with('incoming',key)
        self.modem.current=[]
        self.tick()
        self.tick()
        self.assertEqual([c.args for c in self.notify.call_args_list],[('incoming',key),('missed',key)])

    def test_no_calls_push_when_disabled(self):
        self.modem.current=['+CLCC: 1,1,4,0,0']
        self.tick(False)
        self.notify.assert_not_called()

    def test_explicit_decline_no_missed_notification(self):
        self.modem.current=['+CLCC: 1,1,4,0,0']
        self.tick()
        key=self.calls.call['id']
        with tx():self.calls.action(key,'reject','',self.user)
        self.tick()
        self.notify.assert_called_once_with('incoming',key)
        self.assertEqual(get(key)['reason'],'rejected')
    def test_dial_media_timeout(self):
        with tx():x=self.calls.dial('+14155550123',self.sid,self.user,uid())
        self.tick()
        self.assertIn('ATD+14155550123;',self.modem.commands)
        self.modem.current=['+CLCC: 1,0,0,0,0,"14155550123",145']
        self.tick()
        self.assertIn('AT+CPCMREG=1',self.modem.commands)
        self.link.start.assert_called_once()
        self.link.ready.return_value=False
        self.calls.last_media-=11
        self.tick()
        self.assertIn('AT+CHUP',self.modem.commands)
        self.assertEqual(get(x['id'])['reason'],'media_lost')
    def test_incoming(self):
        self.modem.ring=True
        self.modem.current=['+CLCC: 1,1,4,0,0,"14155550123",145']
        self.tick()
        id=self.calls.call['id']
        with tx():self.calls.action(id,'answer',self.sid,self.user)
        self.tick()
        self.assertIn('ATA',self.modem.commands)
        self.modem.current=['+CLCC: 1,1,0,0,0,"14155550123",145']
        self.tick()
        with tx():self.calls.action(id,'dtmf','',self.user,'#')
        self.tick(False)
        self.assertIn('AT+VTS=#',self.modem.commands)
        self.modem.current=[]
        self.tick()
        self.assertEqual(get(id)['reason'],'remote_end')
    def test_off(self):
        self.modem.ring=True
        self.modem.current=['+CLCC: 1,1,4,0,0']
        self.tick(False)
        self.assertIn('AT+CHUP',self.modem.commands)
        self.assertNotIn('ATA',self.modem.commands)

    def test_last_update_per_slot_wins(self):
        self.modem.current=['+CLCC: 2,1,4,0,0','+CLCC: 2,1,6,0,0']
        self.modem.ring=True
        self.tick()
        self.assertIsNone(self.calls.snapshot())
        self.modem.current=['+CLCC: 2,1,6,0,0','+CLCC: 2,1,4,0,0',
                            '+CLCC: 2,1,4,0,0,"14155550123",145']
        self.modem.ring=True
        self.tick()
        self.assertEqual(self.calls.snapshot()['peer'],'+14155550123')
        self.assertEqual(len(self.calls.lines(self.modem)),1)
        self.assertNotIn('ATA',self.modem.commands)
        self.assertNotIn('AT+CHUP',self.modem.commands)

    @patch.dict(os.environ,{'PCM_PORT':'/dev/test-pcm'})
    def test_automatic_reports_unsupported_still_polls(self):
        normal=self.modem.at
        def at(cmd,*args):
            if cmd=='AT+CLCC=1':raise voice.Rejected('ERROR')
            return normal(cmd,*args)
        self.modem.at=at
        self.calls.setup(self.modem)
        self.modem.current=['+CLCC: 1,1,4,0,0']
        self.tick()
        self.assertEqual(self.calls.snapshot()['status'],'ringing')
        self.assertNotIn('ATA',self.modem.commands)
        self.assertNotIn('AT+CHUP',self.modem.commands)

    @patch.dict(os.environ,{'PCM_PORT':'/dev/test-pcm'})
    @patch('voice.os.path.exists',return_value=False)
    def test_late_pcm_preserves_incoming(self,present):
        self.calls.setup(self.modem)
        self.modem.current=['+CLCC: 1,1,4,0,0']
        self.modem.ring=True
        self.tick()
        before=self.calls.snapshot()
        self.assertFalse(before['audio_ready'])
        with self.assertRaises(voice.HTTPException) as err:
            self.calls.action(before['id'],'answer',self.sid,self.user)
        self.assertEqual(err.exception.detail,'VOICE_UNVERIFIED')
        self.assertFalse(self.link.claimed)
        present.return_value=True
        self.calls.next_audio_check=0
        self.tick()
        self.assertEqual(self.calls.snapshot()['id'],before['id'])
        self.assertTrue(self.calls.snapshot()['audio_ready'])
        self.assertNotIn('AT+CHUP',self.modem.commands)
        self.assertNotIn('ATA',self.modem.commands)
        with tx():self.calls.action(before['id'],'answer',self.sid,self.user)
        self.tick()
        self.assertEqual(self.modem.commands.count('ATA'),1)

    @patch.dict(os.environ,{'PCM_PORT':os.devnull})
    def test_pcm_capability_recheck_after_reconnect(self):
        send=self.modem.at
        def initial(cmd,*args):
            if cmd=='AT+CPCMREG=?':raise voice.Rejected('ERROR')
            return send(cmd,*args)
        with patch.object(self.modem,'at',initial):
            self.calls.setup(self.modem)
        self.assertFalse(self.calls.available)
        self.calls.next_audio_check=0
        self.tick()
        self.assertTrue(self.calls.available)
        self.assertNotIn('AT+CHUP',self.modem.commands)

    def test_disabled_policy_without_pcm(self):
        self.calls.available=False
        self.modem.current=['+CLCC: 1,1,4,0,0']
        self.modem.ring=True
        self.tick(False)
        self.assertEqual(self.modem.commands.count('AT+CHUP'),1)
        self.assertIsNone(self.calls.call)

    def test_busy_pcm_does_not_decline_or_auto_answer(self):
        self.modem.current=['+CLCC: 1,1,4,0,0']
        self.tick()
        first=self.calls.call['id']
        self.link.prepare.side_effect=OSError('busy')
        with tx():self.calls.action(first,'answer',self.sid,self.user)
        self.tick()
        self.link.stop.assert_called_once()
        self.assertIsNone(self.calls.link)
        self.tick()
        self.assertEqual(self.calls.snapshot()['answer_error'],'port_error')
        self.assertEqual(self.calls.snapshot()['id'],first)
        self.assertEqual(self.calls.snapshot()['status'],'ringing')
        self.assertNotIn('ATA',self.modem.commands)
        self.assertNotIn('AT+CHUP',self.modem.commands)

    def test_outbound_pcm_fault_does_not_hang_up_incoming(self):
        with tx():x=self.calls.dial('+14155550123',self.sid,self.user,uid())
        self.modem.current=['+CLCC: 1,1,4,0,0']
        self.link.prepare.side_effect=OSError('busy')
        self.tick()
        self.assertEqual(get(x['id'])['reason'],'port_error')
        self.tick()
        self.assertEqual(self.calls.snapshot()['status'],'ringing')
        self.assertNotIn('AT+CHUP',self.modem.commands)
        self.assertFalse(any(c.startswith('ATD') for c in self.modem.commands))

    @patch.dict(os.environ,{'PCM_PORT':os.devnull})
    def test_ring_survives_setup_and_serial_reconnect(self):
        self.modem.current=['+CLCC:  1,  1,  4, 0, 0, "14155550123", 145']
        self.calls.setup(self.modem)
        self.tick()
        x=self.calls.snapshot()
        self.assertEqual((x['status'],x['peer']),('ringing','+14155550123'))
        self.calls.disconnect(self.modem,'modem_fault')
        self.calls.setup(self.modem)
        self.tick()
        self.assertEqual(self.calls.call['id'],x['id'])
        self.assertNotIn('AT+CHUP',self.modem.commands)
        self.assertNotIn('ATA',self.modem.commands)
        self.modem.current=[]
        self.tick()
        self.assertEqual(get(x['id'])['status'],'missed')

    @patch('voice.clock')
    def test_ring_before_list(self,clock):
        clock.return_value=100
        self.modem.ring=True
        self.tick()
        self.assertIsNone(self.calls.call)
        clock.return_value=100.25
        self.modem.current=['+CLCC: 1,1,6,0,0', '+CLCC: 2,1,4,0,0']
        self.tick()
        self.assertEqual(self.calls.call['status'],'ringing')
        self.assertEqual(self.calls.call['peer'],'未知')
        self.modem.current=['+CLCC: 2,1,4,0,0,"+14155550123",145']
        self.tick()
        self.assertEqual(self.calls.call['peer'],'+14155550123')
        self.assertNotIn('AT+CHUP',self.modem.commands)

    def test_single_waiting_call_requires_explicit_answer(self):
        self.modem.current=['+CLCC: 3,1,5,0,0']
        self.tick()
        self.assertNotIn('ATA',self.modem.commands)
        with tx():self.calls.action(self.calls.call['id'],'answer',self.sid,self.user)
        self.tick()
        self.assertIn('ATA',self.modem.commands)

    def test_answer_does_not_transfer_to_new_caller(self):
        self.modem.current=['+CLCC: 1,1,4,0,0,"14155550123",145']
        self.tick()
        first=self.calls.call['id']
        with tx():self.calls.action(first,'answer',self.sid,self.user)
        self.modem.current=['+CLCC: 1,1,4,0,0,"14155550124",145']
        self.tick()
        self.tick()
        self.assertNotIn('ATA',self.modem.commands)
        self.assertNotIn('AT+CHUP',self.modem.commands)
        self.assertNotEqual(self.calls.call['id'],first)

    def test_only_disconnect_is_not_a_call(self):
        self.modem.current=['+CLCC: 1,1,6,0,0']
        self.tick()
        self.assertIsNone(self.calls.call)
        self.assertNotIn('AT+CHUP',self.modem.commands)

    def test_orphaned_connected_still_hangs_up(self):
        self.modem.current=['+CLCC: 1,0,0,0,0']
        self.tick()
        self.assertIn('AT+CHUP',self.modem.commands)

    def test_ringing_restart_preserves_network_call(self):
        self.modem.current=['+CLCC: 1,1,4,0,0']
        self.tick()
        self.calls.disconnect(self.modem,'shutdown')
        self.assertNotIn('AT+CHUP',self.modem.commands)
        self.assertIsNone(self.calls.call)

    def test_reject_does_not_hang_up_replacement(self):
        self.modem.current=['+CLCC: 1,1,4,0,0']
        self.tick()
        with tx():self.calls.action(self.calls.call['id'],'reject','',self.user)
        self.modem.current=['+CLCC: 2,1,4,0,0']
        self.tick()
        self.assertNotIn('AT+CHUP',self.modem.commands)

    def test_end_outgoing_does_not_decline_new_caller(self):
        with tx():old=self.calls.dial('+14155550123',self.sid,self.user,uid())
        self.tick()
        self.modem.current=['+CLCC: 1,0,3,0,0']
        self.tick()
        self.modem.current=['+CLCC: 1,1,4,0,0,"14155550124",145']
        with tx():self.calls.action(old['id'],'hangup','',self.user)
        self.tick()
        self.tick()
        self.assertNotIn('AT+CHUP',self.modem.commands)
        self.assertEqual(self.calls.call['status'],'ringing')
        self.assertEqual(self.calls.call['peer'],'+14155550124')

    def test_reused_slot_after_ata_is_new_call(self):
        self.modem.current=['+CLCC: 1,1,4,0,0,"14155550123",145']
        self.tick()
        old=self.calls.call['id']
        with tx():self.calls.action(old,'answer',self.sid,self.user)
        self.tick()
        self.modem.current=['+CLCC: 1,1,4,0,0,"14155550124",145']
        self.tick()
        self.tick()
        self.assertNotEqual(self.calls.call['id'],old)
        self.assertEqual(self.calls.call['status'],'ringing')
        self.assertEqual(self.modem.commands.count('ATA'),1)
        self.assertNotIn('AT+CHUP',self.modem.commands)

    def test_incoming_replaces_alerting_without_waiting_for_timeout(self):
        with tx():self.calls.dial('+14155550123',self.sid,self.user,uid())
        self.tick()
        self.modem.current=['+CLCC: 2,1,4,0,0,"14155550124",145']
        self.tick()
        self.tick()
        self.assertEqual(self.calls.call['direction'],'in')
        self.assertNotIn('AT+CHUP',self.modem.commands)

    def test_port_fault_before_outgoing_dial_does_not_decline(self):
        with tx():self.calls.dial('+14155550123',self.sid,self.user,uid())
        self.modem.current=['+CLCC: 2,1,4,0,0']
        self.calls.disconnect(self.modem,'modem_fault')
        self.tick()
        self.assertNotIn('AT+CHUP',self.modem.commands)
        self.assertEqual(self.calls.call['status'],'ringing')

    def test_failed_list_still_releases_connected_call(self):
        with tx():x=self.calls.dial('+14155550123',self.sid,self.user,uid())
        self.tick()
        self.modem.current=['+CLCC: 1,0,0,0,0']
        self.tick()
        with tx():self.calls.action(x['id'],'hangup','',self.user)
        with patch.object(self.calls,'lines',side_effect=[voice.Rejected('ERROR'),[]]):
            self.tick()
        self.assertIn('AT+CHUP',self.modem.commands)
        self.assertEqual(get(x['id'])['reason'],'local_hangup')

    def test_guard(self):
        for n in ['911','+86110','110','12345;ATH','+1234567\rAT']:
            with self.assertRaises(voice.HTTPException):voice.normalize(n)
        self.link.ready.return_value=False
        with self.assertRaises(voice.HTTPException):self.calls.dial('14155550123',self.sid,self.user,uid())
        self.assertFalse(self.modem.commands)
    def test_pcm(self):
        master,slave=pty.openpty()
        b=media.Bridge('test')
        try:
            with patch.dict(os.environ,{'PCM_PORT':os.ttyname(slave)}):b.prepare()
            b.start()
            received=bytearray()
            os.set_blocking(master,False)
            for i in range(36):
                b.up.append(b'\x01\x02'*160)
                os.write(master,b'\x03\x04'*160)
                time.sleep(.02)
                if select.select([master],[],[],0)[0]:received.extend(os.read(master,4096))
                self.assertIsNone(b.fault)
            self.assertGreater(b.tx,5)
            self.assertEqual(b.down.pop(),b'\x03\x04'*160)
            self.assertEqual(received[:320],b'\x01\x02'*160)
        finally:b.stop();os.close(master);os.close(slave)

    @patch('voice.os.path.exists',return_value=True)
    @patch('voice.qmi_client.Session')
    def test_qmi_voice(self,fake,_):
        direct=fake.return_value
        direct.status.side_effect=[(3,'x'),(0,'x')]
        with tx():x=self.calls.dial('+14155550123',self.sid,self.user,uid(),'qmi')
        self.tick()
        direct.dial.assert_called_once_with('+14155550123')
        self.tick()
        self.assertEqual(self.calls.call['status'],'alerting')
        self.tick()
        self.assertEqual(self.calls.call['status'],'connected')
        self.assertIn('AT+CPCMREG=1',self.modem.commands)
        with tx():self.calls.action(x['id'],'hangup','',self.user)
        self.tick()
        direct.close.assert_called_once()
        self.assertEqual(get(x['id'])['route'],'qmi')
        self.assertFalse(any(c.startswith('ATD') for c in self.modem.commands))

    @patch('voice.os.path.exists',return_value=True)
    @patch('voice.qmi_client.Session')
    def test_qmi_no_redial(self,fake,_):
        fake.return_value.dial.side_effect=voice.Rejected('QMI code 3 end 101')
        with tx():x=self.calls.dial('+14155550123',self.sid,self.user,uid(),'qmi')
        self.tick()
        self.assertEqual(get(x['id'])['response'],'QMI code 3 end 101')
        self.assertFalse(any(c.startswith('ATD') for c in self.modem.commands))
        self.assertIsNone(self.calls.call)
