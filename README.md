# 社区壁画节揭贴服务

策展员发布墙版，作者交纸样，值班员按校样发单，贴席可以断开与值班台的连接继续处理已领原单。收场员核清实际贴件，运营方按原册号回读。

## 运行

使用 Python 3.11 标准库。在项目根目录运行控制台提供的完整回归入口。

```text
python3 -B check_project.py
python3 -B -m tests.scenario
```

样例在临时目录使用独立 SQLite 库和动态分配的环回端口。它实际发布 `examples/festival.json` 的墙窗和两幅作品，核对校样、冲突签发、非预览窗实贴、归还、失答核回、结册与重开回读。

分别在三个终端启动常驻服务。每席的 64 位十六进制密钥须与值班台对应配置匹配。重开时沿用原库、席号和密钥。

```text
python3 -B -m station.http --db seat-a.sqlite --seat A --port 8101 --key 1111111111111111111111111111111111111111111111111111111111111111
python3 -B -m station.http --db seat-b.sqlite --seat B --port 8102 --key 2222222222222222222222222222222222222222222222222222222222222222
python3 -B -m issue.http --db desk.sqlite --port 8100 --seat A 8101 1111111111111111111111111111111111111111111111111111111111111111 --seat B 8102 2222222222222222222222222222222222222222222222222222222222222222
```

服务只绑定 `127.0.0.1`。初始化补齐缺失表，保留原数据。墙版号 `wall` 是全库唯一的正式墙版号，发布时绑定 `event`。新场次使用自己的正式墙版号。

## 值班台 HTTP

POST 请求正文为 JSON 对象。GET 参数放在查询串中。

| 调用 | 输入 | 成功响应 |
| --- | --- | --- |
| `POST /open` | `event`、`wall`、`windows`（依序排列的 `{name,cells}` 数组）、`exclusions`（格点数组，可省略）、`recoverable_issuance`（布尔，可省略） | 201，固定墙版、窗序、禁贴格、试用标志和 `is_open` |
| `GET /wall` | `wall` | 200，正式墙版 |
| `POST /artworks` | `artwork`、`title` | 201，作品登记 |
| `POST /revisions` | `artwork`、`revision`、非空 `required_cells` | 201，指定修订与必贴格 |
| `POST /proof` | `wall`、`artwork`、`revision`、`orientation`（0、90、180 或 270） | 201，带 `proof_id` 的固定校样，`windows` 可以为空 |
| `GET /proof` | `proof_id` | 200，原校样 |
| `POST /issue` | `wall`、`artwork`、`revision`、`proof_id`、`seat`、`windows`（普通墙一至两个不同的获准窗；试用墙恰有一个窗并带墙内唯一 `request_id`） | 201，含 `permit` 与 `signature` 的原单（同参复领返回 200）；把整个原单交给指定席 |
| `GET /lookup` | `permit_id` | 200，`status` 为 `pending`、`applied` 或 `returned`，终局见 `outcome` |
| `POST /close` | `event`、`wall` | 200，`status: closed`、`book_id` 与册页。未核清时为 202、`status: pending` 与 `pending` 原单列表 |
| `GET /read` | `book_id` | 200，原册快照 |
| `POST /recover-issuance` | `wall`、全库唯一 `recovery_id` | 依据未齐为 202、`status: pending`；办成 200、`status: completed` 及 `restored_permits` |
| `GET /recover-issuance` | `recovery_id` | 200，该恢复号当前办理记录；未知号 404。查询只读，不推进办理 |

## 贴席 HTTP

| 调用 | 输入 | 成功响应 |
| --- | --- | --- |
| `POST /intake` | `ticket`（签发时返回的完整原单） | 200，原单号与 `status: received` |
| `POST /apply` | `ticket`、`window` | 200，含 `state: applied`、原单号、席号、实际窗、`receipt_id` 和本席 `sequence` 的原首执 |
| `POST /return` | `ticket` | 200，固定归还回执或已成立的实贴首执 |

贴席核验原单的席号和签名。领件也可随首次实贴或归还提交。值班台通过贴席的 `GET /outcome?permit_id=…` 核对终局，该响应包含 `outcome`，尚无终局时为 `null`。

## 业务规则

格点为 `[x,y]`，x 向右、y 向上。朝向是顺时针角度。校样将已转向纸样的最小 x、最小 y 对齐试用窗的对应最小坐标。所有必贴格须落入窗的实际格集合且避开禁贴格。合格窗依墙版定义顺序返回。作品的新修订保留旧修订和旧校样。

未核实终局的原单保护全部获准窗。查单待查时的 `reason` 区分贴席不可达、尚无终局和无法核实的终局响应。核实实贴后只保护实际窗，核实归还后释放原单所有窗。原单中的 `preview` 是首个候选的展示值。实贴同单同窗重投返回相同的首执，改选或归还后迟到实贴拒绝。实贴先成立时，后到的归还返回该首执。

册页按墙版窗序保存实际贴件，条目的 `receipt` 是当时核回的实贴首执。结册时最终待核检查、关闭发行与保存册页一同提交。再次提交同场同墙版的收场请求返回原册。

无效输入返回 400，未知记录返回 404，错误席或无效原单凭据返回 403。闭墙、发单冲突、校样绑定错误、冲突的修订登记和违反终局的实贴返回 409。错误正文的 `error` 是稳定代码，`WINDOW_CONFLICT` 还附有冲突 `windows`。

## 试用墙的持久签发与恢复

`recoverable_issuance` 为 true 的墙启用试用业务：`POST /issue` 必须带墙内唯一的 `request_id`，且 `windows` 恰有一个获准窗。每笔试用签发在交给领件人前，先把经本席密钥签名的持久签发依据写入至少一个可达贴席的独立库；回包失答或值班台重开后，可用原申请号续办或复领同一原票。已绑定申请号改参返回 409，首次成功 201、同参复领 200。签发失答而无法确认是否成立时，对应窗保持保护，相关新请求返回 202（`ISSUANCE_UNVERIFIED`）；其他确知无冲突的窗仍可经任一可达贴席办理，能确定的有效占位冲突仍返回 409。

换盘后先结束旧值班台并恢复首单前备份，再用 `POST /recover-issuance` 提交恢复。恢复在每个可达贴席独立安装截点围栏，两席依据未收齐前新发单与结册返回 202（`RECOVERY_PENDING`），贴席的离线实贴和归还不受影响。截点前已成立的签发按贴席留据完整恢复申请绑定、原票身份、校样、席号和窗位；截点后迟到的旧请求被围栏拒绝（`RECOVERY_FENCE_CLOSED`），确证未成立的旧申请不占窗。恢复号全库唯一；同号同参重开续办待办或复领裁决，查询不推进。恢复的完整约定见 ISSUANCE_RECOVERY.md。
