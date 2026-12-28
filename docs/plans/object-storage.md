# KOne 私有文件存储

普通用户继续在 PRD、知识中心、用例、提意见和任务评价页面操作。遇到图片无法保存，请保留原图，在「系统操作指引」搜索「图片存储」。管理员可以用下面的步骤核对配置、备份或更换存储服务。

## 本地运行

本机使用开源 [Garage](https://garagehq.deuxfleurs.fr/documentation/quick-start/) 2.6.0，通过 Homebrew 服务随当前用户登录启动。S3 只监听本机 3900，节点通信只监听本机 3901。未开放公开网站或管理接口。单节点只有一个副本，适合本机试用。正式环境应安排独立备份、冗余和恢复演练。

在本机终端检查服务。节点状态和桶信息只供本机运维查看，避免将输出粘贴到工单。

```sh
export GARAGE_CONFIG_FILE="$(brew --prefix)/etc/garage/config.toml"
brew services info garage
garage status
garage bucket info kone-images
```

若服务已停止，运行 `brew services start garage`。修改 Garage 配置后运行 `brew services restart garage`。本机数据和元数据分别位于 `~/.local/share/kasione/garage/data` 和 `~/.local/share/kasione/garage/meta`，均在代码仓库外。不要直接在这两个目录增删文件。

### 在另一台 Mac 初始化

仅对新节点执行一次。安装 `brew install garage`。在上面的配置路径创建仅当前用户可读写的文件，目录权限用 700，文件权限用 600。将下列路径替换为绝对路径，使用独立随机生成的 32 字节密钥的 64 位十六进制表示替换占位符。不要复用或提交密钥。

```toml
metadata_dir = "/absolute/private/path/garage/meta"
data_dir = "/absolute/private/path/garage/data"
db_engine = "sqlite"
replication_factor = 1
rpc_bind_addr = "127.0.0.1:3901"
rpc_public_addr = "127.0.0.1:3901"
rpc_secret = "<替换为独立随机密钥>"

[s3_api]
s3_region = "garage"
api_bind_addr = "127.0.0.1:3900"
```

创建上述两个私有目录后，启动服务。以下布局命令仅适用于尚未分配角色的新集群。10 GB 是分配权重，仍需监控实际磁盘空间。

```sh
export GARAGE_CONFIG_FILE="$(brew --prefix)/etc/garage/config.toml"
brew services start garage
garage layout assign -z local -c 10GB "$(garage node id 2>/dev/null | cut -d@ -f1)"
garage layout apply --version 1
garage bucket create kone-images
garage key create kone-app >/dev/null
garage bucket allow --read --write --key kone-app kone-images
```

只授予应用账号指定私有桶的读写权限，读写包括清理已删除的图片。不要授予桶管理权限。通过受保护的本地配置工具直接接收 `garage key info --key-id kone-app` 和 `garage key info --secret-key kone-app` 的输出，避免在终端或日志显示明文。

## KOne 配置与检查

安装 `backend/requirements.txt` 中的依赖。参考仓库根目录的 `.env.example`，将配置写入权限为 600 的本地 `.env` 或通过部署环境注入。若另有 `backend/.env` 或同名进程变量，检查是否覆盖了根目录配置。

| 配置 | 本地取值或要求 |
| --- | --- |
| `OBJECT_STORAGE_BACKEND` | 本机已启用 `s3`。未经配置的其他安装默认使用 `database` |
| `OBJECT_STORAGE_ENDPOINT` | `http://127.0.0.1:3900`。非本机地址使用 HTTPS，不含桶名、路径、凭据和查询参数 |
| `OBJECT_STORAGE_BUCKET` | `kone-images` |
| `OBJECT_STORAGE_REGION` | `garage`，应与服务签名区域相同 |
| `OBJECT_STORAGE_ADDRESSING_STYLE` | 本机用 `path`。其他服务按要求选择 `path`、`virtual` 或 `auto` |
| `OBJECT_STORAGE_ACCESS_KEY`、`OBJECT_STORAGE_SECRET_KEY` | 应用账号标识和密钥。应用仅使用显式配置，密钥轮换后重启后端 |

修改后重启 KOne 后端，启动时为三张图片表和附件表补充可空的 `object_key` 列，为归档表添加 `object_manifest` 列并创建清理队列。应用健康检查不包含桶可用性。以下只读检查从仓库根目录运行，不上传文件。若目标账号不允许查询桶信息，请另用已授权账号从原业务页面核验已存图片。

```sh
cd backend
../.venv/bin/python - <<'PY'
from app.config import settings
from app.services import object_storage
assert settings.OBJECT_STORAGE_BACKEND == 's3'
response = object_storage._client().head_bucket(Bucket=settings.OBJECT_STORAGE_BUCKET)
print(response['ResponseMetadata']['HTTPStatusCode'])
PY
../.venv/bin/python scripts/migrate_objects.py
```

## 备份、恢复与故障处理

- 新增的 PRD 插图、流程图图片、评论图、Figma 冻结快照、从归档复制到 PRD 的配图、意见截图和任务评价截图使用私有桶。数据库保留权限、业务关联、媒体类型和对象键。归档原件、文内本地配图及普通附件也使用私有桶。正文和 Mermaid 源码仍按原方式保存。已有文件需另行执行[历史文件迁移](legacy-objects.md)。未迁移的记录仍从原位置读取。
- KOne 核验业务权限后读取对象，并按键中的 SHA-256 核对内容。应用只通过原有业务接口提供下载和预览。遇到 503，先检查本机服务、磁盘、桶名、凭据、签名区域及文件完整性。恢复前保留待提交内容，不要改成 `database` 试图找回已存入桶的图片。
- 删除或替换文件时，数据库提交后才清理旧对象。回滚时尝试清理本次上传，失败会记录到 `pending_image_deletes`。服务启动、图片删除提交后和每小时按当前端点与桶重试，每轮最多 50 条。若服务在上传后异常退出、网络超时或数据库也不可用，桶中可能残留无引用的文件。备份并对照全部引用后再人工处理，勿设置会误删历史版本的过期规则。
- 备份时暂停应用写入，等待任务完成，备份数据库、附件和归档。单机冷备还应停止 Garage，一起备份元数据、数据目录和受保护的配置，再启动 Garage 和应用。将加密备份保存在另一台设备上。在隔离环境按同一时间点恢复并检查数据库旧图、新图、历史版本、未授权访问和清理队列。
- 正式迁移见[跨桶复制、校验与回退](object-migration.md)。先在目标服务验证读写、权限和条件写入，再切换所有后端实例。保留原对象键后，PRD 正文与页面地址无需修改。
