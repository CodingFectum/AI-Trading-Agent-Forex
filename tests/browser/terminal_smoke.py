"""Optional browser smoke test. Requires Playwright and Chromium on the host."""
import math
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

import pandas as pd
from playwright.sync_api import sync_playwright
from trading_agent.replay.data import import_frame
from trading_agent.research import ResearchStore


def main():
    with tempfile.TemporaryDirectory() as directory:
        replay = directory + "/replay.sqlite"
        research = directory + "/research.sqlite"
        index = pd.date_range("2026-09-01", periods=360, freq="min", tz="UTC")
        close = [1.12 + .001 * math.sin(i / 8) for i in range(len(index))]
        frame = pd.DataFrame({"open":close,"high":[v+.0002 for v in close],
                              "low":[v-.0002 for v in close],"close":close,"volume":10}, index=index)
        import_frame(replay,"EURUSD",frame)
        ResearchStore(research)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port = sock.getsockname()[1]
        env = {**os.environ,"REPLAY_DB":replay,"RESEARCH_DB":research}
        proc = subprocess.Popen([sys.executable,"-m","uvicorn","trading_agent.replay.api:app",
                                 "--host","127.0.0.1","--port",str(port)],env=env,
                                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        base = f"http://127.0.0.1:{port}"
        try:
            for _ in range(100):
                try:
                    urlopen(base+"/api/terminal/catalog",timeout=1).close()
                    break
                except OSError:
                    if proc.poll() is not None: raise RuntimeError("Server exited")
                    time.sleep(.2)
            else: raise RuntimeError("Server startup timed out")
            with sync_playwright() as pw:
                executable = shutil.which("chromium") or shutil.which("chromium-browser")
                browser = pw.chromium.launch(executable_path=executable,args=["--no-sandbox"])
                page = browser.new_page(viewport={"width":1440,"height":900})
                errors = []
                page.on("pageerror",lambda e: errors.append(str(e)))
                page.goto(base+"/terminal/overview")
                page.get_by_role("heading",name="Historical market overview").wait_for()
                nav = page.get_by_role("navigation",name="Terminal navigation")
                nav.get_by_role("link",name="Market Explorer").click()
                page.get_by_role("img",name="Historical candlestick chart with confirmed evidence").wait_for()
                page.get_by_role("button",name="Evaluate closed candles").click()
                page.get_by_text("Historical evaluation",exact=False).wait_for(timeout=60000)
                nav.get_by_role("link",name="Strategy Monitor").click()
                page.get_by_text("Strategy evaluation",exact=True).wait_for()
                nav.get_by_role("link",name="Signal Center").click()
                page.get_by_text("Point-in-time signals",exact=True).wait_for()
                nav.get_by_role("link",name="System Health").click()
                page.get_by_text("Historical database",exact=True).wait_for()
                nav.get_by_role("link",name="Research Lab").click()
                page.get_by_text("Experiment workspace",exact=True).wait_for()
                nav.get_by_role("link",name="Experiment Comparison").click()
                page.get_by_text("Compare completed experiments",exact=True).wait_for()
                page.set_viewport_size({"width":390,"height":844})
                page.get_by_role("button",name="Toggle navigation").click()
                nav.get_by_role("link",name="Settings").click()
                page.get_by_label("Theme").select_option("light")
                assert page.locator(".terminal-shell.light").count()==1
                page.goto(base+"/terminal/market")
                page.get_by_role("heading",name="Market Explorer").wait_for()
                page.goto(base+"/replay")
                page.get_by_role("heading",name="Legacy Replay").wait_for()
                assert not errors, errors
                browser.close()
            print("Browser smoke passed: desktop, mobile, navigation, chart, evaluation, theme, direct routes")
        finally:
            proc.terminate()
            proc.wait(timeout=10)


if __name__ == "__main__":
    main()
