#!/usr/bin/env python3
"""Simple SPA static server for the built frontend."""
import os
import sys
from http.server import HTTPServer, SimpleHTTPRequestHandler

PORT = int(os.environ.get('E2E_FRONTEND_PORT', '3001'))
BUILD_DIR = os.path.join(os.path.dirname(__file__), '..', 'frontend', 'build')

class SPAHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BUILD_DIR, **kwargs)

    def do_GET(self):
        path = self.translate_path(self.path)
        if not os.path.exists(path) or os.path.isdir(path):
            self.path = '/index.html'
        return super().do_GET()

    def log_message(self, format, *args):
        # Suppress noisy logs
        pass

if __name__ == '__main__':
    server = HTTPServer(('127.0.0.1', PORT), SPAHandler)
    print(f'SPA server listening on http://127.0.0.1:{PORT} serving {BUILD_DIR}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
