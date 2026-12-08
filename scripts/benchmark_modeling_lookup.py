"""Read-only fixed search comparison for the Modeling reading vault."""

import argparse
import json
from pathlib import Path

from zhanlu_worker.manual_cli import make_parser, read_reviewed

CASES = (
    ("debug", "ConcatD", "ConcatD 布局校验失败被吞"),
    ("debug", "Fusion miss", "Fusion 回退误标通信瓶颈"),
    ("debug", "retired", "含光优先级静态检查与恢复回归"),
    ("tech-stack", "Profile", "CostModel 归因与 Profile 命中"),
    ("dev", "可解释性", "推理可解释性报告的数据契约"),
    ("dev", "batch-one", "投机 Decode 的 batch-one 剪枝"),
    ("debug", "RmsNorm gamma", "RmsNorm 缺少 gamma 输入"),
    ("dev", "Engram", "Engram 合并批次与序列轴"),
    ("debug", "ＣｏｎｃａｔＤ", "ConcatD 布局校验失败被吞"),
    ("debug", "Ｆｕｓｉｏｎ miss", "Fusion 回退误标通信瓶颈"),
    ("dev", "ｂａｔｃｈ－ｏｎｅ", "投机 Decode 的 batch-one 剪枝"),
    (None, "入库不等于事实复核", None),
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, required=True)
    args = parser.parse_args()
    worker = make_parser()
    rows = []
    heads = set()
    for library, query, expected in CASES:
        argv = ["search", "--vault", str(args.vault), "--query", query, "--limit", "1"]
        if library:
            argv.extend(["--library", library])
        result = read_reviewed(worker.parse_args(argv))
        heads.add(result["head"])
        actual = result["results"][0]["title"] if result["results"] else None
        rows.append({"library": library, "query": query, "expected": expected, "actual": actual,
                     "ok": expected == actual})
    passed = sum(row["ok"] for row in rows)
    print(json.dumps({"head": sorted(heads), "passed": passed, "total": len(rows), "cases": rows},
                     ensure_ascii=False, indent=2))
    return 0 if len(heads) == 1 and passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
