"""GamescopeCalib's calibration tool inside the Console's container (autocal-1, 1 Dec 2026).

    python -B gscalib_tool.py --gscalib <GamescopeCalib> [--auto '<json options>'] <python -m calibtool arguments>

The very same tool as ``python -m calibtool`` (its __main__ runs unchanged), with two differences:

- its server binds GSCALIB_BIND (default 127.0.0.1, as the tool itself). The tool binds 127.0.0.1 only, which inside a
  container no published port reaches; the Console sets 0.0.0.0 there and docker-compose publishes the port on the
  laptop's 127.0.0.1 only. The browser then reaches the page at the tool's own address (127.0.0.1:<port>), so the
  tool's Host / Origin checks hold unchanged.
- with ``--auto`` the auto run starts the moment the server is up: the same call as the page's "Auto calibrate"
  button (``POST /api/auto {op: start, ...}``). At the names door the run waits in this process; the page's Continue
  goes on.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--gscalib", required=True, help="the GamescopeCalib folder")
    ap.add_argument("--auto", default=None, help="JSON options of the auto run to start (length, width, promote, ...)")
    a, rest = ap.parse_known_args(argv)
    sys.path.insert(0, a.gscalib)
    import calibtool.__main__ as tool_main
    import calibtool.server as srv

    bind = os.environ.get("GSCALIB_BIND", "127.0.0.1")
    opts = json.loads(a.auto) if a.auto else None

    class Server(srv.CalibServer):
        allow_reuse_address = os.name != "nt"      # Linux: a restart within TIME_WAIT may bind again; never two listeners

        def __init__(self, app, port):             # noqa: D401 -- CalibServer's own, but bound to `bind`
            self.app = app
            srv.ThreadingHTTPServer.__init__(self, (bind, int(port)), srv.Handler)

    def make_server(app, port: int = 8765):
        server = Server(app, port)
        if opts is not None:
            def go():
                try:
                    st = app.api_auto({"op": "start", **opts})
                    print(f"[console] the auto run started ({st.get('state')})", flush=True)
                except Exception as exc:          # noqa: BLE001 -- said in words, the page can still start it
                    print(f"[console] the auto run did not start: {getattr(exc, 'message', exc)}", flush=True)
            threading.Thread(target=go, name="console-auto-start", daemon=True).start()
        return server

    srv.make_server = make_server
    tool_main.make_server = make_server            # __main__ took the name at its own import
    return tool_main.main(rest)


if __name__ == "__main__":
    sys.exit(main())
