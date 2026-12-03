# LAN Remote 1.4.0

- 新增 macOS 控制端与被控端，支持 Mac 与 Windows 双向互控、Mac 之间互控、多显示器切换和普通桌面观看。
- 跨系统快捷键转换默认开启。聚焦远程画面时，键盘或鼠标宏发出的 ⌘C 与 Ctrl+C 会按远端系统转换，设置页和远控操控球都可以切换。
- Mac 设置页提供屏幕录制和辅助功能授权入口，保存的永久访问密码使用 macOS 钥匙串。
- Windows 之间继续使用原生 H.264。Mac 连接 1.3.0 Windows 被控端时会逐帧取图。被控 Mac 需要登录并解锁桌面。

## 安装

| 平台 | 下载与安装 |
| --- | --- |
| Windows x64 | 下载 [Windows 安装包](https://github.com/EmpK1019/lan-windows-remote/releases/download/v1.4.0/WindowsLANRemoteSetup-1.4.0.exe)，双击后按提示安装。 |
| Mac（Apple 芯片，macOS 13 或更高版本） | 下载 [Mac 安装镜像](https://github.com/EmpK1019/lan-windows-remote/releases/download/v1.4.0/LANRemote-1.4.0-macOS-arm64.dmg)，打开镜像，把 LAN Remote 拖到「应用程序」。此构建使用 ad-hoc 签名，尚未经过 Apple 公证，从网络下载后系统可能阻止首次打开。 |

两台电脑连入同一局域网后，在控制端选择目标并输入对方的访问码。Mac 作为被控端时，观看需要屏幕录制权限，键鼠控制还需辅助功能权限。下载文件的 SHA-256 见附件 `SHA256SUMS.txt`。
