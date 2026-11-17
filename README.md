# 清柏 · Codex 本地记录备份与恢复演练

这是一个先备份、再在副本上恢复的本地工具。新目录模式拒绝覆盖任何已有恢复目录；默认实例迁移是单独的离线入口，先校验暂存副本，完整保留旧目录，并支持保留新目录后回退。

## 打开工具

源码仓库不包含运行环境或便携包。源码运行需 Windows x64 CPython 3.14（包含 Tcl/Tk），可执行 `py -3.14 portable_start.py`；便携包的构建方法见下文。

下载/复制 `dist/QingbaiCodexBackup-1.1.0-win-x64.zip`，将 ZIP **完整解压**到普通文件夹，再双击其中的 `启动工具.cmd`。已内置 Python 3.14.3、Tk 图形界面、SQLite 和 Zstandard，另一台 Windows 64 位电脑无需安装 Python、无需联网安装依赖。

本机项目根目录的 `启动工具.cmd` 也已改为优先使用 `runtime/` 内置环境。请保留整个 `runtime` 文件夹，不要只复制启动器。运行环境只在工具目录中，不修改系统 PATH、注册表或 Python 安装。

工具可以盘点、导出、深度校验、打包 ZIP、解开 ZIP、预览恢复结果、恢复到新目录。恢复按钮不会启动 Codex，也不会替换账号登录信息。

## 工作目录与界面

界面分为“备份”和“恢复”两个步骤页面；默认用中文展示结果，可切换到“原始详情”查看 JSON 和日志。顶部可打开随包提供的完整手册。

默认工作目录为 `%USERPROFILE%\Documents\QingbaiCodexBackups`，可以在界面更改。选择保存在 `%LOCALAPPDATA%\QingbaiCodexBackup\settings.json`，跨工具版本沿用；更改位置不自动搬动旧文件。`backups`、`archives`、`unpacked` 和 `restored` 分别保存导出、ZIP、解包和恢复副本。CLI 的显式输出参数保持不变。

重复打包同一备份时，通过备份清单匹配、ZIP 内容与整体摘要校验后复用已有 ZIP；“另打包一份”才生成额外文件。不会自动删除旧的重复包。

## 操作说明

用户操作统一见 [操作步骤.md](操作步骤.md)，包含逐步操作、输入项含义、工作目录、结果字段、路径映射和常见提示。便携包内也带有同一文件。

## 范围和目前的限制

- 覆盖本地已存在的 Codex 项目登记、聊天、归档、分页数据库、完整物理历史链、账号项目视图、attachments、generated_images、visualizations。保留历史的原模型、提供方、作者信息与消息内容。
- “项目”指 Codex 内的项目登记、根路径和分组。不会复制这些根路径下的代码仓库、工作树及所有业务文件。换电脑时代码需要另行准备。
- 不包含只在 ChatGPT 网页/云端存在、从未下载到本机的数据，也不将数据上传或迁移到 ChatGPT 云端。
- 不主动收集 `auth.json`、API key 配置、浏览器登录缓存、secrets、插件凭据。聊天和生成文件本身仍可能包含你曾写入的敏感内容。ZIP 未加密，按私人聊天备份保管。
- 遇到保留旧账号 ChatGPT 云端关联的项目时，**只在新恢复副本中**将它作为本地项目副本注册，移除旧云端关联字段；原始备份完整保留那些字段。不伪造它已迁移到另一个云端账号。
- 项目归属冲突优先保留当前明确分组；其他账号保存的分组与唯一、最具体的工作区路径相符时，可纠正数据库旧归属。无法唯一判定时只允许预览，停止实际恢复，不猜测。聊天正文不重写。
- 对话中引用的外部临时文件、磁盘其他位置的图片和文档，未自动遍历收集；复制的附件或历史正文里也可能保留原电脑的绝对路径。跨电脑显示这些图片/文件还可能需要单独调整。工具保证保留原始数据，不声称附件显示已全面验收。
- 多个独立 Codex HOME 可以一起导出为多个 profile；本版本恢复时必须选择一个 profile，尚不自动合并不同 HOME 的同 ID 分叉历史。
- 工具针对当前本地 SQLite 结构编写，已在 Windows/Python 3.14 验证。应先用与源电脑相同的 Codex 版本测试。未来应用版本修改结构时可能需要适配。
- 默认实例可通过“恢复到默认实例”离线迁移，必须确认替换范围；新旧目录及事务记录均保留。没有自动切号或持续同步入口，不支持自动合并分叉历史。

## 技术用法

日常命令行可直接使用 `命令行.cmd`，例如 `命令行.cmd scan` 或 `命令行.cmd verify-zip D:\backup.zip`，无需系统 Python。下方的 `py -3.14` 示例也可换成 `.\runtime\python.exe -B`。

```powershell
py -3.14 codex_data.py scan
py -3.14 codex_data.py export --output .\exports\new-backup
py -3.14 codex_data.py verify .\exports\new-backup --deep
py -3.14 codex_data.py pack .\exports\new-backup --output .\exports\new-backup.zip
py -3.14 codex_data.py verify-zip .\exports\new-backup.zip
py -3.14 codex_data.py unpack .\exports\new-backup.zip --output .\exports\unpacked-new
py -3.14 codex_data.py preview .\exports\unpacked-new --target D:\CodexRestoreTest\test-01
py -3.14 codex_data.py restore-test .\exports\unpacked-new --target D:\CodexRestoreTest\test-01 --map E:\work_code=D:\work_code
py -3.14 -m unittest discover -s tests -v
```

源目录可重复指定 `--home`。恢复参数 `--profile profile-001` 选择源，`--account-state <JSON文件>` 指定目标账号的界面状态。默认只读取当前电脑默认目录的账号视图，不复制其凭据。

数据库使用 SQLite 在线 backup API 获取包含 WAL 已提交内容的快照。原始历史流逐字节保留；每个归档文件有 SHA-256，数据库执行 quick_check 和 foreign_key_check；深度检查会解压、解析所有 JSONL，按文件名末尾的物理段 ID 验证分页祖先、循环和字节游标。恢复在唯一临时目录完成校验后改名，拒绝已有目标。

SHA-256 可检测传输损坏和意外改动；这不是对外来不可信备份的数字签名。只恢复自己保管的备份。

`.partial-*` 是未完成的导出/恢复中间目录，不是可恢复备份。完整备份含 `manifest.json` 且校验通过。当前开发过程中保留的未完成副本没有用于正式恢复。

## 参考实现

独立实现；便携版附带标准 Python 运行环境，不安装第三方包；比较参考了用户下载的 codex-transfer、codexchatmigration、Codex-Session-Manager，以及 Cockpit 的账号项目视图处理思路。详见 `THIRD_PARTY_NOTICES.md`。没有修改这些项目，也没有修复或替换 Cockpit。

## 便携版构建与验证

便携版面向 Windows x64。`runtime/python314._pth` 将导入路径限制在工具及其运行库内，不加载本机其他 Python 或用户包。`portable_start.py` 固定使用随包分发的 Tcl/Tk。标准运行库中不包含 site-packages、pip 或本机账号配置；Python 和 Tcl/Tk 等依赖的许可随包保留。

构建脚本为 `build_portable.py`。使用安装好的 Windows x64 CPython 3.14 执行 `--runtime-from <Python安装目录>` 可生成全新运行环境；使用 `--package <项目内新目录>` 生成源码、环境和校验清单组成的便携 ZIP。已有运行环境或发布目录拒绝覆盖。

可用 `runtime\python.exe -B portable_start.py --self-test` 检查运行库、中文界面构造、SQLite、Zstandard 和隔离导入路径。应用真正打开历史记录的验收仍按前文在另一台电脑进行。

### 0.2.1 修复

修复便携包首次解开备份时，`exports` 父目录不存在导致 `[WinError 3]` 的问题；解包现在会自动创建父目录。新增“全新便携目录首次解包”的回归测试。旧版可在 `启动工具.cmd` 同级手动新建 `exports` 后继续，聊天备份不需要重新导出。工具目录应位于可写的普通文件夹；支持中文和空格。恢复目标目录仍然必须不存在，不能提前创建。

### 0.2.2 长路径修复

Windows 传统路径限制可能在解包长文件名和深层附件时报找不到路径。此版统一在文件系统调用时使用扩展长度路径，并使用内置 SQLite 的 win32-longpath 接口；界面和项目元数据仍保持普通路径。不修改注册表、不启用系统全局设置。

新增超过300字符目录、深层附件、解包→校验→恢复全流程回归测试，并在测试进程中模拟传统路径限制。支持中文和空格；工具本身仍建议完整解压到较短、可写的目录，避免其他软件打开这些文件时遇到限制。失败的 `.partial-*` 目录不是有效备份，保留原 ZIP 后重新解包即可，不需要重新导出。

技术依据：[Microsoft Windows 长路径说明](https://learn.microsoft.com/en-us/windows/win32/fileio/maximum-file-path-limitation)；[SQLite Windows VFS](https://www.sqlite.org/vfs.html)。

### 0.2.3 账号视图兼容与诊断

适配已验证的 Codex 26.1106.6628.0 格式：读取 `electron-renderer-content-owner`，在新恢复副本中按该账号保存项目迁移检查点，项目/会话登记保留共享的本地格式。旧版 `electron-account-renderer-state-v1` 仍然兼容。不会读取 auth.json，不复制账号令牌，也不通过归档中的账号标记猜测目标账号；退出登录或两个格式标记冲突时停止恢复。

账号文件不存在与格式缺少标记现已分别提示。预览独立于实际写入：可先查看统计，但 `can_restore=false` 时恢复按钮对应的操作会拒绝写入。路径映射标签改为粗体“项目路径映射（可选）：旧电脑路径=这台电脑路径”，位于操作按钮下方。

恢复测试电脑上的当前账号视图默认路径为 `%USERPROFILE%\.codex\.codex-global-state.json`。从 Cockpit 自定义实例启动时应改选该实例的同名文件。映射是项目代码文件夹的新旧路径对应，例如 `E:\work_code=D:\work_code`；它与账号状态识别报错无关。

维护用的 `portable_start.py --bundle <已解包目录> --target <全新测试目录> --account-state <目标电脑状态文件>` 只预填界面，不自动执行恢复。

### 0.2.4 异机实测补强

在 Windows 传统路径限制下发现：SQLite 只选择 win32-longpath VFS 仍不足，需要把扩展长度原生路径编码进数据库 URI。现在保留扩展长度前缀，同时保留只读 mode=ro；不修改系统设置。新增数据库只读性验证，在长路径全流程测试中同步模拟文件系统和 SQLite 的传统路径限制。测试临时目录的清理也改为扩展长度路径，并验证只能清理本次生成的临时目录。

### 0.2.5 分组纠正与完整操作说明

修复跨账号项目归属合并时数据库旧值覆盖正确保存视图的问题。在独立副本中校正有唯一证据的项目归属，并保留历史正文及分页数据库。当前明确分组仍优先；缺乏唯一证据的冲突不会自动写入。

补充Cockpit实际userDataDir字段的实例发现，界面增加“恢复来源”选择：单来源自动选，多来源必须明确选择；不会默认混合独立目录的分叉记录。新增统一用户手册《操作步骤.md》，随便携包分发。

### 0.3.0 界面与工作目录

按步骤分开备份与恢复，显式勾选来源目录，单来源直接展示、多来源必须选择。工作目录独立于安装目录并可跨版本记住。增加中文结果、原始详情、账号实例选择、代码路径映射表、手册入口与重复打包校验复用；恢复需先通过相同设置的预览。原有只读来源和新目录恢复保护继续使用。

### 1.0.1 侧栏分组与恢复说明

侧栏自定义分组从当前、旧账号和账号专属缓存中合并，使用原生分组 ID 和项目别名确认本地成员，转换到目标账号视图。不同分组成员冲突、目标侧栏账号不明确时停止恢复；云端和远程引用另行报告。不会按项目名编写单独补丁，既有聊天归属规则保持不变。恢复第③步明确只借旧实例读取账号标记；“复制路径”移为独立辅助操作，并说明仅复制文字。详细操作手册同步更新。

### 1.0.2 恢复统计与图标

恢复预览从所选备份数据库统计主要聊天、未归档、归档、内部会话及注册总数；完成后核对副本数量，显示备份与恢复文件体积。恢复报告记录版本、备份时间与清单指纹，界面说明旧副本保留及已有副本数量。窗口和任务栏使用原创备份托盘图标。

### 1.1.0 默认实例离线迁移

新增独立的 default_restore.py 与界面模式：检查客户端及 Cockpit 退出、目标登录视图、持久化路径覆盖、空间及源目标差异；校验暂存副本，保留本机凭据、配置、技能和插件，整目录改名保留旧默认并切换。事务记录支持切换失败回退和保留已变化新目录后手动回退，禁止删除、强制覆盖或静默合并。原新目录模式保护继续有效。远程测试停止后，真实默认目录首次验证由用户在测试机执行。
