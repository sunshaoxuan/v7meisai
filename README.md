# V7-PHR 給与明細同期ツール

V7 の過去月給与明細を抽出し、PHR の初期導入に取り込むための Windows ツールです。現在はサンプルデータ専用です。実環境への接続は実装中です。

## 使用方法

Windows で配布用の V7-PHR-Meisai.exe を実行すると、既定のブラウザーが開きます。画面の案内に沿って、初期化、V7 設定、PHR 設定、出力、出力パッケージの確認、取込、照合を進めてください。サンプルの給与年月は 2026 年 1 月から 3 月までです。

署名が必要な端末では、その端末のポリシーに適合する署名済みビルドを使用してください。ソースから画面を確認する場合は、以下の開発手順を使用できます。

## 開発

Python 3.12 で以下を実行します。

~~~powershell
python app.py
python -m unittest discover -s tests -v
python -m pip install -r requirements-build.txt
python scripts/build.py
~~~

ビルド番号の管理と変更履歴は [CHANGELOG.md](CHANGELOG.md)、要件と設計は [REQUIREMENTS.md](docs/REQUIREMENTS.md) と [DESIGN.md](docs/DESIGN.md) を参照してください。
