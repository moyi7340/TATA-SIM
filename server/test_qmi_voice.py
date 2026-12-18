import socket,struct,threading,unittest
from unittest.mock import Mock,patch
from contextlib import nullcontext
import qmi_voice as q

class VoiceProtocol(unittest.TestCase):
    def test_call_states(self):
        v=q.Voice(None,2)
        v.request=Mock(side_effect=[{}, {16:b'\x05'}, {16:bytes([1,5,3,2,1,4,0,0])}, {}, {}])
        v.dial(b'+14155550123')
        self.assertEqual(v.state(),'connected')
        v.close()
        self.assertEqual(v.request.call_args_list[1].args[0],32)
        fields=q.parse(v.request.call_args_list[1].args[1])
        self.assertEqual(fields,{1:b"+14155550123",16:bytes([0])})
        self.assertEqual(v.request.call_args_list[3].args,(33,q.tlv(1,bytes([5]))))

    def test_busy_line(self):
        v=q.Voice(None,2)
        v.request=Mock(return_value={16:bytes([1,1,2,0,2,4,0,0])})
        with self.assertRaises(q.Failure):v.dial(b'+14155550123')
        self.assertEqual(v.request.call_count,1)

    def test_disconnect(self):
        a,b=socket.socketpair()
        v=Mock()
        def run():
            with b:
                try:q.serve(b)
                except OSError:pass
        with patch.object(q,'channel',return_value=nullcontext(v)):
            t=threading.Thread(target=run)
            t.start()
            a.sendall(b'CALL +14155550123\n')
            self.assertEqual(a.recv(100),b'accepted\n')
            a.close()
            t.join(2)
            v.close.assert_called_once()

    def test_failure_details(self):
        dev=Mock()
        dev.write.side_effect=len
        body=q.tlv(2,struct.pack('<HH',1,3))+q.tlv(20,struct.pack('<H',102))
        dev.read.return_value=struct.pack('<BHBBBBHHH',1,len(body)+12,128,9,4,2,1,32,len(body))+body
        with patch.object(q.select,'select',return_value=([dev],[],[])):
            with self.assertRaisesRegex(q.Failure,'code 3 end 102 dial auto'):q.Voice(dev,4).request(32)

    def test_invalid_payload(self):
        with self.assertRaises(q.Failure):q.parse(bytes([1,2,0,5]))
        for n in [b'+14155550123;AT',b'911',b'112',b'1234567\n']:
            with self.assertRaises(q.Failure):q.Voice(None,4).dial(n)

    def test_network_error_stage(self):
        for msg,stage in [(32,'dial auto'),(47,'list')]:
            dev=Mock()
            dev.write.side_effect=len
            body=q.tlv(2,struct.pack('<HH',1,13))
            dev.read.return_value=struct.pack('<BHBBBBHHH',1,len(body)+12,128,9,4,2,1,msg,len(body))+body
            with patch.object(q.select,'select',return_value=([dev],[],[])):
                with self.assertRaisesRegex(q.Failure,'^code 13 '+stage+'$'):
                    q.Voice(dev,4).request(msg)
            dev.write.assert_called_once()

    def test_lost_dial_response(self):
        for kind in (0,2):
            v=q.Voice(None,2)
            v.pending=True
            v.request=Mock(side_effect=[{16:bytes([1,7,1,kind,1,4,0,0])},{},{}])
            v.close()
            self.assertEqual(v.request.call_args_list[1].args,(33,q.tlv(1,bytes([7]))))
