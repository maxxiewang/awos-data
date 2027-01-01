# awos-data

Linux Mint 采集机场自观数据，NAS 保存全量原始记录和解析结果，香港服务器接收增量副本。报表与分析留在独立项目中。

## 当前可运行的部分

```text
collector enqueue → 本机 SQLite → collector send
                                        ↓ POST /v1/events
                                   server serve
                                        ↓ 提交后确认
                                   NAS SQLite ── server export → JSONL
                                        ↓
                                   server sync → HK HTTPS 接口（待接入）
```

Python 3.9+，NAS 服务端只用标准库，Linux 多机场识别使用 OpenCV 和 Pillow。从仓库根目录执行命令。正式入口在后台线程独立投递，发送失败时可继续采集。Linux 实机首次运行前需要校准。

## 本机演示

在同一个终端运行以下命令。示例使用临时目录和独立端口，避免模拟数据进入真实归档。

```bash
demo=$(mktemp -d)
unset NAS_TOKEN
export NAS_URL=http://127.0.0.1:18080/v1/events
python3 -m server serve --port 18080 --db "$demo/nas.db" &
nas_pid=$!
python3 -m collector --db "$demo/local.db" enqueue examples/sample.json
python3 -m collector --db "$demo/local.db" send &
sender_pid=$!
sleep 3
python3 -m server export --db "$demo/nas.db"
kill "$sender_pid" "$nas_pid"
```

离线测试用 `python3 -m unittest discover -v`，只访问本机回环地址。

## 数据约定

- 每次采集一组跑道。输入示例见 [sample.json](examples/sample.json)，协议校验见 [protocol.py](shared/protocol.py)。原文放在 raw，温度单位为摄氏度，缺测用 null。其他气象要素可在各测点追加字段。样例只含温度。
- observed_at 是页面 UTC 观测时间，collected_at 在创建事件时生成，received_at 由 NAS 单独记录。入队时生成 UUID，之后原样投递。单条上限 256 KiB。
- POST /v1/events 可选 Bearer 认证。首次写入返回 201，相同 ID 和内容重发返回 200，均须返回 `{"accepted":"原事件ID"}`。同 ID 不同内容返回 409。不同采集即使时次相同也保留，分析时按机场、跑道、时次选择所需版本。
- 发送失败保留数据，按 2 至 300 秒退避重试。持续出现 400、401、409 时需检查日志和配置。每个目标只启动一个发送进程。NAS 端保留全量数据。Linux 正式入口每小时清理已确认满 7 天的本地记录。
- NAS 的 sent_at 只表示香港端已确认。云端需要实现同一协议。首次启用同步会从未确认记录开始发送，切换到新目标不会自动重发已确认历史。

## NAS 部署

GitHub Actions 在 main 的服务端相关文件更新时构建 linux/amd64 镜像，测试通过后发布到 GHCR，标签为 latest 和完整提交 SHA。Python Alpine 基础层之上分别复制 shared 和 server，没有采集端、数据文件或 pip 安装层。

在 NAS 本地磁盘建专用目录，放入 compose.yaml 和 .env.example。以下命令都在该目录运行。新装时复制模板，已有 .env 请保留。

```sh
cp -n .env.example .env
chmod 600 .env
```

NAS_TOKEN 未设置或为空时，所有能访问端口的设备都能提交数据。请限制来源为采集机。将 NAS_BIND 改为 NAS 的局域网 IP，默认 127.0.0.1 只允许本机访问。默认端口 3084 可用 AWOS_PORT 修改。不要提交 .env 或分享令牌。

先按现有方式登录 GHCR 并预拉镜像。私有包需要有 read:packages 权限的账号。pull_policy 为 never，启动不会自动下载。若固定版本，将 .env 的 AWOS_TAG 和拉取命令中的 latest 一起改成完整提交 SHA。

```sh
docker pull --platform linux/amd64 ghcr.io/maxxiewang/awos-data:latest
docker compose up -d awos-server
docker compose ps
docker compose logs --tail 50 awos-server
```

访问 http://NAS局域网IP:3084/health 应返回 ok，表示数据库可读。如果启用认证，两端设置相同的 NAS_TOKEN。发送端设置 NAS_URL=http://NAS局域网IP:3084/v1/events。明文 HTTP 仅限可信隔离网络。长期部署建议用 HTTPS 反向代理并限制来源，避免将内置接收服务直接暴露到公网。

香港端就绪后再填写 HK_URL（完整 HTTPS 地址）和 HK_TOKEN。两个服务使用 Compose 默认网络，云端同步通过 HTTPS 直连。

```sh
docker compose --profile cloud up -d
docker compose --profile cloud down
```

## 存储、备份与导出

主库为 NAS 本地 ./state/awos.sqlite3，容器内 /state/awos.sqlite3。SQLite WAL 模式下同目录可能存在 -wal 和 -shm 文件。容器更新和 down 保留宿主机目录。请勿使用网络共享承载运行中的主库。若旧版本已有 data/nas.db，请先停旧服务并做 SQLite 一致性备份，确认新路径为空后再迁移，启动不会自动导入旧库。

events 每条记录有本地递增 seq、唯一事件 id、接收时间、完整 UTF-8 JSON 字节 payload，以及云端投递状态 sent_at、attempts、retry_at。一个采样一条，含 raw 原文和 stations 测点字典。按机场或日期的统计在导出后进行。NAS 不自动删除，云端确认只更新投递状态。默认未启用同步时 sent_at 为空。

```sh
docker compose exec -T awos-server python -m server backup
docker compose exec -T awos-server python -m server export --after 0 > observations.jsonl
```

backup 在线生成独立快照，校验后写入 ./state/backups/。建议用 NAS 计划任务定期执行，另存至独立存储并设置保留周期。恢复时先停止两个服务，完整移走原 state 目录，创建新 state，复制快照为 awos.sqlite3 再启动。不要混用新库和旧 WAL。导出包含原始文本，按 seq 升序。下一次 --after 填上次成功保存的最后一个 seq。

## Linux Mint 采集端

在专用 X11 图形会话的终端运行。保持微信独立网页窗口在前台、已解锁、完整显示网页和跑道栏。程序会占用鼠标键盘并覆盖剪贴板。无需 pip 依赖，Tk 用于剪贴板，Xlib 和 XTest 用于窗口、键盘与鼠标。

```sh
echo "$XDG_SESSION_TYPE"  # 需为 x11
sudo apt install python3 python3-tk libx11-6 libxtst6 python3-opencv python3-pil tesseract-ocr tesseract-ocr-eng
python3 -m collector parse examples/zuuu.txt
python3 -m collector probe
```

probe 启动后 5 秒内切换至微信并单击网页正文，原文保存在 data/probe-*.txt，仅本地验证。若窗口标题不同，可追加 --title '实际标题片段'。point、scan 也支持 --title 和 --delay 10。终端输出中有页面原文，勿提交私人信息。

### 标定与轮询

运行 `./verify-airports.sh` 自动生成八城配置。已有旧版坐标配置仍可使用，需重新验证才能启用自动布局识别。

### 手动启动连续采集

已完成八站自动验证的 Mint 笔记本可直接运行，无需重新标定或更新 NAS 镜像。

```sh
git pull --ff-only
./start.sh
```

- 在 XFCE X11 笔记本上，开盖并接通电源后启动。检测到合盖传感器、活动内屏 eDP-1、XFCE 合盖设置和所需命令时，启动日志会显示“合盖监控已启动”。采集期间临时将合盖交给 logind，并用 systemd-inhibit 阻止其处理合盖和空闲动作。每 2 秒检查一次，合盖且内屏输出关闭时按启动时的分辨率和刷新率恢复，每次合盖最多尝试 3 次。不会解锁桌面。拔掉电源后仍生效，移动电脑前请先停止采集。
- 开盖后按 Ctrl+C 停止，程序会恢复原 XFCE 合盖设置。强制断电或强杀进程可能跳过恢复，如果原值为 false，可用 `xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/logind-handle-lid-switch -s false` 恢复。用 `AWOS_LID=0 ./start.sh` 可跳过合盖监控和防休眠。
- 在 10 秒内切至微信自观详情页顶部，保持窗口完整可见且在前台。脚本会操作鼠标、键盘和剪贴板。切回终端按 Ctrl+C 停止。不要同时跑验证、单轮上传、旧的 scan 或 send。脚本用文件锁防止重复启动。
- 每轮按原八城顺序执行，广州只取指定两组，每轮结束立即开始下一轮。上海在当前列表不可见时先尝试 Ctrl+Home，再分批向上滚动（每批 10 格，最多 8 批），未命中则继续原有双向搜索。仍需两次 OCR 位置一致并确认画面稳定才点击。沿用 config.json 的 settle。旧命令 `python3 -m collector scan` 的 interval 仍只控制旧入口。
- 每组核对后先提交 data/collector.db，再唤醒后台上传线程。默认局域网直连 http://192.168.1.120:3084/v1/events，可用 NAS_URL、NAS_TOKEN 覆盖。启动即补发旧队列中带 runway_tabs 的八站记录，包括上传测试留下的真实待确认记录。未确认记录持续保留，Ctrl+C 时没有发完的下次启动继续发送。
- 在本地保留期内按机场、跑道组、UTC 观测时间查找最新版本。除采集时间与事件 ID 外，原文及解析结果均相同时跳过，有变化就另存一条。此规则仅用于正式连续入口。不会追溯删除 NAS 历史，无法补回没有采到的网页时次。
- 跑道缺失时记录缺口。单站异常等待 2 秒后重试一次，仍失败则标为未完成。自动模式使用当前窗口尺寸。采集中调整大小会中断本次定位，下一次识别时重新计算坐标。窗口失焦或画面无法识别时每 5 秒检查一次，后台继续投递。关闭窗口后重新打开微信自观详情页，按 Home 回到顶部并保持前台即可继续。登录过期需手动处理。手工坐标模式仍需原尺寸。
- logs/collector.log 仅记录启停、异常及每轮汇总，按天轮转，保留当前及最多 13 份历史日志。期间确认数可能含之前积压的记录，待确认数为轮末快照。正式运行只在内存中处理截图和 OCR 图像，不写入图片文件。需要查看详细识别过程时使用验证脚本。相同窗口等待原因只提示一次，连续投递失败每分钟最多提示一次。

数据包括原始剪贴板文本、UTC 时间、跑道标签、各测点的整张观测表和可识别的 M10 风值。站点按表头绑定，跑道名称按标签保存。/// 为 null，零为数字，P2000 等限定值保留文本，未标明单位的降雨量不自行换算。NAS 面板仅展示温度，完整字段通过 server export 读取。

## NAS 网页面板

在局域网访问 `http://NAS局域网IP:3084/`。与接收端共用容器、端口和 SQLite 库。更新镜像后重建容器，保留 ./state 挂载。首次启动会给既有记录建立时间索引，大库需预留时间和磁盘空间。

顶部八个城市按钮按采集顺序排列，默认上海。可直接收藏城市链接，例如 `http://NAS局域网IP:3084/#ZGSZ`。每座城市展示全部已有跑道组的最新温度、各自的观测时间和全部端点和有数据的 MID 曲线，默认近 1 小时，可切换近 30 分钟、2 小时或北京时间当天，共用时间轴和温度刻度。结算点按指定方向的首端 TDZ、末端 END 匹配，绿色实线显示结算点，同一跑道的端点用同色实线和虚线区分，悬停图例可高亮，点击切换显隐。北京 19/01 END、上海 35R/17L TDZ、青岛 16/34 END、广州和成都 02L/20R TDZ、武汉 04/22 TDZ、重庆 20R/02L END、深圳 16L/34R TDZ。日高按北京时间当天截至查询时的全部观测计算，热力表对比同点 5、10、15、30、60 分钟前的温度，红升蓝降。取目标时间前后 90 秒内最近的有效实测值，等距时取较早一条，缺测显示 —。点击温差可查看实际对照时间与读数。距结算点为本测点温度减去同一时次的结算点温度。升温比例的分母为全场最新时次具有 5 分钟对照值的有效测点数。变化提示仅描述观测，不代表预测。全场记录按观测时间降序，同一时次按入库序号降序，每页最多 120 条。CSV 导出当前页并包含跑道和测点名称。时间为北京时间。首页默认 15 秒刷新，查看历史分页时暂停，顶部趋势保留最新快照。10 分钟为界面提示阈值，缺测和超过此间隔的观测不连线。服务在线只代表查询成功。

从首页顶部进入独立的「升温动力」页面，也可收藏 `/momentum#ZGSZ`。页面按城市读取最近 5 小时的观测，以最新观测分钟为基准展示近 3 小时曲线。默认查看结算点，支持切换测点和 5、15、30、60 分钟窗口。变化量对比前一个等长窗口，分时记录固定每 15 分钟一段。全场中位数及升温比例仅统计同分钟有效速率。状态阈值为经验值，计算细节见页底。运行 `node --test tests/momentum.test.mjs` 验证速率与状态计算。

「短时气温预估」按接口查询时刻预测所选测点 10、20、30 分钟后的 AWOS 温度。实验参数为 15、30、60 分钟有效速率中位数的 60%，纳入观测延迟。按各时长近 3 小时回放的平均绝对误差选用趋势或维持原温，不足 20 次时维持原温。回放以观测、采集、接收时间三者最晚者为可用时间，目标前后 90 秒选最近实测，目标过后 10 分钟固定结果。接口仅保留各时次最新版本，回放无法完整还原修订前的预测。预测不代表 METAR 报文或当日最高温。

免密时能连接端口的设备均可读取温度和提交观测。启用 NAS_TOKEN 后页面提示输入密钥。查询接口 GET /v1/dashboard 不返回剪贴板原文。请勿直接开放到公网。

### 多测点观测只读接口

`GET /v1/observations?city=ZSQD&hours=6` 返回一个机场全部跑道的结构化观测。city 必填，使用四字母 ICAO 代码。hours 可省略，默认 6，支持 1 至 24 的整数。时间窗口按观测时次向前滚动，可以跨北京时间午夜。参数错误返回 400，无数据时返回 200 和空 rows。

```sh
curl -fsS --compressed -H "Authorization: Bearer $NAS_TOKEN"   'http://127.0.0.1:3084/v1/observations?city=ZSQD&hours=6'
```

沿用服务端 NAS_TOKEN。未设置时任何可达客户端都可读。公网转发建议仅放行所需 GET 路径并在代理层控制访问，避免向只读客户端分发可写的 NAS_TOKEN。

- 顶层包含 city、hours、start、end、rows，所有时刻均为 UTC。rows 按观测时间升序，同一跑道同一时刻只取最后入库版本。
- 每条记录有 runway、observed_at、collected_at、received_at、stations。stations 按实际跑道端名称及 MID 索引。缺测和旧记录缺少的字段返回 null，零值保留，P2000 等限定值保留字符串。接口不返回剪贴板原文或扩展字段。
- 风场 wind_m10、wind_2min、gust 各含 speed_mps 和 direction_deg。其余字段为 temperature_c、humidity_pct、qnh_hpa、cloud_base_m、optical_range_m、runway_visual_range_m、rain_1min、rain_24h。降雨量沿用采集端读数，不换算单位。

### 跑道历史回放

在跑道实测图例旁点击“历史回放”。默认查看北京时间昨天 12:00–14:00，若该区间没有记录则定位到结算点最高温附近，结算点缺测时使用全场最高温。橙点为当日首次达到结算点最高温的时刻。点击“最高温附近”查看峰值前 90 分钟至后 30 分钟，靠近日界时平移至当天范围内。

拖动主图或横滑触控板平移，双指缩放，拖动下方全天选区两端调整范围。方向键每次移动 15 分钟，配合 Shift 移动 1 小时。悬停查看、点击锁定时刻，再点击解除。热力表使用光标时刻及之前最近观测，超过 10 分钟标记过期，同一时刻才计算距结算点。点击表头上方的“测点温差”可收起表格放大主图。Esc 退出。回放展示已入库的最终记录，按观测时间排序，不模拟当时的数据到达延迟。

只读接口 `GET /v1/history?city=ZSPD&date=2026-12-31` 沿用 NAS_TOKEN 认证，按北京时间取单日数据，另外读取前 62 分钟供跨零点计算温差。当天数据为打开时的快照，再点“今天”重新读取。

### 可选的 Polylite 天气曲线

默认展示跑道实测。切到“模型预测”可查看北京时间当天的 METAR 与各模型，切到“综合对比”再叠加 AWOS 结算点。点击图例控制显隐。左上角的城市名和机场代码链接到 Polymarket 当日最高气温市场。

如果 NAS 已经给 awos-server 设置了 `POLYLITE_API_BASE_URL=http://next-app:3000` 并接入 `hermes-network`，只需更新 AWOS 镜像并重建该服务。使用仓库默认配置时，可以在已存在该网络的 NAS 上使用可选覆盖文件：

```sh
docker compose -f compose.yaml -f compose.polylite.yaml up -d awos-server
```

镜像策略为 never，需预先拉取或导入新版镜像。未配置地址时实测页面可独立运行。浏览器通过已有 NAS_TOKEN 认证访问 `/v1/weather?city=ZGSZ&source=nwp` 或 `source=metar`，仅由 AWOS 后端调用内网服务。模型缓存 300 秒，METAR 缓存 60 秒，按需请求。模型缺项或接口异常会在图表上方提示。只展示上游当前曲线，未加载历史预报快照。

## Mint 一键标定与验证

保持微信自观网页在前台可见，使用 `./verify.sh`（等价于 `python3 -m collector verify`）。10 秒内切到目标网页点击正文，按屏幕底部提示移动鼠标，轻按并松开左 Shift 保存每个点，标定时 Esc 取消。默认匹配标题“微信”和 WeChatAppEx 窗口类。会覆盖剪贴板。若系统快捷键占用左 Shift，请先调整输入法。

脚本读取当前机场的跑道标签，逐一标定和自动试采，最后回到原跑道。右上角机场选择按钮只记坐标，不进入机场列表。全部通过后生成单机场 config.json 和 data/verify-*.json 原文及解析结果，不入队、不上传。已有配置时新配置另存 data/verify-*.config.json。单机场标定仅用于诊断。正式运行前请完成下方八城验证。

## 单轮真实上传

完成标定后执行 `./upload-test.sh`。脚本读取 config.json，检查 NAS 健康状态，等待 10 秒后开始一轮采集，将本轮成功采集的记录（含原始文本）写入正式 NAS 库，并逐条核对确认。中途停止时已入队的本轮记录也会尝试上传。默认使用局域网 192.168.1.120:3084，可通过 NAS_URL 指定完整的 /v1/events 地址。脚本不读取验证文件或投递旧队列，未确认项保留给常驻 send 进程补发。

## 全自动机场验证（默认）

在 Mint 的 X11 会话中，关闭其他采集进程。使用浅色主题，微信详情页完整可见，程序会自动按 Home 回到详情页顶部。执行：

```sh
sudo apt install python3-opencv python3-pil tesseract-ocr tesseract-ocr-eng
./verify-airports.sh
```

广州 ZGGG 暂时只采 02L/20R 和 02R/20L。其余三组不搜索、不计缺口，原文仍保留全部标签。其余七站动态读取全部跑道。

八站自动验证通过后，运行 `./verify-airports.sh --benchmark 3` 连续计时三轮。倒计时内切到微信观测详情页。每轮包含回顶、找机场、切换、复制、解析和重试，不含启动倒计时、轮间休息、入库或上传。仅完整轮次参与平均、最快和最慢统计。测试不改配置。实际采集及 NAS 确认总耗时另见 `./upload-test.sh`（会写入 NAS）。

单站排查可运行 `./verify-airports.sh --only ZGSZ`，10 秒内切到任意观测详情页。脚本只验证深圳，不改配置、不入队、不上传。常规自动切换时会将点击前后的标签栏保存到 `data/tabs-ZGSZ-*/`，上半图圆圈标出计划点击位置，下半图显示切换后的状态。

采集范围固定在 collector/targets.py，依次为上海浦东 ZSPD、青岛胶东 ZSQD、北京首都 ZBAA、广州白云 ZGGG、深圳宝安 ZGSZ、武汉天河 ZHHH、重庆江北 ZUCK、成都双流 ZUUU。每次选站后先按 Home 回到详情页顶部，再定位跑道。切换跑道后也会回顶再复制。无需传入代码。旧的单机场或双机场配置需重新运行 ./verify-airports.sh 后才能正式扫描或试传。10 秒内切换到任意机场详情页后无需按键。脚本先检查当前屏幕，未命中时上海优先快速回顶，其他机场尝试 Home，之后下滚搜索，必要时反向搜索。每次选站实时用本机 Tesseract 识别括号内代码，连续两次位置一致且画面稳定才点击。自动模式不依赖机场行模板。OpenCV 定位正文和跑道，剪贴板复核机场代码和表头。气象观测值不经过 OCR。标签数量不一致时先按实际表头采集可见跑道，再尝试横向滚轮查找其他标签。同一轮同一机场的同一跑道组仅保留一次。网页未提供的观测不会补成零值。如果机场均可进入但部分跑道标签不可访问，脚本会逐项报告缺口，并保留已有八站配置。首次生成八站配置时会备份旧文件并保存可用配置，标明部分通过。仅本地验证，不入队、不上传。之后执行 ./upload-test.sh 使用该配置实际采一轮。

保持微信窗口尺寸和缩放不变，顶部蓝色标题栏和全部跑道标签需可见。若使用其他主题、换行、非括号格式，自动识别可能失败。手动备选方式如下。

## 旧版手工模板标定

先用 ./verify.sh 保存当前观测窗口和右上角机场按钮。暂停扫描并保持窗口尺寸与页面缩放。执行 ./verify-airports.sh --manual，同样只验证固定八城。

10 秒内切到微信观测正文。程序打开选择页并按 Home。按提示用鼠标滚轮自由滚动，确保机场整行完整可见。等页面停稳后把鼠标移到括号内四字机场代码的文字上，轻按左 Shift。脚本在本机截取该行的机场名称和代码文字作为模板并点击。每次进入机场详情后等表格完整显示，将鼠标移至表格中不带链接的空白位置，轻按左 Shift 标定正文焦点。若提示标定跑道，按提示悬停标签并轻按左 Shift。标定时按 Esc 退出。自动回放期间请勿干预，切走窗口会中止。

模板以 PNG 存在本地 config.json 的 airport_templates 中，不保存全屏截图，不随气象数据发送。保持窗口完整可见、无遮挡，沿用浅色主题、字号和缩放。回放每次小幅滚动后做图像匹配，连续两帧匹配位置一致才点击。列表不再变化、搜索达到上限或候选过于相似会停止。选站后仍由剪贴板校验 ICAO 和表头。回放为本地验证，不入队、不上传。每次选机场均从 Home 开始，核对机场和每组跑道。成功后替换 config.json 中的目标机场列表，旧文件备份在 data/config-before-airports-*.json。失焦或选错时原配置保留。若要实际上传一轮，请回到观测页并运行 ./upload-test.sh。

切换机场或跑道后，脚本最多尝试复制 5 次。机场标定时在首次复制前按浮窗提示确认正文。若已进入目标机场观测页，将鼠标移到表格内不会触发跳转的空白位置，轻按左 Shift，脚本将点击此处重新获取焦点。若仍在列表，按 Esc 中止。全部回放通过后才保存正文焦点坐标，之后每次读取该机场或跑道前都会点击该位置，两次复制超时后再点击一次。失去窗口焦点会立即停止。
