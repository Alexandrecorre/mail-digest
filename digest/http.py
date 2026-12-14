"""Petit client HTTP (bibliotheque standard uniquement : aucune dependance a auditer).

Les erreurs n'incluent jamais l'URL ni les en-tetes (qui portent les jetons).
"""

from __future__ import annotations

import json
import secrets
import ssl
import urllib.error
import urllib.request

_CTX = ssl.create_default_context()


class HTTPError(Exception):
    def __init__(self, message: str, status: int | None = None, retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def request(url: str, *, data: bytes | None = None, headers: dict | None = None,
            timeout: int = 60, what: str = "requete") -> dict:
    req = urllib.request.Request(url, data=data, headers=headers or {},
                                 method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_CTX) as resp:
            body = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:500].decode("utf-8", errors="replace")
        retry = exc.headers.get("Retry-After") if exc.headers else None
        try:
            retry = float(retry) if retry else None
        except ValueError:
            retry = None
        raise HTTPError(f"{what} : HTTP {exc.code} {detail}", exc.code, retry) from None
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise HTTPError(f"{what} : {type(exc).__name__} {reason}") from None
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        raise HTTPError(f"{what} : reponse non JSON") from None


def post_json(url: str, payload: dict, headers: dict | None = None, **kw) -> dict:
    h = {"Content-Type": "application/json; charset=utf-8", **(headers or {})}
    return request(url, data=json.dumps(payload).encode("utf-8"), headers=h, **kw)


def post_multipart(url: str, fields: dict[str, str],
                   files: dict[str, tuple[str, bytes, str]], headers: dict | None = None,
                   **kw) -> dict:
    boundary = "----digest" + secrets.token_hex(16)
    out = bytearray()
    for name, value in fields.items():
        out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n"
                f"{value}\r\n").encode("utf-8")
    for name, (filename, content, ctype) in files.items():
        out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; "
                f"filename=\"{filename}\"\r\nContent-Type: {ctype}\r\n\r\n").encode("utf-8")
        out += content + b"\r\n"
    out += f"--{boundary}--\r\n".encode("utf-8")
    h = {**(headers or {}), "Content-Type": f"multipart/form-data; boundary={boundary}"}
    return request(url, data=bytes(out), headers=h, **kw)
