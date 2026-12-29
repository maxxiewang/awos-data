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

Python 3.9+ 标准库。从仓库根目录执行命令。采集与发送分进程，发送失败时可继续采集。当前用 JSON 样例代替微信操作，未连接真实机场或云服务。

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
- 发送失败保留数据，按 2 至 300 秒退避重试。持续出现 400、401、409 时需检查日志和配置。每个目标只启动一个发送进程。目前两端都不自动清理数据，需关注磁盘空间。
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

## 微信端接入计划

在 Mint 实机验证 X11、剪贴板文本和机场切换，校验机场、跑道、观测时次及表头后通过 shared.protocol.capture 和 Store.save 入队。无法确认归属时隔离样本，记录缺口。

## NAS 网页面板

在局域网访问 `http://NAS局域网IP:3084/`。与接收端共用容器、端口和 SQLite 库。更新镜像后重建容器，保留 ./state 挂载。首次启动会给既有记录建立时间索引，大库需预留时间和磁盘空间。

页面按机场和跑道分组，每页最多 120 条采集记录，按观测时间降序，同一时次按入库序号降序。图表与 CSV 展示当前页，时间为北京时间。页面默认 15 秒刷新一次，可暂停。10 分钟为界面提示阈值，缺测和超过此间隔的观测不连线。服务在线只代表查询成功。

免密时能连接端口的设备均可读取温度和提交观测。启用 NAS_TOKEN 后页面提示输入密钥。查询接口 GET /v1/dashboard 不返回剪贴板原文。请勿直接开放到公网。
