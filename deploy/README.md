# 当前作品站部署

作品首页为 https://qteqpid.cn/，目录 `/var/www/qteqpid-apps`；www 与 HTTP 入口跳转到 HTTPS 根域名。`qteqpid-cn.conf` 保存 2026-12-15 已在服务器启用的配置，证书由 Certbot webroot 续期，因此保留 HTTP 验证目录。

## 网页更新

先提交推送仓库，再在 Workbench 更新服务器仓库。备份线上同名文件到 `/var/backups/`，从更新后的源码将 `index.html`、`sitemap.xml`、`browser-time-tracker/index.html`、`mac-desktop-buddy/index.html`、`goodnight-radio/index.html` 按相对目录复制到 `/var/www/qteqpid-apps/`。不要将整个 Git 仓库复制到网站目录。静态页面更新无需重启 Nginx。

水木页面 `smth/index.html` 使用 [独立部署流程](../smth/DEPLOYMENT.md) 发布。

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
