import hashlib
import hmac
import json
import re
import secrets
import subprocess
import time
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal

import psycopg
from psycopg import sql

from payroll import MAX_PACKAGE, PayrollError, canonical, periods

SOURCE = "v7-postgres"
TARGET = "phr-postgres"
HISTORY = tuple("hist_u01_salary" + suffix for suffix in ("", "_key", "print", "printtitle"))
STAGING = tuple("upds_in_dt_" + table + "_table" for table in HISTORY)
OUTPUTS = ("em_payroll", "em_payroll_member", "em_payroll_item_used", "ohr_dc_file_info")
INPUTS = (
    "hrif_ctl_pr_ichiran", "hrif_ctl_pr_title", "hrif_ctl_pr_naiyo",
    "hrif_qmei_execparams", "hrif_qmei_temp_wtkeys", "xkkihon", "xkkijun",
    "xksagaku_s", "xksikyuj", "djnd4001",
)
PROCEDURES = ("hrif_exp_u01_salary", "hrif_exp_u01_salaryprint", "hrif_exp_u01_salaryprint_updwebmeisai")
HELPERS = ("nvl", "decode", "to_number", "to_char", "add_months", "last_day", "trunc")
PHR_FINGERPRINT = "f4451c90e5f688da0578150b9d173a738557f5f630af104873ae66550737f929"
ARCHIVE_SQL = """
    SELECT a.dgaitong, a.ccompkb, a.cqtaikeikb, a.nqshoyokb::integer,
           a.csikyubikb, a.ccode, a.ctableid, t.relname
    FROM public.xcprintctl_j a
    LEFT JOIN pg_catalog.pg_class t ON t.relname = lower(a.ctableid)
      AND t.relnamespace = 'public'::regnamespace AND t.relkind IN ('r','p')
    WHERE a.dgaitong >= %s AND a.dgaitong < %s
      AND a.ccompkb = %s AND a.cqtaikeikb = %s
      AND a.cprogramid = public.f_get_qifs_programid(a.ccompkb,a.cqtaikeikb,a.dgaitong,a.nqshoyokb)
    ORDER BY 1,4,5,6,7
"""


def connection_settings(values):
    if not isinstance(values, dict):
        raise PayrollError("接続情報を入力してください。")
    if not all(isinstance(values.get(key), str) for key in ("host", "port", "dbname", "user", "password")):
        raise PayrollError("接続情報を入力してください。")
    config = {key: values[key].strip() for key in ("host", "port", "dbname", "user")}
    if not all(config.values()) or not config["port"].isdigit() or not 1 <= int(config["port"]) <= 65535:
        raise PayrollError("ホスト、ポート、データベース、ユーザーを確認してください。")
    mode = values.get("sslmode", "require")
    if mode not in ("require", "verify-full", "disable"):
        raise PayrollError("接続の暗号化設定を確認してください。")
    return {**config, "password": values["password"], "sslmode": mode}


def connect(config, readonly=True):
    options = "-c statement_timeout=60000 -c lock_timeout=5000 -c search_path=public"
    if readonly:
        options += " -c default_transaction_read_only=on -c default_transaction_isolation=repeatable\\ read"
    return psycopg.connect(**config, connect_timeout=5, options=options, application_name="V7-PHR-Meisai")


def source_options(config):
    with connect(config) as db:
        db.execute("SELECT pg_catalog.current_setting('transaction_read_only')").fetchone()
        rows = db.execute("""
            SELECT ccompkb, cqtaikeikb, to_char(min(dgaitong),'YYYY-MM'),
                   to_char(max(dgaitong),'YYYY-MM')
            FROM public.xcprintctl_j WHERE cprogramid IN ('QIFS0000','QIFS0100')
            GROUP BY 1,2 ORDER BY 1,2
        """).fetchall()
    if not rows:
        raise PayrollError("V7 に給与明細の集計履歴がありません。")
    return [{"company": company, "system": system, "first": first, "last": last}
            for company, system, first, last in rows]


def routine(db):
    rows = db.execute("""
        SELECT pg_get_functiondef(p.oid) FROM pg_proc p
        WHERE p.pronamespace='public'::regnamespace AND p.proname='upds_in_salary' AND p.prokind='p'
    """).fetchall()
    if len(rows) != 1 or hashlib.sha256(rows[0][0].encode()).hexdigest() != PHR_FINGERPRINT:
        raise PayrollError("この PHR の給与明細取込手続きは対応版と一致しません。")
    return rows[0][0]


def target_options(config):
    with connect(config) as db:
        routine(db)
        rows = db.execute("""
            SELECT payroll_pattern_id::text, coalesce(payroll_pattern_name->>'ja-JP', payroll_pattern_id::text)
            FROM public.em_payroll_pattern WHERE NOT delete_flag ORDER BY 2,1
        """).fetchall()
    if not rows:
        raise PayrollError("PHR に利用できる給与明細パターンがありません。")
    return [{"id": key, "label": name} for key, name in rows]


def run_docker(*args, env=None, timeout=30):
    try:
        return subprocess.run(
            ["docker", *args], capture_output=True, text=True, check=True, timeout=timeout, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as error:
        raise PayrollError("Docker の起動状態と PostgreSQL 作業用イメージを確認してください。") from error


class Scratch:
    def __init__(self, name):
        self.name = name

    def command(self, statement, chunks=()):
        args = ["docker", "exec", "-i", "-u", "postgres", self.name, "psql", "-X", "-qAt",
                "-h", "/var/run/postgresql", "-v", "ON_ERROR_STOP=1", "-d", "postgres",
                "-c", "SET statement_timeout='120s'; SET timezone='Asia/Tokyo'", "-c", statement]
        try:
            process = subprocess.run(args, input=b"".join(chunks), capture_output=True, timeout=140,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError) as error:
            raise PayrollError("作業用 PostgreSQL に接続できません。") from error
        if process.returncode:
            diagnostic = process.stderr.decode("utf-8", errors="replace")
            error = next((line for line in diagnostic.splitlines() if line.startswith("ERROR:")), "")
            if error:
                key = re.search(r"\b(?:column|relation|function) ([\w.]+)", error)
                if key:
                    raise PayrollError("作業用 PostgreSQL の定義を確認してください。" + key[1])
            raise PayrollError("作業用 PostgreSQL で集計の再現に失敗しました。")
        return process.stdout.decode("utf-8")

    def execute(self, statement, values=()):
        query = statement.as_string() if isinstance(statement, sql.Composable) else statement
        if values:
            segments = query.split("%s")
            if len(segments) != len(values) + 1:
                raise ValueError("SQL placeholder count does not match values")
            query = segments[0] + "".join(
                sql.Literal(value).as_string() + tail for value, tail in zip(values, segments[1:], strict=True)
            )
        return self.command(query)

    def rows(self, query, values=()):
        output = self.execute("SELECT row_to_json(r)::text FROM (" + query + ") r", values)
        return [json.loads(line, parse_float=Decimal) for line in output.splitlines() if line]


@contextmanager
def scratch_database():
    name = "v7-phr-" + secrets.token_hex(8)
    image = "postgres:18-alpine"
    run_docker("image", "inspect", image)
    try:
        run_docker("run", "--pull", "never", "--rm", "-d", "--name", name,
                   "--network", "none", "--log-driver", "none", "--tmpfs", "/replay:rw,size=1536m",
                   "-e", "PGDATA=/replay/data", "-e", "POSTGRES_HOST_AUTH_METHOD=trust", image,
                   "-c", "listen_addresses=", "-c", "fsync=off", timeout=90)
        for _ in range(120):
            try:
                run_docker("exec", name, "pg_isready", "-h", "/var/run/postgresql", "-U", "postgres")
                # The image also uses a transient server during initialization.
                run_docker("exec", name, "sh", "-c", "test \"$(cat /proc/1/comm)\" = postgres")
                break
            except PayrollError:
                time.sleep(0.3)
        else:
            raise PayrollError("作業用 PostgreSQL を起動できません。")
        yield Scratch(name)
    finally:
        try:
            run_docker("rm", "-fv", name)
        except PayrollError:
            if run_docker("ps", "-aq", "--filter", f"name=^/{name}$"):
                raise PayrollError("作業用 PostgreSQL の削除を確認できません。")


def columns(db, table):
    return db.execute("""
        SELECT attname,format_type(atttypid,atttypmod),t.typname
        FROM pg_attribute a JOIN pg_type t ON t.oid=a.atttypid
        WHERE attrelid=to_regclass(%s) AND attnum>0 AND NOT attisdropped ORDER BY attnum
    """, ("public." + table,)).fetchall()


def clone_table(source, scratch, table, conditions=sql.SQL(""), values=(), empty=False):
    definitions = columns(source, table)
    if not definitions or any(
        not re.fullmatch(r"[a-z0-9_ ,()\[\]]+", dtype) for _, dtype, _ in definitions
    ):
        raise PayrollError("V7 の集計テーブル構成を確認してください。")
    ddl = sql.SQL(",").join(sql.SQL("{} {}").format(sql.Identifier(key), sql.SQL(dtype))
                            for key, dtype, _ in definitions)
    scratch.execute(sql.SQL("CREATE TABLE public.{} ({})").format(sql.Identifier(table), ddl))
    if empty:
        return ddl
    select = sql.SQL("COPY (SELECT * FROM public.{} {}) TO STDOUT").format(sql.Identifier(table), conditions)
    insert = sql.SQL("COPY public.{} FROM STDIN").format(sql.Identifier(table))
    with source.cursor().copy(select, values) as outgoing:
        scratch.command(insert.as_string(), outgoing)
    return ddl


def install_replay(source, scratch):
    scratch.execute("CREATE SCHEMA phr")
    scratch.execute("CREATE PROCEDURE public.p_ins_pslog(varchar,varchar,varchar) "
                    "LANGUAGE plpgsql AS $$BEGIN NULL; END$$")
    routines = source.execute("""
        SELECT proname, pg_get_functiondef(oid) FROM pg_proc
        WHERE pronamespace='public'::regnamespace AND proname=ANY(%s) AND prokind IN ('f','p')
    """, (list(HELPERS + PROCEDURES),)).fetchall()
    if not set(PROCEDURES).issubset({name for name, _ in routines}):
        raise PayrollError("V7 に対応する明細書 IF 作成処理がありません。")
    for _, statement in routines:
        scratch.execute(statement)
    for table in HISTORY:
        ddl = clone_table(source, scratch, table, empty=True)
        scratch.execute(sql.SQL("CREATE TABLE phr.{} ({})").format(sql.Identifier("dt_" + table), ddl))


def transfer_inputs(source, scratch, archive, start, end, company, system):
    for table in INPUTS:
        names = {name for name, _, _ in columns(source, table)}
        filters = [sql.SQL("{} >= %s AND {} < %s").format(sql.Identifier("dgaitong"), sql.Identifier("dgaitong"))] if "dgaitong" in names else []
        values = [start, end] if filters else []
        for name, value in (("ccompkb", company), ("cqtaikeikb", system), ("cde_sybt", "955")):
            if name in names and (name != "cde_sybt" or table == "djnd4001"):
                filters.append(sql.SQL("{} = %s").format(sql.Identifier(name)))
                values.append(value)
        # The control masters are effective-dated, and some contain fallback definitions.
        if table.startswith("hrif_"):
            filters, values = [], []
        clause = sql.SQL("WHERE ") + sql.SQL(" AND ").join(filters) if filters else sql.SQL("")
        clone_table(source, scratch, table, clause, values,
                    empty=table in ("hrif_qmei_execparams", "hrif_qmei_temp_wtkeys"))
    for table in sorted({row[-1] for row in archive}):
        clone_table(source, scratch, table)


def payday_for(scratch, day, company, system, kind, category):
    sql_text = """
        SELECT DISTINCT s.dsikyngp FROM public.xksikyuj s
        WHERE s.dgaitong=%s AND s.ccompkb=%s AND s.cqtaikeikb=%s AND s.nqshoyokb=%s
          AND s.dsikyngp IS NOT NULL
    """
    params = [day, company, system, kind]
    if kind == 0:
        sql_text += """
          AND EXISTS (SELECT 1 FROM public.xkkijun k
              WHERE k.dgaitong=s.dgaitong AND k.ccompkb=s.ccompkb AND k.cqtaikeikb=s.cqtaikeikb
                AND k.cshainno=s.cshainno AND k.nqshoyokb=0 AND k.nqshoyoseq=s.nqshoyoseq
                AND COALESCE(k.ccode45,(SELECT d.cde_val FROM public.djnd4001 d
                    WHERE d.ccompkb=s.ccompkb AND d.cde_sybt='955'
                      AND s.dgaitong BETWEEN d.dstart AND d.dend AND d.dta2='1'))=%s)
        """
        params.append(category)
    dates = scratch.rows(sql_text, params)
    if len(dates) != 1:
        raise PayrollError(f"{day:%Y-%m} の支給日を一意に特定できません。")
    return date.fromisoformat(dates[0]["dsikyngp"][:10])


def encode(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if value is None or type(value) in (str, int, bool):
        return value
    raise PayrollError("明細に未対応のデータ型があります。")


def replay_batch(scratch, key, tables):
    day, company, system, kind, category = key
    payday = payday_for(scratch, day, company, system, kind, category)
    scratch.execute("TRUNCATE hrif_qmei_execparams," + ",".join(HISTORY))
    scratch.execute("""
        INSERT INTO hrif_qmei_execparams
          (nrecordseq,ccompkb,cqtaikeikb,dgaitong,nqshoyokb,csiqbikb,dsikyngp,nkakosanflg,cmnclient,cmnuser,dopen)
        VALUES (0,%s,%s,%s,%s,%s,%s,1,'MEISAI','MEISAI',%s)
    """, (company, system, day, kind, category, payday, payday))
    for i, (pattern, registered_name, _) in enumerate(tables, 1):
        scratch.execute("INSERT INTO hrif_qmei_execparams(nrecordseq,cpatankb,ctableid) VALUES(%s,%s,%s)",
                        (i, pattern, registered_name))
    for routine_name in PROCEDURES[:2]:
        scratch.execute(sql.SQL("CALL public.{}(%s::varchar,%s::varchar)").format(sql.Identifier(routine_name)),
                        (company, system))
    payload = {}
    for table in HISTORY:
        query = sql.SQL("SELECT * FROM phr.{}").format(sql.Identifier("dt_" + table))
        rows = scratch.rows(query.as_string())
        payload[table] = {"columns": list(rows[0]) if rows else [],
                          "rows": [[encode(value) for value in row.values()] for row in rows]}
        if not payload[table]["rows"]:
            raise PayrollError(f"{day:%Y-%m} の集計履歴から必要な明細を作成できません。")
    return {"month": day.strftime("%Y-%m"), "kind": str(kind), "tables": payload}


def make_package(config, signer, first, last, company, system, kinds):
    months = periods(first, last)
    if not isinstance(company, str) or not isinstance(system, str) or not company or not system:
        raise PayrollError("会社と給与体系を選択してください。")
    if not isinstance(kinds, list) or not kinds or any(type(kind) is not int or kind not in (0, 1, 3) for kind in kinds):
        raise PayrollError("給与・賞与の区分を選択してください。")
    start = date.fromisoformat(first + "-01")
    end_month = date.fromisoformat(last + "-01")
    end = date(end_month.year + (end_month.month == 12), end_month.month % 12 + 1, 1)
    with connect(config) as source:
        if source.execute("SHOW transaction_read_only").fetchone()[0] != "on":
            raise PayrollError("V7 の読み取り専用接続を確認してください。")
        archive = [row for row in source.execute(ARCHIVE_SQL, (start, end, company, system)) if row[3] in kinds]
        missing = set(months) - {row[0].strftime("%Y-%m") for row in archive}
        if missing or any(row[-1] is None for row in archive):
            raise PayrollError("集計履歴の不足を確認してください。" + "、".join(sorted(missing)))
        groups = {}
        for row in archive:
            groups.setdefault(row[:5], []).append(row[5:])
        with scratch_database() as scratch:
            install_replay(source, scratch)
            transfer_inputs(source, scratch, archive, start, end, company, system)
            batches = [replay_batch(scratch, key, tables) for key, tables in groups.items()]
    body = {"format": 2, "source": SOURCE, "months": months, "company": company, "system": system, "batches": batches}
    raw = canonical(body)
    if len(raw) > MAX_PACKAGE - 4096:
        raise PayrollError("出力サイズの上限を超えています。給与年月の範囲を分けてください。")
    return {**body, "signature": hmac.digest(signer, raw, "sha256").hex()}


def authenticated(package, signer):
    if not isinstance(package, dict) or package.get("format") != 2 or package.get("source") != SOURCE:
        raise PayrollError("V7 の出力パッケージを選択してください。")
    signature = package.get("signature")
    if not isinstance(signature, str) or not re.fullmatch(r"[0-9a-f]{64}", signature):
        raise PayrollError("出力パッケージの整合性を確認できません。")
    body = {key: value for key, value in package.items() if key != "signature"}
    if not hmac.compare_digest(hmac.digest(signer, canonical(body), "sha256").hex(), signature):
        raise PayrollError("この端末で作成した出力パッケージを選択してください。")
    return body


def summary_rows(table):
    positions = {name: i for i, name in enumerate(table["columns"])}
    def cell(row, name):
        return row[positions["sa_u01_" + name]]
    employees = {}
    for row in table["rows"]:
        key = (cell(row, "cemployeeid"), cell(row, "dsupplydate")[:10])
        gross = sum(money(cell(row, name)) for name in ("nbasesalary", "npay", "novertime", "nbonus"))
        deduction = sum(money(cell(row, name)) for name in ("nimcometax", "nresidencetax", "nsocialinsurance", "notherdeduction"))
        if key in employees:
            raise PayrollError("同じ職員と支給日の明細が重複しています。")
        employees[key] = (gross, deduction, money(cell(row, "nbalncesalary")))
    return employees


def money(value):
    amount = Decimal(value or 0)
    if not amount.is_finite() or amount != amount.to_integral_value() or not -(2**63) <= amount < 2**63:
        raise PayrollError("PHR が対応する整数の金額範囲を超えています。")
    return int(amount)


def inspect(package, signer, selected=None):
    body = authenticated(package, signer)
    months = body["months"]
    if selected is not None and (
        not isinstance(selected, list) or not selected
        or any(not isinstance(month, str) or month not in months for month in selected)
        or len(selected) != len(set(selected))
    ):
        raise PayrollError("取り込む給与年月を選択してください。")
    batches = [batch for batch in body["batches"] if selected is None or batch["month"] in selected]
    summaries = {}
    for batch in batches:
        summary = summaries.setdefault(batch["month"], {"month": batch["month"], "count": 0, "total": 0})
        entries = summary_rows(batch["tables"][HISTORY[0]])
        summary["count"] += len(entries)
        summary["total"] += sum(amounts[2] for amounts in entries.values())
    return batches, list(summaries.values())

def stage_batch(db, batch, definitions, open_date):
    for table, stage in zip(HISTORY, STAGING):
        data = batch["tables"][table]
        target_columns = definitions[stage]
        indexes = {name: index for index, name in enumerate(data["columns"])}
        if len(indexes) != len(data["columns"]) or set(indexes) != {row[0] for row in target_columns}:
            raise PayrollError("V7 と PHR の明細テーブルの項目が一致しません。")
        names = sql.SQL(",").join(sql.Identifier(name) for name, _, _ in target_columns)
        copy_statement = sql.SQL("COPY pg_temp.{} ({}) FROM STDIN").format(sql.Identifier(stage), names)
        with db.cursor().copy(copy_statement) as copy:
            for row in data["rows"]:
                values = []
                for name, _, dtype in target_columns:
                    value = row[indexes[name]]
                    if name == "sa_u01_dopen":
                        value = open_date
                    if dtype in ("int2", "int4", "int8") and value is not None:
                        value = money(value)
                    values.append(value)
                copy.write_row(values)


def open_import(db, definition, dry_run):
    # The verified routine resolves its relation names through this transaction's search path.
    db.execute("SET LOCAL search_path TO pg_temp, public")
    for table in STAGING + (OUTPUTS if dry_run else ()):
        db.execute(sql.SQL("CREATE TEMP TABLE {} (LIKE public.{} INCLUDING DEFAULTS) ON COMMIT DROP")
                   .format(sql.Identifier(table), sql.Identifier(table)))
    definition, substitutions = re.subn(r"PROCEDURE public\.upds_in_salary\(",
                                        "PROCEDURE pg_temp.upds_in_salary(", definition)
    if substitutions != 1:
        raise PayrollError("PHR の取込手続きを準備できません。")
    definition, substitutions = re.subn(r"EXECUTE Wb_INFO_ID_SQL INTO Wn_INFO_ID;", "NULL;", definition, flags=re.I)
    if substitutions != 2:
        raise PayrollError("PHR の取込手続きのログ処理を確認できません。")
    if dry_run:
        db.execute("CREATE TEMP SEQUENCE validation_ids START 1000000")
        db.execute("CREATE TEMP SEQUENCE validation_file_ids")
        db.execute("""
            ALTER TABLE pg_temp.ohr_dc_file_info ALTER COLUMN id
            SET DEFAULT nextval('pg_temp.validation_file_ids'::regclass)
        """)
        definition, substitutions = re.subn(
            r"SALARY_SNOW_NEXT_ID\(\)", "nextval(''pg_temp.validation_ids'')", definition, flags=re.I)
        if substitutions != 3:
            raise PayrollError("PHR の仮取込用の採番処理を確認できません。")
        definition = re.sub(r"(?m)^(\s*)nextval\(''pg_temp\.validation_ids''\)",
                            r"\1nextval('pg_temp.validation_ids')", definition)
    db.execute(definition)


def readback(db, batches, schema):
    results = []
    for month, ids, expected in batches:
        rows = db.execute(sql.SQL("""
            SELECT m.shain_no,p.pay_date::date::text,m.payment_amount,m.deduction_amount,m.net_amount
            FROM {}.em_payroll p JOIN {}.em_payroll_member m ON m.payroll_id=p.payroll_id
            WHERE p.payroll_id=ANY(%s) AND NOT p.delete_flag AND NOT m.delete_flag
        """).format(sql.Identifier(schema), sql.Identifier(schema)), (ids,)).fetchall()
        actual = {(employee, payday): (gross, deduction, net) for employee, payday, gross, deduction, net in rows}
        results.append((month, len(rows) == len(actual) and actual == expected, len(rows),
                        sum((row[4] or 0) for row in rows)))
    totals = {}
    for month, matched, count, amount in results:
        summary = totals.setdefault(month, {"month": month, "count": 0, "total": 0})
        summary["count"] += count
        summary["total"] += amount
    return {"matched": all(row[1] for row in results), "actual": list(totals.values())}


def import_package(config, signer, package, selected, pattern, date_value, time_value, dry_run):
    if not isinstance(pattern, str) or not re.fullmatch(r"[0-9]{1,19}", pattern):
        raise PayrollError("給与明細パターンを選択してください。")
    if not isinstance(date_value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date_value):
        raise PayrollError("公開日を設定してください。")
    open_date = date.fromisoformat(date_value)
    if not isinstance(time_value, str) or not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", time_value):
        raise PayrollError("公開時刻を設定してください。")
    batches, summary = inspect(package, signer, selected)
    expected_batches = [summary_rows(batch["tables"][HISTORY[0]]) for batch in batches]
    receipt = []
    with connect(config, readonly=False) as db:
        definition = routine(db)
        if not db.execute("SELECT 1 FROM public.em_payroll_pattern WHERE payroll_pattern_id::text=%s AND NOT delete_flag",
                          (pattern,)).fetchone():
            raise PayrollError("PHR の給与明細パターンが見つかりません。")
        definitions = {stage: columns(db, stage) for stage in STAGING}
        if not dry_run:
            db.execute("LOCK TABLE public.em_payroll, public.em_payroll_member IN SHARE ROW EXCLUSIVE MODE")
            for batch, expected in zip(batches, expected_batches):
                dates = sorted({date.fromisoformat(key[1]) for key in expected})
                if db.execute("""
                    SELECT 1 FROM public.em_payroll
                    WHERE pay_date::date=ANY(%s) AND payment_type::text=%s AND NOT delete_flag LIMIT 1
                """, (dates, batch["kind"])).fetchone():
                    raise PayrollError(f"{batch['month']} の同じ支給日・種別に既存の明細があります。")
        open_import(db, definition, dry_run)
        for batch, expected in zip(batches, expected_batches):
            db.execute(sql.SQL("TRUNCATE {}").format(
                sql.SQL(",").join(sql.Identifier("pg_temp", stage) for stage in STAGING)))
            stage_batch(db, batch, definitions, open_date)
            kinds = db.execute("""
                SELECT DISTINCT sap_u01_ntitlekind::text FROM pg_temp.upds_in_dt_hist_u01_salaryprint_table
                ORDER BY 1
            """).fetchall()
            # Use the IF-derived PHR payment type, which can differ from V7's calculation kind.
            payment_types = db.execute("""
                SELECT DISTINCT sap_u01_nsalarykubun::text FROM pg_temp.upds_in_dt_hist_u01_salaryprint_table
            """).fetchall()
            if len(payment_types) != 1 or payment_types[0][0] != batch["kind"]:
                raise PayrollError("V7 と PHR の給与・賞与区分が一致しません。")
            old_ids, ids, errors = db.execute("""
                CALL pg_temp.upds_in_salary('0'::varchar,%s::varchar,%s::varchar,
                    NULL::varchar[],NULL::bigint[],NULL::bigint[],'0'::varchar,%s::varchar[],%s::varchar)
            """, (pattern, time_value + ":00", [kind for (kind,) in kinds], payment_types[0][0])).fetchone()
            if old_ids or errors or not ids:
                raise PayrollError(f"{batch['month']} の取込結果を確認できません。取込を取り消しました。")
            for stage in STAGING:
                if db.execute(sql.SQL("SELECT 1 FROM pg_temp.{} LIMIT 1").format(sql.Identifier(stage))).fetchone():
                    raise PayrollError("PHR に未処理の明細が残ったため取込を取り消しました。")
            receipt.append((batch["month"], ids, expected))
        checked = readback(db, receipt, "pg_temp" if dry_run else "public")
        if not checked["matched"]:
            raise PayrollError("職員または金額に差異があるため取込を取り消しました。")
        if dry_run:
            db.rollback()
    return {"inserted": sum(row["count"] for row in summary), "existing": 0,
            "dryRun": dry_run, "checked": checked}, receipt if not dry_run else None


def verify(config, receipt):
    with connect(config) as db:
        return readback(db, receipt, "public")
