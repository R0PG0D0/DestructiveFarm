# 本地启动

访问：http://127.0.0.1:5000/（WSL 中运行时，Windows 浏览器也可尝试此地址）。

用户名任意，例如 `admin`；当前配置密码为 `1234`。

## 启停（systemd 用户服务）

当前 5000 由 systemd 用户服务 `roundbreaker.service` 托管，异常退出会自动重启，
并在登录后自动启动：

```sh
systemctl --user status roundbreaker
systemctl --user restart roundbreaker
systemctl --user stop roundbreaker
journalctl --user -u roundbreaker -f
```

服务配置：`~/.config/systemd/user/roundbreaker.service`。
日志仍追加到 `artifacts/startup/server.log`。

如需改回前台手动运行，先停用服务：

```sh
systemctl --user disable --now roundbreaker
cd /home/zhang/projects/DestructiveFarm
./start_local.sh
```

手动命令：`./start_local.sh`；换端口用 `PORT=5001 ./start_local.sh`。
脚本默认使用 `.venv`、监听 `127.0.0.1:5000`，并使用亚洲/上海时区。

## Hunting 的 Agent 工具

在 [Agent 工具检查](http://127.0.0.1:5000/agent-check) 填写支持工具调用的模型提供方和 Key。
其它兼容 Chat Completions 的完整 Base URL 可加到 `server/config.py` 的 `DSH_PROVIDER_BASE_URLS`。

从项目根目录在 DeepSeek Harness 中加载项目状态工具。

```sh
dsh web --patch "$PWD/roundbreaker.dsh.yml"
```

DSH 的模型地址和 Key 在其模型设置中填写。插件提供只读项目状态工具
`mcp__roundbreaker__get_project_status`，以及只查询 FOFA 并生成本地报告的
`mcp__roundbreaker__run_fofa_look`。

### Hunting Look（FOFA 资产清单）

Hunting 页面中绿色 `Hunting` 右侧的 `Look` 只使用 FOFA 语句和资产条数，执行被动资产查询，
不会运行 CVE 利用代码。服务通过 `FOFA_API_KEY` 环境变量读取 Key；结果会写入
`instance/hunting-look/<报告 ID>/`，包括 `fofa_raw.json`、`fofa_assets.csv` 和
`fofa_assets.xlsx`。Excel 包含中文表头、筛选、冻结首行、列宽调整、资产统计和技术栈统计。

### Hunting 漏洞仓库目录

页面会自动扫描 `instance/hunting-repos/` 下按 CVE 编号命名的目录。仓库由宿主机 Ubuntu
手动拉取；页面的 Ubuntu Git 命令框也只允许 `git clone` 和
`git -C <CVE目录> pull --ff-only`，应用只读展示文件，不执行仓库代码：

```sh
mkdir -p /home/zhang/projects/DestructiveFarm/instance/hunting-repos
git clone https://github.com/AabyssZG/NemesIIS-CVE-2026-142748.git \
  /home/zhang/projects/DestructiveFarm/instance/hunting-repos/CVE-2026-142748
# 已存在的仓库更新：
git -C /home/zhang/projects/DestructiveFarm/instance/hunting-repos/CVE-2026-142748 pull --ff-only
```

## 当前状态

- Python 虚拟环境和 `server/requirements.txt` 依赖已安装。
- 原始 `server/start_server.sh` 和 `server/config.py` 保持原样。
- 数据库由服务自动创建于 `server/flags.sqlite`。
- 当前仅启动服务端；尚未运行客户端脚本。
- 配置仍为项目示例：29 个队伍地址、`ructf_tcp`、`127.0.0.1:31337`。
  接入比赛前，在 `server/config.py` 填写实际队伍、flag 格式、提交协议、
  提交地址及凭据，并设置网页密码与 API 认证。

## 验证与记录

```sh
.venv/bin/python artifacts/startup/verify_startup.py BASELINE
.venv/bin/python artifacts/startup/verify_startup.py MODIFIED
.venv/bin/python artifacts/startup/verify_startup.py ROLLBACK
```

测试使用临时数据库，不写入当前服务数据库。完整记录见
`artifacts/startup/VERIFICATION.txt`，安装版本见同目录 `requirements.lock.txt`。

`artifacts/startup/ROLLBACK.sh` 默认把新增的 `start_local.sh` 恢复为原启动脚本的字节，
也可接收另一个副本路径；原脚本需要位于带有 `standalone.py` 的 server 目录才能直接运行。
需要原版启动方式时使用：

```sh
PATH="$PWD/.venv/bin:$PATH" sh server/start_server.sh
```
