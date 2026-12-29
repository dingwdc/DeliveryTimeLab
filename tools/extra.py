"""把补充实验中可公开的统计量收进演示资料，不依赖逐单表。"""
import csv
from delivery.settings import REPORTS, DATA, read_json, write_json


def numerics(filename):
    def parse(v):
        if v == "":
            return None
        for converter in (int, float):
            try:
                return converter(v)
            except ValueError:
                pass
        return v
    with (REPORTS / filename).open(encoding="utf-8-sig", newline="") as fh:
        return [{key:parse(v) for key,v in row.items()} for row in csv.DictReader(fh)]


def build():
    extra = {
        "balance": [r for r in numerics("12_附加分层.csv") if r["outcome"]=="total"],
        "rolling": [r for r in numerics("10_逐日滚动验证.csv") if r["code"] in ("direct","staged")],
        "diagnostics": read_json(REPORTS / "分段残差诊断.json"),
        "calibration": [r for r in numerics("14_预测分箱诊断.csv") if r["模型"] == "staged"],
        "progress": numerics("15_取餐进度按在手量分解.csv"),
        "context": numerics("16_接单环境附加分层.csv"),
    }
    assert len(extra["balance"])==3 and len(extra["rolling"])==12
    assert len(extra["progress"])==4 and len(extra["context"])==6
    assert abs(sum(r["权重占比"] for r in extra["progress"])-1)<1e-10
    assert abs(extra["balance"][0]["delta"] - read_json(DATA / "analysis.json")["contrasts"][0]["delta"]) < 1e-8
    write_json(DATA / "extended.json", extra)


if __name__=="__main__":
    build()
