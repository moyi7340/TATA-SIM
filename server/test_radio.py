import runpy
import struct
import unittest
from pathlib import Path

parse_pdp=runpy.run_path(str(Path(__file__).resolve().parents[1]/'tools/voice-status'))['pdp_result']

def frame(up,code):
    body=struct.pack('<BHI',2,4,0)+struct.pack('<BHB',16,1,up)+struct.pack('<BHI',17,4,code)
    return struct.pack('<BHBBBBHHH',1,12+len(body),128,33,5,2,1,40,len(body))+body

class RadioTest(unittest.TestCase):
    def test_generic_failure_is_not_success(self):
        self.assertEqual(parse_pdp(frame(0,0),5),{'ims_pdp':False,'ims_pdp_error':0})
    def test_connected_ignores_old_error(self):
        self.assertEqual(parse_pdp(frame(1,3),5),{'ims_pdp':True})
    def test_unknown_data(self):
        d=frame(0,2)
        for data,cid in [(d,6),(d[:-1],5),(frame(2,0),5),(b'',5)]:
            self.assertIsNone(parse_pdp(data,cid))

    def test_voice_domain(self):
        parse=runpy.run_path(str(Path(__file__).resolve().parents[1]/'tools/voice-status'))['domain_result']
        def nas(n):
            body=struct.pack('<BHI',2,4,0)+struct.pack('<BHI',42,4,n)
            return struct.pack('<BHBBBBHHH',1,12+len(body),128,3,5,2,1,77,len(body))+body
        for n,label in enumerate(('none','ims','1x','3gpp')):
            self.assertEqual(parse(nas(n),5),{'lte_voice_domain':label})
        for d in (nas(4),nas(0)[:-1],frame(0,0),b''):
            self.assertIsNone(parse(d,5))
        self.assertIsNone(parse(nas(0),6))

    def test_status_collects_pdp_on_working_line(self):
        from unittest.mock import patch
        path=Path(__file__).resolve().parents[1]/'tools/voice-status'
        outputs={
            '--pdc-list-configs=software': 'Configuration 1: Description: VoLTE-ATT\nStatus: Active',
            '--nas-get-system-info': "LTE service:\n Status: 'available'\n IMS voice support: 'yes'",
            '--imsa-get-ims-registration-status': "Status: 'registered'",
            '--imsa-get-ims-services-status': "SMS service\n Status: 'available'\n Voice service\n Status: 'available'",
        }
        snapshot=runpy.run_path(str(path))['snapshot']
        def read_status(service,name,msg,parser):
            if name=='imsa':
                self.assertEqual((service,msg),(33,40))
                return parser(frame(1,0),5)
            self.assertEqual((service,name,msg),(3,'nas',77))
            return {'lte_voice_domain':'ims'}
        with patch.dict(snapshot.__globals__,read=outputs.__getitem__,query=read_status):
            data=snapshot()
        self.assertEqual(data['ims_voice'],'available')
        self.assertEqual(data['lte_voice_domain'],'ims')
        self.assertIs(data['ims_pdp'],True)
        self.assertNotIn('ims_pdp_error',data)
