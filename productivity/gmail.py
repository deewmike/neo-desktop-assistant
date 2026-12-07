"""OAuth credentials are never passed to the language model."""
import argparse
import base64
import os
import threading
from email.message import EmailMessage
from pathlib import Path

SCOPES=['https://www.googleapis.com/auth/gmail.readonly','https://www.googleapis.com/auth/gmail.send']

class Gmail:
    def __init__(self, token):
        self.token=Path(token); self.lock=threading.Lock()

    def _service(self):
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request
        from googleapiclient.discovery import build
        if not self.token.exists(): raise ValueError('Gmail non autorizzato: python -m productivity.gmail')
        creds=Credentials.from_authorized_user_file(str(self.token),SCOPES)
        if not creds.valid:
            if not creds.refresh_token: raise ValueError('Riautorizzare Gmail')
            creds.refresh(Request()); save_token(self.token,creds.to_json())
        from google_auth_httplib2 import AuthorizedHttp
        import httplib2
        return build('gmail','v1',http=AuthorizedHttp(creds,http=httplib2.Http(timeout=15)),cache_discovery=False)

    def search(self, query='is:unread', limit=10):
        with self.lock:
            service=self._service(); messages=service.users().messages()
            result=messages.list(userId='me',q=query,maxResults=min(limit,20)).execute()
            out=[]
            for x in result.get('messages',[]):
                r=messages.get(userId='me',id=x['id'],format='metadata',metadataHeaders=['From','Subject','Date']).execute()
                out.append(metadata(r))
            return out

    def unread_ids(self):
        with self.lock:
            r=self._service().users().messages().list(userId='me',q='in:inbox is:unread',maxResults=100).execute()
        return [x['id'] for x in r.get('messages',[])]

    def read(self, ident):
        with self.lock:
            r=self._service().users().messages().get(userId='me',id=ident,format='full').execute()
        return {**metadata(r),'body':plain(r.get('payload',{}))[:20000] or '(Corpo testuale non disponibile; aprire Gmail)'}

    def send(self, draft):
        msg=EmailMessage(); msg['To']=draft['recipient']; msg['Subject']=draft['subject']; msg.set_content(draft['body'])
        raw=base64.urlsafe_b64encode(msg.as_bytes()).decode()
        with self.lock:
            return self._service().users().messages().send(userId='me',body={'raw':raw}).execute(num_retries=0)['id']


def metadata(r):
    h={x['name'].lower():x['value'] for x in r.get('payload',{}).get('headers',[])}
    return {'id':r['id'],'from':h.get('from','')[:500],'subject':h.get('subject','')[:500],'date':h.get('date','')[:100]}


def plain(p):
    if p.get('filename'): return ''
    if p.get('mimeType')=='text/plain':
        s=p.get('body',{}).get('data',''); return base64.urlsafe_b64decode(s+'='*(-len(s)%4)).decode('utf-8','replace')
    return '\n'.join(filter(None,(plain(x) for x in p.get('parts',[]))))


def save_token(path, content):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix('.tmp'); fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'w') as f: f.write(content)
    tmp.chmod(0o600); tmp.replace(path)


def main():
    from dotenv import load_dotenv
    from google_auth_oauthlib.flow import InstalledAppFlow
    load_dotenv(); p=argparse.ArgumentParser(); p.add_argument('--credentials',default='credentials.json'); p.add_argument('--token',default=os.getenv('NEO_GMAIL_TOKEN','data/gmail_token.json')); a=p.parse_args()
    flow=InstalledAppFlow.from_client_secrets_file(a.credentials,SCOPES)
    creds=flow.run_local_server(port=0,access_type='offline',prompt='consent'); save_token(Path(a.token),creds.to_json()); print('Autorizzazione Gmail salvata localmente.')

if __name__=='__main__': main()
