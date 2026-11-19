# DestructiveFarm 中文完整使用手册

> 本文依据当前本地源码、实际 CLI 帮助以及隔离演示测试编写，适用于 `/home/zhang/projects/DestructiveFarm` 这份项目。已有的前端汉化、本地虚拟环境和 `start_local.sh` 均计入本文。项目后续改动后，应以对应源码为准。

> 当前界面已升级为 **RoundBreaker**。本文保留基础 Farm 的原始行为说明；新版界面以 [控制台说明](AWD_CONSOLE.md) 为准，内置 fscan 1.8.4 的用法见 [B 段探活](FSCAN_USAGE.md)。

## 目录

1. 项目定位、架构、当前环境
2. 启动、登录与停止
3. 从零体验：完全本地的端到端演示
4. 网页全部操作
5. Flag 状态和完整生命周期
6. 服务端全部配置
7. 四种提交协议及配置方法
8. 脚本格式与解释器
9. 客户端全部命令行参数
10. 周期、并发、超时的计算
11. 多脚本、多成员、多机器分工
12. 去重、重试、限额与假 Flag 处理
13. 全部 HTTP 接口与调用示例
14. 账号、密码和三类 Token
15. 环境变量、路径、时区、日志及部署方式
16. 数据库、备份、导出、恢复和新比赛隔离
17. 排障清单和源码中的实际边界
18. 已有功能、尚未实现的功能
19. 比赛前、中、后的操作清单
20. 扩展入口、文件索引及实测说明
21. AWD 控制台二次开发

---

## 1. 项目定位、架构、当前环境

### 1.1 一句话说明

**这是一个“你提供脚本，它负责周期运行、提取 Flag、集中提交、展示结果”的攻防 CTF 工具。**

它不是漏洞扫描器，也不是打开网页就会自行寻找漏洞的自动攻击平台。有效的取 Flag 脚本、比赛队伍列表和评分系统参数由使用者提供。

### 1.2 三个角色

| 角色 | 对应文件 | 负责内容 |
|---|---|---|
| 你写的脚本 | 任意脚本或可执行程序 | 接收一个主机参数，执行自己的逻辑，把 Flag 打印出来 |
| Farm 客户端 | `client/start_sploit.py` | 获取队伍列表、按周期并发启动脚本、按正则提取输出、向 Farm 服务端上传 |
| Farm 服务端 | `server/` | 保存 Flag、去重、安排提交、接收评分结果、提供网页查询 |

数据流：

```text
脚本 stdout / stderr
        ↓ 正则提取
客户端内存上传队列
        ↓ HTTP，正常情况下每 5 秒尝试上传
Farm 服务端 SQLite 数据库
        ↓ 按提交周期、限额和分组公平选择
比赛评分系统
        ↓ 接受 / 拒绝 / 稍后重试等反馈
服务端更新状态
        ↓ 用户查询或刷新
浏览器表格
```

管理员运行一个 Farm 服务端；不同成员在自己的环境中运行客户端和脚本。运行脚本的机器是**客户端所在机器**，不是打开网页的浏览器，也不是自动交给服务端执行。

### 1.3 你本地当前具备的内容

- 项目根目录：`/home/zhang/projects/DestructiveFarm`。
- 已创建 `.venv`，本次核对时其中为 Python 3.13.1、Flask 3.1.3。
- 已添加本地入口：`./start_local.sh`。
- 页面已汉化，源码为 `server/templates/index.html`、`server/static/js/ui.js`、`server/static/css/style.css`。
- 原始比赛配置仍在 `server/config.py`。
- 默认网页密码为 `1234`；用户名不参与校验，填写 `admin` 即可。
- 当前示例队伍是 `10.0.0.1` 到 `10.0.0.29`，不是自动发现出来的实际比赛队伍。
- 当前提交协议为 `ructf_tcp`，评分系统地址为 `127.0.0.1:31337`。
- 当前 API 认证默认关闭。
- 本次整理时，主数据库已有文件、记录数为 0；没有检测到 `127.0.0.1:5000` 的服务监听。需要访问网页时，先执行下一节的启动命令。这个状态是整理时的快照，不代表之后的运行状态。

**安装完成、网页打开、客户端运行、评分系统接受，是四个不同的阶段。** 只打开网页不会运行任何客户端脚本。

---

## 2. 启动、登录与停止

### 2.1 最简单的启动方式

在 WSL 终端执行：

```bash
cd /home/zhang/projects/DestructiveFarm
TZ=Asia/Shanghai ./start_local.sh
```

浏览器打开：

```text
http://127.0.0.1:5000/
```

登录填写：

```text
用户名：admin
密码：1234
```

这是浏览器的 HTTP Basic 登录框，不是项目自带的账号注册页面。当前代码只检查密码，`admin` 并不具有额外管理员角色。

启动后保持该终端运行；停止时按 `Ctrl+C`。重新执行启动命令即重新启动。默认数据库继续使用原文件，因此普通重启不会清空已保存的 Flag。

### 2.2 修改端口

```bash
PORT=5001 TZ=Asia/Shanghai ./start_local.sh
```

此时网页和客户端的 Farm URL 都应改为 `http://127.0.0.1:5001`。

### 2.3 给其他成员连接

```bash
HOST=0.0.0.0 PORT=5000 TZ=Asia/Shanghai ./start_local.sh
```

其他成员连接：

```text
http://这台服务端的实际可达地址:5000
```

`0.0.0.0` 是监听地址，不是提供给浏览器或 `-u` 的目标地址。另一台机器的 `127.0.0.1` 指的是另一台机器自身。

WSL 中还存在 Windows 主机与 WSL 虚拟网络之间的转发层：Windows 本机通过 `localhost` 访问和其他电脑通过局域网访问不是同一件事。后者需要对应的实际地址、网络转发和端口连通条件，项目不会配置这些网络层设置。

### 2.4 原始启动脚本与本地启动脚本的区别

| 项目 | `start_local.sh` | 原始 `server/start_server.sh` |
|---|---|---|
| Python | 固定使用项目 `.venv/bin/python` | 使用当前 PATH 中的 `python3` |
| 默认绑定 | `127.0.0.1` | `0.0.0.0` |
| 默认端口 | 5000，支持 `PORT` 覆盖 | Flask 默认端口，可由 `FLASK_RUN_PORT` 控制 |
| 时区 | `TZ` 未设置或为空时，设为 `Asia/Shanghai` | 继承运行环境 |
| 追加 Flask 参数 | 会传递 `"$@"` | 原脚本没有传递 `"$@"` |
| 从任意目录启动 | 脚本先切换到项目根目录 | 通过绝对路径定位 standalone |

建议在你当前项目里统一使用 `start_local.sh`。

等价的核心启动命令是：

```bash
.venv/bin/python -m flask --app server.standalone run --host 127.0.0.1 --port 5000 --with-threads
```

不要把 `server.standalone` 随意换成 `server`：后者加载网页应用，但没有执行这里用于启动后台提交线程的 standalone 入口。

### 2.5 日志和进程

前台启动的日志在当前终端。需要同时保存日志时可执行：

```bash
mkdir -p logs
TZ=Asia/Shanghai ./start_local.sh 2>&1 | tee -a logs/server.log
```

查询监听进程：

```bash
ss -ltnp 'sport = :5000'
```

已有的 `artifacts/startup/server.pid`、`server.log` 是之前托管启动的记录。`start_local.sh` **不会自动更新这个 PID 文件**。不要把历史 PID 文件当成正在运行的进程清单；停止进程前应先核对进程命令或使用原启动终端的 `Ctrl+C`。

---

## 3. 从零体验：完全本地的端到端演示

这一节能让你看到完整链路：脚本打印 → 客户端上传 → SQLite 入库 → 模拟评分系统 → 页面出现接受/拒绝结果。

演示使用 `5001` 网页端口及独立 `.demo/flags.sqlite`，不混入主数据库。这里的 Flag 是演示字符串，不产生实际比赛分数。

### 3.1 准备独立演示配置和脚本

在项目根目录执行：

```bash
mkdir -p .demo

cat > .demo/config.py <<'PY'
CONFIG = {
    'TEAMS': {'本地演示': '127.0.0.1'},
    'FLAG_FORMAT': r'[A-Z0-9]{31}=',
    'SYSTEM_PROTOCOL': 'ructf_tcp',
    'SYSTEM_HOST': '127.0.0.1',
    'SYSTEM_PORT': 31337,
    'SUBMIT_FLAG_LIMIT': 50,
    'SUBMIT_PERIOD': 1,
    'FLAG_LIFETIME': 300,
    'SERVER_PASSWORD': '1234',
    'ENABLE_API_AUTH': False,
    'API_TOKEN': 'local-demo-token'
}
PY

cat > .demo/demo_sploit.py <<'PY'
#!/usr/bin/env python3
import sys

print('本地演示目标：', sys.argv[1], flush=True)
print('A' * 30 + '1=', flush=True)
print('B' * 30 + 'X=', flush=True)
PY
```

该脚本只输出演示数据，不连接传入的主机。

### 3.2 终端一：运行仓库自带的模拟评分系统

```bash
cd /home/zhang/projects/DestructiveFarm
.venv/bin/python tests/mock_checksystem/mock_checksystem.py
```

这份测试程序固定监听 `0.0.0.0:31337`。如果 31337 已被别的程序使用，应先核对占用；需要更换测试端口时，模拟程序中的固定端口和 `.demo/config.py` 的 `SYSTEM_PORT` 要同时修改。

其判定逻辑非常简单：

- 倒数第二个字符为数字：返回 `congrats brothers and sisters`，映射为接受。
- 倒数第二个字符既不是数字也不是小写 `f`：返回 `bad flag`，映射为拒绝。
- 倒数第二个字符是小写 `f`：返回未识别反馈，客户端不会因此认为 Flag 已有效。

默认正则只包含大写字母和数字，所以第三种小写 `f` 场景不适合直接拿默认脚本输出演示；本例只演示前两种。

### 3.3 终端二：启动演示 Farm

```bash
cd /home/zhang/projects/DestructiveFarm
CONFIG="$PWD/.demo/config.py" \
FLAGS_DATABASE="$PWD/.demo/flags.sqlite" \
PORT=5001 TZ=Asia/Shanghai ./start_local.sh
```

打开 `http://127.0.0.1:5001/`，使用 `admin / 1234` 登录。

### 3.4 终端三：运行客户端

```bash
cd /home/zhang/projects/DestructiveFarm
.venv/bin/python client/start_sploit.py .demo/demo_sploit.py \
  -u http://127.0.0.1:5001 \
  --interpreter "$PWD/.venv/bin/python" \
  --alias 本地演示脚本 \
  --pool-size 1 \
  --attack-period 20 \
  --verbose-attacks 1
```

正常情况下，客户端下一次 5 秒上传周期后，服务端再按 1 秒提交周期处理。浏览器点击“查询”，应看到：

| Flag 内容 | 状态 | 评分系统响应 |
|---|---|---|
| 30 个 `A` 后接 `1=` | 已接受 | `congrats brothers and sisters` |
| 30 个 `B` 后接 `X=` | 已拒绝 | `bad flag` |

脚本会重复打印这两个字符串，但数据库仍是两条记录，因为按完整 Flag 去重。

### 3.5 停止与重做演示

依次在客户端、演示 Farm、模拟评分系统的终端按 `Ctrl+C`。演示数据保留在 `.demo/flags.sqlite`。

再次运行会复用旧记录。需要观察新的“首次入库 → 状态变化”过程时，使用新的数据库文件名，例如 `.demo/flags-second.sqlite`，再启动演示 Farm。主服务和演示服务可以使用不同端口、不同数据库各自运行。

---

## 4. 网页全部操作

### 4.1 “查询 Flag”区域

| 字段 | 如何使用 | 实际匹配方式 |
|---|---|---|
| 利用脚本 | 选择脚本文件名或 `--alias` 的别名 | 精确匹配数据库 `sploit` |
| 队伍 | 选择队伍名 | 精确匹配 `team`，不是按 IP 模糊搜索 |
| Flag | 输入 Flag 的任意一段 | 不区分大小写的子串匹配 |
| 开始时间 | 输入如 `2026-11-16 20:00` | 首次入库时间大于等于该时刻 |
| 结束时间 | 输入如 `2026-11-16 21:00` | 首次入库时间小于等于该时刻 |
| 状态 | 排队中、已接受、已拒绝、已跳过 | 使用对应英文状态码精确匹配 |
| 评分系统响应 | 输入如 `expired`、`timeout` | 不区分大小写的子串匹配 |
| 查询 | 提交上述条件 | 所有非空条件用 AND 连接，并回到第 1 页 |

空白或“全部”表示不加该项限制。没有内置 OR 查询、通配符语法或正则搜索；输入 `%` 不会被当作 SQL 的通配符。

### 4.2 日期与时区

- 输入格式严格为 `YYYY-MM-DD HH:MM`，例如 `2026-11-16 20:30`。
- 不填秒，不使用中文年月日作为实际输入字符。
- 时间筛选由服务端按其本地时区解析；旁边的时区标签来自服务端。
- 表格时间由浏览器 JavaScript 按浏览器本地时区显示。浏览器与服务端时区不一致时，筛选和你看到的表格时间可能产生偏差。
- 本地入口可显式用 `TZ=Asia/Shanghai` 启动，浏览器所在系统也使用相同时区会更直观。
- 结束时间是包含边界的分钟起点：填写 `20:30` 表示截至 `20:30:00`，不是截至 `20:30:59`。要覆盖这一分钟，可把结束时间填到下一分钟，并理解其仍是包含该边界。
- 非法格式没有单独的字段级校验提示，通常表现为查询失败。

### 4.3 “共找到 N 个 Flag”是什么意思

它是满足**当前组合筛选条件**的记录总数，不一定是全库数量，也不是本页行数。

例如选择“本地演示脚本 + 已接受”，显示的就是该脚本已接受的唯一 Flag 数。要看全库数量，清空各个条件后再查询。

### 4.4 表格每列含义

| 列 | 解释 |
|---|---|
| 利用脚本 | 客户端传入的来源名；通常为脚本文件名，或 `--alias` |
| 队伍 | 服务端配置中的队伍名；手动提交为 `*` |
| Flag | 原始 Flag 字符串 |
| 接收时间 | 这条 Flag 第一次进入 Farm 数据库的时间 |
| 状态 | 当前提交状态，不是脚本进程状态 |
| 评分系统响应 | 最近一次记录的评分反馈或提交异常消息 |

时间不是对方服务生成 Flag 的时间，也不是最后一次成功提交的时间。表格没有脚本运行耗时、HTTP 响应时间等列。

### 4.5 分页与排序

- 每页固定 30 条，定义在 `server/views.py` 的 `FLAGS_PER_PAGE`。
- 按首次入库时间倒序，较新的记录在前。
- 同一秒的多条记录没有额外的稳定排序键。
- 数字切换页面，`«` 和 `»` 用于跳到首页、末页，只有相关条件成立时才出现。
- 没有点表头排序、修改每页条数、拖拽列等功能。
- 移动端表格可横向滚动查看右侧列。

### 4.6 “手动提交 Flag”区域

1. 在“包含 Flag 的文本”中粘贴一条、多条 Flag，或包含 Flag 的日志文本。
2. 服务端使用当前 `FLAG_FORMAT` 正则提取匹配项。
3. 点击“提交”，匹配结果写入 Farm 数据库，初始状态为排队中。
4. 这些记录的原始来源为 `Manual`，网页显示“手动提交”；队伍为 `*`。
5. 当前汉化版提交成功后会自动选中“手动提交”，清空其他筛选并回到第 1 页。
6. 后台提交线程随后处理这些记录，不是点击按钮就等同于评分系统接受。

重复 Flag 不会新增一行；没有匹配到任何 Flag 时，接口也可以成功返回空响应。因此“请求成功”不代表“这段文本中一定提取到了 Flag”。

当前页面没有给手动 Flag 指定队伍、指定脚本名、跳过排队直接提交的控件。

### 4.7 刷新行为

页面会在首次打开、点击查询、翻页以及手动提交成功后请求数据。**没有后台定时自动刷新，也没有 WebSocket 实时推送。**

服务端状态更新后，需要再次点“查询”或刷新页面。脚本、队伍、状态下拉选项来自页面打开时的数据库内容；新增来源或状态后，整页刷新才能完整更新这些选项。手动提交来源有前端专门补充选项的逻辑。

### 4.8 汉化覆盖范围

界面标题、标签、按钮、表头、状态显示、加载/失败/空结果提示和分页辅助文字已汉化。底层 API 仍保留原英文标识。

队伍名、脚本名、Flag 内容、评分系统原始响应保持原文。浏览器 Basic 登录弹窗由浏览器控制；客户端 CLI 日志仍主要为英文。项目没有完整的语言切换框架。

---

## 5. Flag 状态和完整生命周期

| 网页状态 | 数据库存储值 | 解释 | 后台后续处理 |
|---|---|---|---|
| 排队中 | `QUEUED` | 待发送、暂时失败、限额等待或反馈尚未明确 | 后续周期继续尝试，直到超出本地寿命 |
| 已接受 | `ACCEPTED` | 协议适配器将评分反馈识别为接受 | 不再自动提交 |
| 已拒绝 | `REJECTED` | 反馈被识别为拒绝 | 不再自动提交 |
| 已跳过 | `SKIPPED` | Flag 在 Farm 中等待时间超过 `FLAG_LIFETIME` | 不再自动提交，记录仍保留 |

典型转换：

```text
新记录 → QUEUED → ACCEPTED
                → REJECTED
                → QUEUED（异常、未知反馈、暂时性反馈）
                → SKIPPED（本地等待超时）
```

### 5.1 排队中不一定是故障

刚入库、当前批次未选中、评分系统未开始、连接超时、暂时超额、评分系统暂未收录 Flag、返回了适配器不认识的文案，都可能保持排队中。

判断时结合“评分系统响应”和服务端日志，而不是只看状态文字。

### 5.2 已拒绝也不一定表示脚本没有拿到真正的 Flag

可能是过期、重复、自队 Flag、错误队伍 Token、协议将某个文案归类为拒绝等。真实原因取决于评分系统响应。Farm 自身没有独立核验比赛分数的机制。

### 5.3 寿命的计时基准

服务端保存首次入库的秒级时间戳。过期筛选按：

```text
首次入库时间 < 当前时间 - FLAG_LIFETIME
```

判断，并只把仍然排队的记录标为跳过。

它没有解析 Flag 的真正生成时间、比赛轮次或评分系统绝对过期时间。重复上传不会延长首次入库时间。评分系统仍是有效性的最终判定来源。

### 5.4 终态与手工重投

已接受、已拒绝、已跳过都没有内置的一键“重新排队”按钮。重新粘贴同一个 Flag 或重新调用上传 API，也不会改变它，因为数据库会忽略相同主键的插入。

需要人工干预时属于停服后的数据库运维或代码扩展，不是现有网页功能。

---

## 6. 服务端全部配置

默认文件：`server/config.py`，顶层对象名必须是 `CONFIG`。

### 6.1 逐项配置表

| 配置项 | 当前示例值 | 含义 / 影响 |
|---|---|---|
| `TEAMS` | 29 个 `Team #N → 10.0.0.N` | 队伍名称到脚本主机参数的字典 |
| `FLAG_FORMAT` | `r'[A-Z0-9]{31}='` | 客户端逐行提取与网页手动提取使用的正则 |
| `SYSTEM_PROTOCOL` | `'ructf_tcp'` | `server/protocols/` 下的模块名，不带 `.py` |
| `SYSTEM_HOST` | `'127.0.0.1'` | TCP / VolgaCTF 适配器连接的评分系统主机 |
| `SYSTEM_PORT` | `31337` | 两个 TCP 适配器使用的端口 |
| `SYSTEM_URL` | 当前未启用 | `ructf_http` 使用的完整提交 URL |
| `SYSTEM_TOKEN` | 当前未启用 | HTTP 评分系统的队伍 Token |
| `TEAM_TOKEN` | 当前未启用 | ForcAD TCP 握手使用的队伍 Token |
| `SUBMIT_FLAG_LIMIT` | `50` | 每个服务端提交周期最多选取的 Flag 数 |
| `SUBMIT_PERIOD` | `5` | 提交周期，秒；提交操作本身较慢时，实际间隔会变长 |
| `FLAG_LIFETIME` | `300` | Farm 中仍可尝试提交的本地等待寿命，秒 |
| `SERVER_PASSWORD` | `'1234'` | 网页 Basic 认证密码，用户名不检查 |
| `ENABLE_API_AUTH` | `False` | 是否为两个 `/api/` 接口启用 Token 认证 |
| `API_TOKEN` | `'00000000000000000000'` | Farm 客户端上传/取配置用的 Token |

端口、限额、周期和寿命应使用正确的数值类型；周期、寿命、并发等参数应按正值配置。当前代码没有完善的参数范围校验。

### 6.2 配置队伍列表

例：

```python
'TEAMS': {
    '队伍一': '10.20.0.11',
    '队伍二': '10.20.0.12',
    '队伍三': '10.20.0.13',
},
```

键是页面展示与数据库归属名；值会原样作为脚本第一个参数传入。它通常是 IP 或域名，不是 Farm 服务端地址。

- 不会自动枚举队伍、读取比赛排行榜或剔除本队。
- 没有内置目标排除参数，需要在 `TEAMS` 中表达实际参与列表。
- 没有每个服务独立的一组目标配置；所有普通客户端读取同一份 `TEAMS`，除非自行扩展或使用脚本内部逻辑。
- 没有单独的“目标服务端口”字段；脚本自行决定连接目标的哪个服务端口。

### 6.3 配置 Flag 正则

默认例子表示匹配 31 个大写英文字母或数字，后跟 `=`。Farm 会在输出文本中寻找子串，而不是要求整行只含 Flag。

其他格式可以调整，例如：

```python
'FLAG_FORMAT': r'flag\{[^\r\n}]+\}',
```

这只是格式例子，实际应与比赛说明一致。

**使用非捕获分组 `(?:...)`，不要为了分组写捕获括号。** 客户端和手动提交用的是 `re.findall()`：带捕获组时可能返回组内片段或元组，而不是完整 Flag，影响上传和入库。

客户端按 `readline()` 逐行提取，跨多行的 Flag 不适合直接依赖默认采集逻辑。API 上传路线不会重新按这个正则严格校验格式；正则匹配也不等于 Flag 真实有效。

### 6.4 保存配置后的生效时机

- 服务端 `get_config()` 检查配置文件修改时间，并尝试重新执行配置文件。
- 提交循环下一次读取时会使用更新后的配置；网页/API 请求也可能触发读取。
- 客户端在每个新运行周期开始获取配置，不是实时推送。
- 修改已有配置项后，正常情况下不必重启进程。
- 初次加载配置本身错误时，服务可能启动失败。
- 后续重载发生语法或执行错误时，通常保留上次可用配置，并记录 `Failed to reload config`。
- “New config loaded”只说明文件执行成功，不说明协议模块、字段完整性和参数范围已经验证。
- 改错协议名、删掉必要字段或改为错误的数据类型，可能使后台提交线程停止；网页仍可能继续响应。
- `CONFIG`、`FLAGS_DATABASE`、监听地址和监听端口等进程环境参数，需要重启进程来切换。

修改配置可以先检查语法：

```bash
.venv/bin/python -m py_compile server/config.py
```

该命令只检查 Python 语法，不检查比赛配置是否正确。

---

## 7. 四种提交协议及配置方法

这些是源码中现有的四个适配器，不意味着兼容所有使用相同比赛名称的现行部署。需要核对本次评分系统的实际握手、请求格式和返回内容。

### 7.1 `ructf_tcp`

```python
'SYSTEM_PROTOCOL': 'ructf_tcp',
'SYSTEM_HOST': 'CHECKSYSTEM_HOST',
'SYSTEM_PORT': 31337,
```

行为：连接 TCP，检查问候中是否出现 `Enter your flags`，然后逐条发送 `flag + 换行`，读取响应。

该适配器没有发送队伍 Token 的步骤。遇到要求 Token 握手的服务，仅填写一个额外 Token 配置不会改变协议流程，应选择相应适配器或调整协议实现。

当前 TCP 连接/读取超时常量为 5 秒，追加读取间隔为 0.05 秒；不是 `config.py` 中已有的可调项。

### 7.2 `ructf_http`

```python
'SYSTEM_PROTOCOL': 'ructf_http',
'SYSTEM_URL': 'http://CHECKSYSTEM_HOST/flags',
'SYSTEM_TOKEN': '比赛提供的队伍Token',
```

实际请求：

```text
PUT SYSTEM_URL
X-Team-Token: SYSTEM_TOKEN
Content-Type: application/json

["flag1", "flag2"]
```

适配器期望返回可遍历的 JSON，每个元素至少有 `flag` 和 `msg` 字段。请求超时为 5 秒。返回 JSON 结构不同，即使 URL 可访问，也需要适配代码。

该模块读取的是 `SYSTEM_URL` 与 `SYSTEM_TOKEN`；填写 `SYSTEM_HOST`、`SYSTEM_PORT` 不会自动替你拼接 HTTP URL。

### 7.3 `forcad_tcp`

```python
'SYSTEM_PROTOCOL': 'forcad_tcp',
'SYSTEM_HOST': 'CHECKSYSTEM_HOST',
'SYSTEM_PORT': 31337,
'TEAM_TOKEN': '比赛提供的队伍Token',
```

行为：TCP 连接后期待含有 `Welcome` 的问候，发送 `TEAM_TOKEN + 换行`，检查后续包含 `enter your flags` 的邀请，然后逐条发送 Flag。

它额外识别一些 ForcAD 风格的拒绝字段，例如 `already_submitted`、`team_not_found`、`too_old`。实际文本仍需与当前评分系统相符。

### 7.4 `volgactf`

```python
'SYSTEM_PROTOCOL': 'volgactf',
'SYSTEM_HOST': 'CHECKSYSTEM_HOST',
```

使用已列入依赖的 `themis.finals.attack.helper.Helper` 和 `Result`。当前模块只将 `SYSTEM_HOST` 传给 Helper，不读取本项目的 `SYSTEM_PORT` 或两个队伍 Token 字段。

返回 `SUCCESS_FLAG_ACCEPTED` 映射为接受；过期、自队、重复、未找到等指定结果映射为拒绝；其他结果继续排队。

### 7.5 文案匹配并非完整协议协商

三个 RuCTF/ForcAD 风格模块主要用小写响应中的关键词子串分类：

- 类似 `accepted`、`congrat`：接受。
- 类似 `bad`、`wrong`、`expired`、`invalid flag`：拒绝。
- 类似 `timeout`、`try again later`、`game not started`、`no such flag`：继续排队。
- 未识别文案：继续排队，通常会在日志中记录未知反馈。

分类取决于代码中的关键词，不是服务器“理解”了自然语言。响应格式变化、关键词重叠、握手变化等都需要检查对应适配器。

---

## 8. 脚本格式与解释器

### 8.1 脚本的基本约定

普通逐队模式要求脚本：

1. 第一个命令行参数为目标主机。
2. 向 stdout 或 stderr 打印 Flag。
3. 每次输出 Flag 后换行并刷新缓冲区。
4. 在所分配的时间内结束，或接受超时后被终止。

最小接口例子：

```python
#!/usr/bin/env python3
import sys

host = sys.argv[1]
# 在这里调用你自己的采集逻辑。
# 演示只打印固定字符串；它不是能在比赛中取 Flag 的实现。
print('目标：' + host, flush=True)
print('A' * 30 + '1=', flush=True)
```

如果使用 `--not-per-team`，客户端不会传入主机参数，脚本应自行组织其目标或工作内容。

### 8.2 单独验证脚本

在交给客户端前先直接运行，例如：

```bash
.venv/bin/python .demo/demo_sploit.py 127.0.0.1
```

确认能运行、输出格式正确，再用客户端调度。客户端不会补齐脚本自己的依赖、凭据、连接逻辑和参数解析。

### 8.3 哪些语言可以使用

可执行脚本和二进制都可以。自动识别脚本扩展名目前只有：

| 扩展名 | Windows 自动选择的解释器 |
|---|---|
| `.py` | `python` |
| `.pl` | `perl` |
| `.rb` | `ruby` |

其他类型应自行保证可执行权限和正确的执行入口。Linux/WSL 上已识别的脚本缺少用户执行位时，客户端会尝试添加；普通二进制或未识别扩展名不走同样的自动处理。

### 8.4 解释器与依赖环境

Farm 服务端有依赖；`start_sploit.py` 自身使用 Python 标准库，不需要把整套服务端依赖装到每台客户端。

但你的脚本可能需要 `requests` 等库，应该装进实际运行该脚本的解释器环境。尤其需要区分：

```text
运行客户端的 Python
运行具体脚本的 Python
```

两者可以不同。即使用 `.venv/bin/python` 启动了客户端，脚本的 shebang `#!/usr/bin/env python3` 也可能在未激活环境时找到系统 Python。

明确指定解释器：

```bash
.venv/bin/python client/start_sploit.py .demo/demo_sploit.py \
  -u http://127.0.0.1:5001 \
  --interpreter "$PWD/.venv/bin/python"
```

或先 `source .venv/bin/activate`，再运行相关命令。

`--interpreter` 是一个可执行文件名或路径，不会按 shell 命令拆分。不要把 `python3 -u` 当成一个解释器文件名传入。客户端已为子进程设置 `PYTHONUNBUFFERED=1`。

### 8.5 输出采集的细节

- stderr 被合并到 stdout，因此异常日志中匹配正则的字符串也可能被提取。
- 按行读取，完整行出现后就可提取，不必等整个脚本退出。
- 终端详细输出通常在这次脚本进程输出读取结束后集中显示；“实时提取”不等于终端逐字符直播。
- 为避免未换行或缓冲导致的延迟，显式使用 `print(..., flush=True)`。
- 客户端对已识别脚本的 `flush()`/`flush=` 检查是源文本启发式检查，不是运行正确性的证明。
- 捕获到的输出会在内存中累积，输出量很大的脚本也会增加客户端内存占用。
- 脚本自己的业务异常和非零退出码不会自动映射为 Flag 的已拒绝状态；Flag 状态来自提交结果。

---

## 9. 客户端全部命令行参数

查看当前真实帮助：

```bash
.venv/bin/python client/start_sploit.py --help
```

### 9.1 完整参数表

| 参数 | 默认值 | 使用说明 |
|---|---|---|
| `sploit` | 必填位置参数 | 脚本或可执行文件路径 |
| `-u`, `--server-url` | `http://farm.kolambda.com:5000` | **Farm 服务端地址**，不是目标队伍或评分系统地址 |
| `-a`, `--alias` | 文件名 | 覆盖入库来源名，供网页筛选 |
| `--token` | 未设置 | 启用 API 认证时，传入 Farm 的 `API_TOKEN` |
| `--interpreter` | 未设置 | 明确指定脚本解释器 |
| `--pool-size` | `50` | 同时运行脚本实例的最大数量 |
| `--attack-period` | `120` 秒 | 启动新一轮任务的计划周期 |
| `-v`, `--verbose-attacks` | `1` | 前 N 轮打印每个队伍的脚本输出和找到的 Flag；`0` 关闭这类详细输出 |
| `--not-per-team` | 关闭 | 每轮只运行一次脚本，不传主机参数，队伍记为 `*` |
| `--distribute K/N` | 未设置 | 按地址哈希分为 N 片，仅处理第 K 片 |
| `-h`, `--help` | — | 显示帮助后退出 |

**每次都建议显式写 `-u`。** 当前默认域名不是你的本地服务，项目也没有自动发现本地 Farm 的广播机制。

### 9.2 普通逐队运行

```bash
.venv/bin/python client/start_sploit.py ./your_sploit.py \
  -u http://127.0.0.1:5000 \
  --interpreter "$PWD/.venv/bin/python" \
  --alias service-a-main \
  --pool-size 10 \
  --attack-period 60 \
  --verbose-attacks 2
```

`your_sploit.py` 是你实际准备的脚本路径，这个文件不是仓库自动生成的。参数值应按实际队伍数量、脚本耗时和机器资源调整，不是通用最优配置。

### 9.3 非逐队模式

```bash
.venv/bin/python client/start_sploit.py ./collector.py \
  -u http://127.0.0.1:5000 \
  --not-per-team \
  --alias collector
```

此时相当于运行 `collector.py`，而不是 `collector.py HOST`。这个脚本要自行实现它需要的目标组织方式。单实例仍然受周期算出的超时时间约束，不代表无限期常驻。

### 9.4 参数之间的限制

- `--not-per-team` 与 `--distribute` 互斥。
- `--distribute K/N` 要求 `N >= 2`、`1 <= K <= N`。
- 一个客户端进程只调度一个脚本。
- 没有 `--once`、`--service`、`--exclude-team`、`--timeout`、自定义上传周期等现成参数。
- 没有通用的额外脚本参数转发机制；普通模式固定追加一个主机参数。其他参数可放入脚本自身配置、环境变量或包装入口。

### 9.5 停止客户端

在对应终端按 `Ctrl+C`。客户端会设置退出事件，并终止它记录的运行中脚本进程。

退出流程没有保证把内存中尚未上传的 Flag 最后全部送达。需要确认交付时，先观察上传日志、等待队列清空，再停止。进程结束后，内存队列不会自动恢复。

---

## 10. 周期、并发、超时的计算

源码公式：

```text
单个脚本实例最大运行时间
= attack_period / ceil(当前客户端负责的队伍数 / pool_size)
```

| 队伍数 | pool-size | attack-period | 单实例上限 |
|---:|---:|---:|---:|
| 29 | 50 | 120 秒 | 120 秒 |
| 100 | 20 | 120 秒 | 24 秒 |
| 100 | 50 | 120 秒 | 60 秒 |
| 200 | 20 | 60 秒 | 6 秒 |

非逐队模式视为一个工作项，通常上限等于 `attack-period`。

### 10.1 调参含义

- 增大并发：更多目标同时运行，单实例可分到更长预算，但消耗更多进程、连接和内存。
- 减小并发：降低同时运行的资源量，但队伍多时单实例预算会缩短。
- 增大周期：放宽实例超时，但对同一队伍重跑更慢，可能错过短寿命 Flag。
- 减小周期：重跑更勤，但实例可用时间变短，超时比例可能上升。
- 使用分片：减少单台客户端负责的队伍数，需要其他分片实际有人运行。

客户端会提示单实例时间上限及累计超时比例。这个比例是客户端已完成实例的累计统计，不是网页成功率。

### 10.2 三种周期不要混淆

| 项目 | 默认值 | 调整位置 |
|---|---|---|
| 脚本重跑周期 | 120 秒 | 客户端 `--attack-period` |
| 客户端向 Farm 上传周期 | 5 秒 | `client/start_sploit.py` 的 `POST_PERIOD` 常量，没有 CLI 参数 |
| Farm 向评分系统提交周期 | 5 秒 | 服务端 `SUBMIT_PERIOD` |

默认 50 条 / 5 秒相当于理想情况下约 10 条/秒的选取上限，不是持续吞吐保证。网络耗时、逐条 TCP 往返、批次失败和评分系统规则都会改变实际速度。

源码会在首轮给出近似关系提醒：

```text
attack_period < FLAG_LIFETIME - SUBMIT_PERIOD - POST_PERIOD
```

这只是提示，不会强制阻止运行，也没有考虑所有真实比赛时序。

### 10.3 调度不是硬实时系统

线程池限制同时运行的实例数；任务提交、网络、进程启动和退出都有开销。周期不是“保证所有目标严格在该秒之前完成”的全局硬截止时间。极端负载下可能有排队和轮次重叠，应结合客户端超时比例和实际资源占用判断。

超时终止调用的是已记录进程的 `kill()`，没有容器隔离、CPU/内存配额或完整进程树清理。脚本另行派生的子孙进程不在现成的完整作业管理机制中。

---

## 11. 多脚本、多成员、多机器分工

### 11.1 同时运行多个脚本

每个脚本启动一个客户端进程，例如分别在两个终端运行：

```bash
.venv/bin/python client/start_sploit.py ./service_a.py -u http://FARM_HOST:5000 --alias service-a
.venv/bin/python client/start_sploit.py ./service_b.py -u http://FARM_HOST:5000 --alias service-b
```

两者向同一 Farm 汇总，但分别维护本机线程池、去重集合和上传队列。

如果每个客户端 `pool-size=50`，运行 4 个客户端意味着理论上可同时产生约 200 个脚本实例；这个限制不是整台机器或全队共享的。

### 11.2 多成员使用

1. 管理员发布 Farm 的可达 URL 和 API Token（如已开启认证）。
2. 成员准备自己的 Python/其他解释器及脚本依赖。
3. 每位成员使用本地的 `start_sploit.py`，明确写 `-u`。
4. 给脚本设置有区分度的别名，例如 `service-a-alice-v2`。
5. 管理员通过网页按别名、队伍和状态查看结果。

别名只是来源标签，不是账号、访问控制、独立队列名称或独立凭据。相同别名会在查询上合并。最好避开 `Manual` 这个名字，因为网页会把它显示为“手动提交”。

### 11.3 同一个脚本分片到多台机器

机器一：

```bash
.venv/bin/python client/start_sploit.py ./service_a.py \
  -u http://FARM_HOST:5000 --alias service-a --distribute 1/3
```

机器二、三分别使用 `--distribute 2/3` 和 `--distribute 3/3`。

分片依据是 `crc32(队伍地址的编码) % N`，不是简单把队伍按列表切成连续三段，因此每片人数未必相等。所有机器需要一致的队伍地址与 N 值。

- K 从 1 开始。
- 一个地址归属一片；不同名称但相同地址会归属同一片。
- 改变 N 会改变地址的分片归属。
- 一台机器掉线后，其分片不会自动迁移。
- 没有服务器分配任务、客户端心跳、负载均衡和自动补位机制。

### 11.4 停掉服务端不等于停掉所有客户端

客户端首轮获取配置失败会退出；已经运行过的客户端后续取配置失败，会继续使用旧配置。上传失败时，Flag 暂存在客户端内存队列中等待下一次上传。

所以要停整套工作，必须分别停止客户端，再停止 Farm。网页没有“停止所有脚本”按钮。

---

## 12. 去重、重试、限额与假 Flag 处理

### 12.1 两层去重

**客户端层：** 每个客户端进程维护一个内存集合。同一个 Flag 在该进程生命周期内只进入一次上传队列；第一次记录的队伍来源保留。重启后该集合重置。

**服务端层：** SQLite 的 `flag` 是主键，使用 `INSERT OR IGNORE`。同一数据库中，同一个 Flag 只能有一行，即使来自不同成员、不同脚本或不同队伍。

服务端重复插入不会更新来源、时间、状态或响应。这也意味着没有“所有发现者列表”和多来源归因；先入库者的信息占据该条记录。

### 12.2 客户端上传失败

- 正常每 5 秒尝试上传当前待发内容。
- 一次会取出当前队列快照作为一批上传，没有现成的分批大小参数；积压很多内容时，请求体也会相应变大。
- 请求超时常量是 5 秒。
- 请求成功后从客户端队列移除本次发送数量。
- 出错时保留队列，下一轮尝试。
- 队列和已见集合都在内存中，没有本地磁盘恢复、队列上限和完整持久化交付保证。

“flags posted to the server”只表示 Farm 接收接口正常返回，不表示这些 Flag 已被比赛接受，也不一定表示每条都新增：重复或特定过滤规则命中的内容可能被忽略。

### 12.3 服务端提交失败

评分协议执行期间的异常通常被转为 `QUEUED`，把异常类型和消息写入响应字段，后续周期继续尝试。未知响应通常也会重试。

没有指数退避、每条重试次数上限、人工死信队列；主要靠本地寿命最终转为 `SKIPPED`。

协议模块导入失败发生在异常包裹之外，可能直接让后台线程退出，因此“系统一定会自行恢复”并非适用于所有错误。

### 12.4 公平选择和提交限额

待发 Flag 按 `(脚本来源, 队伍)` 分组，在各组之间尽量公平分配当前批次名额，组内带随机抽取，并对结果打乱顺序。

目的是减少单个来源、某个队伍大量输出占满提交名额的情况。它不是严格按入库顺序的 FIFO，也不是按脚本质量优先排序。

`SUBMIT_FLAG_LIMIT` 只是本 Farm 每个周期主动控制的数量。没有从评分系统自动读取剩余配额，也没有确保多套 Farm 共享同一个总配额。

### 12.5 当前分支的额外 Flag 过滤

除公平调度外，这份源码的 `server/spam.py` 还有 `is_spam_flag()`：API 上传会过滤匹配该实现特定格式的内容。它使用固定的实现规则和内部字符串，**不是通用的真假 Flag 验证器**，也不是与比赛公钥接入的通用签名验证功能。

网页手动提交路线没有调用这个过滤函数。两条入库路线的行为并非完全相同。

当前 `spam.py` 中的内部字符串与网页密码没有配置联动；修改 `SERVER_PASSWORD` 不会改变这一算法。库中也有生成和自测相关代码，但没有网页开关或通用规则编辑器。

---

## 13. 全部 HTTP 接口与调用示例

实际应用路由是：

```text
GET  /
GET  /api/get_config
POST /api/post_flags
POST /ui/show_flags
POST /ui/post_flags_manual
GET  /static/<path:filename>
```

Flask 还会提供相应的 HEAD/OPTIONS 行为；这不是额外的业务接口。

以下 `TOKEN` 表示你自己配置的 Farm API Token。API 认证关闭时可以省略 `X-Token`。

### 13.1 获取配置：`GET /api/get_config`

```bash
curl -sS http://127.0.0.1:5000/api/get_config \
  -H 'X-Token: TOKEN'
```

返回配置 JSON，剔除键名中包含大写 `PASSWORD` 或 `TOKEN` 的字段。队伍列表、正则、周期、限额以及其他未被过滤的配置仍可能返回给客户端。

API 认证开启时，缺失或错误 Token 返回 403。网页 Basic 用户名/密码不是这个接口的 Token。

### 13.2 上传 Flag：`POST /api/post_flags`

请求类型为 JSON 数组，每项包含 `flag`、`sploit`、`team`：

```json
[
  {
    "flag": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAA1=",
    "sploit": "example-source",
    "team": "本地演示"
  }
]
```

使用本地演示 Farm 时可以这样调用：

```bash
curl -i http://127.0.0.1:5001/api/post_flags \
  -H 'Content-Type: application/json' \
  --data '[{"flag":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAA1=","sploit":"example-source","team":"本地演示"}]'
```

成功一般是 HTTP 200、空响应体。没有新增条数、逐条拒绝理由或最终评分结果的回执。

该接口没有查询、删除或改状态功能。JSON 结构错误、缺字段等也没有完整的业务级错误对象。

### 13.3 查询记录：`POST /ui/show_flags`

这是网页内部使用的表单接口，使用 Basic 密码，而不是 API Token。所有表单键都应提供：

```bash
curl -sS -u admin:1234 http://127.0.0.1:5000/ui/show_flags \
  --data-urlencode 'sploit=' \
  --data-urlencode 'team=' \
  --data-urlencode 'status=ACCEPTED' \
  --data-urlencode 'flag=' \
  --data-urlencode 'checksystem_response=' \
  --data-urlencode 'time-since=' \
  --data-urlencode 'time-until=' \
  --data-urlencode 'page-number=1'
```

返回示意：

```json
{
  "rows": [],
  "rows_per_page": 30,
  "total_count": 0
}
```

真实行对象包括：`flag`、`sploit`、`team`、`time`、`status`、`checksystem_response`。`time` 为 Unix 秒级时间戳；`status` 是英文原值。分页从 1 开始。

这可以用于自定义查询脚本，但项目没有独立版本化的公共记录查询 API 文档/SDK，也没有单条 Flag 查询接口。

### 13.4 手动入库：`POST /ui/post_flags_manual`

```bash
curl -i -u admin:1234 http://127.0.0.1:5001/ui/post_flags_manual \
  --data-urlencode 'text=演示文本 AAAAAAAAAAAAAAAAAAAAAAAAAAAAAA1='
```

与网页手动提交相同：按正则提取，来源为 `Manual`，队伍为 `*`，成功返回空响应。示例的 5001 是本地演示实例。

### 13.5 首页和静态资源

`GET /` 需要 Basic 认证。`/static/` 由 Flask 静态文件机制提供，没有套用页面的 Basic 装饰器。

### 13.6 从其他工具接入

你不一定要用仓库客户端：任何程序都可按上传接口的 JSON 结构向 Farm 提交。这是接入现有采集器最直接的入口。

但第三方程序要自行实现来源归属、凭据、采集、缓冲和重试；调用上传接口不会让服务端替它运行脚本。

---

## 14. 账号、密码和三类 Token

| 名称 | 配置位置 | 作用对象 | 使用方式 |
|---|---|---|---|
| 网页密码 | `SERVER_PASSWORD` | 浏览器和 `/ui/` 路由 | HTTP Basic，用户名任意 |
| Farm API Token | `API_TOKEN` | 客户端 → Farm | `--token` 或 `X-Token` |
| HTTP 评分系统 Token | `SYSTEM_TOKEN` | Farm → HTTP 评分系统 | `X-Team-Token` |
| ForcAD 队伍 Token | `TEAM_TOKEN` | Farm → ForcAD TCP | 协议握手中发送 |

后三项名称虽相近，但不是同一个用途；比赛给你的队伍 Token 不应直接当成“客户端连接 Farm 的认证方式”来理解。

开启 Farm API 认证：

```python
'ENABLE_API_AUTH': True,
'API_TOKEN': '你为Farm设置的实际Token',
```

客户端相应加上：

```bash
--token '你为Farm设置的实际Token'
```

修改网页密码：更改 `SERVER_PASSWORD`。浏览器可能缓存 Basic 凭据；重新触发登录或使用新的浏览器会话后输入新密码。

当前没有注册、用户列表、独立成员密码、角色分级、账号禁用、找回密码、会话管理和审计操作记录。页面没有注销按钮；Basic 凭据缓存由浏览器处理。

---

## 15. 环境变量、路径、时区、日志及部署方式

### 15.1 项目相关环境变量

| 环境变量 | 默认行为 | 说明 |
|---|---|---|
| `HOST` | 本地脚本设为 `127.0.0.1` | 仅 `start_local.sh` 使用，控制监听地址 |
| `PORT` | 本地脚本设为 `5000` | 仅 `start_local.sh` 使用，控制监听端口 |
| `TZ` | 本地脚本在未设置时用上海时区 | 影响服务端本地时间展示和日期输入解析 |
| `CONFIG` | `server/config.py` | 指定其他 Python 配置文件路径 |
| `FLAGS_DATABASE` | `server/flags.sqlite` | 指定其他 SQLite 文件路径 |
| `FLASK_DEBUG` | 继承环境 | Flask 调试开关，不是比赛配置项 |
| `PYTHONUNBUFFERED` | 客户端给脚本设为 `1` | 促使 Python 脚本及时输出 |

Flask 本身还支持其他 CLI/环境设置，不应把它们误当作本项目全部已经封装好的配置项。

### 15.2 独立配置和数据库

```bash
mkdir -p data/game-a
cp server/config.py data/game-a/config.py

CONFIG="$PWD/data/game-a/config.py" \
FLAGS_DATABASE="$PWD/data/game-a/flags.sqlite" \
TZ=Asia/Shanghai ./start_local.sh
```

先编辑对应配置，再启动。数据库父目录要先创建；SQLite 不会自动替你创建整个目录树。

推荐使用绝对路径。`start_local.sh` 会切换到项目根目录，相对路径的实际解析位置未必是你发起命令时所在的目录。

### 15.3 服务不是自动常驻管理

仓库没有提供开机自启、进程守护、崩溃自动恢复、日志轮转的现成部署配置。当前本地脚本是前台 Flask 入口，不是后台守护程序。

如需长期运行，应另行配置实际运行环境的进程管理和日志管理。只把终端关闭、WSL 停止或电脑休眠，都可能结束相关工作。

### 15.4 多进程部署要理解提交线程

后台提交循环在导入 `server.standalone` 时启动。随意改成多个 worker，可能让每个进程都启动自己的提交循环；当前队列调度没有跨进程领取锁、分布式配额或提交者选举。

所以不要把“多开几个 Web worker”等同于现成的高可用架构。需要扩展时，应先把 Web 接口与单一/协调后的提交执行器拆清楚。

### 15.5 日志在哪里

- 服务端：运行 Flask 的终端或该进程的输出重定向文件。
- 客户端：各成员运行客户端的终端或其各自日志文件。
- 脚本输出：由对应客户端采集，前 N 轮按详细输出设置显示。
- 网页：只展示记录及评分响应，没有客户端控制台或完整服务日志。

重要服务端日志关键词：`Starting submit loop`、`New config loaded`、`Submitting ... flags`、`Exception on submitting flags`、`Unknown checksystem response`、`Failed to reload config`。

---

## 16. 数据库、备份、导出、恢复和新比赛隔离

### 16.1 表结构

当前只有核心 `flags` 表：

| 字段 | 类型 / 含义 |
|---|---|
| `flag` | 文本主键，完整 Flag |
| `sploit` | 来源名 |
| `team` | 队伍名 |
| `time` | 首次入库 Unix 时间戳 |
| `status` | 英文状态字符串 |
| `checksystem_response` | 最近一次评分反馈/异常信息 |

包含来源、队伍、状态+时间及时间索引。没有用户表、任务表、客户端表、比赛轮次表和每次提交的历史明细表。

### 16.2 查看数据库数量与状态分布

项目根目录执行：

```bash
.venv/bin/python - <<'PY'
import sqlite3

db = sqlite3.connect('file:server/flags.sqlite?mode=ro', uri=True)
print('总数：', db.execute('SELECT COUNT(*) FROM flags').fetchone()[0])
for status, count in db.execute('SELECT status, COUNT(*) FROM flags GROUP BY status'):
    print(status, count)
db.close()
PY
```

使用自定义数据库路径时，替换路径。

### 16.3 用 SQLite 备份接口保存快照

```bash
mkdir -p backups
.venv/bin/python - <<'PY'
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import sqlite3

stamp = datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d-%H%M%S-%f')
target = Path('backups') / ('flags-' + stamp + '.sqlite')
source = sqlite3.connect('file:server/flags.sqlite?mode=ro', uri=True)
destination = sqlite3.connect(target)
try:
    source.backup(destination)
    result = destination.execute('PRAGMA integrity_check').fetchone()[0]
    assert result == 'ok', result
    print(target.resolve())
finally:
    destination.close()
    source.close()
PY
```

这比把正在写入的单个数据库文件随手复制更适合一致性快照。完整恢复还应保留对应比赛配置及协议改动。

### 16.4 导出 CSV

网页没有导出按钮，但可通过 Python 读取 SQLite 导出：

```bash
mkdir -p exports
.venv/bin/python - <<'PY'
import csv
import sqlite3

db = sqlite3.connect('file:server/flags.sqlite?mode=ro', uri=True)
cursor = db.execute('SELECT flag, sploit, team, time, status, checksystem_response FROM flags ORDER BY time DESC')
with open('exports/flags.csv', 'w', newline='', encoding='utf-8-sig') as f:
    writer = csv.writer(f)
    writer.writerow([column[0] for column in cursor.description])
    writer.writerows(cursor)
db.close()
print('exports/flags.csv')
PY
```

CSV 中保留数据库原始时间戳和英文状态。导出是运维脚本，不是已有网页功能；读取自定义数据库时也应调整路径。

### 16.5 恢复已有快照

1. 停止相关客户端和 Farm。
2. 选择正确的备份文件与对应配置。
3. 可以直接用 `FLAGS_DATABASE` 指向要继续使用的有效数据库副本。
4. 启动 Farm 后核对数量和状态，再恢复客户端。

不要在进程仍持有连接时直接替换或删除其正在使用的数据库文件。提交线程拥有长连接，路径上的文件被换掉并不意味着旧连接已切换。

### 16.6 开始新比赛

优先为新比赛使用新的配置与数据库路径，而不是在运行中清表。这样可以保留旧比赛记录、避免去重跨比赛干扰，并方便恢复。

仅删除数据库记录不等于重置客户端的内存去重集合；确实需要完整重置时也应重启相应客户端。

### 16.7 记录保留

已跳过的记录不会被自动删除。当前没有周期清理、归档计划、数据库容量配额或自动备份任务。

---

## 17. 排障清单和源码中的实际边界

### 17.1 网页打不开

依次检查：

```bash
cd /home/zhang/projects/DestructiveFarm
ss -ltnp 'sport = :5000'
curl -i http://127.0.0.1:5000/
```

- HTTP 401：通常说明服务已通，只是尚未提供正确 Basic 密码。
- 连接失败/HTTP 000：先检查进程、端口、地址，再考虑 WSL 网络层。
- 端口冲突：确认占用程序，或用 `PORT=5001`，并同步修改客户端 `-u`。
- 绑定 `127.0.0.1`：其他机器不会因为知道你的地址就自动连上。

### 17.2 页面空白、没有 Flag

按链路逐步确认：

1. 只启动服务端，不会自行产生 Flag。
2. 客户端是否连接正确的 `-u`？
3. 认证开启时是否传了 `--token`？
4. 脚本是否真的输出匹配正则的内容，且有换行和 flush？
5. 是否显示 `flags posted to the server`？
6. 网页是否选中了旧的筛选条件或错误页码？
7. 是否查看了另一端口、另一数据库的实例？
8. 是否刷新了数据，以及新增的下拉选项？

### 17.3 客户端提示 shebang / flush 校验失败

- Python 脚本首行加 `#!/usr/bin/env python3`，或明确指定 `--interpreter`。
- 输出使用 `print(..., flush=True)`。
- Windows 行尾或错误 shebang 也可能影响直接执行；明确指定解释器常有助于区分问题。

### 17.4 客户端出现 `ModuleNotFoundError`

看缺模块的是客户端启动阶段还是具体脚本输出。脚本的解释器未必是启动客户端的解释器；确认 `--interpreter`、激活环境、依赖安装位置。

### 17.5 `--interpreter 'python3 -u'` 找不到文件

解释器选项没有 shell 参数拆分。改为 `--interpreter python3` 或绝对路径。这个客户端已经设置 `PYTHONUNBUFFERED=1`。

### 17.6 一直排队，响应包含 Connection refused

常见原因是 `SYSTEM_HOST:SYSTEM_PORT` 没有评分系统监听。当前默认 `127.0.0.1:31337` 只代表“连接 Farm 所在机器的 31337”，不会自动运行模拟器或连接真实比赛。

核对协议、实际地址、端口、Token，以及服务端日志中的异常。

### 17.7 `Checksystem does not greet us`

TCP 已连接但问候不符合选定适配器。核对选用的 `ructf_tcp` / `forcad_tcp` 是否匹配，而不是只反复修改 Flag 格式。

### 17.8 `Unknown checksystem response`

反馈文案没有落入现有映射。查看原始反馈和当前比赛说明，再修改相应 `RESPONSES` 或适配器解析。新模块代码通常需要重启进程才能可靠加载。

### 17.9 网页正常，提交似乎永远没有动作

- 确认使用的是 `server.standalone` 入口。
- 检查是否有 `Starting submit loop` 日志。
- 查看后台线程异常堆栈。
- 检查 `SYSTEM_PROTOCOL` 是否拼错、模块是否存在、依赖是否安装。
- 检查必要配置项是否缺失或类型不正确。
- 修正配置/协议后重启 Farm，再确认真实提交动作。网页进程活着不等于后台提交线程活着。

当前没有专门的提交线程健康状态 API、心跳面板或自动拉起机制。

### 17.10 大量已拒绝

查看评分响应：过期、重复、自队、格式不对、鉴权错误、来源脚本提取了无效内容，都可能导致拒绝。演示脚本随机/固定输出并不保证比赛有效性。

### 17.11 大量已跳过

查看首次入库时间、本地寿命、每周期限额、提交耗时、评分系统可用性和未知反馈。单纯增大本地寿命不会让比赛本身已经过期的 Flag 重新有效。

### 17.12 超时比例很高

先手动测脚本耗时，再按第 10 节公式检查预算。可以减少单机目标数、分片、合理增加并发、调整周期，或改进脚本自身的超时与性能。

没有单独 `--timeout` 参数；也没有自动根据超时率调整并发的机制。

### 17.13 客户端断线后是否继续

- 第一次配置请求失败：该客户端通常结束，需要修复后重启。
- 已运行后的配置请求失败：沿用旧配置。
- 后续上传失败：保留内存队列，继续尝试。
- 客户端退出/崩溃：内存待发内容不持久保存。

这些不同情况不等于“网络恢复后所有东西都会自动恢复”。

### 17.14 配置改了没变化

- 是否正在使用 `CONFIG` 指向的另一个文件？
- 是否确实保存并改变了修改时间？
- 是否有重载失败日志？
- 客户端是否已进入下一周期？
- 网页是否只更新数据而未刷新初始化下拉选项？
- 改的是协议 Python 代码或模板代码，而不是配置数据？这类改动通常应重启服务。

### 17.15 数据库锁/写入异常

检查是否开了多套实例共用同一数据库、是否有外部程序长期占用写事务、文件目录是否可写，以及日志堆栈。SQLite 没有自动变成分布式数据库；增开服务进程也没有自动协调提交。

### 17.16 查不到刚才手动提交的文本

确认正则是否匹配、Flag 是否已存在、页面是否已选中“手动提交”、是否查看错误数据库。相同 Flag 以前若归属其他来源，本次手动提交不会改掉首次记录的来源。

### 17.17 浏览器时间与筛选时间对不上

服务端解析筛选时间，浏览器格式化表格时间。核对双方时区，不要只看网页出现了中文就假定时区也统一。

### 17.18 依赖与测试边界

当前依赖文件使用多个最低版本约束，没有锁定整个可重建环境。你这次安装的版本记录在 `artifacts/startup/requirements.lock.txt`；它是本地安装快照，不是完整的跨平台部署方案。

仓库中的 mock 和本地添加的浏览器/手册验证脚本用于验证特定行为，不等于覆盖全部生产场景。`tests/mock_sploits/spl_heavy.py` 会请求外部网站，不是纯本地演示的必需组件。

---

## 18. 已有功能、尚未实现的功能

### 18.1 已经具备

| 功能 | 使用入口 / 实际边界 |
|---|---|
| 多目标重复运行脚本 | 客户端读取同一份 `TEAMS` |
| 限制单客户端并发 | `--pool-size`，不是全队共享限制 |
| 自动计算实例超时并终止 | 周期 / 队伍数 / 并发公式 |
| 接收任意语言可执行程序 | 正确解释器、参数及权限由使用者准备 |
| stdout/stderr 按正则提取 Flag | 逐行读取，非真正多行流式协议 |
| 采集与上传并行 | 客户端上传线程，默认 5 秒 |
| 客户端内存去重 | 进程生命周期内有效 |
| 服务端持久去重 | `flag` 主键，首次来源保留 |
| 多成员集中汇总 | 共用 Farm URL，可加 API Token |
| 脚本来源别名 | `--alias` |
| 地址哈希分片 | `--distribute K/N`，静态分工 |
| 非逐队单实例模式 | `--not-per-team` |
| 暂时性错误重试 | 客户端上传和服务端提交分别处理 |
| 每周期提交数量控制 | `SUBMIT_FLAG_LIMIT` |
| 分组公平选取 | 按来源、队伍分组，不是严格 FIFO |
| 本地寿命到期跳过 | `FLAG_LIFETIME` |
| 四种评分系统适配器 | 与本次实际协议核对后使用 |
| 网页多条件查询 | AND 组合、子串搜索、时间段、状态 |
| 固定 30 条分页 | 按首次入库时间倒序 |
| 手动从文本提取入库 | 自动标记 `Manual` / `*` |
| HTTP Basic 页面认证 | 共享密码，没有成员角色 |
| 可选 API Token | 两个 `/api/` 路由 |
| 配置文件热重载 | 以配置文件修改时间为基础 |
| SQLite 单文件存储 | 无 MySQL/Redis 前置需求 |
| 自定义配置/数据库路径 | `CONFIG`、`FLAGS_DATABASE` |
| 自带模拟评分系统与脚本 | 用于演示和行为验证 |
| 当前本地中文网页 | 非完整多语言系统 |
| 本地虚拟环境启动脚本 | 不是原仓库全部部署能力 |

### 18.2 尚未内置，需要自己补充或另用工具

| 你可能期待的能力 | 当前实际情况 |
|---|---|
| 自动漏洞扫描、自动写可用脚本 | 没有；脚本由你提供 |
| 网页上传、编辑、版本化脚本 | 没有 |
| 网页启动/停止/暂停客户端 | 没有 |
| 自动把脚本分发到远程机器 | 没有 |
| 客户端在线清单、心跳和故障转移 | 没有 |
| 自动发现队伍、评分系统、Flag 格式 | 没有 |
| 自动排除本队或每脚本目标集 | 没有对应现成配置/参数 |
| 每服务独立生命周期、协议、配额 | 默认只有一份全局配置 |
| 多比赛工作区切换面板 | 没有；可用独立进程/文件隔离 |
| 脚本仓库、依赖自动安装 | 没有 |
| 容器运行脚本、资源沙箱 | 没有 |
| CPU/内存配额、完整子进程树管理 | 没有 |
| 自动调节并发、调度优先级 | 没有 |
| 运行一次后退出的客户端开关 | 没有 `--once` |
| 网页实时日志、终端或调试器 | 没有 |
| 页面定时刷新、WebSocket 推送 | 没有 |
| 成功率曲线、历史图表、排名/分数同步 | 没有；主要是筛选计数 |
| CSV/JSON 一键导出按钮 | 没有；可通过接口/数据库自行导出 |
| 删除、编辑 Flag、重新排队按钮 | 没有 |
| 每条 Flag 完整提交历史 | 没有；只保留最近响应 |
| 多来源归因与发现者列表 | 没有；主键去重保留首次来源 |
| 稳定磁盘客户端队列、断点恢复 | 没有 |
| 精确一次提交与绝对不丢不重保证 | 没有；异常时存在重复提交及内存丢失边界 |
| 通用真 Flag/密码学签名验证 | 没有；正则和特定过滤不是通用验证 |
| 自动识别评分系统任意反馈 | 没有；依赖适配器映射 |
| 自动获取真实剩余配额 | 没有 |
| 多实例共享限额、领导者选举 | 没有 |
| 多用户注册、角色权限、审计面板 | 没有 |
| 内置 HTTPS、反向代理、单点登录 | 没有相应部署配置 |
| webhook、消息机器人、邮件通知 | 没有 |
| 自动备份、清理归档、数据库迁移系统 | 没有 |
| Docker Compose、systemd 开箱配置、CI 工作流 | 当前仓库没有提供这些配置 |
| 轮次调度、攻击时间窗、每服务策略 | 没有现成策略管理器 |
| 提交线程健康面板与自动重启 | 没有 |
| 完整中文客户端和可切换多语言 | 没有；目前是本地网页汉化 |

“可以写代码扩展”与“现在已有该功能”应分开理解。本文的 CSV/备份脚本、独立演示配置就是操作方案，不代表网页已经有对应按钮。

---

## 19. 比赛前、中、后的操作清单

### 19.1 比赛前：管理员

1. 为这次比赛准备独立配置和数据库路径。
2. 填入真实队伍列表，并明确处理本队/不参与目标。
3. 核对 Flag 正则，不使用破坏完整返回值的捕获组。
4. 核对评分系统协议、地址、端口与队伍 Token。
5. 根据真实配额设置周期和每周期上限。
6. 设置网页密码和 Farm API 认证。
7. 确认后台提交线程正常启动，而不只是网页可打开。
8. 给成员分发 Farm URL、API Token 和脚本接口约定。
9. 用本地演示或单条受控测试验证完整链路。
10. 安排日志、进程管理、备份和时区。

### 19.2 比赛前：脚本作者

1. 在自己的解释器环境中装好脚本依赖。
2. 手动运行 `脚本 HOST`，确认功能与耗时。
3. 输出 Flag 时换行、flush。
4. 明确指定客户端 `-u`，必要时指定 `--token` 和 `--interpreter`。
5. 设定唯一/清晰的脚本别名。
6. 根据队伍数计算实例预算，再设并发和周期。
7. 如果使用分片，核对全部 K/N 分工是否有人运行。

### 19.3 比赛中

- 管理员观察队列、拒绝原因、过期数量以及真实提交日志。
- 成员观察脚本异常、提取数量、上传队列和累计超时比例。
- 网页查到的是入库结果，不是在线客户端列表。
- 修改配置后确认热重载和下一个客户端周期，必要时重启相关进程。
- 评分协议发生变化时，应修正适配器，而不是反复提交完全相同的终态记录。
- 定期做 SQLite 快照和配置备份。

### 19.4 比赛结束

1. 分别停止各客户端。
2. 确认需要保留的待发内容已入库。
3. 处理或观察剩余队列后停止 Farm。
4. 保存数据库、比赛配置、修改过的协议、脚本与日志。
5. 按需要导出记录复盘。
6. 下一场使用新的配置/数据库，不在旧数据上混跑。

---

## 20. 扩展入口、文件索引及实测说明

### 20.1 想扩展功能时改哪里

| 目的 | 主要位置 |
|---|---|
| 添加评分系统协议 | `server/protocols/新模块.py`，实现 `submit_flags(flags, config)` |
| 增加反馈识别 | 相应模块的 `RESPONSES` 或解析逻辑 |
| 改提交调度、批次与重试 | `server/submit_loop.py` |
| 加 API | `server/api.py` |
| 改网页查询和手动提交 | `server/views.py` |
| 改网页布局与文案 | `server/templates/index.html` |
| 加自动刷新、客户端交互 | `server/static/js/ui.js` |
| 改样式和响应式布局 | `server/static/css/style.css` |
| 改认证策略 | `server/auth.py` |
| 改数据库结构 | `server/schema.sql`、数据库访问代码；现有库需额外处理迁移 |
| 改脚本调度/参数/上传行为 | `client/start_sploit.py` |

新协议的返回契约是可迭代的 `SubmitResult(flag, status, checksystem_response)`，其中 status 来自 `FlagStatus`。要区分临时失败和永久拒绝，不应把所有异常都标为拒绝。

配置文件有热重载，但协议模块使用 Python 导入缓存；修改模块或前端模板后，重启服务再验证通常最清晰。当前已有的汉化回滚包在 `artifacts/i18n/`，这不是比赛数据备份。

### 20.2 关键源码和原始文档

- [项目说明](../../README.md)
- [原始服务端文档](../en/farm_server.md)
- [原始客户端文档](../en/farm_client.md)
- [原始脚本接口文档](../en/exploit_format.md)
- [原始 FAQ](../en/faq.md)
- [客户端实现](../../client/start_sploit.py)
- [脚本示例](../../client/spl_example.py)
- [配置文件](../../server/config.py)
- [API](../../server/api.py)
- [网页查询与手动提交](../../server/views.py)
- [认证](../../server/auth.py)
- [配置重载](../../server/reloader.py)
- [提交循环](../../server/submit_loop.py)
- [SQLite 访问](../../server/database.py)
- [数据库结构](../../server/schema.sql)
- [Flag 特定过滤](../../server/spam.py)
- [本地启动说明](../../LOCAL_START.md)

### 20.3 本次验证

除逐项核对源码和执行 `--help`、列出 Flask 实际路由外，本次还提供了独立验证脚本：

```bash
.venv/bin/python artifacts/manual/verify_manual.py
```

该验证只使用本机回环地址、临时配置和临时 SQLite；脚本仅打印演示字符串，主比赛配置和主数据库保持原样。它检查：

- 分片覆盖全部目标且互不重叠；非逐队模式无主机参数。
- 客户端去重保留首次来源。
- Basic 页面认证、中文页面与 API Token 拒绝/放行。
- API 配置不返回内置密码/Token 字段。
- 演示脚本 → 真实客户端上传 → 真实 Farm 提交 → 仓库模拟评分逻辑。
- 演示接受、拒绝状态及脚本别名/队伍归属。
- 相同 Flag 重投不更新首次来源和已记录状态。
- 手动文本提取及 `Manual` / `*` 元数据。
- 配置热重载与本地寿命超时转为 `SKIPPED`。

验证中为了立即覆盖寿命边界，临时配置专门把寿命设为负值；这仅是测试手段，正常配置应使用正值。

完整输出在 [手册验证记录](../../artifacts/manual/VERIFICATION.txt)。这是一组行为验证，不代表所有评分协议都已经对接真实比赛系统。

---

## 21. AWD 控制台二次开发

本次新增的 AWD 页面、接口、数据表、字段说明和验证命令见独立文档：[AWD 控制台二次开发说明](AWD_CONSOLE.md)。

控制台入口为首页 `/`。页面主体沿用源项目原始 Flag 查询和表格布局，顶部只放小尺寸的比赛、脚本、探活、目标和刷新按钮；对应表单默认隐藏，点击按钮后展开。当前实现支持轮次、EXP 导入与批量执行、fscan 探活与目标导入、Flag 自动入库、基于 EXP `--shell` 的交互式终端，以及不死马动作的本地演练记录。它仍不会部署持久化文件，也不会通过不死马建立远程 shell。

---

## 最后记住这七点

1. **网页管 Flag，不管远程脚本进程。**
2. **客户端运行脚本，服务端集中提交。**
3. **`-u` 是 Farm 地址，不是队伍地址或评分系统地址。**
4. **Flag 入库成功，不等于评分系统接受。**
5. **同一个 Flag 只保留一条，第一次入库的信息不会因重投而刷新。**
6. **页面不是实时仪表盘，要主动查询；配置下拉变化还可能需要整页刷新。**
7. **你要提供有效脚本和真实比赛配置；示例脚本、示例队伍和模拟器只负责演示链路。**
