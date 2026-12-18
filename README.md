# 方隅影院 (Vamos Cinema)

极简、零广告、低开销的自建家庭私人影院系统，支持 **网页端 (Web)**、**安卓手机端** 与 **安卓电视端 (Android TV)**，用于直接播放家庭服务器本地已下载的电影、番剧与视频库。

## 项目结构

- `backend/` — 轻量 **FastAPI + SQLite (WAL)** 服务端
  - 自动扫描本地媒体目录，识别电影、番剧剧集（`S03E01`）与多段视频，提取内封/外挂字幕与音轨信息；
  - 优先读取本地 `cover.jpg` / `poster.jpg`，缺图自动使用 `ffmpeg` 抽帧缓存；支持手动编辑信息、上传封面与可选 TMDB 中文刮削；
  - 支持 HTTP Range（`206 Partial Content` + `HEAD`）原画直连，以及按需实时转码（**NVIDIA NVENC 优先 → Intel VAAPI 兜底 → CPU 软编**），提供 `原画 / 720P / 480P / 360P` 多档码率；
  - 跨端播放进度同步（「继续观看」）；
  - 私密片库 PIN 码隔离（PBKDF2 哈希 + HMAC 会话令牌，未解锁时服务端接口严格隐藏并拦截 `403`）。
- `frontend/` — 极简暗黑影院风 **Vue 3 + Vite** 网页端（构建产物仅 ~42 KB gzipped）
  - 内外网自动识别默认画质（内网原画 / 外网 720P），播放器支持音轨/字幕/倍速/清晰度切换与偏移校准字幕同步。
- `android/` — 纯原生 **Kotlin + AndroidX Media3 (ExoPlayer) + FFmpeg 音频解码扩展** 通用安装包
  - **一包双端自适应**：自动识别手机触控模式与 Android TV 10-foot 遥控器焦点模式（设置中可手动切换）；
  - **内网 / 外网一键切换**：局域网满速硬解直连（MKV / HEVC 10-bit / AC3 5.1 / PGS & ASS & SRT 字幕），外网自动切换至 GPU 降画质转码流；
  - 电视端默认完全隐藏私密片库入口。

## 快速运行

### 服务端 & 网页端
```bash
# 1. 构建前端
cd frontend
pnpm install && pnpm build

# 2. 启动后端
cd ../backend
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
CINEMA_MEDIA_ROOT=/data/jellyfin/media \
CINEMA_DATA_DIR=/data/vamos-cinema/data \
CINEMA_WEB_DIR=../frontend/dist \
./venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8095
```

### 安卓客户端
在 `android/` 目录下配置 `local.properties`（Android SDK 路径）及可选 `keystore.properties` 后执行：
```bash
./gradlew assembleRelease
```
