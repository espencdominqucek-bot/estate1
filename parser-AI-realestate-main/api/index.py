from http.server import BaseHTTPRequestHandler


class handler(BaseHTTPRequestHandler):
    """Minimal Vercel Python function used for deployment health checks."""

    def do_GET(self):
        body = b"{\"status\":\"ok\"}"
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
