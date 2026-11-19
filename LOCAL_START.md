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
