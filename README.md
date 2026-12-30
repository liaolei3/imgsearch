# ImgSearch 图片搜索

**说一句，找到那张图。**

ImgSearch 是一个开源的 Windows 绿色小工具：给指定的文件夹建立本地索引，然后用一句自然语言描述画面，把对应的图片搜出来。不用记得文件名，也不用记得日期。

![ImgSearch 首页](docs/images/home.png)

## 亮点

- **用画面内容搜索**：输入“一只橘猫在草地上”“夕阳下的海滩”“一份披萨”，按画面相似度排序，而不是匹配文件名
- **零依赖，解压即用**：不用安装 Python、Node 或任何运行库，解压后双击即可运行
- **全本地运行**：模型在本机 CPU 上推理，图片不会上传到任何地方；除了首次下载模型，程序不访问网络
- **边建边搜**：后台建立索引，处理好的图片立刻可搜；中断后下次自动续做
- **中文优先**：选用原生中文图文模型 Chinese-CLIP，中文查询效果有据可查
- **智能去重**：完全相同的文件只保留一条记录；聊天软件保存的多尺寸近似副本在结果中自动合并
- **界面清爽**：浅色 / 深色 / 跟随系统，支持键盘操作

## 效果图

| 搜索结果 | 筛选条件 |
| --- | --- |
| ![搜索结果](docs/images/search.png) | ![筛选条件](docs/images/filters.png) |
| **本地模型** | **深色主题** |
| ![本地模型](docs/images/model.png) | ![深色主题](docs/images/dark.png) |

## 下载与使用

1. 到 [Releases](../../releases) 下载 `ImgSearch-<版本>-win-x64.zip`
2. 解压后会得到一个 `ImgSearch` 文件夹（所有文件都在里面），放到任意位置，双击其中的 `ImgSearch.exe`（或 `启动.bat`）
3. 首次启动会自动从 ModelScope 下载模型（约 719 MB，国内直连，支持断点续传），页面显示下载进度
4. 下载完成后点「选择文件夹…」添加要索引的目录，等进度条走完，在搜索框里输入一句话即可

> **Windows 弹出“已保护你的电脑”？** 这是因为程序没有购买代码签名证书。点「更多信息」→「仍要运行」即可。程序完全开源，欢迎审查代码或从源码自行构建。

**系统要求**：Windows 10（1809 及以上）或 Windows 11，64 位。

程序启动后驻留在系统托盘：右键托盘图标可以打开界面、暂停 / 继续索引、打开日志文件夹或退出。重复双击 exe 只会打开已有实例的界面，不会启动第二份。

## 使用说明

### 添加文件夹

在首页点「选择文件夹…」，选中放图片的目录。**选中的文件夹会被递归扫描，内部任意层级的子文件夹里的图片都会自动纳入索引**；索引在后台进行，期间可以正常搜索已经处理好的图片，也可以随时暂停 / 继续。

默认会跳过 `node_modules`、`.git`、`venv`、`__pycache__` 等软件 / 缓存目录以及符号链接目录，其余子文件夹全部包含。

- 索引进度和数量显示在文件夹行与顶部进度条
- 「立即刷新」会立刻做一次增量扫描（新增、修改、删除的图片都会被同步）
- 每次启动也会自动做一次增量扫描
- 「重新索引」可单独重建某个文件夹
- 「移除」只删除该文件夹的索引，不会动原文件
- 移动硬盘或网络盘断开时，文件夹会标记为不可用，已有索引保留；重新接上后自动更新

### 搜索

在搜索框里输入一句画面描述，回车或点「找图」。搜索词会经过中文图文模型编码，再与所有图片向量计算相似度，按相关度从高到低排列。

- 默认开启「只看高度相关」，过滤掉明显不相关的结果；想要更宽泛的结果，可以在筛选面板里取消勾选
- 默认开启「合并几乎相同的图」，聊天软件保存的同一张图的不同尺寸副本只会显示一张；取消勾选可看到全部
- 结果滚动到底部自动加载下一页，每页 100 张
- 最近 20 条搜索记录保存在浏览器本地，点击可重新搜索

### 筛选条件

搜索框下方有醒目的「筛选条件」按钮，展开后是一个三列对齐的面板：

| 筛选条件 | 说明 |
| --- | --- |
| 文件夹 | 只在选中的文件夹里找，可多选 |
| 日期范围 | 优先使用 EXIF 拍摄时间，没有则使用文件修改时间 |
| 格式 | jpg / png / gif / webp / bmp / tiff / heic |
| 最小分辨率 | 宽、高都需达到所选像素值 |
| 文件名包含 | 按文件名做不区分大小写的子串匹配，找特定文件时最直接 |
| 结果处理 | 「只看高度相关」「合并几乎相同的图」两个开关 |

已启用的筛选条件会以数量徽章和摘要（例如「已启用：JPG」）显示在按钮和面板顶部；面板顶部提供「清空筛选」。

### 结果与预览

搜索结果以密排图片墙展示，悬停显示文件名和日期。点击任意图片打开灯箱：

- `←` / `→` 切换上一张、下一张，`Esc` 关闭
- 显示文件名、像素尺寸、文件大小、拍摄 / 修改日期和完整路径
- 「打开文件」「打开所在文件夹」「复制路径」
- 如果同一张图存在多个完全相同的文件路径，可在下拉框中选择要定位的路径

### 本地模型

点击顶栏的「模型」可以查看当前使用的模型信息：

- 模型名称、运行状态、规格、占用空间、存放位置、来源和许可
- 每个模型文件的名称与大小
- 「打开模型文件夹」和「检查模型文件」按钮

模型信息：

| 项目 | 内容 |
| --- | --- |
| 模型 | Chinese-CLIP ViT-B/16（约 1.88 亿参数） |
| 格式 | ONNX · fp32 · 512 维向量 · 输入 224×224 |
| 来源 | ModelScope 仓库 `Xenova/chinese-clip-vit-base-patch16` |
| 文件 | `onnx/model.onnx`（718.8 MB）+ 分词器与预处理配置，共 719.2 MB |
| 许可 | Apache-2.0 |
| 校验 | 每个文件固定 SHA256，下载完成后校验 |

### 设置

- 索引使用的 CPU 线程数（0 = 自动，约 2/3 逻辑核心）
- 启动时自动打开浏览器
- 清除索引、清除缩略图缓存、清除全部数据（模型文件保留）
- 查看数据目录与版本号
- 顶栏可切换主题：浅色 / 深色 / 跟随系统

### 支持的格式

`jpg` / `jpeg` / `png` / `gif` / `webp` / `bmp` / `tiff` / `tif` / `heic` / `heif`

动图 GIF、WebP 只取第一帧；ICO 不再作为图片格式索引（仅保留为程序自身图标）。

### 明确不做的事

OCR 文字识别、以图搜图、收藏 / 标签 / 整理文件、删除原文件、常驻后台实时监控、自动更新、遥测。

## 常见问题

**索引要多久？** 取决于图片数量和 CPU。在 i7-14700 上实测约 19 张/秒，1 万张约 9 分钟；索引期间可以正常搜索已完成的图片，界面显示进度和预计剩余时间。

**搜索有多快？** 一句话编码约 50–65 毫秒，向量比对和筛选在毫秒级，10 万张以内整体在 100 毫秒左右。

**数据放在哪里？** 默认 `%LOCALAPPDATA%\ImgSearch`：`imgsearch.db`（索引）、`thumbs/`（缩略图缓存）、`logs/`（日志）、`model/`（模型文件）、`settings.json`（设置）。可用环境变量 `IMGSEARCH_DATA_DIR` 或命令行 `--data-dir` 覆盖。卸载 = 删除程序目录，再在设置里清除全部数据即可。

**没有网络怎么下载模型？** 打开 [ModelScope 模型页面](https://modelscope.cn/models/Xenova/chinese-clip-vit-base-patch16)，把 `onnx/model.onnx`、`tokenizer.json`、`tokenizer_config.json`、`preprocessor_config.json` 下载到 `%LOCALAPPDATA%\ImgSearch\model\`（保持 `onnx/` 相对路径），然后在「模型」弹窗里点「检查模型文件」。

**为什么搜某些词效果不好？** 模型擅长描述画面的词（物体、颜色、场景、动作），对抽象词（“图标”“截图”）或图片里的文字内容效果较弱；这类需求可以配合文件名筛选。

**会修改或上传我的图片吗？** 不会。索引和搜索都是只读操作，程序只监听 `127.0.0.1` 并要求本机令牌，图片不离开你的电脑。

**为什么不用体积更小的 int8 量化模型？** 实测三种 int8 方案与 fp32 的检索结果重合度只有 50–60%，未达到预设的 97% 门槛，因此采用 fp32 原版。完整数据见 [docs/benchmark.md](docs/benchmark.md)。

## 技术说明

- **模型**：[Chinese-CLIP ViT-B/16](https://github.com/OFA-Sys/Chinese-CLIP)（Apache-2.0），ONNX 格式由 [Xenova](https://huggingface.co/Xenova/chinese-clip-vit-base-patch16) 转换，fp32 精度，用 onnxruntime 在 CPU 上推理
- **索引**：图片经 Pillow（含 pillow-heif）解码、EXIF 方向校正、缩放到 224×224、归一化后送入视觉塔，得到 512 维归一化向量，以 BLOB 存入 SQLite；同时生成长边 256 px 的 JPEG 缩略图缓存
- **搜索**：文字经 WordPiece 分词送入文本塔得到 512 维向量，与内存中全部图片向量做矩阵乘法（点积即余弦相似度），再应用筛选、严格模式、近似去重和分页
- **近似去重**：结果按分数从高到低遍历，若某张图与已保留的任一张向量相似度大于 0.97 则合并；完全相同的文件在索引阶段按 SHA256 合并为一条记录并保留全部路径
- **后端**：Python 3.12 + FastAPI + SQLite + onnxruntime + Pillow + tokenizers
- **前端**：原生 HTML / CSS / JavaScript，无构建步骤，文案集中在 `imgsearch/ui/i18n/zh-CN.js`
- **打包**：PyInstaller onedir，随包携带 VC++ 运行库并在启动时预加载（兼容仍装着旧运行库的电脑），压缩为单一顶层目录的 zip

## 从源码运行

需要 Python 3.12+ 和 [uv](https://docs.astral.sh/uv/)：

```powershell
uv sync
uv run python -m imgsearch
```

常用参数：

| 参数 | 说明 |
| --- | --- |
| `--no-tray` | 前台运行服务，方便调试，Ctrl+C 退出 |
| `--no-browser` | 启动时不自动打开浏览器 |
| `--data-dir <目录>` | 指定数据目录（模型需放在该目录的 `model/` 下） |
| `--port <端口>` | 指定起始端口（默认 17860，被占用时自动顺延） |

运行测试与检查：

```powershell
uv run pytest
uv run ruff check imgsearch tests scripts spike
```

## 构建与发布

```powershell
pwsh scripts/build.ps1          # 生成 dist/ImgSearch/ 和 dist/ImgSearch-<版本>-win-x64.zip
pwsh scripts/build.ps1 -NoZip   # 只生成 dist/ImgSearch/，测试阶段直接运行 exe
```

推送到 `v*` 标签时，GitHub Actions 会自动运行测试、构建并发布 zip 到 GitHub Releases。

## 目录结构

```
imgsearch/          后端源码
  ui/               网页界面（index.html / style.css / app.js / i18n / 图标）
  store.py          SQLite 存储与图片索引
  model.py          模型加载、图片预处理与编码
  indexer.py        后台索引器
  search.py         内存检索、筛选、严格模式与近似合并
  server.py         FastAPI 接口与令牌校验
  launcher.py       单实例、托盘、日志、打开浏览器
  app.py            应用装配与状态
  downloader.py     ModelScope 下载器（断点续传、校验）
tests/              单元测试
spike/              基准测试与实验脚本
scripts/            构建、图标生成、测试图片抓取、许可证收集
packaging/          PyInstaller 规格与入口
docs/               基准报告与 README 效果图
```

## 许可证

代码以 [MIT 许可证](LICENSE) 发布。模型 Chinese-CLIP 以 Apache-2.0 许可证发布；发布包的 `licenses/` 目录附带全部第三方组件的许可证文本。

---

**English (short):** ImgSearch is an open-source, portable Windows tool that indexes images in folders you choose and lets you search them with a natural-language description of the picture (Chinese works best). It runs fully locally with a Chinese-CLIP model (ONNX, fp32, CPU), ships as a dependency-free zip, and is built with Python (FastAPI, SQLite, onnxruntime) and a vanilla web UI. Download the zip from Releases, unzip, run `ImgSearch.exe`. Code: MIT; model: Apache-2.0.
