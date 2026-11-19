# RoundBreaker：fscan 1.8.4 B 段探活

## 使用

1. 打开首页 `/`，点击查询卡片内的 **探活**。
2. 页面自动读取运行项目的 Ubuntu 网卡 IPv4，并计算前两段对应的 `/16`。
   例如：`172.18.247.172 → 172.18.0.0/16`。
   这是 B 段，不是网卡实际掩码 `/20`，也不是某个 `/24`。
3. 核对界面显示的范围后，点击 **开始扫描**。不需要复制命令或手动运行 fscan。
4. 页面每 1.5 秒读取任务状态；标题为“B端探活”，小框仅显示 Ubuntu IP。
   结果按 IP 和开放端口列表展示，无结果时显示图标和“暂无符合条件的IP”。
   执行中按钮显示扫描状态；统计、说明文字和日志入口不在页面显示，完整日志仍保留在服务器。
5. 可点击 **停止扫描**。完成或停止后，已有结果仍保留。
6. 点击探活面板中的 **导入目标**（唯一导入入口）。
   目标导入创建该任务时对应的轮次，按端口分类，并对 IP+端口去重。
7. 刷新页面后仍可读取最近任务，运行中的任务会继续更新状态。

## 扫描内容

- 固定使用官方发布的 Linux amd64 **fscan 1.8.4**。
- 模式固定为 `-m portscan`，并固定 `-nopoc -nobr -noredis`。
- 先由 fscan 执行 ICMP/Ping 存活检测，再对存活主机做 TCP 端口连接探测。
- 扫描 21 个常用端口：
  `21,22,80,81,135,139,443,445,1433,1521,3306,5432,6379,7001,8000,8080,8089,9000,9200,11211,27017`。
- 端口连接并发 128、连接超时 1 秒，单任务最长 30 分钟。
- 不执行凭据爆破、漏洞利用、Redis 写入、远程命令或持久化操作。
- ICMP/Ping 不响应的主机可能未被后续端口探测覆盖；扫描零结果不等于网段没有主机。
- 自动范围仅从 Ubuntu 的内网 IPv4 推导；客户端不能通过请求参数换成其他扫描命令或更大的网段。

一次只运行一个扫描任务。再次开始时会返回现有任务，避免重复并发扫描。
停止 Web 服务时，独立监督进程会终止 fscan 子进程并记录中断状态。

## 数据与文件

- `server/bin/fscan-1.8.4`：官方 Linux amd64 可执行文件。
- `server/bin/fscan-1.8.4.json`：版本、来源 URL 和 SHA-256。
- `server/bin/FSCAN-LICENSE.txt`：fscan MIT 许可原文。
- `server/scans.py`：鉴权、范围推导、任务管理、状态和结果导入接口。
- `server/fscan_common.py`：版本校验、命令参数、结果解析。
- `server/fscan_worker.py`：后台进程监督、停止、超时及持久化。
- SQLite 表 `awd_scan_jobs` 保存任务、结果及轮次归属。
- 扫描日志在当前 SQLite 所在目录下的 `scan_runs/<任务ID>/`。
  默认即 `server/scan_runs/`。指定 `FLAGS_DATABASE` 时日志也随数据库隔离。

运行前会核对二进制 SHA-256：

```text
e82ecbe3823046a27d8c39cc0a4acb498f415549946c9ff0e241838b34ed5a21
```

## 接口

均使用现有网页 Basic 认证：

| 方法与地址 | 用途 |
|---|---|
| `GET /api/awd/scans/preview` | Ubuntu IP、计算后的 /16、版本与端口列表 |
| `POST /api/awd/scans` | 确认范围并开始后台任务 |
| `GET /api/awd/scans/latest` | 最近任务 |
| `GET /api/awd/scans/<id>` | 状态、统计、日志尾部及前 200 条预览结果 |
| `POST /api/awd/scans/<id>/cancel` | 停止扫描 |
| `POST /api/awd/scans/<id>/import` | 将全部结果导入原任务轮次，重复导入不重复新增 |

开始请求只接受既有轮次和确认后的计算范围：

```json
{"round_id": 1, "round_no": 1, "confirmed_cidr": "172.18.0.0/16"}
```

Ubuntu 网卡地址发生变化时，旧的确认范围会被拒绝，应重新点击探活读取。

## 来源

- 官方版本：https://github.com/shadow1ng/fscan/releases/tag/1.8.4
- 官方校验文件：https://github.com/shadow1ng/fscan/releases/download/1.8.4/checksums.txt
- 扫描模式实现：https://github.com/shadow1ng/fscan/blob/1.8.4/Plugins/scanner.go

## 本地验证

```bash
.venv/bin/python artifacts/fscan-integration/verify.py BASELINE
.venv/bin/python artifacts/fscan-integration/verify.py MODIFIED
.venv/bin/python artifacts/fscan-integration/verify.py ROLLBACK
```

实际二进制验证只扫描测试进程自己创建的 `127.0.0.1/32` 单端口监听器。
`/16` 范围的计算和任务启动使用模拟启动器验证；没有在开发测试中启动实际 `/16` 扫描。

### 普通用户下的探活

无需以 root 启动 RoundBreaker。当前 Ubuntu 用户没有 raw ICMP 权限时，
fscan 1.8.4 会自动回退到系统 `ping`；本机已通过回环 `/30` 的实际测试。
系统需安装可执行的 `ping`。主机不回应 ICMP/Ping 时，此探测模式可能遗漏该主机。
