# RoundBreaker 控制台使用说明

控制台：首页 `/`。竞赛操作位于“查询 Flag”卡片内，按需展开，不占据页头。fscan 最新使用说明见 [B 段探活](FSCAN_USAGE.md)。

启动后访问：

```bash
cd /home/zhang/projects/DestructiveFarm
TZ=Asia/Shanghai ./start_local.sh
```

然后打开 `http://127.0.0.1:5000/`，网页密码仍为 `server/config.py` 中的 `SERVER_PASSWORD`（当前为 `1234`）。点击页面左上角 RoundBreaker 品牌也可回到首页。

## 已实现的页面功能

### 1. 时间与轮次

- 点击“时间设置”，选择当天的 24 小时开始/结束时间和轮数，改动自动保存。
- 没有比赛名称或创建按钮。比赛结束后仍可选择全部历史轮次，并显示总轮数。
- 只在进行中标注当前轮次；手动选择历史轮次后，刷新仍保留选择。
- 下方保留脚本、队伍、状态筛选以及六列 Flag 表格，终端列紧接状态列。

### 2. 脚本导入与执行

- 选择任意 `.py` 脚本导入。
- 保存文件名、大小、SHA-256 和本地存储路径。
- 导入后状态为 `STAGED_ONLY`；点击“爆flag”时才会在服务器本地执行。
- 单文件上限为 2 MiB。
- 执行使用项目 `.venv` 的 Python（已包含 pwntools）；也可用
  `EXPLOIT_PYTHON` 环境变量或 `config.py` 中的 `EXPLOIT_PYTHON` 指定解释器。
- EXP 依赖的本地文件放在 `server/exploit_assets/`（全局）或
  `server/awd_uploads/assets/`（兼容旧位置）；也支持 `EXPLOIT_ASSET_DIR`。
- 推荐按题目使用顶层 `challenges/` 附件包，保持目录干净：

  ```text
  challenges/
  ├── pwn48/
  │   ├── exp.py
  │   └── pwn
  └── another_challenge/
      ├── exp.py
      └── libc.so.6
  ```

  页面导入的 EXP 会按 **SHA-256** 匹配 bundle 里的 `.py`；命中后整个
  bundle（含子目录、`pwn`、`libc.so.6` 等）会复制到本次运行目录。
  bundle 优先于全局附件，不同题目的同名 `pwn` 不会互相覆盖。
- 默认搜索 `challenges/` 和旧的 `server/exploit_bundles/`。
  也可以用 `EXPLOIT_BUNDLE_DIR`（环境变量或 `config.py`）指定额外的干净目录，
  多个目录用 `os.pathsep` 分隔；如果该目录本身就是一个 bundle（直接含 `.py`），
  也可以直接指向它。
- 未命中 bundle 时回退到全局附件目录；缺少 `ELF('./pwn')` 这类依赖会返回明确错误，
  不再只显示“0 个 Flag”。
- 上传的 `exp.py` 必须与 bundle 里的 `exp.py` 字节一致，否则哈希不匹配。

### 3. 爆flag

- 打开“探活”面板后点击绿色“爆flag”。
- 目标来源有两类，自动合并并去重：
  - 页面“人工导入”的 IP:端口（浏览器本地记录，点击时提交给后端）；
  - 当前轮次通过探活“导入目标”写入 `awd_targets` 的 IP:端口。
- 使用当前轮次最近导入的 `.py` EXP；该轮次没有 EXP 时回退到同一比赛日最近的一份。
- 每个目标以 `python exp.py <IP> <PORT>` 执行，最多重试 2 次，单次超时 60 秒，
  最多同时执行 4 个目标。
- 从 stdout/stderr 中按 `FLAG_FORMAT` 和 `flag{...}` 提取 Flag。
- 命中的 Flag 写入原 `flags` 表：`sploit` 为 EXP 文件名，`team` 为 IP，
  `time` 为接收时间，`status` 为 `ACCEPTED`，
  `checksystem_response` 记录目标端口（`CAPTURED_BY_EXPLOIT:<port>`）。
- 每次执行的目标、状态、返回码和输出摘录保存在 `awd_flag_runs` 表。
- 任务在后台执行，页面轮询进度，结束后自动刷新 Flag 表。
- 进度提示使用独立的常驻 toast，轮询时只更新文字，不再每秒重启动画；
  任务结束后才换成结果提示并自动淡出，避免“反复出现又消失”。
- 爆flag 结束后，人工目标表会给**既没有拿到 Flag、也没有存活持久 Shell**的目标
  加红色“未攻克”徽标。状态保存在浏览器 `roundbreaker.target-status.v1`，
  刷新后仍保留；后续该目标成功拿到 Flag 或建立 Shell 会自动清除。
- 删除目标或一键剔除端口时，对应状态一起清理。当前徽标只显示在人工导入表；
  探活扫描结果表暂不显示。
- 未攻克目标行会额外显示一个小“爆flag”按钮。点击只对该 IP 的所有端口执行，
  请求带 `only_targets: true`，不会再把当前轮次的其他目标或探活导入目标带上。
  成功后红色“未攻克”和按钮一起消失；仍失败则保留。

### 4. fscan 1.8.4 探活与目标导入

- 点击“探活”，自动读取 Ubuntu 实际网卡 IP 并计算 B 段 `/16`。
- 例如 `172.18.247.172 → 172.18.0.0/16`；核对范围后点击“开始扫描”。
- 后台执行 ICMP/Ping 存活检测与常用 TCP 端口探测，界面显示状态、数量、耗时和日志。
- 支持停止、最近任务恢复、结果分类导入和重复去重。
- 仅保留探活面板的“导入目标”；顶部重复入口和手工文本导入表单已移除。
- [完整参数、进程管理、来源校验与接口说明](FSCAN_USAGE.md)。

### 5. 终端

- 每条 Flag 记录提供“EXP 终端”和“Horse 终端”两个入口。
- “EXP 终端”会在 Flag 表格下方内嵌**持久终端**：后端用同一份 EXP 以
  `python exp.py <IP> <PORT> --shell` 启动本地 PTY，页面轮询输出并回传键盘输入。
  前提是 EXP 支持 `--shell` 并进入交互模式。
- 终端输入框支持回车发送和 Ctrl+C；命令回显由 PTY 单独处理，页面不会重复显示
  输入字符（EXP 子进程固定使用 `PWNLIB_NOTERM=1`）。
- 持久终端按 `(IP, 端口)` 复用：第一次点击创建，点击“关闭”只收起面板，不会结束会话；
  再次点击同一目标会回到原会话并从上次位置继续显示输出。
- `/shell/<id>` 独立页面仍保留，可直接打开同一个会话。
- 目标端口从 `flags.checksystem_response` 的 `:<port>` 后缀读取。
- `GET /api/awd/shells` 列出当前所有持久终端；终端页“结束持久会话”会销毁进程。
- 会话闲置 12 小时或目标进程退出后回收；服务重启会丢失内存中的会话，需要重新点击。
- “Horse 终端”已接入 `rcm.php`：目标上需要 PHP 和本机 HTTP 入口。
  红色“一键注入不死马”会为当前轮次所有已拿到 Flag 的目标部署：
  检查/安装 PHP、上传 `rcm.php`、生成 `.index.php`、启动
  `php -S 0.0.0.0:8080` 并执行一次验证。两个测试目标均已 READY。
- 由于该容器只对外发布 6666，后端通过持久 EXP shell 调用目标本机的
  PHP HTTP 客户端，把命令经 `127.0.0.1:8080/.index.php?pass=123456` 交给
  `rcm.php` 执行，再把结果返回页面。Horse 终端不是公网 8080 直连。
- 每条 Horse 命令执行前都会检查 PHP、`/tmp/horse/.index.php` 和 8080 端口；
  如果 PHP 服务掉了会自动 `setsid` 重启，不再静默返回空输出。PHP 或
  `.index.php` 缺失时会返回明确错误，提示重新“一键注入不死马”。
- 一键部署会跳过已经能响应 `HORSE_ALIVE` 的目标；目标 1 已就绪时会快速跳过。
- 容器重建后 `/tmp/horse` 和 PHP 进程会丢失，重新点一次红色按钮即可部署。

### 6. 一键注入不死马

- 红色“一键注入不死马”会对**当前轮次所有已拿到 Flag 的目标**执行部署。
- 每个目标的流程：
  1. 复用已有持久 EXP shell；没有则用当前轮次最近的 EXP 新建；
  2. 先执行 `HORSE_ALIVE` 健康检查，已就绪则跳过；
  3. `command -v php` 检查 PHP，缺失时执行
     `apt-get update` + `apt-get install -y php-cli`；
  4. 把 `rcm.php` 写入 `/tmp/horse/rcm.php`；
  5. 运行一次 `rcm.php` 生成 `.index.php`；
  6. `setsid php -S 0.0.0.0:8080 -t /tmp/horse` 启动本机 PHP 服务；
  7. 经 `rcm.php` 执行 `echo HORSE_READY` 验证。
- 部署结果写入 `awd_horses` 表，并在页面提示“x/y 个目标就绪”。
- 目标只发布了 6666，8080 不对外；Horse 终端通过持久 shell 调用目标本机
  `127.0.0.1:8080`，所以不需要公网 Web 入口。
- 自动安装 PHP 会修改目标环境，耗时可能数分钟；页面轮询进度，可关闭页面后重新点击查看。
- 注意：容器重建会丢失 `/tmp/horse` 和 PHP 进程；重新点击即可。

## 新增接口

所有接口都使用网页 Basic 密码认证：

```text
GET  /
GET  /api/awd/state?round_id=1&round_no=1
POST /api/awd/rounds
POST /api/awd/exploits       multipart/form-data
GET/POST /api/awd/probe
GET/PUT /api/awd/schedule
GET  /api/awd/scans/preview
POST /api/awd/scans
GET  /api/awd/scans/latest
GET  /api/awd/scans/<id>
POST /api/awd/scans/<id>/cancel
POST /api/awd/scans/<id>/import
POST /api/awd/targets/import
POST /api/awd/terminal/open
GET  /api/awd/terminal/<id>
POST /api/awd/terminal/<id>/command
POST /api/awd/persistence
POST /api/awd/flags/burst
GET  /api/awd/flags/burst/<job_id>
POST /api/awd/shells
GET  /api/awd/shells
POST /api/awd/horses/exec
POST /api/awd/horses/deploy
GET  /api/awd/horses/deploy/<job_id>
GET  /api/awd/horses
GET  /shell/<session_id>
GET  /api/awd/shells/<id>/output
POST /api/awd/shells/<id>/input
DELETE /api/awd/shells/<id>
```

### 旧版创建轮次接口（兼容保留，当前页面不用此入口）

```json
{
  "name": "AWD 演示赛",
  "start_time": "2026-11-17T10:00",
  "end_time": "2026-11-17T12:00",
  "total_rounds": 10
}
```

### 导入扫描文本

```json
{
  "round_id": 1,
  "round_no": 1,
  "text": "10.0.0.11:80 open\n10.0.0.12:22 open"
}
```

### 查看能力开关

`/api/awd/state` 返回：

```json
{
  "upload_exec": true,
  "remote_scan": true,
  "remote_shell": true,
  "persistence_deploy": false,
  "local_scan_import": true
}
```

## 新增文件

| 文件 | 作用 |
|---|---|
| `server/awd.py` | 轮次、脚本、目标、终端和动作记录 API |
| `server/templates/awd.html` | AWD 控制台页面 |
| `server/static/js/awd.js` | 页面交互 |
| `server/static/css/awd.css` | 页面样式 |
| `server/awd_uploads/` | 导入脚本的本地暂存目录（运行后创建） |
| `server/flag_farm.py` | 批量执行 EXP、解析并入库 Flag、任务状态接口 |
| `server/shells.py` | 基于 EXP `--shell` 的交互式 PTY 会话 |
| `server/horse_deploy.py` | 一键安装 PHP、部署 rcm.php、启动并验证 Horse |
| `server/templates/shell.html` | 交互终端页面 |
| `server/flag_runs/` | 每次爆flag/终端的临时运行目录（运行后创建） |

SQLite 表在第一次访问 AWD 接口时通过 `CREATE TABLE IF NOT EXISTS` 创建：`awd_rounds`、`awd_exploits`、`awd_targets`、`awd_terminal_sessions`、`awd_persistence_actions`、`awd_flag_runs`。

## 验证

```bash
.venv/bin/python artifacts/awd/verify_awd.py BASELINE
.venv/bin/python artifacts/awd/verify_awd.py MODIFIED
```

验证覆盖轮次隔离、脚本暂存、仅本机探活、fscan 文本解析、目标分类、只读终端、非法终端命令拒绝和持久化演练记录。
