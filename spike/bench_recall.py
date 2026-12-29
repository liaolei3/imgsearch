"""召回基准。

1) 对测试集全部图片分别用量化版和 fp32 计算向量（同一批解码结果喂给两个模型），记录吞吐；
2) 计算同一张图在两版模型下向量的余弦相似度（量化保真度）；
3) 用 30 句中文查询在两版模型下各取 top-50，计算重合度（召回一致性），对照验收门槛 97%；
4) 生成可视化：每句查询一张对比图（上排量化版 top-10，下排 fp32 top-10）+ HTML 报告。

用法：python spike/bench_recall.py
输出：spike/output/recall.json、spike/output/sheets/*.png、spike/output/report.html
"""

from __future__ import annotations

import html
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import numpy as np
from common import (
    FP32,
    OUTPUT_DIR,
    QUANTIZED,
    encode_images,
    encode_texts,
    load_image,
    load_session,
    load_tokenizer,
    preprocess,
)
from PIL import Image, ImageDraw

TOPK = 50
GATE = 0.97
BATCH = 32
THREADS = 14
QUERIES = [
    "一只猫", "一只狗", "汽车", "风景", "人物", "美食", "报错弹窗截图", "代码编辑器界面", "一张图表",
    "聊天记录截图", "卡通表情包", "可爱的动画角色", "红色图标", "蓝色图标", "箭头图标", "文件夹图标",
    "文字文档", "表格", "建筑", "花", "树木", "天空", "手机截图", "网页设计稿", "logo", "按钮",
    "设置图标", "人物头像", "黑白图片", "地图",
]


def compute_embeddings(manifest: list[dict]) -> tuple[np.ndarray, np.ndarray, list[dict], float]:
    """返回 (量化版向量, fp32 向量, 成功编码的条目, 吞吐 张/秒)。"""
    sq, sf = load_session(QUANTIZED, THREADS), load_session(FP32, THREADS)
    paths = [m["path"] for m in manifest]
    used: list[dict] = []
    eq, ef = [], []
    t0 = time.perf_counter()

    def decode(p: str):
        try:
            return preprocess(load_image(p))
        except Exception:  # noqa: BLE001
            return None

    with ThreadPoolExecutor(4) as ex:
        for i in range(0, len(paths), BATCH):
            chunk = manifest[i : i + BATCH]
            arrs = list(ex.map(decode, [m["path"] for m in chunk]))
            keep = [(m, a) for m, a in zip(chunk, arrs, strict=True) if a is not None]
            if not keep:
                continue
            batch = np.stack([a for _, a in keep])
            eq.append(encode_images(sq, batch))
            ef.append(encode_images(sf, batch))
            used.extend(m for m, _ in keep)
            if (i // BATCH) % 10 == 0:
                print(f"  {i + len(chunk)}/{len(paths)}", flush=True)
    elapsed = time.perf_counter() - t0
    return np.vstack(eq), np.vstack(ef), used, len(used) / elapsed


def sheet(query: str, top_q: list[int], top_f: list[int], used: list[dict], out: Path, thumb: int = 112) -> None:
    w = 10 * (thumb + 4) + 4
    img = Image.new("RGB", (w, 2 * (thumb + 4) + 24), "white")
    d = ImageDraw.Draw(img)
    for row, top in enumerate((top_q, top_f)):
        y = row * (thumb + 4) + 24
        for col, idx in enumerate(top[:10]):
            try:
                with Image.open(used[idx]["path"]) as im:
                    im = im.convert("RGB")
                    im.thumbnail((thumb, thumb))
                    img.paste(im, (4 + col * (thumb + 4), y))
            except Exception:  # noqa: BLE001, S110
                pass
    d.text((4, 4), f"{query}   (top: quantized / bottom: fp32)", fill="black")
    img.save(out)


def main() -> int:
    manifest = json.loads((OUTPUT_DIR / "manifest.json").read_text(encoding="utf-8"))
    print(f"computing embeddings for {len(manifest)} images ...")
    eq, ef, used, thr = compute_embeddings(manifest)
    print(f"encoded {len(used)} images, {thr:.1f} 张/秒 (两个模型合计)")

    # 量化保真度
    fidelity = np.sum(eq * ef, axis=1)
    rec = {
        "n_images": len(used),
        "failed": len(manifest) - len(used),
        "fidelity_cosine": {
            "mean": float(fidelity.mean()),
            "p1": float(np.percentile(fidelity, 1)),
            "min": float(fidelity.min()),
        },
        "queries": [],
    }

    tok = load_tokenizer()
    sq, sf = load_session(QUANTIZED, THREADS), load_session(FP32, THREADS)
    tq, tf = encode_texts(sq, tok, QUERIES), encode_texts(sf, tok, QUERIES)
    # 预先把每个查询的相似度矩阵算好（N 张 × 512 的矩阵乘 30 条查询向量）
    sim_q, sim_f = eq @ tq.T, ef @ tf.T

    sheets = OUTPUT_DIR / "sheets"
    sheets.mkdir(exist_ok=True)
    overlaps, overlaps10 = [], []
    rows_html = []
    for qi, q in enumerate(QUERIES):
        order_q, order_f = np.argsort(-sim_q[:, qi]), np.argsort(-sim_f[:, qi])
        top_q, top_f = order_q[:TOPK], order_f[:TOPK]
        ov = len(set(top_q.tolist()) & set(top_f.tolist())) / TOPK
        ov10 = len(set(order_q[:10].tolist()) & set(order_f[:10].tolist())) / 10
        overlaps.append(ov)
        overlaps10.append(ov10)
        rec["queries"].append({"query": q, "overlap@50": ov, "overlap@10": ov10,
                               "top_quantized": [used[i]["path"] for i in order_q[:10]],
                               "top_fp32": [used[i]["path"] for i in order_f[:10]]})
        sheet(q, order_q[:10].tolist(), order_f[:10].tolist(), used, sheets / f"{qi:02d}.png")
        print(f"  {q:10s} overlap@50={ov:.2f}  overlap@10={ov10:.2f}")
        rows_html.append(
            f"<h3>{html.escape(q)} <small>overlap@50 {ov:.2f} · overlap@10 {ov10:.2f}</small></h3>"
            + _row(order_q[:10], used, "量化版") + _row(order_f[:10], used, "fp32")
        )

    rec["overlap@50"] = {"mean": float(np.mean(overlaps)), "min": float(np.min(overlaps))}
    rec["overlap@10"] = {"mean": float(np.mean(overlaps10)), "min": float(np.min(overlaps10))}
    rec["gate"] = GATE
    rec["gate_passed"] = bool(np.mean(overlaps) >= GATE)
    (OUTPUT_DIR / "recall.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    np.save(OUTPUT_DIR / "emb_quantized.npy", eq)
    np.save(OUTPUT_DIR / "emb_fp32.npy", ef)
    (OUTPUT_DIR / "used.json").write_text(json.dumps(used, ensure_ascii=False), encoding="utf-8")

    summary = (
        f"<h1>Chinese-CLIP 量化版 vs fp32 召回一致性</h1>"
        f"<p>图片 {len(used)} 张（失败 {rec['failed']}），查询 {len(QUERIES)} 句。</p>"
        f"<p>同一张图两版向量的余弦相似度：均值 {fidelity.mean():.4f}，1% 分位 {rec['fidelity_cosine']['p1']:.4f}，"
        f"最低 {fidelity.min():.4f}。</p>"
        f"<p>top-50 重合度：均值 {rec['overlap@50']['mean']:.4f}，最低 {rec['overlap@50']['min']:.2f}；"
        f"top-10 重合度：均值 {rec['overlap@10']['mean']:.4f}。</p>"
        f"<p>验收门槛 {GATE:.0%}：<b>{'通过' if rec['gate_passed'] else '未通过'}</b></p>"
    )
    (OUTPUT_DIR / "report.html").write_text(
        "<meta charset=utf-8><style>body{font-family:sans-serif;background:#f4f4f4;margin:16px}"
        "img{height:96px;margin:2px;vertical-align:top}small{color:#666}</style>"
        + summary + "".join(rows_html),
        encoding="utf-8",
    )
    print(json.dumps({k: v for k, v in rec.items() if k != "queries"}, ensure_ascii=False, indent=1))
    print("report:", OUTPUT_DIR / "report.html")
    return 0


def _row(order: list, used: list[dict], label: str) -> str:
    imgs = "".join(f'<img src="file:///{html.escape(used[i]["path"]).replace(chr(92), "/")}" title="{html.escape(used[i]["path"])}">' for i in order)
    return f"<div><b>{label}</b><br>{imgs}</div>"


if __name__ == "__main__":
    sys.exit(main())
