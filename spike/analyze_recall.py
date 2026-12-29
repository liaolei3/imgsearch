"""把若干模型变体与 fp32 对照，判断量化是否真的伤害了检索质量。

指标：
- 保真度：同一张图两版向量的余弦相似度（均值 / 1% 分位 / 最低）
- 重合度：top-50、top-10 与 fp32 的重合比例（原始门槛口径）
- 参考集召回：fp32 前 20 名有多少落在变体的前 50 名（对尾部噪声更鲁棒）
- 分数间隔：fp32 的 top-10 最低分比中位数高多少（判断排序本身稳不稳）
- 弱标签准确率：用文件来源当标签（图标目录、QQ 表情目录、浏览器截图目录、项目素材目录），
  算每个模型自己的 precision@10 与 recall@100——这是不依赖 fp32 的绝对指标。

用法：python spike/analyze_recall.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import numpy as np
from common import (
    FP32,
    OUTPUT_DIR,
    encode_texts,
    load_session,
    load_tokenizer,
)

QUERIES = [
    "一只猫", "一只狗", "汽车", "风景", "人物", "美食", "报错弹窗截图", "代码编辑器界面", "一张图表",
    "聊天记录截图", "卡通表情包", "可爱的动画角色", "红色图标", "蓝色图标", "箭头图标", "文件夹图标",
    "文字文档", "表格", "建筑", "花", "树木", "天空", "手机截图", "网页设计稿", "logo", "按钮",
    "设置图标", "人物头像", "黑白图片", "地图",
]
# (名称, 查询词列表, 期望命中的来源集合)
WEAK_LABELS = [
    ("图标", ["图标", "应用图标", "软件图标", "一个小图标"], {"软件图标(干扰)", "系统图标(干扰)"}),
    ("表情包", ["表情包", "卡通表情", "搞笑表情"], {"QQ 聊天图与表情"}),
    ("浏览器截图", ["浏览器截图", "网页截图", "电脑截图"], {"AI 浏览器截图"}),
    ("项目素材", ["设计素材", "插画", "矢量插图"], {"项目素材"}),
]
VARIANTS = [("xenova_quantized", "emb_quantized", "onnx/model_quantized.onnx"),
            ("xenova_uint8", "emb_model_uint8", "onnx/model_uint8.onnx"),
            ("ort_int8_dyn", "emb_model_int8_dyn", "onnx/model_int8_dyn.onnx")]


def main() -> int:
    ref = np.load(OUTPUT_DIR / "emb_fp32.npy")
    used = json.loads((OUTPUT_DIR / "used.json").read_text(encoding="utf-8"))
    sources = np.array([u["source"] for u in used])
    extra = [q for _, qs, _ in WEAK_LABELS for q in qs if q not in QUERIES]
    all_queries = QUERIES + extra
    tok = load_tokenizer()
    sess_ref = load_session(FP32, 8)
    t_ref = encode_texts(sess_ref, tok, all_queries)
    sim_ref = ref @ t_ref.T
    order_ref = np.argsort(-sim_ref, axis=0)
    n = len(QUERIES)

    # fp32 自身的排序稳定性：top-10 最低分与中位数之差
    med = np.median(sim_ref[:, :n], axis=0)
    gap = sim_ref[order_ref[:10, :n], np.arange(n)].min(axis=0) - med
    print("fp32 分数间隔（top-10 最低分 − 中位数）：", " ".join(f"{g:.3f}" for g in gap))

    report: dict = {"fp32": _weak(sim_ref, sources, WEAK_LABELS, all_queries)}
    print("\n== 弱标签绝对准确率 ==")
    print("fp32    ", json.dumps(report["fp32"], ensure_ascii=False))
    base = {k: float(np.mean([s in v for s in sources])) for k, _, v in WEAK_LABELS}
    print("随机基线  ", json.dumps({k: round(v, 3) for k, v in base.items()}, ensure_ascii=False))

    for name, emb_file, rel in VARIANTS:
        p = OUTPUT_DIR / f"{emb_file}.npy"
        if not p.exists():
            print(f"[skip] {name}: {p} 不存在")
            continue
        var = np.load(p)
        if var.shape != ref.shape:
            print(f"[skip] {name}: 形状 {var.shape} 与 fp32 {ref.shape} 不一致")
            continue
        fid = np.sum(ref * var, axis=1)
        sim_v = var @ encode_texts(load_session(rel, 8), tok, all_queries).T
        order_v = np.argsort(-sim_v, axis=0)
        cols = np.arange(n)
        ov50 = np.mean([len(set(order_ref[:50, c]) & set(order_v[:50, c])) / 50 for c in cols])
        ov10 = np.mean([len(set(order_ref[:10, c]) & set(order_v[:10, c])) / 10 for c in cols])
        ref_recall = np.mean([len(set(order_ref[:20, c]) & set(order_v[:50, c])) / 20 for c in cols])
        rev_recall = np.mean([len(set(order_v[:20, c]) & set(order_ref[:50, c])) / 20 for c in cols])
        weak = _weak(sim_v, sources, WEAK_LABELS, all_queries)
        report[name] = {
            "fidelity": {"mean": float(fid.mean()), "p1": float(np.percentile(fid, 1)), "min": float(fid.min())},
            "overlap@50": float(ov50), "overlap@10": float(ov10),
            "fp32_top20_recall@50": float(ref_recall), "variant_top20_in_fp32_top50": float(rev_recall),
            "weak": weak,
        }
        print(f"\n== {name} ==")
        print(json.dumps(report[name], ensure_ascii=False, indent=1))

    (OUTPUT_DIR / "analyze.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


def _weak(sim: np.ndarray, sources: np.ndarray, groups: list, all_queries: list[str]) -> dict:
    out = {}
    for name, queries, expect in groups:
        idx = [all_queries.index(q) for q in queries]
        prec, rec = [], []
        for c in idx:
            order = np.argsort(-sim[:, c])
            prec.append(float(np.mean(np.isin(sources[order[:10]], list(expect)))))
            expect_n = int(np.sum(np.isin(sources, list(expect))))
            rec.append(float(np.sum(np.isin(sources[order[:100]], list(expect)))) / min(100, expect_n))
        out[name] = {"precision@10": round(float(np.mean(prec)), 3), "recall@100": round(float(np.mean(rec)), 3)}
    return out


if __name__ == "__main__":
    sys.exit(main())
