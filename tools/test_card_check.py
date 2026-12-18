"""No network, real SIM, gateway configuration or private data are used."""
import hashlib
import io
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock,patch
import card_check as check


TEST_CARD=b'12345678901234567890'
DIGEST=hashlib.sha256(TEST_CARD).hexdigest()


def modem():
    p=Mock()
    replies={'AT+CLCC':[], 'AT+CPIN?':[b'+CPIN: READY'],
             'AT+CICCID':[b'+ICCID: '+TEST_CARD], 'AT+CEREG?':[b'+CEREG: 2,5,"AA"'],
             'AT+COPS?':[b'+COPS: 0,0,"AT&T",7']}
    p.write.side_effect=lambda b:setattr(p.readline,'side_effect',replies[b.decode().strip()]+[b'OK'])
    return p,replies


class CheckTest(unittest.TestCase):
    def test_identity_and_fixed_read_commands(self):
        p,_=modem()
        self.assertEqual(check.check_card(p,DIGEST),'AT&T')
        self.assertEqual([c.args[0] for c in p.write.call_args_list],
                         [b'AT+CLCC\r',b'AT+CPIN?\r',b'AT+CICCID\r',b'AT+CEREG?\r',b'AT+COPS?\r',b'AT+CLCC\r'])
        with self.assertRaises(ValueError):check.read_at(p,'ATA')

    def test_other_card_fails_without_disclosing_id(self):
        p,_=modem()
        with self.assertRaises(check.Unavailable) as e:check.check_card(p,'0'*64)
        self.assertNotIn(TEST_CARD.decode(),str(e.exception))

    def test_ring_during_check_fails_closed(self):
        for notice in [b'RING',b'+CRING: VOICE',b'+CLCC: 1,1,4,0,0',b'+CCWA: "555",145']:
            p,replies=modem()
            replies['AT+COPS?'].append(notice)
            with self.assertRaises(check.Unavailable):check.check_card(p,DIGEST)

    @patch('card_check.socket.socket')
    def test_queue_or_active_call_blocks_modem_probe(self,make):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'test.db'
            db=sqlite3.connect(path,isolation_level=None)
            self.addCleanup(db.close)
            db.executescript("create table queue(state);create table forwarding(id);create table events(seq,kind);")
            for table,values in [('queue',"'queued'"),('queue',"'sending'"),('forwarding','1'),
                                 ('events',"1,'call.ringing'"),('events',"1,'call.connected'")]:
                db.execute('insert into '+table+' values('+values+')')
                with self.assertRaises(check.Unavailable):check.check_idle(path)
                self.assertEqual(db.execute('select count(*) from '+table).fetchone()[0],1)
                db.execute('delete from '+table)
            make.assert_not_called()
            db.execute("insert into events values(1,'call.ended'),(2,'call.policy.updated')")
            conn=make.return_value.__enter__.return_value
            handle=conn.makefile.return_value.__enter__.return_value
            handle.readline.return_value=b'busy\n'
            with self.assertRaises(check.Unavailable):check.check_idle(path)
            conn.sendall.assert_called_once_with(b'CHECK\n')
            handle.readline.return_value=b'ready\n'
            check.check_idle(path)
            self.assertTrue(all(c.args==(b'CHECK\n',) for c in conn.sendall.call_args_list))

    def test_stale_incomplete_and_future_snapshots(self):
        r=dict(checked=100,lte=True,ims_pdp=True,ims_registration='registered',
               ims_voice='available',lte_voice_domain='ims')
        self.assertTrue(check.fresh_voice(r,250))
        self.assertFalse(check.fresh_voice(r,251))
        self.assertFalse(check.fresh_voice(r,99))
        for k in r:
            self.assertFalse(check.fresh_voice({**r,k:None},120))

    def test_unexpected_exception_is_sanitized(self):
        out=io.StringIO()
        with patch('card_check.settings',side_effect=RuntimeError(TEST_CARD)),redirect_stdout(out):
            self.assertEqual(check.main(),1)
        self.assertNotIn(TEST_CARD.decode(),out.getvalue())


if __name__=='__main__':
    unittest.main()
