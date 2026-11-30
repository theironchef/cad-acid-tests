"""A minimal client for MitCad's headless MCP server (mitcad-cli mcp --workspace DIR): newline-delimited
JSON-RPC 2.0 over the process's stdin and stdout, protocol 2025-11-25."""
import json
import os
import queue
import subprocess
import threading


class MCPError(Exception):
    pass


class MitCad:
    def __init__(self, cli, workspace, memory_mb=None):
        args = [cli, "mcp", "--workspace", os.path.abspath(workspace)]
        if memory_mb:
            args += ["--memory-limit", str(memory_mb)]
        self.p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  cwd=os.path.abspath(workspace))
        self.q, self.n = queue.Queue(), 0
        threading.Thread(target=self._read, daemon=True).start()
        self._rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                 "clientInfo": {"name": "acid-tests", "version": "1"}}, timeout=120)
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _read(self):
        for line in self.p.stdout:
            line = line.strip()
            if line:
                try:
                    self.q.put(json.loads(line))
                except ValueError:
                    pass
        self.q.put(None)

    def _send(self, obj):
        self.p.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))
        self.p.stdin.flush()

    def _rpc(self, method, params, timeout=None):
        self.n += 1
        rid = self.n
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        while True:
            msg = self.q.get(timeout=timeout)
            if msg is None:
                raise MCPError("the MitCad process ended (exit code %s)" % self.p.poll())
            if msg.get("id") == rid:
                if "error" in msg:
                    raise MCPError(msg["error"].get("message", json.dumps(msg["error"])))
                return msg["result"]

    def tool(self, name, timeout=None, **args):
        """A tool's structured result; a tool error raises MCPError with its message."""
        res = self._rpc("tools/call", {"name": name, "arguments": args}, timeout=timeout)
        sc = res.get("structuredContent")
        if sc is None:
            txt = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
            try:
                sc = json.loads(txt)
            except ValueError:
                sc = {"text": txt}
        if res.get("isError"):
            raise MCPError(sc.get("error_detail") or sc.get("error") or json.dumps(sc)[:600])
        return sc

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=20)
        except Exception:  # noqa: BLE001
            self.p.kill()

    def kill(self):
        self.p.kill()
