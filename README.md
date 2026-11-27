# Cover Art Picker (Picard 3)

Experimental local plugin / 实验版。本插件不依赖其他 Apple Music 插件，不需要 VPS、API Key 或登录。许可证 MIT。

## 安装

1. 将仓库目录放在固定位置；保留 `picard-cover-art-picker` 目录下的 `.git` 隐藏目录。本包是 Picard 3 插件，不能直接当成 Picard 2 插件安装。
2. Picard 3 → Options → Options → Plugins → 安装本地仓库 (Install from local repository)，选择包含 `MANIFEST.toml` 的 `picard-cover-art-picker` 目录，而不是 ZIP 或 `__init__.py`。
3. 启用 Cover Art Picker。如果界面不显示右键菜单，重启 Picard。
4. CLI 备选：`picard-cli plugins install "<插件目录>"`（如你的安装包含 CLI）。

## 使用

在右侧专辑列表选择一张完全加载的专辑，右键 → Plugins → Choose cover art from multiple sources…（从多个来源选择封面）。窗口中显示当前正面封面。可修改艺术家与专辑搜索词；点击 Search / 搜索全部来源。

搜索时始终查询 **Apple Music（依次搜索 US / CN / TW / JP 并自动去重）、网易云、QQ 音乐、Deezer、Bandcamp**，并枚举 Picard 当前 Cover Art 设置中已启用的 Provider。各 Provider 独立收集正面候选，不因另一来源有封面而跳过；但 Provider 自身的匹配、限制及内部返回数量仍然生效。编辑搜索词影响这 5 个内置网络来源；Picard Provider 使用原专辑的元数据及 MBID。

各内置源统一请求最高可用分辨率：
- **Apple Music**：依次检索 US、CN、TW、JP 四个地区并按资源路径与 SHA-256 自动去重，固定请求最高档 `3000×3000`（失败或超限时自动回退 `1200×1200`）
- **网易云**：请求原始 `picUrl` 未压缩大图
- **QQ 音乐**：请求 `T002M000` 未缩放母版原图（失败或超限时按 `1500 → 1200 → 800 → 500` 回退）
- **Deezer**：优先请求 `1920×1920`（最高画质参数 `-100-`）；若 CDN 静默降级至 `1200×1200`，自动探测 `1500×1500` / `1400×1400` 并保留最高像素版本
- **Bandcamp**：优先请求艺人原图 `_0.jpg`（失败或超限时自动回退 `1200×1200` `_10.jpg`）

缩略图列表按实际解码后的**分辨率从大到小自动排序**（像素总数降序，同像素优先更接近正方形及文件体积更大者）。完全相同的图片按 SHA-256 合并并保留所有来源名称。选中封面后点击 Apply selected cover，使用 Picard 原生 CoverArtSetter 替换正面封面（保留其他类型的封面），最后在 Picard 主界面点击 Save。取消不会更改封面。保存时仍遵循 Picard 自己的嵌入/外部图片及不替换较大封面等设置。等待 Picard 原有加载任务完成后才允许应用。一次操作一张专辑。

## 范围与限制

- Picard 3 API 3.0；第三方 Provider 兼容性为 best effort，采用独立收集器及 AlbumProxy，未调用原生自动下载队列。依赖 Picard 内部 provider registry 和 CoverArtSetter，未来版本可能改变。只显示 Provider 返回的正面图片，某些 Provider 仅返回第一张候选，部分 Provider 可能依赖真实 Album 对象或其他私有接口，失败显示在窗口底部。未验证所有插件。
- 每个来源最多 8 张（Bandcamp 最多 6 张），总计最多 96 张候选，单张下载上限 16 MiB，候选原始数据合计最多 192 MiB，最大 40 MP。已排队任务的临时内存不包含在 192 MiB 计数中。后台下载使用 6 个线程。每次打开窗口仅搜索一次；如需修改词语重新搜索，请关闭窗口再打开。已开始的网络任务可能在关闭后短暂运行至超时。
- Apple Music 使用公开 iTunes Search API；Deezer 使用官方公开 REST API；网易云（`music.163.com/api/search/get`、`/api/album/{id}`）、QQ 音乐（`c.y.qq.com/soso/fcgi-bin/client_search_cp`）与 Bandcamp（`bandcamp.com/api/fuzzysearch/2/app_autocomplete`）使用无需登录的公开/非官方接口，可能受地区、限流或平台变更影响，无法保证长期可用。
- 本插件自有 HTTP 请求使用 Python 标准库，直接联网，不继承 Picard 或系统代理设置；原生 Provider 的元数据请求仍使用其自己的 Picard 网络模块。只有用户主动搜索时才调用内置网络源。艺术家与专辑名会发往这些平台；不会上传音乐文件、凭据或日志。启用的其他 Provider 有各自网络行为及权限。
- 自有下载要求 HTTPS，各内置源均有域名白名单；对其他 Provider 的远程候选检查公开 DNS 地址并重新检查跳转目标。DNS 检查不是严格的 DNS pinning；第三方 Provider 本身不是沙箱。只允许原生 Local Files Provider 返回的本地路径；不会读取音乐内容。本地原有封面读取通过 Picard 数据对象完成。
- 建议先在复制的音乐文件上测试嵌入与保存效果。

## 开发参考

- https://github.com/metabrainz/picard/blob/master/docs/PLUGINSV3/API.md
- https://github.com/metabrainz/picard/blob/master/picard/coverart/providers/provider.py
- https://github.com/metabrainz/picard/blob/master/picard/coverart/setters/__init__.py
- https://github.com/tamnd/neteasemusic-cli/blob/main/neteasemusic/neteasemusic.go

运行离线测试：`python -m unittest discover -s tests -v`。
