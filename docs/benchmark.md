# 基准冲刺记录（2026-12-29）

目的：在正式开发前，用本机真实图片把"索引速度"和"量化精度损失"从估算变成实测数字。
脚本在 `spike/`，可重复运行；测试集为 2,255 张本机图片（截图、聊天图、项目素材 + 900 张软件图标作干扰项）。

## 环境

i7-14700（20 核 / 28 线程）、31.7 GB 内存、无独立显卡；onnxruntime 1.32.0 CPU；模型 `Xenova/chinese-clip-vit-base-patch16`（ModelScope）。

## 速度

| 项目 | 实测 |
|---|---|
| 解码 + 预处理（小图为主） | 串行 7.0 ms/张；4 线程 0.75 ms/张 |
| 视觉推理 fp32（753 MB） | 45–55 ms/张（14–28 线程，批 32） |
| 视觉推理 int8（190 MB） | 30–40 ms/张（8–14 线程，批 8–32） |
| 端到端索引 fp32（解码 4 线程 + 推理 14 线程，批 32） | 18.6 张/秒 → 1 万张约 9 分钟 |
| 端到端索引 int8 | 25–39 张/秒 → 1 万张约 4–7 分钟 |
| 文本查询编码 fp32 | 63 ms/句（含一次占位视觉前向） |

结论：fp32 比 int8 慢约 1.8 倍，但 1 万张 9 分钟仍在可接受范围内。

## 精度（int8 是否可用）

验收门槛：int8 版与 fp32 版在 30 句中文查询上的 top-50 重合度 ≥ 97%。

| 模型文件 | 大小 | 同图向量余弦（均值 / 最低） | top-50 重合 | top-10 重合 |
|---|---|---|---|---|
| `model_quantized.onnx`（Xenova，7 位权重） | 190.8 MB | 0.951 / 0.790 | 58.7% | 50.7% |
| `model_uint8.onnx`（Xenova） | 190.2 MB | 0.956 / 0.810 | 50.2% | 42.7% |
| `model_int8_dyn.onnx`（本次用 onnxruntime 量化） | 190.9 MB | 0.960 / 0.818 | 59.8% | 55.7% |

三种 int8 方案全部**未通过**门槛。弱标签绝对准确率（图标目录、QQ 表情目录、浏览器截图目录、项目素材目录）在三者和 fp32 之间差异都在噪声范围内，说明测试集偏图标/表情包、分不出高下；但也无法证明 int8 无损。重合度与查询的"分数间隔"正相关（Spearman 0.40）：查询越明确，两版越一致。

**决定**：按约定的回退规则采用 **fp32 原版**（753 MB）。ModelScope 实测下载 14 MB/s，58 秒下完。模型做成配置项，将来若有经校准的静态量化方案能通过门槛，可再切换。

## 过程中发现的坑

- 开发机 System32 的 `msvcp140.dll` 是 2018 年的 14.16 版，onnxruntime 1.3x 导入即崩溃（0xC0000005）。`os.add_dll_directory` 无效，必须用完整路径**预加载**新版 DLL（见 `spike/_bootstrap.py`）。正式软件随包携带运行库并在启动时预加载。
- ModelScope 上大文件（LFS）走 CDN 很快，小文件（分词器配置）通道慢且会提前断开，下载器必须有断点重试（已实现）。
- `tokenizers` ≥ 1.0 的 API 有变：`Tokenizer` 需先 `compile()` 再 `encode`，`Encoding` 不再有 `tokens` 字段。
- 用户内容目录若包含 `node_modules`，会带入上千张图标；索引器默认排除 `node_modules`、`.git` 等目录。

## 复现

```
uv sync
python spike/download_model.py            # 下载全部文件（含对照用的 fp32）
python spike/collect_images.py            # 收集测试集
python spike/bench_speed.py               # 速度
python spike/bench_recall.py              # 召回一致性 + 可视化报告 spike/output/report.html
```
