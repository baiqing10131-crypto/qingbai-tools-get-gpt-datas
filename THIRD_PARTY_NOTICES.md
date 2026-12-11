# 参考来源与许可

本项目原创部分使用仓库根目录的 [MIT LICENSE](LICENSE)，Copyright (c) 2026 qingbai。下列第三方项目及 Python/Tcl/Tk 运行库的版权与许可独立保留，不因本项目许可证而变更。

本工具独立实现。以下项目用于理解数据结构、数据保护和项目视图；未直接调用其导入程序，也没有把它们作为运行依赖。

便携版同时分发 CPython 3.14.3 及其自带的标准库、DLL、Tcl/Tk 等运行库。Python 及其集成组件许可见 `runtime/LICENSE.txt`；Tcl/Tk 等组件自身许可保留在 `runtime/tcl/` 对应目录中。`runtime/runtime-manifest.json` 记录分发文件和校验和，不包含源电脑的安装路径或账号。

| 项目 | 本次参考内容 | 许可 |
| --- | --- | --- |
| [jab11/codex-transfer](https://github.com/jab11/codex-transfer) | 两个数据库联合备份、分页依赖、项目元数据、预检与回退边界 | MIT，Copyright (c) 2026 jab11 |
| [gvishaal7/codexchatmigration](https://github.com/gvishaal7/codexchatmigration) | Windows 迁移与分页数据库表范围 | MIT，Copyright (c) 2026 Vishaal Gopalan |
| [fengchenzxc/Codex-Session-Manager](https://github.com/fengchenzxc/Codex-Session-Manager) | 本地会话管理界面思路 | MIT，Copyright (c) 2026 fengchenzxc |
| [jlcodes99/cockpit-tools](https://github.com/jlcodes99/cockpit-tools) | 账号隔离的 renderer globals、本地项目注册与旧云端关联的区分 | 以对应仓库许可为准；未复制其实现代码 |

开发时使用的原始参考代码未修改，`github-project/` 仅为本地参考目录，不随源码发布。三个下载项目的 MIT 许可全文另存于 `third_party_licenses/`。公开链接以用户提供源码内的来源信息为准。
