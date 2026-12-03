import hashlib
import hmac
import json
import re
import sqlite3
from contextlib import closing
from itertools import groupby

SOURCE = "v7-sample"
TARGET = "phr-sample"
MAX_PACKAGE = 8 * 1024 * 1024


class PayrollError(ValueError):
    pass


def periods(first, last):
    def number(value):
        if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{3}-(0[1-9]|1[0-2])", value):
            raise PayrollError("給与年月を入力してください。")
        return int(value[:4]) * 12 + int(value[5:]) - 1

    start, end = number(first), number(last)
    if not 0 <= end - start < 120:
        raise PayrollError("開始月から終了月までを120か月以内で指定してください。")
    return [f"{n // 12:04}-{n % 12 + 1:02}" for n in range(start, end + 1)]


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def make_package(first, last):
    months = periods(first, last)
    available = {"2026-01": 0, "2026-02": 1000, "2026-03": 2000}
    missing = [month for month in months if month not in available]
    if missing:
        raise PayrollError("出力できる明細がありません。対象月 " + "、".join(missing))
    rows = [
        [month, employee, code, amount + available[month] if code == "BASE" else amount]
        for month in months
        for employee, code, amount in (
            ("0001", "BASE", 260000), ("0001", "DEDUCTION", -12000),
            ("0002", "BASE", 283000), ("0002", "DEDUCTION", -13000),
        )
    ]
    body = {"format": 1, "source": SOURCE, "months": months, "rows": rows}
    return {**body, "sha256": hashlib.sha256(canonical(body)).hexdigest()}


def inspect_package(package):
    if not isinstance(package, dict) or set(package) != {"format", "source", "months", "rows", "sha256"}:
        raise PayrollError("パッケージの形式が正しくありません。")
    months, rows = package["months"], package["rows"]
    if type(package["format"]) is not int or package["format"] != 1 or package["source"] != SOURCE:
        raise PayrollError("対応する出力形式と出力元を確認してください。")
    if not isinstance(months, list) or not months or months != periods(months[0], months[-1]):
        raise PayrollError("給与年月が連続していません。")
    if not isinstance(rows, list):
        raise PayrollError("明細の形式が正しくありません。")
    keys = set()
    row_months = set()
    for row in rows:
        if (
            not isinstance(row, list) or len(row) != 4
            or not all(isinstance(value, str) for value in row[:3])
            or row[0] not in months or not re.fullmatch(r"[0-9]{4}", row[1])
            or row[2] not in ("BASE", "DEDUCTION")
            or type(row[3]) is not int or not -(10**12) < row[3] < 10**12
        ):
            raise PayrollError("明細の項目が正しくありません。")
        key = tuple(row[:3])
        if key in keys:
            raise PayrollError("重複する明細があります。")
        keys.add(key)
        row_months.add(row[0])
    if row_months != set(months):
        raise PayrollError("明細が不足している月があります。")
    checksum = package["sha256"]
    body = {key: value for key, value in package.items() if key != "sha256"}
    if not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum):
        raise PayrollError("照合用の値が正しくありません。")
    if not hmac.compare_digest(hashlib.sha256(canonical(body)).hexdigest(), checksum):
        raise PayrollError("パッケージの整合性を確認できません。")
    return rows


def summarize(rows):
    return [
        {"month": month, "count": len(items), "total": sum(row[3] for row in items)}
        for month, grouped in groupby(sorted(rows), key=lambda row: row[0])
        for items in [list(grouped)]
    ]


def select_rows(package, months):
    rows = inspect_package(package)
    if (
        not isinstance(months, list) or not months
        or not all(isinstance(month, str) and month in package["months"] for month in months)
        or len(months) != len(set(months))
    ):
        raise PayrollError("取り込む給与年月を選択してください。")
    return sorted(row for row in rows if row[0] in months)


def open_target(path):
    connection = sqlite3.connect(path)
    try:
        with connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS payroll (
                    month TEXT NOT NULL, employee TEXT NOT NULL,
                    code TEXT NOT NULL, amount INTEGER NOT NULL,
                    PRIMARY KEY (month, employee, code)
                ) WITHOUT ROWID
            """)
            columns = connection.execute("PRAGMA table_info(payroll)").fetchall()
            if [(row[1], row[2], row[5]) for row in columns] != [
                ("month", "TEXT", 1), ("employee", "TEXT", 2),
                ("code", "TEXT", 3), ("amount", "INTEGER", 0),
            ]:
                raise PayrollError("サンプル取込先のデータ形式を確認してください。")
    except Exception:
        connection.close()
        raise
    return connection


def import_package(path, package, months):
    rows = select_rows(package, months)
    inserted = 0
    with closing(open_target(path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        for month, employee, code, amount in rows:
            current = connection.execute(
                "SELECT amount FROM payroll WHERE month=? AND employee=? AND code=?",
                (month, employee, code),
            ).fetchone()
            if current is None:
                connection.execute("INSERT INTO payroll VALUES (?, ?, ?, ?)", (month, employee, code, amount))
                inserted += 1
            elif current[0] != amount:
                raise PayrollError("既存明細と金額が異なるため、今回の取込を中止しました。")
    return {"inserted": inserted, "existing": len(rows) - inserted}


def verify_target(path, package, months):
    expected = select_rows(package, months)
    placeholders = ",".join("?" for _ in months)
    with closing(open_target(path)) as connection:
        actual = [list(row) for row in connection.execute(
            f"SELECT month, employee, code, amount FROM payroll WHERE month IN ({placeholders}) "
            "ORDER BY month, employee, code",
            months,
        )]
    return {"matched": actual == expected, "actual": summarize(actual), "expected": summarize(expected)}
