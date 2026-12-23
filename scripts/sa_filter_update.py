#!/usr/bin/env python3
"""수집 제외 규칙 주간 갱신(hermes 크론 sa-filter-update). 본체는 auto_filter.update.

표준출력은 크론이 텔레그램으로 보낸다. `--dry-run`은 저장·휴지통 이동 없이 결과를 자세히 보인다(모델은 부른다).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import auto_filter  # noqa: E402


def main(argv: list[str]) -> int:
    dry = argv == ["--dry-run"]
    if argv and not dry:
        print("인자는 --dry-run만 받습니다", file=sys.stderr)
        return 2
    try:
        out = auto_filter.update(apply=not dry)
    except Exception as e:  # noqa: BLE001 — 실패도 텔레그램으로 알린다. 기존 규칙은 그대로다
        print(f"⚠️ sa 수집 제외 주간 갱신 실패: {e}\n기존 규칙은 그대로 씁니다.")
        return 1
    if dry:
        print("모델", out["model"])
        for r in out["added"]:
            print("추가", r["label"], r["basis"], r["pattern"], f"게시 {len(r['hits'])}건")
            for i in r["hits"]:
                print("   ", i, out["titles"][i])
        for r in out["rejected"]:
            print("버림", r["label"], r["why"])
        print("---")
    text = auto_filter.report(out)
    if text:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
