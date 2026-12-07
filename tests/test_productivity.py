import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from productivity.store import Store,utc
from productivity.service import make_app
from productivity.gmail import plain
import base64

class FakeGmail:
    def __init__(self,path): self.token=path;path.touch();self.sent=[]
    def search(self,q,limit): return [{'id':'x','subject':'Test','from':'a@example.com','date':'today'}]
    def read(self,ident): return {'id':ident,'body':'testo','subject':'Test','from':'a@example.com'}
    def send(self,draft): self.sent.append(draft);return 'msg-1'

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db.sqlite';self.s=Store(self.path)
        self.g=FakeGmail(Path(self.tmp.name)/'token');self.c=TestClient(make_app(self.s,self.g),base_url='http://localhost');self.h={'Origin':'http://localhost'}
    def tearDown(self): self.c.close();self.tmp.cleanup()
    def test_persistence(self):
        a=self.s.item({'kind':'reminder','title':'Studia','start':'2026-12-01T10:00'})
        s=Store(self.path);self.assertEqual(s.get(a['id'])['title'],'Studia');self.assertEqual(a['start'],'2026-12-01T09:00:00+00:00')
        self.assertEqual(s.tick('2026-12-01T09:00:00+00:00'),1);self.assertEqual(s.tick('2026-12-01T09:00:01+00:00'),0);self.assertEqual(len(s.notifications(True)),1)
        s.mark(a['id']);self.assertEqual(s.notifications(True),[]);self.assertEqual(len(s.notifications()),1)
    def test_edit_delete(self):
        a=self.s.item({'kind':'reminder','title':'A','start':'2026-12-01T10:00'});self.s.tick('2026-12-01T10:00:00+00:00')
        self.s.item({'kind':'reminder','title':'B','start':'2026-12-02T10:00'},a['id']);self.assertEqual(self.s.notifications(),[]);self.assertEqual(len(self.s.list('2026-12-02','2026-12-03')),1)
        self.s.delete(a['id']);self.assertEqual(self.s.list('2026-12-02','2026-12-03'),[])
    def test_dst(self):
        for val in ('2026-03-29T02:30','2026-10-25T02:30'):
            with self.assertRaises(ValueError): utc(val,'Europe/Rome')
    def test_mail_seen(self):
        self.assertEqual(self.s.record_mail(['a']),0);self.assertEqual(self.s.record_mail(['a','b']),1);self.assertEqual(Store(self.path).record_mail(['b']),0);self.assertEqual(len(self.s.notifications()),1)
    def test_api(self):
        d={'title':'Appuntamento','start':'2026-12-01T10:00'}
        self.assertEqual(self.c.post('/api/items',json=d).status_code,403)
        r=self.c.post('/api/items',json=d,headers=self.h);self.assertEqual(r.status_code,200);self.assertEqual(len(self.c.get('/api/items?start=2026-12-01&end=2026-12-02').json()),1)
        self.assertEqual(self.c.get('/api/mail').json()[0]['id'],'x');self.assertEqual(self.c.get('/api/mail/x').json()['body'],'testo');self.assertEqual(self.c.get('/').status_code,200)
    def test_mail_confirm(self):
        d=self.c.post('/api/drafts',json={'recipient':'a@example.com','subject':'Hello','body':'Text'},headers=self.h).json();url='/api/drafts/'+d['id']+'/send'
        self.assertEqual(self.c.post(url,json={'confirm':False},headers=self.h).status_code,400);self.assertEqual(self.g.sent,[])
        self.assertEqual(self.c.post(url,json={'confirm':True},headers=self.h).status_code,200);self.assertEqual(self.c.post(url,json={'confirm':True},headers=self.h).status_code,400);self.assertEqual(len(self.g.sent),1)
    def test_uncertain_send(self):
        def fail(d): raise TimeoutError()
        self.g.send=fail;ident=self.s.draft('a@example.com','Hi','Test')
        self.assertEqual(self.c.post('/api/drafts/'+ident+'/send',json={'confirm':True},headers=self.h).status_code,502);self.assertEqual(self.s.drafts()[0]['status'],'unknown')
    def test_plain(self):
        self.assertEqual(plain({'mimeType':'text/plain','body':{'data':base64.urlsafe_b64encode(b'hello').decode()}}),'hello')
        self.assertEqual(plain({'mimeType':'text/plain','filename':'file.txt','body':{'data':'aGVsbG8='}}),'')
if __name__=='__main__': unittest.main()
