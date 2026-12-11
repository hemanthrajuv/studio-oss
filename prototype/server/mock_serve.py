# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mock backend for the Studio platform preview. Predefined responses, in-memory state, no AI calls,
no paid APIs. Serves web/ (preview.html as the home page) and /api/* from mock_data.py.

    python3 server/mock_serve.py            # http://127.0.0.1:8791
    STUDIO_MOCK_PORT=9000 python3 server/mock_serve.py

Everything a click changes lives in memory and resets on restart.
"""
import copy, json, mimetypes, os, pathlib, re, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, unquote, parse_qs

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import mock_data as M

WEB = pathlib.Path(__file__).resolve().parents[1] / "web"
MEDIA = pathlib.Path(__file__).resolve().parents[2] / "films" / "the-count" / "assets" / "images"
STATE = copy.deepcopy(M.DATA)


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def find(rows, key, val):
    for r in rows:
        if r.get(key) == val:
            return r
    raise KeyError(val)


def copilot_reply(page, text):
    t = (text or "").lower()
    for rule in M.COPILOT:
        if rule.get("page") not in (None, page):
            continue
        if any(k in t for k in rule["keys"]) or not rule["keys"]:
            return rule["reply"]
    return M.COPILOT_FALLBACK


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def json(self, obj, code=200):
        self.send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json")

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def route(self, method):
        u = urlparse(self.path)
        p = [unquote(x) for x in u.path.strip("/").split("/") if x]
        try:
            if p[:1] != ["api"]:
                return self.static(u.path)
            return self.api(method, p[1:], {k: v[0] for k, v in parse_qs(u.query).items()})
        except KeyError as e:
            self.json({"error": f"not found: {e}"}, 404)
        except Exception as e:  # a preview: show the error, don't crash
            self.json({"error": f"{type(e).__name__}: {e}"}, 500)

    def static(self, path):
        if path in ("/", "/index.html"):
            path = "/preview.html"
        f = (WEB / path.lstrip("/")).resolve()
        if WEB not in f.parents or not f.is_file():
            return self.send(404, b"not found", "text/plain")
        ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
        if f.suffix == ".js":
            ctype = "text/javascript"
        self.send(200, f.read_bytes(), ctype)

    def api(self, method, p, q):
        S = STATE
        if p == ["me"]:
            return self.json(S["me"])
        if p == ["home"]:
            return self.json({"me": S["me"], "projects": S["projects"], "inbox": S["inbox"]})
        if p[:1] == ["media"] and len(p) == 2:
            f = (MEDIA / p[1]).resolve()
            if MEDIA not in f.parents or not f.is_file():
                return self.send(404, b"", "image/jpeg")
            return self.send(200, f.read_bytes(), "image/jpeg")
        if p[:1] == ["projects"] and len(p) >= 2:
            proj = find(S["projects"], "id", p[1])
            if len(p) == 2:
                return self.json(dict(proj, **S["project_detail"].get(p[1], {})))
            if p[2] == "tasks" and method == "POST":
                b = self.body()
                t = find(S["project_detail"][p[1]]["tasks"], "id", b["id"])
                t["col"] = b["col"]
                return self.json(t)
        if p[:1] == ["takes"] and len(p) >= 2:
            take = find(S["takes"], "id", p[1])
            if len(p) == 2:
                return self.json(take)
            if p[2] == "verdict" and method == "POST":
                b = self.body()
                take["verdict"] = b.get("verdict")
                take["reason"] = b.get("reason")
                take["note"] = b.get("note")
                if b.get("verdict") == "rejected":
                    S["flags"].insert(0, {"id": f"fl-{len(S['flags']) + 1}", "take": take["id"], "reason": b.get("reason"),
                                          "note": b.get("note"), "who": S["me"]["name"], "at": now(), "cluster": "lens"})
                    c = find(S["clusters"], "id", "lens")
                    c["count"] += 1
                return self.json(take)
        if p == ["library"]:
            return self.json({"prompts": S["prompts"], "scenarios": S["scenarios"]})
        if p[:1] == ["library"] and len(p) >= 2:
            pr = find(S["prompts"], "id", p[1])
            if len(p) == 2:
                return self.json(pr)
            if p[2] == "promote" and method == "POST":
                v = self.body().get("v")
                for ver in pr["versions"]:
                    if ver["status"] == "live":
                        ver["status"] = "retired"
                find(pr["versions"], "v", v)["status"] = "live"
                pr["live"] = v
                return self.json(pr)
        if p == ["models"]:
            return self.json({"scenarios": S["scenarios"], "rankings": S["rankings"], "formula": M.FORMULA})
        if p == ["evals"]:
            return self.json({"rubrics": S["rubrics"], "runs": S["runs"]})
        if p[:2] == ["evals", "run"] and method == "POST":
            b = self.body()
            run = copy.deepcopy(M.CANDIDATE_RUN)
            run["id"] = f"run-{len(S['runs']) + 101}"
            run["prompt"], run["v"] = b.get("prompt"), b.get("v")
            S["runs"].insert(0, run)
            return self.json(run)
        if p == ["feedback"]:
            return self.json({"clusters": S["clusters"], "flags": S["flags"]})
        if p[:2] == ["feedback", "candidate"] and method == "POST":
            cid = self.body().get("cluster")
            c = find(S["clusters"], "id", cid)
            pr = find(S["prompts"], "id", c["prompt"])
            if not any(v["v"] == c["proposes"]["v"] for v in pr["versions"]):
                pr["versions"].append(copy.deepcopy(c["proposes"]))
            c["status"] = "candidate created"
            return self.json({"prompt": pr["id"], "v": c["proposes"]["v"]})
        if p == ["traces"]:
            return self.json({"traces": [{k: t[k] for k in t if k != "spans"} for t in S["traces"]]})
        if p[:1] == ["traces"] and len(p) == 2:
            return self.json(find(S["traces"], "id", p[1]))
        if p == ["team"]:
            return self.json(S["team"])
        if p == ["copilot"] and method == "POST":
            b = self.body()
            return self.json(copilot_reply(b.get("page"), b.get("text")))
        raise KeyError("/".join(p))


def main():
    port = int(os.environ.get("STUDIO_MOCK_PORT", 8791))
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    print(f"Studio preview (mock backend) on http://127.0.0.1:{port}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
