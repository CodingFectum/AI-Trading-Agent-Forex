"""Optional browser smoke test. Requires Playwright and Chromium on the host."""
import math
import os
import json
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
        import_frame(replay,"GBPUSD",frame * 1.1)
        store = ResearchStore(research)
        dataset = store.register({"EURUSD":frame},{"source":"synthetic browser fixture","price_basis":"bid"})
        start = int(index[0].timestamp()*1000)
        spec = dict(name="Synthetic browser fixture",dataset_id=dataset,symbols=["EURUSD"],timeframes=["5m"],
            instruments={"EURUSD":dict(symbol="EURUSD",base="EUR",quote="USD",contract_size=100000,
                min_volume=.01,max_volume=100,volume_step=.01,tick_size=.00001,pip_size=.0001,
                leverage=100,spread=.0001,commission_per_lot=3.5,account_currency="USD",verified=True,
                source="synthetic browser fixture",session_calendar="ALWAYS_OPEN",
                long_swap_per_lot=0.,short_swap_per_lot=0.)},calendars={},
            candidates=[{"id":"breakout","strategies":{"market_structure_breakout":{}},"execution":{"slippage":0.}}],
            windows=[dict(train=[start,start+600000],validation=[start+600000,start+1200000],
                          test=[start+1200000,start+1800000])],seed=42,cost_multipliers=[])
        signal={"signal_id":"s1","source_setup_ids":["setup1"],"originating_strategy_ids":["market_structure_breakout"],
                "status":"QUALIFIED","symbol":"EURUSD","quality_score":80}
        result={"metrics":{"closed_net_pnl":1,"trades":1},"equity":[[start,10000],[start+60000,10001]],
            "diagnostics":[{"time":start+120000,"signals":[signal],"decisions":[
                {"setup_id":"setup1","strategy_id":"market_structure_breakout","eligibility":{"passed":True}}]}],
            "trades":[{"trade_id":"t1","order_id":"o1","signal_id":"s1","symbol":"EURUSD","open_volume":1,"net":1,
                       "opened_at":start+120000,"entry":1.12}],
            "simulation":{"orders":[{"id":"o1","proposal":{"signal_id":"s1","source_setup_ids":["setup1"]},"state":"FILLED"}],
                "trades":[{"trade_id":"t1","order_id":"o1","signal_id":"s1","symbol":"EURUSD","open_volume":1}],
                "events":[{"timestamp":start+120000,"kind":"RISK_ACCEPTED","signal_id":"s1","order_id":"o1",
                           "trade_id":"t1"},{"timestamp":start+120000,"kind":"FILL","signal_id":"s1",
                           "order_id":"o1","trade_id":"t1"}],
                "ledger":[{"timestamp":start+120000,"trade_id":"t1","amount":1,"balance":10001}],"account":{"equity":10001},
                "risk":{"kill_switch":False},"specifications":{}}}
        report={"aggregate":{"net_pnl":1,"trades":1},"qualification":"INSUFFICIENT_DATA",
                "windows":[{"window":spec["windows"][0],"selected":"breakout","result":result}]}
        with store.connect() as db:
            db.execute("INSERT INTO research_experiments(id,created,spec,status,report) VALUES (?,?,?,'COMPLETED',?)",
                       ("browser-fixture","2026-01-01",json.dumps(spec),json.dumps(report)))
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
                executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
                browser = pw.chromium.launch(executable_path=executable,args=["--no-sandbox"])
                page = browser.new_page(viewport={"width":1440,"height":900})
                page.set_default_timeout(12000)
                page.on("response",lambda r: print("HTTP ERROR",r.status,r.url,flush=True) if r.status>=400 else None)
                errors = []
                console_errors = []
                page.on("console",lambda msg: console_errors.append(msg.text) if msg.type=="error" else None)
                page.on("pageerror",lambda e: errors.append(str(e)))
                fallback_requests = []
                page.add_init_script("""(() => {
                  const Native = window.WebSocket;
                  window.jobConnections = 0;
                  window.WebSocket = class extends Native {
                    constructor(url, ...args) {
                      super(url, ...args);
                      if (String(url).includes('/ws/terminal/jobs/')) {
                        window.jobConnections++;
                        if (window.jobConnections === 1)
                          this.addEventListener('open', () => this.close());
                      }
                    }
                  };
                })()""")
                page.on("request",lambda r: fallback_requests.append(r.url) if "/api/terminal/jobs/" in r.url else None)
                page.goto(base+"/terminal/overview")
                page.get_by_role("heading",name="Historical market overview").wait_for()
                nav = page.get_by_role("navigation",name="Terminal navigation")
                nav.get_by_role("link",name="Market Explorer").click()
                page.get_by_role("img",name="Historical candlestick chart with confirmed evidence").wait_for()
                page.get_by_label("Instrument").first.select_option("GBPUSD")
                page.get_by_label("Instrument").first.select_option("EURUSD")
                page.get_by_label("Timeframe").select_option("5m")
                page.get_by_label("Structure",exact=True).uncheck()
                page.get_by_label("Structure",exact=True).check()
                page.get_by_label("Observation time · UTC").fill("2026-09-01T03:00")
                page.get_by_label("Tick size · verified instrument").fill("0.00001")
                page.get_by_role("button",name="Evaluate closed candles").click()
                page.get_by_text("Historical evaluation",exact=False).wait_for(timeout=60000)
                assert page.locator(".chart-feature").count()>0, "No rendered evidence overlays"
                page.locator(".chart-candle rect").first.click()
                page.get_by_role("heading",name="Evidence inspector").wait_for()
                page.get_by_role("button",name="Close",exact=True).click()
                page.get_by_role("button",name="Evaluate closed candles").click()
                page.get_by_text("Historical evaluation",exact=False).wait_for(timeout=60000)
                page.get_by_role("button",name="Play loaded candles").click()
                page.get_by_role("button",name="Pause").click()
                page.get_by_role("button",name="Reset",exact=True).click()
                page.get_by_role("button",name="Earlier candles").click()
                page.get_by_role("button",name="Reset",exact=True).click()
                nav.get_by_role("link",name="Strategy Monitor").click()
                page.get_by_text("Strategy evaluation",exact=True).wait_for()
                page.locator("label").filter(has_text="Experiment").locator("select").first.select_option("browser-fixture")
                page.get_by_role("heading",name="Recorded research observations").locator("../..").get_by_label("Strategy",exact=False).select_option("market_structure_breakout")
                page.get_by_label("Signal state").select_option("QUALIFIED")
                page.get_by_role("heading",name="Signal observations").wait_for()
                page.get_by_role("heading",name="Recorded research observations").locator("../..").get_by_role("button",name="Inspect").last.click()
                page.get_by_role("heading",name="Simulation record trace").wait_for()
                page.get_by_role("button",name="Close trace").click()
                nav.get_by_role("link",name="Signal Center").click()
                page.get_by_text("Point-in-time signals",exact=True).wait_for()
                nav.get_by_role("link",name="Trade & Execution").click()
                page.get_by_label("Research experiment").select_option("browser-fixture")
                page.get_by_role("heading",name="Simulated trades").locator("../..").get_by_role("button",name="Inspect").first.click()
                page.get_by_role("heading",name="Simulation record trace").wait_for()
                page.get_by_role("button",name="Close trace").click()
                nav.get_by_role("link",name="Portfolio & Risk").click()
                page.get_by_role("heading",name="End-of-window positions and risk decisions").wait_for()
                nav.get_by_role("link",name="System Health").click()
                page.get_by_text("Historical database",exact=True).wait_for()
                nav.get_by_role("link",name="Research Lab").click()
                page.get_by_role("heading",name="Strategy simulator").wait_for()
                page.get_by_text("Register imported candles",exact=True).click()
                page.get_by_label("Data source").fill("Synthetic browser fixture")
                assert page.get_by_role("button",name="Run historical simulation").is_disabled()
                nav.get_by_role("link",name="Advanced Research").click()
                page.get_by_text("Experiment workspace",exact=True).wait_for()
                page.get_by_role("button",name="New experiment").click()
                draft={**spec,"name":"Synthetic browser created"}
                page.get_by_label("Full configuration JSON",exact=False).fill(json.dumps(draft))
                page.get_by_role("button",name="Create immutable experiment").click()
                page.get_by_role("button",name="Cancel job").wait_for(timeout=15000)
                page.wait_for_function("window.jobConnections >= 2",timeout=15000)
                assert fallback_requests, "REST fallback was not requested"
                page.get_by_role("button",name="Cancel job").click()
                page.locator(".status").filter(has_text="Cancelled").first.wait_for(timeout=15000)
                nav.get_by_role("link",name="Experiment Comparison").click()
                page.get_by_text("Compare completed experiments",exact=True).wait_for()
                page.set_viewport_size({"width":1024,"height":768})
                page.get_by_role("heading",name="Experiment Comparison").wait_for()
                page.keyboard.press("Tab")
                assert page.evaluate("document.activeElement !== document.body")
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
                assert not console_errors, console_errors
                browser.close()
            print("Browser smoke passed: desktop/tablet/mobile, keyboard, chart controls, playback, filters, traces, research create/cancel, WebSocket reconnect and REST fallback, navigation, theme, console")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


if __name__ == "__main__":
    main()
