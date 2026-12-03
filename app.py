import json
import os
import secrets
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from psycopg import Error as DatabaseError

import payroll
import postgres_sync as pg


class Application:
    def __init__(self, path):
        self.target = path
        self.source_configured = False
        self.target_configured = False
        self.source_pg = None
        self.target_pg = None
        self.pg_receipt = None
        self.pg_checked = None

    def signer(self):
        path = self.target.with_name("package.key")
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("xb") as handle:
                handle.write(secrets.token_bytes(32))
        except FileExistsError:
            pass
        key = path.read_bytes()
        if len(key) != 32:
            raise payroll.PayrollError("出力パッケージ用のキーを読み込めません。")
        return key


    def execute(self, action, data):
        if action == "/config/source":
            self.source_pg = None
            self.source_configured = data.get("source") == payroll.SOURCE
            if data.get("source") == pg.SOURCE:
                config = pg.connection_settings(data.get("connection"))
                options = pg.source_options(config)
                self.source_pg = config
                return {"ready": True, "options": options}
            return {"ready": self.source_configured}
        if action == "/config/target":
            self.target_configured = False
            self.target_pg = None
            self.pg_receipt = None
            self.pg_checked = None
            if data.get("target") == pg.TARGET:
                config = pg.connection_settings(data.get("connection"))
                patterns = pg.target_options(config)
                self.target_pg = config
                return {"ready": True, "patterns": patterns}
            if data.get("target") == payroll.TARGET:
                self.target.parent.mkdir(parents=True, exist_ok=True)
                with closing(payroll.open_target(self.target)):
                    self.target_configured = True
            return {"ready": self.target_configured}
        if action == "/export":
            if self.source_pg:
                return pg.make_package(self.source_pg, self.signer(), data.get("first"), data.get("last"),
                                       data.get("company"), data.get("system"), data.get("kinds"))
            if not self.source_configured:
                raise payroll.PayrollError("V7 の設定を確認してください。")
            return payroll.make_package(data.get("first"), data.get("last"))
        package = data.get("package")
        is_pg = isinstance(package, dict) and package.get("format") == 2
        if action == "/inspect" and is_pg:
            return {"months": pg.inspect(package, self.signer())[1]}
        if action == "/import" and is_pg:
            if not self.target_pg or data.get("target") != pg.TARGET:
                raise payroll.PayrollError("PHR の取込先設定を確認してください。")
            self.pg_receipt = None
            self.pg_checked = None
            result, self.pg_receipt = pg.import_package(
                self.target_pg, self.signer(), package, data.get("months"), data.get("pattern"),
                data.get("openDate"), data.get("openTime"), data.get("dryRun") is not False,
            )
            self.pg_checked = result["checked"]
            return result
        if action == "/verify" and is_pg:
            if not self.target_pg or self.pg_checked is None:
                raise payroll.PayrollError("先に PHR への取込を実行してください。")
            return pg.verify(self.target_pg, self.pg_receipt) if self.pg_receipt else self.pg_checked
        if action == "/inspect":
            return {"months": payroll.summarize(payroll.inspect_package(package))}
        if action in ("/import", "/verify"):
            if not self.target_configured or data.get("target") != payroll.TARGET:
                raise payroll.PayrollError("PHR の取込先設定を確認してください。")
            action = payroll.import_package if action == "/import" else payroll.verify_target
            return action(self.target, package, data.get("months"))
        raise payroll.PayrollError("操作を確認してください。")


def main():
    default_dir = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "V7-PHR-Meisai"
    app = Application(Path(sys.argv[1]) / "sample.sqlite3" if len(sys.argv) > 1 else default_dir / "sample.sqlite3")
    for line in sys.stdin.buffer:
        try:
            request = json.loads(line)
            reply = app.execute(request["action"], request["data"])
        except payroll.PayrollError as error:
            reply = {"error": str(error)}
        except DatabaseError as error:
            reply = {"error": f"データベース処理に失敗しました。（{error.sqlstate or '接続エラー'}）"}
        except (ValueError, KeyError, TypeError, RecursionError):
            reply = {"error": "入力内容を確認してください。"}
        except (OSError, sqlite3.Error):
            reply = {"error": "ファイルとアクセス権を確認してください。"}
        sys.stdout.buffer.write(payroll.canonical(reply) + b"\n")
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
