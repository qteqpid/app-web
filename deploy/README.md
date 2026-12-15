# 当前作品站部署

作品首页为 https://qteqpid.cn/，目录 `/var/www/qteqpid-apps`；www 与 HTTP 入口跳转到 HTTPS 根域名。`qteqpid-cn.conf` 保存 2026-12-15 已在服务器启用的配置，证书由 Certbot webroot 续期，因此保留 HTTP 验证目录。

## 首次获取仓库（Workbench 终端）

先在本地提交并推送，服务器再获取。使用部分浅克隆和稀疏检出，不获取 APK 内容或历史版本：

```bash
sudo git clone --depth 1 --filter=blob:none --no-checkout https://github.com/qteqpid/app-web.git /opt/app-web
cd /opt/app-web
sudo git sparse-checkout init --cone
sudo git sparse-checkout set .well-known deploy browser-time-tracker goodnight-radio mac-desktop-buddy mini_icons screenshots tools
sudo git checkout
```

cone 模式会包含根目录文件；未选择 downloads 和 smth，因此不下载 APK。GitHub 支持 partial clone；若输出“不支持 filtering”，先停止排查，普通 sparse checkout 本身不能减少网络下载。已有 `/opt/app-web` 时先确认内容，不删除或覆盖已有目录。

## 每次网页更新

```bash
sudo bash /opt/app-web/deploy/update.sh
```

更新脚本会检查 main 分支和本地修改，并拒绝并发更新；存在本地改动或拉取失败时停止，不部署。脚本只发布根目录 HTML、sitemap 和约定的作品资源目录，备份到 `/var/backups/qteqpid-apps/`，逐文件原子替换、校验，首页最后发布。不删除线上已有文件，不发布 downloads、smth、Git 元数据或配置文件，不修改 Nginx。失败时可能已有部分文件更新，会打印备份位置。

回滚：将打印的 `.tar.gz` 解压回 `/var/www/qteqpid-apps/`；对应 `.new-files.txt` 记录本次新增文件，按需删除这些新增文件。静态页面更新无需重启 Nginx。

水木页面使用 [独立部署流程](../smth/DEPLOYMENT.md) 发布。健康检查与 Nginx 也是单独操作，不随网页自动部署。

## 基础设施更新

核对 `nginx -T` 中域名没有重复配置，确认两个域名证书已存在。备份 `/etc/nginx/conf.d/qteqpid-cn.conf` 后，将本目录同名文件复制到该位置。执行 `sudo nginx -t`，通过后才执行 `sudo systemctl reload nginx`；失败则恢复备份，不重载。

健康检查 `../smth/infra/qteqpid-web-healthcheck` 已改为检查 `.cn`。上传后安装至 `/usr/local/sbin/qteqpid-web-healthcheck`，保留可执行权限。先确认根域名证书和页面正常再启用，检查失败会重启 Nginx。

## 验证与保留项

```bash
curl --fail --head https://qteqpid.cn/
curl --head https://www.qteqpid.cn/
curl --fail https://qteqpid.cn/sitemap.xml
```

根域名应返回 200；www 返回 301，Location 指向根域名；作品站网站地图使用 `.cn`。不收录网页播放器 `/player`。

旧 `.xyz` 配置在 `../smth/nginx-pending.conf`，线上仍启用；修改前需核对证书和旧客户端兼容性，不覆盖当前 .cn 配置。`radio.qteqpid.xyz`、`telemetry.qteqpid.xyz` 是独立服务，测试中的旧域名用于验证兼容行为，不批量替换。

## 线上配置核对记录（2026-12-15）

- `/etc/nginx/conf.d/qteqpid-cn.conf` 与本目录同名配置功能一致，仅排版和注释不同。
- `/etc/nginx/conf.d/smth-cn.conf` 已按用户提供的线上内容原样保存为本目录 `smth-cn.conf`。
- `/etc/nginx/sites-enabled/smth-pending.conf` 与 `../smth/nginx-pending.conf` 除本地说明注释外一致，旧 `.xyz` 配置仍在线上启用。
- `smth-cn.conf` 包含 `/events` 到 `telemetry.qteqpid.xyz` 的独立代理，不随作品站域名迁移替换。
- `smth-cn.conf` 引用 `/etc/nginx/snippets/smth-topic-mappings.conf`，其源模板为 `../smth/topic-mappings/nginx-location.conf`，并依赖限流 zone 配置。线上 snippet 和 limits 文件尚未逐项比对，不宣称已同步；部署该站点前应保留这些现有依赖。

这些文件是各站点独立配置，不能将其中一份当成全站配置覆盖其他文件。本次仅同步到本地仓库，没有修改服务器。

## 下载包的发布渠道

`downloads/` 的安装包及下载页面通过 https://qteqpid.github.io/app-web/downloads/ 使用。它们保留在仓库并由 GitHub Pages 发布，不复制到本服务器。服务器保持 sparse checkout 排除 downloads，不需要每次下载 APK。更新脚本不提交、不推送，也不修改 Nginx。

首次获取新增的 update.sh 时，先在本地提交推送，然后在服务器执行：

```bash
cd /opt/app-web
sudo git pull --ff-only && sudo bash deploy/update.sh
```

之后每次只需执行上方的一条更新命令。网页部署备份路径由脚本打印；线上域名和重定向可按验证章节检查。

## 微软发布者域验证

公开文件 `.well-known/microsoft-identity-association.json` 由网页部署脚本单独允许发布；其他隐藏文件仍不发布。现有服务器的稀疏检出需要先执行 `sudo git sparse-checkout add .well-known`，再运行更新脚本。

访问 https://qteqpid.cn/.well-known/microsoft-identity-association.json 应返回 JSON。确认后在微软后台点击“验证并保存域”。该步骤只验证应用的发布者域，不等于完成 Partner Center 发布者验证。
