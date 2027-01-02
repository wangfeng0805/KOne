# KASI ONE 本地助手内测分发

## 站点与权限

同事使用浏览器信任的 HTTPS 工作台地址。调试可使用同机的 localhost 或 127.0.0.1，其他电脑通过局域网 HTTP 地址访问不满足要求。反向代理需保留工作台 API，电脑本身也要能验证站点的 HTTPS 证书。不要将助手端口开放到局域网。

安装包只在用户打开后的五分钟内接收配对请求。此时回环接口仅接受站点提议，不返回凭证，不能操作文件。由用户在本机核对协议、主机和端口。确认后随系统账号登录启动，仅接受该站点。浏览器登录、个人资料范围、选取文件和发送片段分别授权。更换站点需要退出原助手，重新打开安装包确认。

## 构建和发布

1. 在受信任的提交上运行 GitHub Actions 的 **Workspace installers**，或分别在 Windows x64、Apple 芯片 Mac、Intel Mac 的原生 Python 3.12 隔离环境中，从仓库根目录安装 `backend/runner/desktop-requirements.txt` 并运行 `python backend/scripts/build_workspace.py`。构建机需要 Tk，Mac 还需系统签名和磁盘镜像工具。终端用户无需开发工具。
2. 每个构建在打包后执行 GUI 初始化、文档解析、检索及站点隔离自检。下载对应提交的构建产物，核对归档摘要和目标架构。当前内测版 Mac 使用本机临时签名，Windows 未做发布者签名。正式分发前应完成 Windows 发布者签名和 Apple Developer ID 签名、公证，按公司策略验证。遇到拦截时请联系管理员，勿关闭系统防护。
3. 将审核通过的 `KasiOne-Setup.exe`、`KasiOne-AppleSilicon.dmg` 和 `KasiOne-Intel.dmg` 暂存到服务端受控目录，确认完整后移入 `DATA_DIR/workspace-installers/`。目录不接受用户上传。旧包留存用于回退。只显示已就绪的版本，缺包时页面提供重试。核对 `/api/workspace-device/installers` 清单，再逐个下载复核摘要。旧版开发用 pyz 接口保留。
4. 分别执行 KONE-REG-335 和 KONE-REG-336。记录系统安全策略、登录项是否生效、拒绝和接受站点后的结果、浏览器授权以及用户切换后的隔离情况。

## 停用与回退

先在工作台移除不再需要的授权。停止助手不会删除文件或授权索引。Windows 在任务管理器结束 KasiOne，在启动应用中禁用 KasiOne。当前用户安装位置为 `%LOCALAPPDATA%\KasiOne\KasiOne.exe`，登录项为当前用户 Run 下的 KasiOne。Mac 在活动监视器退出 KasiOne，在登录项中停用，程序位于 `~/Applications/KasiOne.app`，登录配置位于 `~/Library/LaunchAgents/com.kasione.workspace.plist`。卸载时由管理员核对后移除对应配置和应用。回退时替换分发目录中的安装包，用户退出当前版本后重新打开已核验的旧包。索引与原文件分开保留。
