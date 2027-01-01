"""定时清理脚本：物理执行冷静期已满（7 天到期）的账号注销申请（ACC-08 / V1.0 生产加固）。

用法：
  python scripts/purge_deleted_accounts.py --dry-run
  python scripts/purge_deleted_accounts.py --limit 50
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import create_app  # noqa: E402
from app.modules.account.purge import purge_expired_delete_requests  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="物理清理 7 天冷静期已满的账号注销申请")
    parser.add_argument("--dry-run", action="store_true", help="仅统计待清理账号，不修改数据库与磁盘文件")
    parser.add_argument("--limit", type=int, default=50, help="单次最多清理的账号数（默认 50，上限 500）")
    args = parser.parse_args()

    app = create_app()
    with app.app_context():
        result = purge_expired_delete_requests(dry_run=args.dry_run, limit=args.limit)
    print(json.dumps(result, ensure_ascii=False))
    return 1 if result.get("errors") else 0


if __name__ == "__main__":
    raise SystemExit(main())
