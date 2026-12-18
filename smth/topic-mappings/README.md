# 帖子 ID 映射服务

入口：`https://smth.qteqpid.cn/api/topic-mappings/`，复用该域名现有的 HTTPS 服务器，不改官网页面和证书。Python 3 标准库 + SQLite，无第三方运行依赖。

## 部署

将程序包 `smth-topic-mappings.tar.gz` 和私有签名文件 `smth-topic-mappings.env` 分别上传到官网 ECS 的 `/tmp/`，在 Workbench 执行：

```bash
mkdir -p /tmp/smth-topic-mappings
tar -xzf /tmp/smth-topic-mappings.tar.gz -C /tmp/smth-topic-mappings
sudo bash /tmp/smth-topic-mappings/install.sh /tmp/smth-topic-mappings.env
```

脚本自动从 `nginx -T` 查找唯一的 `smth.qteqpid.cn` HTTPS 配置，备份后插入单独的 API location；找不到或存在歧义时停止。安装独立 systemd 服务，只监听 `127.0.0.1:8766`。先检查 Nginx 配置、服务健康，再 reload。健康检查依次检查本机服务、本机 HTTPS/SNI 路由（固定连接 127.0.0.1）和公网路由；每层最多尝试 20 次，容忍服务启动及旧 Nginx worker 的短暂失败，每次均核对签名配置已就绪。失败会尝试恢复：先停止新服务，再还原文件，并恢复之前的启用/运行状态。数据库留在 `/var/lib/smth-topic-mappings/mappings.sqlite`，升级时不覆盖，已有数据库会用 SQLite backup 备份到 `/var/backups/smth-topic-mappings/`。

部署包只含源码和公开配置，不含密钥；私有环境文件不能放进公共仓库或公开下载目录。脚本需 Ubuntu/systemd、已安装的 Nginx、Python 3、curl。脚本会自动新建专用系统用户 `smth-mappings`，设置只读程序目录及单独可写数据目录。

安装前校验密钥配置，不执行上传文件中的 shell 内容。密钥保存到 root 独有的 `/etc/smth-topic-mappings/report.env`（0600），由 systemd 注入；备份目录为 0700。后续升级省略环境文件参数时复用已安装密钥；首次部署必须提供。代码、密钥和服务配置一起备份，失败会一起尝试回滚，已有数据库不覆盖。

确认公网 `/api/topic-mappings/health` 返回 `ok=true`、`reportSigningConfigured=true` 后，再发布 app-config 仓库的 `smth.json`。只构建 App 不会发布配置或服务。确认成功后可删除 ECS `/tmp/` 下的私有环境文件，并在安全位置保留备份。

## 协议

- `GET sync`：返回最近 10000 条，按 sequence 升序，`cursor` 为数据库最大 sequence，`reset=true`。
- `GET sync?after=7`：返回大于游标的前 1000 条；`hasMore=true` 则继续请求。数据库恢复导致客户端游标超过服务器最大值时返回初始快照。
- `GET lookup?board=Test&wapID=123456`，或 `GET lookup?board=Test&webID=42`：返回 `{"item":记录或null}`，两个 ID 只能填一个。
- `POST report`：必须携带 HMAC 签名，JSON 仅允许 `board`、`wapID`、`webID`，成功返回 `{"item":记录}`。重复上报需重新签名并生成新 nonce，返回原记录；任一方向冲突返回 HTTP 409，原记录不变。
- `GET health`：进程健康检查，不计入客户端正常阅读路径。

记录示例：`{"sequence":7,"board":"test","wapID":"123456","webID":42}`。board 为小写英文版名，WAP ID 支持数字或 32 位十六进制，WEB ID 为正整数。

同步游标仅由 sync 推进，精确查询和上报返回的 sequence 不推进游标，避免遗漏未下载的中间记录。服务端默认持续保存映射，可用下方维护脚本手动清理。客户端分开保存本机已验证缓存和共享缓存，本机已验证缓存仍优先，每条有效期 30 天。本机验证结果只写本机缓存并排队上报，上报成功仅移除待上报项，不重复写共享缓存；共享缓存只接收服务器全量/增量同步和单条 lookup 命中结果，双向去重并拒绝冲突，没有 10000 条总量上限。首次/每日全量快照最多返回 10000 条并替换共享缓存，期间的增量和 lookup 结果全部保留至下次成功全量替换。

双端同步时机由客户端控制：首次启动或没有同步游标时请求最近 10000 条快照，成功时间随游标一起持久化。随后每次启动/回前台请求增量；距上次成功快照满 24 小时后，在下一次启动/回前台刷新一次快照，不设后台定时任务，也不在午夜重复刷新。原有 5 分钟同步间隔已移除，同一时刻的同步请求仍合并。

增量每页最多 1000 条，`hasMore=true` 时继续，单次前台同步最多请求 10 页，剩余内容下次续传。空快照会保存游标 0，下次正常请求 `after=0`；没有新增记录时增量返回空列表。失败保留缓存和游标，至少退避 30 秒后允许下一次前台重试，失败不计入当天成功快照。数据库恢复导致游标超出服务器最大值时，服务端仍返回恢复快照；接口地址变化或缓存损坏也允许重新初始化，这些是每日快照频率的恢复例外。

## 共享在线人数

`GET /api/cache?key=board-online:v1:familylife` 命中时返回 `{"value":{"current":1,"peakLabel":"[最高3408人]"}}`，响应头 `Cache-Control: private, max-age=N` 提供剩余秒数。未命中或已过期返回 HTTP 404 和 `{"hit":false}`。

`POST /api/cache` 接收 `key`、`value` 和秒数 `ttl`。TTL 最长 600 秒。成功写入返回 `{"stored":true}`，已有同键数据时覆盖旧值，并从本次写入按传入的 TTL 重新计算过期时间。写请求沿用映射服务签名，签名原文的请求路径使用 `/api/cache`。使用同一部署脚本更新服务和 Nginx 转发，数据库继续沿用现有路径。

## 共享 WEB 十大

WEB 十大使用 `web-top10:v1`。其 `value` 为 `{"topics":[...]}`，按官网排序保存主榜和分区的卡片。单条包含 `board`、`boardTitle`、数字 `id`、`title`、`replyCount`、`hasAttachment`，可选 `section`、`author`、`preview`、Unix 毫秒 `createdAt`。省略 `section` 表示主榜。读取、覆盖写入和过期规则与在线人数一致。

十大写请求上限为 128 KiB，在线人数为 1 KiB。共享榜单包含官网返回的各个版面，公开 GET 可读取卡片字段。客户端在 WEB 已登录时优先使用此缓存。WEB 来源失败时，客户端继续用 WAP 兜底。

## 上报签名与构建配置

仅上报接口签名，查询和同步保持公开。签名头：

- `X-SMTH-Key-ID`：密钥标识。
- `X-SMTH-Timestamp`：Unix 秒。
- `X-SMTH-Nonce`：每次请求重新生成的 32 位小写十六进制随机数。
- `X-SMTH-Signature`：HMAC-SHA256 结果的 64 位小写十六进制。

密钥为随机 32 字节，配置为 64 位 hex，签名前解码为原始字节。签名原文为以下 7 行 UTF-8，以换行连接，末尾无额外换行：

```text
SMTH-MAPPING-HMAC-V1
{keyID}
POST
/api/topic-mappings/report
{timestamp}
{nonce}
{SHA256(实际发送的原始正文 bytes) 的小写 hex}
```

服务端不重新编码 JSON，直接校验收到的正文；时间容差为 ±300 秒，拒绝缺失、重复或无效签名头。通过验签后原子占用 `(keyID, nonce)`，SQLite 持久化防重放，服务重启后仍有效，过期记录在后续上报时清理。服务器和手机需保持正常时间同步。

在本机仓库根目录执行以下命令可首次生成或恢复两端构建配置；重复执行复用原密钥，不自动轮换，不覆盖不一致的客户端配置：

```bash
python3 smth/topic-mappings/prepare_signing.py \
  --ios-root ../smth_ios \
  --android-root ../smth_android \
  --export-env /tmp/smth-topic-mappings.env
```

私有文件均以 0600 写入，并被 Git 忽略：

- 服务端密钥原件：`smth/topic-mappings/.local/report.env`。
- iOS：`Config/TopicMapping.local.xcconfig`，通过 `Config/TopicMapping.xcconfig` 注入 Info.plist。
- Android：`topic-mapping.local.properties`，构建时注入 BuildConfig。
- 手工部署副本：`/tmp/smth-topic-mappings.env`。

新电脑或 CI 需从安全备份提供同一套私有配置。缺少客户端密钥时仍能构建、阅读、查询和同步，只保留上报队列，不发送匿名请求。`smth.json` 只配置接口地址，不能存放签名密钥。

服务端环境变量 `SMTH_TOPIC_MAPPING_REPORT_KEYS` 是 `{keyID: secretHex}` 的 JSON，支持同时接受最多 8 把密钥以便轮换。先部署新旧双密钥配置，再让新版 App 使用新 keyID；旧版本仍在使用时保留旧密钥。没有服务端密钥时，读取服务仍启动，上报返回 503；生产安装脚本会提前拒绝缺失配置。

## 容错与写入边界

客户端命中共享映射后直接使用，不再为了该映射请求水木校验。首次搜索依然执行原同帖校验，只有通过后才异步上报。服务端不访问水木，不接收标题、作者、正文、Cookie 或密码。

此接口接收客户端确认的记录，通过共享 HMAC 密钥限制任意匿名写入；Nginx 做 IP 限流、连接数与请求体限制，数据库做格式检查、双向唯一和禁止覆盖。服务端不执行同帖业务校验。App 内密钥仍可能被提取，HMAC 不能绝对证明数据真实，也不是独立设备身份认证。冲突不会自动取代已有记录；管理员核实错误后需停服务、备份数据库再处理，客户端缓存需相应失效。

服务挂掉、超时、429、无效 JSON 均只使共享查询失效，随后走 App 原有的 WEB/WAP 搜索。单条查询约 1.5 秒超时，失败至少退避 30 秒；全量同步/上报不阻塞主线程。失败上报最多保留 100 条，后续前台同步重试，成功和 409 均结束该条重试。

上报返回 401/403 时只让上报暂停 5 分钟，保留队列；查询、同步和正常阅读继续，不因验签失败触发全局查询退避。每次重试重新生成时间戳和 nonce。

`smth.json` 的 `topicMappingBaseURL` 是 HTTPS 根地址；设为 null/空串可关闭远程操作，本机已有映射仍可用。配置请求失败保留上次配置。

## 检查与维护

```bash
systemctl status smth-topic-mappings --no-pager
journalctl -u smth-topic-mappings -n 50 --no-pager
curl -fsS https://smth.qteqpid.cn/api/topic-mappings/health
```

关闭共享服务前先将配置设为 null；客户端即使还没收到新配置，也会超时回退。服务端不记录 ID 查询串和上报内容；Nginx 的现有 access log 策略由官网管理。

本地验证：`python3 -m unittest discover -s smth/topic-mappings -v`。

## 查询记录总数

`count_topic_mappings.py` 只读统计 `mappings` 表的实际记录数，不包括签名防重放记录。这是可单独上传运行的脚本，仅依赖 Python 3 标准库，无需安装删除脚本。可在线查询，无需重启服务。

新版部署会同时安装两个脚本。已有服务只需将查询脚本上传到 `/tmp/` 后执行：

```bash
sudo install -m 644 /tmp/count_topic_mappings.py /opt/smth-topic-mappings/count_topic_mappings.py
sudo -u smth-mappings python3 /opt/smth-topic-mappings/count_topic_mappings.py
```

输出示例：`当前共有 12345 条帖子 ID 映射记录。` 默认数据库为 `/var/lib/smth-topic-mappings/mappings.sqlite`，自定义路径使用 `--database /绝对路径/mappings.sqlite`。路径错误不会新建数据库；删除前后分别执行即可核对剩余条数。服务持续接收新上报时，条数也可能随之增加。

## 手动清理最老记录

独立脚本 `prune_topic_mappings.py` 仅使用 Python 3 标准库。新版部署会安装到 `/opt/smth-topic-mappings/`；已有服务也可只上传这一文件到 `/tmp/`，然后安装，不需要重新部署服务：

```bash
sudo install -m 644 /tmp/prune_topic_mappings.py /opt/smth-topic-mappings/prune_topic_mappings.py
```

默认数据库为 `/var/lib/smth-topic-mappings/mappings.sqlite`，按 `sequence` 升序删除最早入库的 N 条。先预览删除最老 1000 条的结果：

```bash
sudo -u smth-mappings python3 /opt/smth-topic-mappings/prune_topic_mappings.py 1000 --dry-run
```

实际删除并压缩数据库、尝试收缩 WAL 日志：

```bash
sudo -u smth-mappings python3 /opt/smth-topic-mappings/prune_topic_mappings.py 1000 --vacuum
```

将 `1000` 换成需要的条数，超过现存数量时删除全部。普通删除为一个事务，可在线执行；加 `--vacuum` 后可能短暂占用写锁，建议在低峰执行。省略 `--vacuum` 时释放的页供后续写入复用，文件通常不会立即缩小；脚本会显示数据库及日志文件的前后占用。

压缩失败时删除可能已提交，脚本会明确提示。此时仅重试压缩，避免再次删除 N 条：

```bash
sudo -u smth-mappings python3 /opt/smth-topic-mappings/prune_topic_mappings.py --vacuum-only
```

自定义数据库使用 `--database /绝对路径/mappings.sqlite`。脚本以现有文件模式打开并检查表结构，路径错误时不会新建数据库。写操作需由数据库所有者执行，避免 root 创建的日志文件影响服务账户后续写入。

清理仅删除服务器的历史映射，防重放记录和自增序号会保留，已有记录不重新编号。清空全部映射时客户端可走现有快照重置恢复；下次上报仍使用更大的自增序号。手机已有的有效映射可继续使用，服务端缺失时仍可回退原搜索并重新上报。
