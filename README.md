# E-NAS 网页版云盘

将 Windows 上的一个目录作为带登录的网页文件库。可以用浏览器整理和传输文件、预览并编辑图片、播放存放在电脑或 NAS 上的视频。数据保存在你配置的目录中，适合希望自己管理存储的个人和家庭。

[版本下载](https://github.com/xiaoyelaijiangzi/e-nas-web/releases) · [迁移与开发说明](迁移与开发说明.md) · [English overview](#english-overview)

## 功能

| 模块 | 能做什么 |
| --- | --- |
| 文件管理 | 浏览目录、搜索当前文件夹、按类型筛选和排序。支持新建文件夹、重命名、上传和下载，单文件上传上限为 1 GiB。 |
| 图片 | 在文件列表和预览界面切换图片，使用内置编辑器裁剪、旋转、绘图或添加文字。编辑后的图片另存为 PNG，保留原图。 |
| 视频 | 浏览器播放兼容的视频。配置 FFmpeg 和 FFprobe 后，可以按需转码、选择画质，以及读取部分内嵌文本字幕。播放进度保存在当前浏览器。 |
| 登录与会话 | 通过环境变量设置一个访问账号和文件根目录，使用会话 Cookie 维持登录。服务默认仅监听本机的 `127.0.0.1:8765`。 |

服务端使用 Python 标准库，网页和第三方前端资源随源码一起提供。当前版本使用一个账号管理整个文件根目录。

## 在 Windows 上试用

准备 Git 和 Python 3。本版在 Windows 11、Python 3.14.6 上验证过。以下命令使用单独的试用目录，也可以将 `NAS_ROOT` 换成当前 Windows 账号有读写权限的目录。

在 PowerShell 中运行下面的命令。

```powershell
git clone https://github.com/xiaoyelaijiangzi/e-nas-web.git
Set-Location .\e-nas-web\source

$env:NAS_ROOT = Join-Path $env:LOCALAPPDATA 'E-NAS\files'
New-Item -ItemType Directory -Path $env:NAS_ROOT -Force | Out-Null
$env:NAS_USERNAME = 'nas-user'
$nasCredential = Get-Credential -UserName $env:NAS_USERNAME -Message '设置 E-NAS 登录密码'
$env:NAS_PASSWORD = $nasCredential.GetNetworkCredential().Password
try {
    python .\nas_web_v2.py
} finally {
    Remove-Item Env:NAS_PASSWORD -ErrorAction SilentlyContinue
}
```

浏览器打开 `http://127.0.0.1:8765`，用刚设置的账号登录。上传一个小文件，再下载核对内容。按 `Ctrl+C` 停止前台服务。也可从版本发布页下载源码 ZIP，解压后进入 `source` 并运行配置和启动命令。

## 配置与部署

| 配置 | 用途 |
| --- | --- |
| `NAS_ROOT` | 必填。已存在的文件根目录，可使用 Windows 本地目录或服务进程可访问的 NAS 共享目录。 |
| `NAS_USERNAME`、`NAS_PASSWORD` | 必填。启动时读取的账号和密码。 |
| `NAS_TRUSTED_HOSTS` | 通过 HTTPS 反向代理访问时填写外部主机名。如使用非默认端口，主机名应含端口。多个值以逗号分隔。 |
| `source/ffmpeg/` | 可选。将 Windows 版 `ffmpeg.exe` 和 `ffprobe.exe` 放在此目录或它的子目录。生成的转码文件和字幕缓存在文件根目录中的 `.nas-cache`。 |

本机试用直接访问回环地址。局域网或远程访问由 HTTPS 反向代理接入，代理转发到本机的 `127.0.0.1:8765` 并保留浏览器访问的 `Host`。Windows 后台任务、日志、数据迁移和 NAS 部署细节见 [迁移与开发说明](迁移与开发说明.md)。

## 验证与维护

首个源码版本在临时数据目录中完成了 HTTP 验证，覆盖登录和退出、目录列表、新建文件夹、上传和下载、同名上传拒绝、重命名、图片预览及另存副本。另用 Chrome 验证了登录、查看样例文件和退出。验证范围是本机使用流程，FFmpeg 转码和远程 HTTPS 部署需在目标环境复测。

[nas_web_v2.py](source/nas_web_v2.py) 处理会话、文件接口和媒体转码。[nas.html](source/nas.html) 和 [nas_login.html](source/nas_login.html) 提供文件库和登录界面。[run-nas-background.py](source/run-nas-background.py) 用于 Windows 后台启动和日志记录。

反馈问题时，请注明 Windows 和 Python 版本、浏览器、访问方式、操作步骤及实际结果。提供去除账号、密码、内部地址和文件内容的日志或样例。[GitHub Issues](https://github.com/xiaoyelaijiangzi/e-nas-web/issues)

## English overview

E-NAS turns a Windows directory into a self-hosted web file library with a single login. It supports browsing, uploading, downloading, creating folders, renaming files, editing images, and playing videos. The server uses the Python standard library. FFmpeg and FFprobe are optional for video inspection and transcoding.

To try it locally, set `NAS_ROOT`, `NAS_USERNAME`, and `NAS_PASSWORD`, run `python nas_web_v2.py` from `source/`, then open `http://127.0.0.1:8765`. The first source release was checked on Windows 11 with Python 3.14.6, including browser sign-in and round-trip file operations. The project is licensed under MIT.

## 开源许可证

本项目的代码和文档采用 [MIT 许可证](LICENSE)。随项目提供的第三方组件保留各自的版权和许可证。详见 [TOAST UI Color Picker](source/assets/LICENSE-tui-color-picker.txt)、[TOAST UI Image Editor](source/assets/LICENSE-tui-image-editor.txt)、[Viewer.js](source/assets/LICENSE-viewerjs.txt) 和 [Plyr](source/assets/PLYR-LICENSE.md) 的声明。
