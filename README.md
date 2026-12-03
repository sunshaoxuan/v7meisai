# V7-PHR 給与明細同期ツール

V7 で集計済みの過去月給与明細を出力し、PHR の初期導入に取り込む Windows ツールです。

## 使用方法

1. Windows で V7-PHR-Meisai.exe を実行し、表示された Windows ウィンドウで V7 の読み取り専用接続を設定します。
2. PHR の接続を設定します。出力だけを行う場合は後で設定できます。接続先には対象テナントの給与データベースを指定します。
3. 会社・給与体系、開始月・終了月、給与の種別を選んで出力します。必要に応じてパッケージを保存し、取り込む月を選びます。
4. 給与明細パターン、公開日、公開時刻を指定して一時テーブルで検証します。実際に登録するときは「一時テーブルで検証する」のチェックを外して実行します。同じ支給日・種別に登録済みの明細がある場合は中止します。
5. 登録した職員、支給日、支給額、控除額、差引支給額を照合します。

過去月の再構成には、実行端末で Docker の Linux コンテナーを利用できることと、ローカルに `postgres:18-alpine` イメージがあることが必要です。利用前に `docker pull postgres:18-alpine` で取得できます。再構成用データは一時コンテナーのメモリー内に置き、そのコンテナーは処理後に削除されます。再構成用の PostgreSQL にはコンテナー内の Unix ソケットで接続します。アプリのインストールや Python の導入は不要です。署名を強制する端末では、そのポリシーに適合する署名済み EXE を使用してください。

導入済みの PHR 取込処理に対応する版を接続時に検証します。パッケージは作成した Windows ユーザーで開いてください。接続設定は外部ファイルで再利用できます。

## 接続設定の再利用

V7 または PHR の接続画面で「接続設定を保存」を選ぶと、両方の設定を JSON に保存できます。`meisai.config.json` を EXE と同じフォルダーに置くと起動時に読み込みます。環境別に名前を付けて保存したファイルは、開始画面の「接続設定を開く」から選べます。接続の実行には画面の「接続を確認」を押してください。

手作業で作成する場合は `meisai.config.example.json` をコピーして名前と接続先を編集してください。既定ではパスワードを省きます。保存時に「はい」を選んだ場合は JSON に平文で記録します。

## 署名付き Windows ビルド

組織の Authenticode 署名証明書を利用できる Windows 発行環境でビルドします。環境変数 `MEISAI_SIGN_THUMBPRINT` に証明書の拇印、`MEISAI_TIMESTAMP_URL` に RFC 3161 タイムスタンプ URL を設定してください。SignTool が PATH にない場合は `MEISAI_SIGNTOOL` に実行ファイルのパスを設定します。ローカルコンピューターの証明書ストアを使う場合は `MEISAI_SIGN_MACHINE_STORE=1` を設定します。

ビルドは内蔵処理プログラムを署名してから単一ファイルに組み込み、最後に配布用 EXE を署名します。両方の署名を検証してから成果物を出力します。配布前に Smart App Control を有効にした対象端末で起動と仮取込を確認してください。

## 開発

Python 3.12 と .NET 10 SDK で以下を実行します。

~~~powershell
python -m pip install -r requirements-build.txt
dotnet run --project desktop/Meisai.csproj
python -m unittest discover -s tests -v
python scripts/build.py
~~~

ビルド番号と変更履歴は [CHANGELOG.md](CHANGELOG.md)、要件と設計は [REQUIREMENTS.md](docs/REQUIREMENTS.md) と [DESIGN.md](docs/DESIGN.md) を参照してください。
