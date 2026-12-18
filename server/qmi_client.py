"""Session scoped to a single outbound call, owned by the serial worker."""
import socket
from modem import Rejected

SOCKET='/run/tatasim-qmi.sock'

class Session:
    def __init__(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.sock.settimeout(17)
        try:
            self.sock.connect(SOCKET)
            self.reader=self.sock.makefile('rb')
        except OSError:
            self.sock.close()
            raise Rejected('QMI offline') from None

    def send(self,command):
        try:
            self.sock.sendall((command+'\n').encode('ascii'))
            data=self.reader.readline(96)
        except OSError:
            raise Rejected('QMI transport') from None
        if not data.endswith(b'\n'):raise Rejected('QMI closed')
        value=data.decode('ascii').strip()
        if value.startswith('error '):raise Rejected('QMI '+value[6:])
        return value

    def dial(self,number):
        if self.send('CALL '+number)!='accepted':raise Rejected('QMI dial')
        self.sock.settimeout(5)

    def status(self,peer):
        status=self.send('STATE')
        if status in ('ending','none'):return None
        state={'connected':0,'dialing':2,'alerting':3}.get(status)
        if state is None:raise Rejected('QMI state')
        return state,peer

    def close(self):
        try:
            self.sock.settimeout(8)
            return self.send('END')=='closed'
        except Rejected:return False
        finally:
            self.reader.close()
            self.sock.close()
