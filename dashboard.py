"""Read-only paper dashboard server."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json, os
ROOT=Path(__file__).resolve().parent
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path=='/api/report':
            try: body=json.dumps(json.loads((ROOT/'forward-report.json').read_text()),allow_nan=False).encode()
            except (OSError,ValueError): body=b'null'
            kind='application/json'
        elif self.path=='/': body=(ROOT/'dashboard.html').read_bytes(); kind='text/html; charset=utf-8'
        else: self.send_error(404); return
        self.send_response(200); self.send_header('Content-Type',kind); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(body)
if __name__=='__main__':
    from threading import Thread
    from cloud_engine import run
    Thread(target=run,args=(ROOT,),daemon=True).start()
    ThreadingHTTPServer(('0.0.0.0',int(os.environ.get('PORT','8765'))),Handler).serve_forever()
