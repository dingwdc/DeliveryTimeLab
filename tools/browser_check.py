"""通过真实浏览器测试动态页面。可设 CHROME_BIN 指定 Chrome 可执行文件。"""

from pathlib import Path
import csv
import hashlib
import json
import os
import threading
from urllib.request import urlopen
from playwright.sync_api import sync_playwright, expect
from waitress import create_server
from delivery.web import create_app
from delivery.storage import Store
from delivery.settings import REPORTS, write_json


def run():
    out = REPORTS.parent / ".local" / "screenshots"
    out.mkdir(parents=True, exist_ok=True)
    chrome = os.environ.get(
        "CHROME_BIN", "C:/Program Files/Google/Chrome/Application/chrome.exe"
    )
    store = Store("sqlite")
    server = create_server(
        create_app(store),
        host="127.0.0.1",
        port=0,
        threads=6,
        asyncore_loop_timeout=0.1,
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.effective_port}/"
    try:
        data = json.load(urlopen(base + "api/meta"))
        assert data["extra"]["balance"][0]["covered_n"] == 99519
        with sync_playwright() as pw:
            b = pw.chromium.launch(executable_path=chrome, headless=True)
            p = b.new_page(viewport={"width": 1440, "height": 940}, locale="zh-CN")
            p.set_default_timeout(4000)
            failures = []
            external = []
            p.on("pageerror", lambda e: failures.append(str(e)))
            p.on(
                "console",
                lambda m: failures.append(m.text) if m.type == "error" else None,
            )
            p.on(
                "request",
                lambda req: (
                    external.append(req.url) if not req.url.startswith(base) else None
                ),
            )
            p.goto(base, wait_until="networkidle")

            def shot(k):
                p.mouse.move(1, 1)
                if k in (
                    "overview1440",
                    "overview390",
                    "segments1440",
                    "added-matched",
                    "progress-split",
                    "added-models",
                    "added-errors",
                    "added-predict",
                    "source1440",
                    "lunch-example",
                    "tiny-sample",
                ):
                    fn = {
                        "overview1440": "01_配送概览",
                        "overview390": "07_窄屏概览",
                        "segments1440": "02_分组分析",
                        "added-matched": "03_同骑手对照",
                        "progress-split": "09_取餐进度分解",
                        "added-models": "04_模型评估",
                        "added-predict": "05_情景对照",
                        "source1440": "06_数据溯源",
                        "added-errors": "08_长时订单",
                        "lunch-example": "10_筛选组合3383单",
                        "tiny-sample": "11_小样本2单",
                    }[k]
                    p.screenshot(path=str(out / (fn + ".png")), full_page=True)
                assert p.evaluate("document.body.scrollWidth===innerWidth")

            def click(k):
                p.locator(k).first.click()

            def val(v):
                click(f'[data-val="{v}"]')

            def page(k):
                click(f'#nav a[href="#{k}"]')
                p.wait_for_selector(f'#nav a[href="#{k}"][aria-current]')

            def pick(k, v):
                if p.input_value("#" + k) == str(v):
                    return
                with p.expect_response(lambda r: "/api/explore?" in r.url):
                    p.select_option("#" + k, str(v))
                p.wait_for_selector("#view[aria-busy]", state="detached")

            def check(k, text):
                expect(p.locator(k)).to_contain_text(text, timeout=2000)

            check("#k-n", "546,302")
            check("#k-mean", "25.13")
            check("#k-tail", "8.82")
            p.locator("#hist-chart .hit").nth(3).hover()
            check("#tooltip", "20–25")
            p.keyboard.press("Escape")
            val("n")
            check(".chart-grid", "接单量最高")
            val("time")
            # 按使用教程中的顺序操作，保留真实下载文件作为离线核对样例。
            for k, v in (("day", 23), ("period", 2), ("dist_bin", 1), ("load_bin", 0)):
                pick(k, v)
            check("#k-n", "3,383")
            check("#k-mean", "23.54")
            check("#k-p90", "34.96")
            check("#view", "中位数 22.35 分钟")
            check("#view", "共 139 单")
            shot("lunch-example")
            with p.expect_download() as demo:
                click("#export")
            raw_csv = demo.value.path().read_bytes()
            assert hashlib.sha256(raw_csv).hexdigest() == "e158a903c64e4ea65403b08ae96e7636a5cd0d50b4d66f73d8fbfca1889c6116"
            with demo.value.path().open(encoding="utf-8-sig", newline="") as fd:
                sample = list(csv.DictReader(fd))
            assert sample[0]["单量"] == "3383" and sample[0]["超过40分钟单量"] == "139"
            hourly = [int(r["单量"]) for r in sample if r["切面"] == "接单小时"]
            assert hourly == [758, 1011, 865, 749] and sum(hourly) == 3383
            assert raw_csv == (REPORTS.parent / "examples" / "lunch.csv").read_bytes()
            click("#reset")
            check("#k-n", "546,302")
            pick("dist_bin", 5)
            pick("load_bin", 3)
            check("#k-n", "2")
            check("#k-mean", "—")
            check("#k-p90", "—")
            check("#view", "不足 30 单")
            shot("tiny-sample")
            click("#reset")
            check("#k-n", "546,302")
            click('[data-cut="load_bin"][data-id="2"]')
            check("#k-n", "91,853")
            pick("load_bin", 3)
            pick("day", 17)
            pick("period", 0)
            pick("dist_bin", 0)
            check("#k-n", "17")
            check("#k-mean", "—")
            check("#view", "不足 30 单")
            pick("dist_bin", 3)
            pick("load_bin", 4)
            check("#k-n", "0")
            check("#view", "当前组合没有订单")
            click("#reset")
            check("#k-n", "546,302")
            pick("period", 2)
            check("#k-n", "209,662")
            with p.expect_download() as di:
                click("#export")
            rows = list(csv.DictReader(di.value.path().open(encoding="utf-8-sig")))
            assert rows[0]["单量"] == "209662"
            assert (
                sum(int(r["单量"]) for r in rows if r["切面"] == "接单小时") == 209662
            )
            assert (
                sum(int(v) for k, v in rows[0].items() if k.endswith("分钟_单量"))
                == 209662
            )
            assert (
                sum(int(r["单量"]) for r in rows if r["切面"] == "接单时段") == 546302
            )
            assert len(p.query_selector_all("#hour-chart .hit")) == 4
            page("segments")
            val("period")
            check(".tablebox", "209,662")
            val("day")
            val("dist_bin")
            val("load_bin")
            click("#reset")
            page("matched")
            check("#delta", "+5.83")
            check(".coverage", "10.57%")
            check(".coverage", "1.50%")
            check(".context-checks", "16,229")
            check(".context-checks", "+6.202")
            shot("added-matched")
            val("picked")
            check("#delta", "-1.34")
            check(".progress-split", "82.08%")
            check(".progress-split", "68,527")
            check(".context-checks", "27,280")
            check(".context-checks", "-1.055")
            shot("progress-split")
            assert not p.query_selector(".coverage")
            val("after")
            check("#view", "-1.21")
            val("active")
            page("models")
            check(".rolling", "349,874")
            check(".rolling", "5.8824")
            shot("added-models")
            val("ablation")
            check(".meter-list", "1.2738")
            val("direct")
            val("contribution")
            val("after")
            check(".meter-list", "4.951")
            val("errors")
            val("staged")
            check(".calibration", "2,677")
            check(".calibration", "64.23%")
            shot("added-errors")
            page("predict")
            check("#pred-total", "26.34")
            click("#save-case")
            p.fill("#in-picked", "3")
            click("#calculate")
            check("#predict-error", "不能大于")
            p.fill("#in-active", "3")
            with p.expect_response(
                lambda r: r.url.endswith("/api/predict")
            ) as response:
                click("#calculate")
            pred = response.value.json()
            check("#pred-total", str(round(pred["total"], 2)))
            check("#prediction", "与已保存情景比较")
            assert abs(pred["before"] + pred["after"] - pred["total"]) < 1e-8
            shot("added-predict")
            p.fill("#in-active", "10")
            click("#calculate")
            assert not p.eval_on_selector("#in-active", "e=>e.validity.valid")
            click('[data-action="example"]')
            check("#pred-total", "26.34")
            page("source")
            click("summary")
            check("details", data["source"]["sha256"])
            for w in (390, 320, 768, 1024, 1280, 1440):
                p.set_viewport_size({"width": w, "height": 940})
                for k in (
                    "overview",
                    "segments",
                    "matched",
                    "models",
                    "predict",
                    "source",
                ):
                    page(k)
                    if k == "models":
                        for tab in ("scores", "ablation", "contribution", "errors"):
                            val(tab)
                            shot(tab + str(w))
                    elif k == "matched":
                        for tab in ("picked", "active"):
                            val(tab)
                            shot(tab + str(w))
                    else:
                        shot(k + str(w))
            assert not external, external
            assert not failures, failures
            report = dict(
                结论="通过",
                浏览器="Chrome " + b.version,
                数据库=store.backend,
                视口宽度=[320, 390, 768, 1024, 1280, 1440],
                高度=940,
                页面数=6,
                页面=[
                    "配送概览",
                    "分组分析",
                    "同骑手对照",
                    "模型评估",
                    "情景预测",
                    "数据溯源",
                ],
                验证项=[
                    "页面无整页横向溢出",
                    "默认控制数和图表提示",
                    "按在手量选择及重置",
                    "四维组合3383单与4个小时单量、2单时长隐藏",
                    "17单抑制与零匹配",
                    "午餐CSV与小时及直方图一致",
                    "同骑手两项差值及三组覆盖",
                    "四种在手量的进度分解、两种对照下的接单环境限制",
                    "滚动与分组消融及分段贡献",
                    "长时订单与预测分箱",
                    "情景保存对照与越界校验",
                    "数据来源校验值",
                ],
                示例变更="保持默认值并将此前在手及已取未送同时设为3",
                情景结果=pred,
                午餐导出行=len(rows),
                筛选组合导出=dict(所选总体=3383, 小时计数=hourly, 超过40分钟=139,
                               SHA256=hashlib.sha256(raw_csv).hexdigest()),
                脚本控制台错误=failures,
                页面外部请求=external,
                说明="桌面版浏览器模拟视口宽度，未在真实手机硬件上测试。未点击任何站外链接。",
            )
            write_json(out / "browser-test.json", report)
            print(report)
            b.close()
    finally:
        server.close()
        server.task_dispatcher.shutdown()
        thread.join(timeout=3)
        store.close()


if __name__ == "__main__":
    run()
