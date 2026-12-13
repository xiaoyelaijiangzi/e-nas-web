# E-NAS 网页版云盘

将 Windows 上的一个目录作为带登录的网页文件库。Python 服务处理文件和会话，浏览器界面提供文件浏览、上传下载、图片预览和编辑，以及视频播放。

## 已实现的功能

| 模块 | 行为 |
| --- | --- |
| 文件 | 从配置的根目录浏览目录树，在网页中上传、下载和预览文件。 |
| 图片 | 内置图片浏览和编辑界面，查看图片时可以切换文件。 |
| 视频 | 支持浏览器播放、调用 FFmpeg 按需转码，以及使用 FFprobe 检查音视频信息。 |
| 登录 | 启动时从环境变量读取账号、密码和数据路径，使用会话 Cookie 管理登录。 |

## 本地试跑

进入 `source/`，确认目标目录已经存在。在同一个 PowerShell 窗口填写配置并启动。以下密码在凭据窗口中输入。

```powershell
$env:NAS_ROOT = 'D:\NAS-Data'
$env:NAS_USERNAME = 'nas-user'
$nasCredential = Get-Credential -UserName $env:NAS_USERNAME -Message '输入云盘密码'
$env:NAS_PASSWORD = $nasCredential.GetNetworkCredential().Password
python .\run-nas-background.py
```

打开 `http://127.0.0.1:8765`，先试登录和小文件上传下载。需要视频转码时，将 Windows 版 FFmpeg 和 FFprobe 放到 `source/ffmpeg/` 下。通过 HTTPS 反向代理访问时，按实际域名设置 `NAS_TRUSTED_HOSTS`。

## 源码与迁移

[nas_web_v2.py](source/nas_web_v2.py)处理会话、文件接口和转码，[nas.html](source/nas.html)实现文件页面，[nas_login.html](source/nas_login.html)实现登录页。NAS 可以作为数据目录，服务仍可由 Windows 主机运行。直接迁移到 Linux 时需调整 FFmpeg 路径和后台启动方式。配置细节见[迁移与开发说明](迁移与开发说明.md)。

## 开源许可证

本项目的代码和文档采用 [MIT 许可证](LICENSE)。随项目提供的第三方组件保留各自的版权和许可证。详见 [TOAST UI Color Picker](source/assets/LICENSE-tui-color-picker.txt)、[TOAST UI Image Editor](source/assets/LICENSE-tui-image-editor.txt)、[Viewer.js](source/assets/LICENSE-viewerjs.txt) 和 [Plyr](source/assets/PLYR-LICENSE.md) 的声明。
