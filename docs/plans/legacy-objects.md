# 将 KOne 本地原件和历史图片迁入私有对象存储

迁移工具适用于**本地磁盘或数据库到已配置的私有桶**。两个 S3 兼容服务之间的转移使用[跨桶复制工具](object-migration.md)。应用配置和备份见[私有文件存储](object-storage.md)。

## 范围与权限

- `feature_prd_images`、`support_images` 和 `rating_images` 中尚无对象键的旧图片保留数据库原值。迁移后优先读取对象。页面继续验证文档权限、库归属、反馈作者及任务归属。
- `archive_documents` 按归档记录迁移 `local_path` 指向的原件和正文引用的本地配图。归档清单的空字符串键对应原件，配图以规范化的相对路径匹配。如果旧导入只留存 Markdown，迁移只能复制这份 Markdown。新上传归档的原始文件可随清单的 `:upload` 项一起保留。不会扫描文档旁的无关文件，下载外部图片或为原件开通新的下载地址。
- `attachments` 包含用例附件、步骤文件、任务资料和待关联上传。同一路径可能关联多条记录，每条记录使用独立的对象键。删除一条记录不会影响另一条的对象。未关联文件仍仅上传者可见，已有用例仍按原规则授权。
- 磁盘文件和归档资源每个最多 128 MiB，原有上传入口的格式和大小限制仍生效。超过上限、源文件在读取时改变、附件大小不符或摘要不符都会报错。每条记录的全部可读取文件回读成功后才切换指针。原始字段、业务编号和页面链接保持不变。

## 执行

1. 先正常升级后端以补齐兼容字段。确认数据库和桶属于同一环境，检查磁盘、备份、密钥和时钟。备份数据库和文件，保留与业务库一致的恢复点。在迁移窗口暂停文件上传、删除、归档同步和其他会改变来源的任务。
2. 在后端目录运行下列命令。将目录改为实际使用的绝对路径。可重复使用 `--allow-root` 指定多个可信根目录，不要将整个磁盘加入范围。报告包含内部对象标识，请保存在仓库外的私有目录，并为每次运行指定新文件名。
3. 首先执行盘点，确认来源和容量后再复制。最后从当前业务库重新读出指针，按本次复制清单逐个回读，与源文件再次比较。脚本默认只盘点，只有 `--mode copy` 会写入业务库和存储桶。

```sh
cd backend
umask 077
report_dir="$(mktemp -d "$HOME/kone-migration.XXXXXXXX")"
archive_root="/absolute/path/to/archive"
attachment_root="/absolute/path/to/attachments"

../.venv/bin/python scripts/migrate_legacy_objects.py --mode inventory \
  --allow-root "$archive_root" --allow-root "$attachment_root" \
  --report "$report_dir/inventory.jsonl"

../.venv/bin/python scripts/migrate_legacy_objects.py --mode copy \
  --allow-root "$archive_root" --allow-root "$attachment_root" \
  --report "$report_dir/copy.jsonl"

../.venv/bin/python scripts/migrate_legacy_objects.py --mode verify \
  --allow-root "$archive_root" --allow-root "$attachment_root" \
  --receipt "$report_dir/copy.jsonl" --report "$report_dir/verify.jsonl"
```

并行度 `--workers` 默认为 8，可选 1 到 16。大量大文件时可调低并行度。盘点或无清单的全库核验要求有对应的本地源，已含原生对象存储记录的环境应按批次清单核验，避免将没有本地副本的新文件误判为历史缺失。

## 核验、异常与回退

- 核对退出码和汇总。按对象计数的 `copied` 应与本次复核的 `verified`、对象字节数一致。按记录计数的 `failed` 应为零，汇总未出现的项目表示零。`skipped` 是复制时已经有指针的记录，`text_only` 是无本地原件的纯文本归档。若分多次复制，请逐份核验各次成功清单。用 `scripts/migrate_objects.py` 复查所有业务引用总数。
- `missing_refs` 表示原本缺失的本地图片引用，`invalid_refs` 表示路径或文件类型不允许访问。报告按归档编号记录状态码与引用摘要。这些引用不计入成功对象。空文件按原样保留并计入 `empty`，摘要相同仅证明字节未改变。到知识中心核对原文后从可信来源补正，通过归档同步流程更新，不要自行猜测或替换失效图片。
- 语雀导出归档的配图若误用 `.bin` 扩展名，维护人员应先核实所属文档和引用路径，校验内容确为 PNG，再将该图关联到原文档并存入私有 OSS。用原链接复核权限，不对其他二进制文件放开访问。转义的 HTML 示例和外部网址不计入本地缺图。若原文仍指向本机路径、原图不存在或无权读取，请文档所有者提供原图或将原图上传到原文后再核对，不要用相邻图片替换。
- 迁移使用新键，逐个比对大小、SHA-256 与实际内容。失败的记录保留原指针，重试时跳过已完成的记录。存储故障、意外中止或写库失败可能留下未引用对象，须先核对全部业务引用。报告中 `unreclaimed` 列出本次未能清理的对象。切勿自动清空桶。
- 恢复写入前，以有权、无权和未登录状态分别验证旧链接、预览、下载、范围请求及历史图片。验证失败时暂停写入，保留当前库和桶，在隔离环境核对备份。回退仅恢复该批记录的旧指针，需核对清单所列键仍与当前记录一致，原件完整，期间无新版本。若使用整库恢复，必须先处理备份后新增的业务数据。不要直接禁用对象存储或清空其他批次的指针。
