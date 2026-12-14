import hashlib
import json
import logging
import os
import re
import socket
import sqlite3
import time
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit

from app import Handler, answer
from assistant import MAX_BODY, REQUEST_SLOTS, quota, reply


class ApiHandler(Handler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, format, *args):
        # Exclude URL parameters, conversation content and credentials.
        return

    def allowed_origin(self):
        origin=self.headers.get('Origin')
        if not origin:
            return True
        local={f'http://127.0.0.1:{self.server.server_port}',f'http://localhost:{self.server.server_port}'}
        allowed={s.strip() for s in os.environ.get('BIKEFLOW_ALLOWED_ORIGINS','').split(',') if s.strip()}
        return origin in allowed or (os.environ.get('RENDER')!='true' and origin in local)

    def send_json(self, status, value):
        body=json.dumps(value,ensure_ascii=False).encode()
        self.send_response(status)
        if self.headers.get('Origin') and self.allowed_origin():
            self.send_header('Access-Control-Allow-Origin',self.headers['Origin'])
            self.send_header('Vary','Origin')
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_OPTIONS(self):
        if self.path!='/api/chat' or not self.allowed_origin():
            return self.send_json(403,{'message':'Origin not permitted.'})
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin',self.headers.get('Origin',''))
        self.send_header('Access-Control-Allow-Methods','POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers','Content-Type')
        self.send_header('Vary','Origin')
        self.end_headers()

    def do_GET(self):
        path=urlsplit(self.path).path
        if path=='/health':
            return self.send_json(200,{'status':'ok'})
        return self.send_json(404,{'message':'Use the BikeFlow dashboard to ask a question.'})

    def do_POST(self):
        if self.path!='/api/chat':
            return self.send_json(404,{'message':'Page not found.'})
        if not self.allowed_origin():
            return self.send_json(403,{'message':'Origin not permitted.'})
        if self.headers.get_content_type()!='application/json' or self.headers.get('Transfer-Encoding'):
            return self.send_json(415,{'message':'Expected a JSON request.'})
        length=self.headers.get('Content-Length','')
        if not re.fullmatch(r'[0-9]{1,5}',length) or not 0<int(length)<=MAX_BODY:
            return self.send_json(413,{'message':'Question or conversation context is too long.'})
        if not REQUEST_SLOTS.acquire(blocking=False):
            return self.send_json(429,{'message':'BikeFlow is busy. Please try again shortly.'})
        try:
            now=time.time()
            # The global cap also protects requests made by clients that omit Origin.
            if not quota('http',str(int(now//60)),45,now,120):
                return self.send_json(429,{'message':'BikeFlow is busy. Please try again shortly.'})
            request=json.loads(self.rfile.read(int(length)))
            if not isinstance(request,dict):
                raise ValueError
            response=reply(answer,request)
            self.send_json(200,response)
        except (ValueError,TypeError):
            self.send_json(400,{'message':'Enter a question of 1 to 400 characters.'})
        except (socket.timeout,BrokenPipeError,ConnectionResetError):
            return
        except (OSError,KeyError,sqlite3.Error):
            self.send_json(503,{'message':'The decision service is temporarily unavailable.'})
        finally:
            REQUEST_SLOTS.release()


if __name__=='__main__':
    logging.basicConfig(level=logging.INFO,format='%(levelname)s %(message)s')
    port=int(os.environ.get('PORT','8766'))
    host='0.0.0.0' if os.environ.get('RENDER')=='true' else '127.0.0.1'
    print(f'BikeFlow backend listening on {host}:{port}',flush=True)
    ThreadingHTTPServer((host,port),ApiHandler).serve_forever()
