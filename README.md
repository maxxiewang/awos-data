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
export NAS_TOKEN=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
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
- POST /v1/events 使用 Bearer 认证。首次写入返回 201，相同 ID 和内容重发返回 200，均须返回 `{"accepted":"原事件ID"}`。同 ID 不同内容返回 409。不同采集即使时次相同也保留，分析时按机场、跑道、时次选择所需版本。
- 发送失败保留数据，按 2 至 300 秒退避重试。持续出现 400、401、409 时需检查日志和配置。每个目标只启动一个发送进程。目前两端都不自动清理数据，需关注磁盘空间。
- NAS 的 sent_at 只表示香港端已确认。云端需要实现同一协议。首次启用同步会从未确认记录开始发送，切换到新目标不会自动重发已确认历史。

## NAS 部署草案

在 NAS 本地磁盘上运行，避免通过网络共享直接挂载 SQLite。两个 NAS 进程共享 data/nas.db。创建未纳入 Git 的 .env，设置随机 NAS_TOKEN 和 NAS_BIND（NAS 局域网 IP，默认仅本机）。Linux 发送端环境变量设为相同 NAS_TOKEN 和完整 NAS_URL。内置 HTTP 服务用于受控网络验证，明文 HTTP 会暴露令牌和数据，长期部署建议通过 HTTPS 反向代理并限制来源。不要直接暴露到公网。

```bash
docker compose up -d --build nas
docker compose logs -f nas
docker compose exec -T nas python -m server export --after 0 > observations.jsonl
docker compose down
```

导出按 NAS 序号升序，下一次将 --after 改为已保存的最后一个 seq。导出包含原文，请保存在私有目录。定期使用 SQLite 在线备份，避免仅复制运行中的主库文件。

香港接口就绪后再设置 HK_URL（完整 HTTPS 地址）和独立 HK_TOKEN，运行 `docker compose --profile cloud up -d --build`，停止用 `docker compose --profile cloud down`。

## 微信端接入计划

1. 在 Mint 实机确认 X11 会话、窗口标题和剪贴板原文格式。先标定两个机场及跑道，记录切换前后的文本。
2. 实现窗口激活、切换、等候剪贴板更新和解析。校验机场、跑道、时次、表头与测点对应关系。无法确认归属时隔离样本，记录缺口。
3. 通过 shared.protocol.capture 和 Store.save 入队。用真实样本做回归测试，测量整轮耗时再决定轮询间隔。
4. 验证桌面会话启动、掉线恢复和本地已确认记录清理。NAS 长期保留全量记录。
