"""Interactive live demo for the NOC Operator Service.

Calls the deployed API and shows every request and response, step by step.
Standard library only: nothing to install.

    python scripts/demo.py                 # uses APP_URL and AZ_TOKEN from .azure.env
    python scripts/demo.py --local         # uses http://localhost:8000 and $TOKEN

The token is read silently and never printed.
"""
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.request

# ---------- look and feel (ANSI colors; set NO_COLOR=1 to disable) ----------
USE_COLOR = sys.stdout.isatty() and not os.getenv("NO_COLOR")


def c(code, s):
    return f"\033[{code}m{s}\033[0m" if USE_COLOR else str(s)


BOLD, DIM = (lambda s: c("1", s)), (lambda s: c("2", s))
GOLD, BLUE, GREEN, RED, CYAN, MAG = (lambda s: c("33", s)), (lambda s: c("94", s)), (lambda s: c("92", s)), \
    (lambda s: c("91", s)), (lambda s: c("96", s)), (lambda s: c("95", s))
WIDTH = 78

SCENARIOS = {
    "1": ("DDoS-style surge at the edge", [
        {"source": "edge-fw-02", "type": "connection_table_exhaustion", "value": "98%"},
        {"source": "api-gw-01", "type": "rate_limit_triggered", "value": "12x baseline"}]),
    "2": ("DNS resolver failures", [
        {"source": "resolver-pool-a", "type": "servfail_spike", "value": "35%"},
        {"source": "anycast-dns-3", "type": "health_check_failed", "region": "us-central"}]),
    "3": ("5G timing (PTP) loss", [
        {"source": "ptp-gm-1", "type": "sync_loss", "du_cluster": "DU-14"},
        {"source": "fronthaul-sw-4", "type": "jitter_high", "value": "420 ns"}]),
    "4": ("SASE tunnel instability", [
        {"source": "ipsec-gw-7", "type": "tunnel_flap", "count": 14},
        {"source": "ztna-conn-2", "type": "packet_loss", "value": "9%"}]),
}


class Demo:
    def __init__(self, url, token):
        self.url, self.token = url.rstrip("/"), token
        self.show_json = True
        self.run_id = None
        self.last = None

    # ---------- HTTP with a visible "API call" box ----------
    def call(self, method, path, body=None, auth=True, quiet=False, timeout=90):
        headers = {"Content-Type": "application/json"}
        if auth:
            headers["Authorization"] = f"Bearer {self.token}"
        data = json.dumps(body).encode() if body is not None else None
        if not quiet:
            self.announce(method, path, body, auth)
        req = urllib.request.Request(self.url + path, data=data, method=method, headers=headers)
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                status, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        except (urllib.error.URLError, TimeoutError) as e:
            print(RED(f"\n  ✗ Could not reach the API: {e}. Is the app awake and the URL right?"))
            return None, None
        ms = (time.perf_counter() - t0) * 1000
        try:
            payload = json.loads(raw or b"null")
        except json.JSONDecodeError:
            payload = raw.decode(errors="replace")
        if not quiet:
            self.box(method, path, status, ms, body, payload, auth)
        return status, payload

    def announce(self, method, path, body, auth):
        """Print the whole API call before it is sent (token masked)."""
        print("\n" + MAG(BOLD("▶ Executing API call ...")))
        print(MAG("  ") + BOLD(f"{method} {self.url}{path}"))
        print(MAG("  headers: ") + ("Authorization: Bearer ••••••••, " if auth else "(no Authorization header), ")
              + "Content-Type: application/json")
        if body is not None:
            if self.show_json:
                print(MAG("  body:"))
                for line in pretty(body).splitlines():
                    print("    " + line)
            else:
                print(MAG("  body: ") + DIM(json.dumps(body, ensure_ascii=False)[:150]))
        curl = f'curl -X {method} "{self.url}{path}"'
        if auth:
            curl += ' -H "Authorization: Bearer $AZ_TOKEN"'
        curl += ' -H "Content-Type: application/json"'
        if body is not None:
            curl += " -d '" + json.dumps(body, ensure_ascii=False) + "'"
        print(MAG("  as curl: ") + DIM(curl))
        sys.stdout.write(DIM("  sending..."))
        sys.stdout.flush()

    def box(self, method, path, status, ms, body, payload, auth):
        col = GREEN if 200 <= status < 300 else (GOLD if status < 500 else RED)
        print(" " + col("received"))
        print(CYAN("┌─ API RESPONSE " + "─" * (WIDTH - 15)))
        print(CYAN("│ ") + BOLD(f"{method} {path}") + "   " + col(f"HTTP {status}") + DIM(f"   {ms:,.0f} ms"))
        print(CYAN("│ ") + DIM(f"{self.url}{path}"))
        print(CYAN("│ ") + DIM("Authorization: Bearer ••••••••" if auth else "Authorization: (none)"))
        if self.show_json:
            print(CYAN("│ ") + GOLD("response body:"))
            for line in pretty(payload).splitlines()[:40]:
                print(CYAN("│   ") + line)
        print(CYAN("└" + "─" * (WIDTH - 1)))

    # ---------- waiting for the agent ----------
    def wait(self, until=("awaiting_approval", "done", "failed"), limit=120):
        spin, i, t0, polls = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏", 0, time.time(), 0
        while time.time() - t0 < limit:
            status, run = self.call("GET", f"/v1/runs/{self.run_id}", quiet=True)
            polls += 1
            if run and run.get("status") in until:
                sys.stdout.write("\r" + " " * WIDTH + "\r")
                print(DIM(f"  (polled GET /v1/runs/{{id}} {polls}× while the agent worked, {time.time() - t0:.1f} s)"))
                self.last = run
                return run
            sys.stdout.write(f"\r  {GOLD(spin[i % len(spin)])} agent working… status: {run.get('status') if run else '?'}   ")
            sys.stdout.flush()
            i += 1
            time.sleep(1.5)
        print(RED("\n  ✗ Still running after the time limit. Try menu 9 (status) in a moment."))
        return None

    # ---------- menu actions ----------
    def health(self):
        title("Health check", "GET /healthz: the app answers and can reach its database. "
                              "The first call may take 10–30 s if the app scaled to zero.")
        self.call("GET", "/healthz", auth=False)

    def security(self):
        title("Security check", "A request without a token must be refused.")
        status, _ = self.call("POST", "/v1/runs", {"alarms": [{"source": "x"}]}, auth=False)
        if status == 401:
            print(GREEN("  ✓ Refused with 401: no token, no access."))

    def incident(self):
        title("Run an incident", "Send alarms, let the agent triage, search the runbooks and propose an action.")
        for k, (name, _) in SCENARIOS.items():
            print(f"   {GOLD(k)}  {name}")
        choice = input(BOLD("\n  Pick a scenario [1-4]: ")).strip()
        if choice not in SCENARIOS:
            return print(RED("  Unknown scenario."))
        name, alarms = SCENARIOS[choice]
        print(BOLD(f"\n  Scenario: {name}"))
        status, resp = self.call("POST", "/v1/runs", {"alarms": alarms})
        if not resp or "run_id" not in resp:
            return print(RED("  ✗ The run was not created (see the response above)."))
        self.run_id = resp["run_id"]
        print(GREEN(f"  ✓ Run created: {self.run_id}. The API answered at once; the agent works in the background."))
        run = self.wait()
        if run:
            self.render(run)

    def decide(self, approved):
        if not self.run_id:
            return print(RED("  Start an incident first (menu 3)."))
        title("Approve" if approved else "Decline",
              "A human decision resumes the paused run from its Postgres checkpoint. The approver comes from the token.")
        note = "approved in live demo" if approved else "declined in live demo"
        status, resp = self.call("POST", f"/v1/runs/{self.run_id}/approve", {"approved": approved, "note": note})
        if status == 409:
            return print(GOLD("  The run is not waiting for approval (it may have been auto-approved or already decided)."))
        if status and status < 300:
            run = self.wait(until=("done", "failed"))
            if run:
                self.render(run)

    def twice(self):
        if not self.run_id:
            return print(RED("  Start an incident first (menu 3)."))
        title("Approve twice", "A second approval of the same run must be refused (no replays).")
        status, _ = self.call("POST", f"/v1/runs/{self.run_id}/approve", {"approved": True, "note": "second try"})
        if status == 409:
            print(GREEN("  ✓ Refused with 409 Conflict."))

    def search(self):
        title("Search the runbooks", "Hybrid retrieval: vector search by meaning + full-text by keywords, fused with RRF.")
        q = input(BOLD("  Your question (Enter for an example): ")).strip() or "BGP session keeps flapping after a change"
        status, resp = self.call("POST", "/v1/search", {"query": q, "k": 5})
        if resp and "results" in resp:
            print(BOLD("\n  Top runbook sections"))
            for i, r in enumerate(resp["results"], 1):
                score = DIM(f"score {r['score']:.4f}")
                print(f"   {GOLD(i)}. {BOLD(r['doc_id'])} · chunk {r['chunk_id']} · {r['section']}  {score}")
                print(DIM(f"      {r['preview'][:110]}"))

    def metrics(self):
        if not self.last:
            return print(RED("  Run an incident first (menu 3)."))
        title("Cost and timing", "Measured per step by the service and stored with the run.")
        x = self.last.get("result") or {}
        for m in x.get("metrics", []):
            extra = f"  {m.get('input_tokens', 0)} in / {m.get('output_tokens', 0)} out  ${m.get('cost_usd', 0):.6f}" if "cost_usd" in m else ""
            print(f"   {m['step']:<10} {m['ms']:>6} ms{extra}")
        t = x.get("totals") or {}
        if t:
            print(BOLD(f"\n   Total: {t.get('processing_ms', 0)} ms processing · ${t.get('llm_cost_usd', 0):.6f} LLM cost"))
        print(DIM("   Cost uses list prices configured in the code; verify before quoting."))

    def status(self):
        if not self.run_id:
            return print(RED("  Start an incident first (menu 3)."))
        title("Run status", f"GET /v1/runs/{self.run_id}")
        status, run = self.call("GET", f"/v1/runs/{self.run_id}")
        if run and isinstance(run, dict) and "status" in run:
            self.last = run
            self.render(run)

    def links(self):
        title("Where to look next", "")
        print(f"   API docs (Swagger)   {BLUE(self.url + '/docs')}")
        print(f"   Code + architecture  {BLUE('https://github.com/danvzla/noc-operator-service')}")
        print(f"   CI eval gate         {BLUE('https://github.com/danvzla/noc-operator-service/actions')}")
        print(f"   Traces (Langfuse)    {BLUE('https://us.cloud.langfuse.com')}  → Sessions → session = run id")
        if self.run_id:
            print(f"   This run's session   {GOLD(self.run_id)}")

    # ---------- pretty result ----------
    def render(self, run):
        x = run.get("result") or {}
        st = run.get("status", "?")
        col = {"done": GREEN, "awaiting_approval": GOLD, "failed": RED}.get(st, BLUE)
        print("\n" + BOLD("  RESULT  ") + col(f"● {st.upper()}"))
        t = x.get("triage")
        if t:
            step(1, "Triage", f"severity {BOLD(t.get('severity'))} · {t.get('summary')}")
        ev = x.get("evidence") or []
        if ev:
            step(2, "Evidence", "runbook sections found by hybrid search:")
            for e in ev:
                print(f"        chunk {e['chunk_id']:>3}  {e['doc_id']} / {e['section']}")
        p = x.get("proposal")
        if p:
            step(3, "Proposal", f"{BOLD(p.get('action'))} on {p.get('target')}  · cites {p.get('citations')}")
            print(DIM(f"        why: {str(p.get('rationale'))[:220]}"))
        if st == "awaiting_approval":
            step(4, "Policy gate", GOLD("⏸ paused for a human: rules in code require approval. Use menu 4 or 5."))
        elif x.get("outcome"):
            o = x["outcome"]
            who = (x.get("decision") or {}).get("approver") or o.get("approved_by")
            gate = "approved by a human" if x.get("decision") else "auto-approved or rejected by the rules"
            step(4, "Policy gate", gate + (f" ({who})" if who else ""))
            step(5, "Outcome", GREEN(o.get("status")) + (f" · {o.get('action')} on {o.get('target')}" if o.get("action") else ""))
        if x.get("totals"):
            tt = x["totals"]
            print(DIM(f"\n  cost so far ${tt.get('llm_cost_usd', 0):.6f} · processing {tt.get('processing_ms', 0)} ms"))
        if x.get("error"):
            print(RED(f"  ✗ error recorded: {x['error']}"))


def pretty(obj):
    def trim(v):
        if isinstance(v, str) and len(v) > 160:
            return v[:157] + "…"
        if isinstance(v, list):
            return [trim(i) for i in v]
        if isinstance(v, dict):
            return {k: trim(i) for k, i in v.items()}
        return v
    return json.dumps(trim(obj), indent=2, ensure_ascii=False)


def title(t, sub):
    print("\n" + GOLD("━" * WIDTH))
    print(BOLD(f"  {t}"))
    if sub:
        print(DIM(f"  {sub}"))


def step(n, name, text):
    print(f"  {GOLD(f'{n}.')} {BOLD(f'{name:<11}')} {text}")


def load_env(path=".azure.env"):
    env = {}
    p = pathlib.Path(path)
    if p.exists():
        for line in p.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def main():
    if "--local" in sys.argv:
        url, token = "http://localhost:8000", os.getenv("TOKEN", "")
    else:
        env = load_env()
        url = os.getenv("APP_URL") or env.get("APP_URL", "")
        token = os.getenv("AZ_TOKEN") or env.get("AZ_TOKEN", "")
    if not url or not token:
        sys.exit("APP_URL / token not found. Run from the repo folder with .azure.env present "
                 "(or use --local with TOKEN set).")
    d = Demo(url, token)
    menu = [
        ("1", "Check health", "GET /healthz, wakes the app", d.health),
        ("2", "Security check", "no token → 401", d.security),
        ("3", "Run an incident", "alarms → triage → search → proposal → policy", d.incident),
        ("4", "Approve the paused run", "resume → outcome", lambda: d.decide(True)),
        ("5", "Decline the paused run", "resume → declined", lambda: d.decide(False)),
        ("6", "Try approving twice", "→ 409, no replays", d.twice),
        ("7", "Search the runbooks", "your own question", d.search),
        ("8", "Cost and timing", "per-step metrics of the last run", d.metrics),
        ("9", "Run status", "show the current run again", d.status),
        ("L", "Links", "docs, GitHub, CI, Langfuse", d.links),
        ("J", "Toggle JSON", "technical vs. business audience", None),
        ("Q", "Quit", "", None),
    ]
    while True:
        print("\n" + BLUE("═" * WIDTH))
        print(BOLD("  NOC Operator Service · live demo") + DIM(f"   {d.url}"))
        print(DIM(f"  JSON: {'on' if d.show_json else 'off'}   run: {d.run_id or '—'}"))
        print(BLUE("═" * WIDTH))
        for key, name, hint, _ in menu:
            print(f"   {GOLD(key)}  {name:<26} {DIM(hint)}")
        choice = input(BOLD("\n  Choose: ")).strip().upper()
        if choice == "Q":
            break
        if choice == "J":
            d.show_json = not d.show_json
            continue
        action = next((m[3] for m in menu if m[0] == choice), None)
        if action:
            try:
                action()
            except KeyboardInterrupt:
                print(GOLD("\n  (interrupted)"))
            input(DIM("\n  Press Enter for the menu…"))


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print()
