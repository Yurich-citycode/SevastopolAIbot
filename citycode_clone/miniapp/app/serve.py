#!/usr/bin/env python3
"""Локальный сервер для прототипов CITY CODE.

Зачем свой, когда есть `python -m http.server`: тот отдаёт `304 Not Modified`
и браузер показывает старую версию из кеша. С прототипом это смертельно:
правишь файл — а на экране вчерашняя картинка, и непонятно, кто виноват.

Здесь кеш запрещён полностью. Плюс простой лог запросов, чтобы было видно,
какие файлы реально загрузились.

Запуск:  python3 serve.py [порт]
"""

from __future__ import annotations

import os
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

NO_CACHE = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
    "Access-Control-Allow-Origin": "*",
}


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        for key, value in NO_CACHE.items():
            self.send_header(key, value)
        super().end_headers()

    def send_head(self):
        # Отключаем if-modified-since: иначе браузер получит 304 и старую копию.
        self.headers.replace_header("If-Modified-Since", "") \
            if "If-Modified-Since" in self.headers else None
        if "If-None-Match" in self.headers:
            del self.headers["If-None-Match"]
        return super().send_head()

    def log_message(self, fmt, *args):
        sys.stderr.write("%s — %s\n" % (self.address_string(), fmt % args))


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8100
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"CITY CODE · прототипы: http://127.0.0.1:{port}/  (кеш отключён)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
