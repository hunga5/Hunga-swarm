"""Read-only paper dashboard server."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import gzip, json, os
from urllib.parse import urlsplit
ROOT=Path(__file__).resolve().parent
class Handler(BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.do_GET()
    def do_GET(self):
        path=urlsplit(self.path).path
        if path in ('/api/report','/api/coverage','/api/research'):
            name={'/api/report':'forward-report.json','/api/coverage':'market-coverage-report.json','/api/research':'market-research-report.json'}[path]
            try: body=json.dumps(json.loads((ROOT/name).read_text()),allow_nan=False).encode()
            except (OSError,ValueError): body=b'null'
            kind='application/json'
        elif path=='/': body=(ROOT/'dashboard.html').read_bytes(); kind='text/html; charset=utf-8'
        else: self.send_error(404); return
        compressed=path in ('/api/report','/api/coverage','/api/research') and 'gzip' in self.headers.get('Accept-Encoding','').lower()
        if compressed:body=gzip.compress(body,compresslevel=3)
        self.send_response(200); self.send_header('Content-Type',kind); self.send_header('Cache-Control','no-store')
        if path in ('/api/report','/api/coverage','/api/research'):self.send_header('Vary','Accept-Encoding')
        if compressed:self.send_header('Content-Encoding','gzip')
        self.send_header('Content-Length',str(len(body))); self.end_headers()
        if self.command!='HEAD': self.wfile.write(body)
if __name__=='__main__':
    from threading import Thread
    from cloud_engine import run
    from market_survey import run as survey_run
    Thread(target=run,args=(ROOT,),daemon=True).start()
    Thread(target=survey_run,args=(ROOT,),daemon=True).start()
    host='127.0.0.1' # V5 dev: local only, no unauthenticated remote exposure
    ThreadingHTTPServer((host,int(os.environ.get('PORT','8766'))),Handler).serve_forever()

