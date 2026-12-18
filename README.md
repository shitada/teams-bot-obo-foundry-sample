# teams-bot-obo-foundry-sample

**Teams Bot SSO（`signin/tokenExchange`）** ＋ **Azure API Management** ＋ **認証認可モジュール（OBO）** 経由で **Microsoft Foundry（Responses API / Agent + Code Interpreter ツール）** を呼び出すサンプルアプリケーションです。

---

## 1. アプリの概要

- **言語・ランタイム**: Python 3.12（コンテナは `python:3.12-slim`）。`bot-app` は **Microsoft 365 Agents SDK for Python**（`aiohttp`）、`auth-obo-module` は `FastAPI` + `PyJWT` + `MSAL`）
- **ホスティング構成**: Azure Container Apps 上で **Bot アプリケーション（`bot-app`）** と **認証認可モジュール（`auth-obo-module`）** を別 Container App として分割構成（いずれも `minReplicas: 1` でコールドスタート対策）
- **認証・認可（2 段階トークン連携）**:
  1. **Teams SSO**: Azure Bot Service の OAuth Connection と Teams マニフェストの `webApplicationInfo` により、サインイン済みユーザーの委任トークン（Audience = 認証認可モジュール）をサイレント取得
  2. **OBO 交換**: APIM の Inbound ポリシーから認証認可モジュールを呼び出し、JWT 署名・`tid`/`oid`・呼び出し元アプリ（`azp`/`appid`）を検証した上で Entra ID にて Foundry 向け委任トークン（`https://ai.azure.com/.default`）へ OBO 交換
- **Foundry 呼び出し**: APIM が `Authorization: Bearer` ヘッダーを OBO 交換後トークンへ差し替え、Microsoft Foundry Project の **Responses API**（`POST /openai/v1/responses` + `agent_reference`）を呼び出し、**Code Interpreter ツール** 実行結果を含む回答を Teams へ返却

---

## 2. Azure リソース構成

```mermaid
flowchart TB
    Teams["Microsoft Teams<br/>(カスタム Teams アプリ / Teams SSO)"]

    subgraph Entra["Microsoft Entra ID"]
        EntraBot["Entra ID アプリ登録: bot-app 用<br/>(SingleTenant / api://botid-&lt;BotAppId&gt;)<br/>Teams SSO 事前承認"]
        EntraObo["Entra ID アプリ登録: auth-obo-module 用<br/>(api://&lt;AuthOboAppId&gt;/access_as_user)<br/>Foundry 委任権限 + OBO 資格情報"]
    end

    BotSvc["Azure Bot Service (Global)<br/>SingleTenant + Teams チャネル<br/>OAuth Connection (AAD v2)"]

    subgraph RG["Azure リソースグループ (eastus2)"]
        ACR["Azure Container Registry<br/>(コンテナイメージ)"]
        LAW["Log Analytics Workspace<br/>(ログ基盤)"]
        subgraph CAE["Container Apps Environment"]
            BotACA["Container App: bot-app<br/>(Python / aiohttp / minReplicas=1)"]
            OboACA["Container App: auth-obo-module<br/>(Python / FastAPI / minReplicas=1)"]
        end
        APIM["Azure API Management<br/>(Inbound ポリシー: OBO 呼出 → Bearer 差替)"]
        Foundry["Microsoft Foundry<br/>(AI Services / Project)<br/>Agent (teams-obo-agent + Code Interpreter)"]
    end

    Teams <--> BotSvc
    BotSvc -- "POST /api/messages" --> BotACA
    BotSvc -. "Teams SSO (signin/tokenExchange)" .-> EntraBot
    BotACA -- "POST /foundry/responses<br/>Bearer &lt;利用者トークン&gt;" --> APIM
    APIM -- "POST /obo/token<br/>(X-Auth-Module-Key)" --> OboACA
    OboACA -- "OBO 交換 (MSAL)" --> EntraObo
    APIM -- "POST /openai/v1/responses<br/>Bearer &lt;Foundry OBO トークン&gt;" --> Foundry
    ACR -. "イメージ Pull (Managed Identity)" .-> BotACA
    ACR -. "イメージ Pull (Managed Identity)" .-> OboACA
    BotACA -. "ログ出力" .-> LAW
    OboACA -. "ログ出力" .-> LAW
```

| リソース | 役割 |
|---|---|
| **Azure Bot Service** | Teams チャネル連携・Activity Protocol の中継・OAuth Connection による Teams SSO トークン交換を担当 |
| **Container App (`bot-app`)** | `/api/messages` で Bot Service の JWT を検証し、Teams SSO を処理して利用者トークンを APIM へ送信（`minReplicas=1`） |
| **Container App (`auth-obo-module`)** | 利用者トークンの JWT 署名・`tid`/`oid`・呼び出し元アプリ（`azp`/`appid`）を検証し、Entra ID で Foundry 向け OBO 交換を実行（`minReplicas=1`） |
| **Azure API Management** | Inbound ポリシー（`<send-request>`）で `auth-obo-module` を呼び出し、`Authorization: Bearer` を OBO 後トークンへ差し替えて Foundry へ転送 |
| **Microsoft Foundry（Project）** | モデルデプロイ（`gpt-4.1`）と Code Interpreter ツール付き Agent（`teams-obo-agent`）をホストし、Responses API で応答を生成 |
| **Azure Container Registry / Log Analytics** | 両 Container Apps のイメージ格納（System-Assigned Managed Identity で `AcrPull`）および稼働ログ基盤 |

> **本番ネットワーク構成との差分（最小構成）**
> 本サンプルでは再現性と検証スピードを優先し、Azure Front Door / Azure Firewall / NAT Gateway / VNet 閉域化を省略しています。本番展開時は、`bot-app` の手前に Front Door を配置して Bot Service の Messaging Endpoint に登録し、`auth-obo-module` を VNet 内の Internal Ingress として APIM から閉域接続する構成を推奨します。

---

## 3. リポジトリのフォルダ構成

```text
teams-bot-obo-foundry-sample/
├── apps/
│   ├── auth-obo-module/               # Container App: 認証認可・OBO 交換モジュール
│   │   ├── app/
│   │   │   ├── main.py                # FastAPI アプリ (GET /healthz, POST /obo/token)
│   │   │   ├── config.py              # 環境変数設定 (テナント・許可アプリ・OBO スコープ等)
│   │   │   ├── token_validator.py     # Entra ID JWKS 検証 + tid / oid / azp / scp 照合
│   │   │   └── obo_client.py          # MSAL ConfidentialClientApplication による OBO 交換
│   │   ├── tests/
│   │   │   └── test_auth_obo.py       # JWT 検証・許可アプリ照合・OBO 交換の単体テスト
│   │   ├── Dockerfile                 # Python 3.12-slim コンテナ定義 (非 root 実行)
│   │   ├── pyproject.toml             # 依存関係・pytest 設定
│   │   └── requirements.txt
│   └── bot-app/                       # Container App: Teams Bot ハンドラー
│       ├── app/
│       │   ├── main.py                # aiohttp サーバー (GET /healthz, POST /api/messages / JWT 認証ミドルウェア)
│       │   ├── config.py              # APIM / Foundry Agent 設定（Bot 認証は SDK が環境変数から直接読込）
│       │   ├── agent.py               # Agents SDK 構成 (AgentApplication)・メッセージ / logout ハンドラー
│       │   └── apim_client.py         # APIM 経由 Foundry Responses API 呼出・ツール結果抽出
│       ├── tests/
│       │   └── test_bot_app.py        # ハンドラー・APIM クライアント・認証ミドルウェア単体テスト
│       ├── Dockerfile                 # Python 3.12-slim コンテナ定義 (非 root 実行)
│       ├── pyproject.toml             # 依存関係・pytest 設定
│       └── requirements.txt
├── apim/
│   └── policies/
│       └── foundry-responses-policy.xml  # APIM Inbound ポリシー (OBO 呼出 → Foundry 転送)
├── infra/
│   └── main.bicep                     # ACR / ACA 環境 / 2x ACA / APIM / Bot / Foundry Bicep
├── scripts/
│   ├── setup-entra.ps1                # Entra ID 2 アプリ登録 (bot-app / auth-obo-module)・事前承認・同意
│   ├── create-foundry-agent.py        # Code Interpreter 付き Foundry Agent 作成スクリプト
│   ├── build-teams-package.ps1        # manifest.json 展開 + アイコン生成 → teams-app.zip 作成
│   ├── deploy.ps1                     # Entra 登録〜Bicep〜ACR ビルド〜Agent〜zip 一括デプロイ
│   └── e2e-teams-playwright.py        # Playwright による Teams Web E2E 検証補助スクリプト
├── teams-manifest/
│   └── manifest.template.json         # Teams アプリマニフェスト (webApplicationInfo 設定済み)
├── .gitignore                         # .env.deploy / teams-app.zip 等を除外
└── README.md                          # 本ドキュメント
```

---

## 4. 認証・認可の仕組み（Teams SSO ＋ OBO の 2 段階連携）

本構成では **Entra ID アプリ登録を `bot-app` 用と `auth-obo-module` 用の 2 つに分離**し、Bot 側へ Foundry OBO 資格情報を持たせない最小権限設計としています。

```mermaid
flowchart LR
    Teams["Teams クライアント<br/>(サインイン済みユーザー)"]
    BotSvc["Azure Bot Service<br/>(OAuth Connection)"]
    BotACA["Container App:<br/>bot-app"]
    APIM["API Management"]
    OboACA["Container App:<br/>auth-obo-module"]
    Foundry["Microsoft Foundry<br/>(Azure AI User RBAC)"]

    Teams -- "① SSO トークン<br/>aud: api://botid-&lt;BotAppId&gt;" --> BotSvc
    BotSvc -- "② 交換後トークン<br/>aud: api://&lt;AuthOboAppId&gt;<br/>azp: &lt;BotAppId&gt;" --> BotACA
    BotACA -- "Bearer 転送" --> APIM
    APIM -- "③ OBO 依頼" --> OboACA
    OboACA -- "④ OBO トークン<br/>aud: https://ai.azure.com" --> APIM
    APIM -- "Bearer 差し替え後呼出" --> Foundry
```

### Entra ID アプリ登録と権限の役割分担

| Entra ID アプリ登録 | 対応 Container App | Application ID URI / スコープ | 事前承認済みクライアント | API アクセス許可（委任） | 役割 |
|---|---|---|---|---|---|
| **`bot-app` 用** | `bot-app` | `api://botid-<BotAppId>`<br/>`access_as_user` | Teams Desktop (`1fec8e78-...`)<br/>Teams Web (`5e3ce6c0-...`) | `auth-obo-module` 用の `access_as_user`<br/>＋ 管理者同意 | Azure Bot Service の SingleTenant 認証および Teams SSO の受け口。Redirect URI に `https://token.botframework.com/.auth/web/redirect` を登録 |
| **`auth-obo-module` 用** | `auth-obo-module` | `api://<AuthOboAppId>`<br/>`access_as_user` | `bot-app` 用（`<BotAppId>`） | Azure AI / Foundry (`https://ai.azure.com` / `user_impersonation`)<br/>＋ 管理者同意 | 利用者トークンの `iss`/`aud`/`tid`/`oid`/`azp` 照合と、Entra ID での Foundry 向け OBO 交換を実行 |

> **Foundry 側の RBAC（Azure ロール割り当て）について**
> OBO 交換後のトークンは **Teams のサインインユーザー本人** として Foundry へ提示されるため、Foundry リソースに対して利用ユーザー（または対象グループ）へ **`Azure AI User`**（`53ca6127-db72-4b80-b1b0-d745d6d5456d`）ロールを付与する必要があります（`scripts/deploy.ps1` で自動付与します）。

---

## 5. 処理シーケンス

1. **利用者が Teams でチャット送信**: Teams アプリ（`Foundry OBO Bot`）へメッセージを送信します。
2. **Teams SSO（サイレント認証）**: `bot-app`（Microsoft 365 Agents SDK）が、`auth_handlers` を付けたメッセージルートで Azure Bot Service の OAuth Connection から利用者トークンを確認します。未取得の場合は SDK がサインインカード（`tokenExchangeResource` 付き）を返却し、Teams クライアントが自動で `signin/tokenExchange` を送信、Bot Service の OAuth Connection が **`auth-obo-module` 宛ての利用者委任トークン**（`aud=api://<AuthOboAppId>`, `azp=<BotAppId>`）へ交換します。サインイン完了後は SDK が元のメッセージを自動で再実行します（`typing` 表示も SDK が自動送信）。
3. **APIM へのリクエスト送信**: `bot-app` は `typing` Activity を送信しつつ、取得した利用者トークンを `Authorization: Bearer` に付与して APIM（`POST /foundry/responses`）を呼び出します。
4. **APIM → 認証認可モジュール（検証＋OBO 交換）**: APIM の Inbound ポリシーが `<send-request>` で `auth-obo-module`（`POST /obo/token`）を呼び出します。`auth-obo-module` は JWKS 署名検証・`tid`/`oid` チェック・呼び出し元アプリ（`azp`/`appid`）照合を行い、MSAL で Entra ID から **`https://ai.azure.com/.default`** スコープの OBO トークンを取得して返却します。
5. **Foundry Responses API（Agent + Code Interpreter）実行**: APIM が `Authorization: Bearer` を OBO 後トークンへ差し替えて Microsoft Foundry の `POST {project_endpoint}/openai/v1/responses`（`agent_reference: teams-obo-agent`）を呼び出し、Foundry 側で `code_interpreter` ツールを実行して回答を生成します。
6. **回答の返却**: APIM → `bot-app` → Azure Bot Service → Teams へ回答テキストおよび使用ツール名（例: `使用ツール: code_interpreter_call`）を返却します。

```mermaid
sequenceDiagram
    actor User as Teams 利用者
    participant Teams as Teams クライアント
    participant BotSvc as Azure Bot Service
    participant BotACA as Container App<br/>(bot-app)
    participant APIM as Azure API Management
    participant OboACA as Container App<br/>(auth-obo-module)
    participant Entra as Microsoft Entra ID
    participant Foundry as Microsoft Foundry<br/>(teams-obo-agent)

    User->>Teams: 「1から100までの素数の合計をPythonで計算して」
    Teams->>BotSvc: Message Activity
    BotSvc->>BotACA: POST /api/messages (Bot JWT 検証)

    Note over Teams,BotACA: Teams SSO (初回またはキャッシュ期限切れ時)
    BotACA-->>Teams: OAuthCard (tokenExchangeResource)
    Teams->>BotSvc: Invoke: signin/tokenExchange
    BotSvc->>Entra: OAuth Connection で auth-obo-module 宛てトークンへ交換
    Entra-->>BotSvc: 利用者トークン (aud=api://AuthOboAppId, azp=BotAppId)
    BotSvc-->>BotACA: 利用者トークン返却

    BotACA->>APIM: POST /foundry/responses<br/>Authorization: Bearer <利用者トークン>
    APIM->>OboACA: POST /obo/token (X-Auth-Module-Key)
    Note over OboACA: JWKS署名検証 / tid・oid・azp(BotAppId)照合
    OboACA->>Entra: OBO 交換 (scope: https://ai.azure.com/.default)
    Entra-->>OboACA: Foundry 向け委任トークン
    OboACA-->>APIM: access_token 返却

    APIM->>Foundry: POST /openai/v1/responses (agent_reference)<br/>Authorization: Bearer <Foundry OBO トークン>
    Note over Foundry: code_interpreter ツール実行 → 1060 算出
    Foundry-->>APIM: Responses API JSON
    APIM-->>BotACA: Responses API JSON
    BotACA-->>BotSvc: 回答テキスト + 使用ツール名
    BotSvc-->>Teams: 回答表示
```

---

## 6. 設計・運用上の考慮事項

- **Container Apps の分割理由**: `bot-app`（外部公開・Teams Activity 受信）と `auth-obo-module`（OBO クライアントシークレット保持・トークン検証）を分離することで、Bot 側に Foundry 向け資格情報や OBO 後トークンを持たせず、影響範囲を限定しています。
- **配置先 Container Apps Environment（CAE）の考え方（前段 CAE 同居 vs 後段バックエンド側 CAE 配置）**:
  - 本サンプルでは最小構成として `bot-app` と `auth-obo-module` を同一の Container Apps Environment（CAE）上に配置していますが、**Container App 自体が分かれていれば、APIM より後段（バックエンド側）の別 CAE に `auth-obo-module` を新規作成しても、アプリ実装・Entra ID 設定・OBO の仕組み自体は全く同じ**です（APIM の Named Value `AuthOboModuleUrl` の向き先 URL を変更するだけで動作します）。
  - 違いが出るのは **ネットワーク境界（VNet / 公開範囲）の整理のしやすさ** です。外部公開が必要な前段（`bot-app`）と、APIM からのみ呼び出される後段（`auth-obo-module`）で CAE を分けておくと、後段 CAE 側を VNet 閉域（Internal）にして `auth-obo-module` を外部非公開にしやすくなります（※同一 CAE 上でも `bot-app` を External、`auth-obo-module` を Internal に混在させることは可能です）。
- **コールドスタート対策**: 両 Container App とも `minReplicas: 1` を設定しています。Agents SDK は受信した Activity に即座に `202` を返して非同期に応答し、処理中は `typing` を自動送信するため、Teams の同期応答制限（15〜25 秒）には掛かりません。APIM（Consumption SKU）がアイドル後に遅くなる場合に備え、`bot-app` から APIM への HTTP タイムアウトは `APIM_TIMEOUT_SECONDS`（既定 60 秒）で調整できます。
- **APIM からの呼び出し元保護**: サンプル最小構成では APIM（Consumption SKU）から接続するため `auth-obo-module` を External Ingress にしていますが、共有鍵ヘッダー（`X-Auth-Module-Key`）と厳格な Entra ID JWT 検証（`tid` / `oid` / `azp`）を必須にしています。

---

## 7. セットアップ・テスト・デプロイ・検証手順

### 7.1 ローカルでの単体テスト

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r apps\auth-obo-module\requirements.txt -r apps\bot-app\requirements.txt pytest pytest-asyncio

pytest -c apps\auth-obo-module\pyproject.toml apps\auth-obo-module\tests -v
pytest -c apps\bot-app\pyproject.toml apps\bot-app\tests -v
```

### 7.2 テスト用 Entra ID テナント・サブスクリプションへのログイン

```powershell
az login --tenant <your-tenant-id> --use-device-code
az account set --subscription <your-subscription-id>
```

### 7.3 一括デプロイ（Entra 登録 → Bicep → ACR ビルド → RBAC → Foundry Agent → Teams zip）

```powershell
.\scripts\deploy.ps1 `
  -SubscriptionId "<your-subscription-id>" `
  -TenantId "<your-tenant-id>" `
  -ResourceGroup "rg-teams-obo-foundry" `
  -Location "eastus2"
```

実行すると以下が自動構築され、Teams 導入用パッケージ `teams-manifest\teams-app.zip` が生成されます。
1. Entra ID アプリ登録（`bot-app` 用 / `auth-obo-module` 用・事前承認・管理者同意）→ `.env.deploy` に保存（git 除外）
2. Bicep による全 Azure リソース作成（ACR / ACA 環境 / 2x Container App / APIM + ポリシー / Bot Service + Teams チャネル + OAuth Connection / Microsoft Foundry + `gpt-4.1`）
3. `az acr build` によるコンテナビルド＆両 Container App の更新
4. サインインユーザーへの Foundry `Azure AI User` ロール付与と `teams-obo-agent`（Code Interpreter 付き）作成
5. `teams-manifest\teams-app.zip` の生成

### 7.4 Teams へのアプリ導入とチャット確認

1. テスト用アカウントで Microsoft Teams（https://teams.cloud.microsoft）にサインインします。
2. 左メニューの **Store（アプリ） → Manage your apps → Upload an app** から `teams-manifest\teams-app.zip` をアップロードします。
3. **Built for your org** に表示された **Foundry OBO Bot** を開いて **Add → Open** をクリックします。
4. チャットで以下のように送信し、サイレント Teams SSO → OBO → Foundry Agent（`code_interpreter_call`）経由で回答が返ることを確認します。
   - 送信例: `1から100までの素数の合計をPythonで計算して`
   - 応答例: `1から100までの素数の合計は「1060」です。` / *`使用ツール: code_interpreter_call`*
5. SSO を再テストしたい場合は `logout` と送信してトークンキャッシュをクリアできます。
6. 利用ユーザーごとに Foundry リソースへの **`Azure AI User`** ロールが必要です。付与が無いユーザーは、OBO までは成功しても Foundry 側で `HTTP 403` になります（付与後の反映には数分かかる場合があります）。
