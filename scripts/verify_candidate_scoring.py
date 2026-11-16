# -*- coding: utf-8 -*-
"""
候选打分范式最小验证 v2（不接主链路，只读跑分）

v1 结论：cross-encoder 用 "列名 取值为 X" 作候选文档时 top-1 仅 8/15，
且概率极平（gap≈0.005），输给双塔余弦（11/15）。
本版回答一个问题：是范式不成立，还是候选构造不对？

测三种候选表示 × cross-encoder：
  context  列名 取值为 X        （v1 用过的）
  bare     X                   （裸值，最短）
  nli      问句 + 其中「列名」的值取 X   （把 query 塞进候选，接近蕴含判定）

另输出余弦的 top1-top2 间隔，判断 73% 是否也只是分数平、靠运气。

用法：backend/venv/Scripts/python.exe scripts/verify_candidate_scoring.py
"""
import sys
import numpy as np

CASES = [
    dict(id="A1", col="客户风险等级", q="统计风险等级为「高风险」的客户数量",
         cands=["平衡", "保守", "成长", "进取", "稳健"], gold={"进取", "成长"}),
    dict(id="A2", col="客户风险等级", q="有多少稳健型的客户",
         cands=["平衡", "保守", "成长", "进取", "稳健"], gold={"稳健"}),
    dict(id="A3", col="客户风险等级", q="保守型投资者一共几个",
         cands=["平衡", "保守", "成长", "进取", "稳健"], gold={"保守"}),
    dict(id="A4", col="客户风险等级", q="激进型客户有多少",
         cands=["平衡", "保守", "成长", "进取", "稳健"], gold={"进取"}),
    dict(id="A5", col="客户风险等级", q="风险偏好处于中等的客户",
         cands=["平衡", "保守", "成长", "进取", "稳健"], gold={"平衡"}),
    dict(id="B1", col="对手方信用评级", q="信用评级为 A 的对手方有几家",
         cands=["A+", "AA", "A", "BBB", "BB", "B", "CCC", "D"], gold={"A"}),
    dict(id="B2", col="对手方信用评级", q="投资级的交易对手方",
         cands=["A+", "AA", "A", "BBB", "BB", "B", "CCC", "D"],
         gold={"A+", "AA", "A", "BBB"}),
    dict(id="B3", col="对手方信用评级", q="属于投机级或垃圾级的对手方",
         cands=["A+", "AA", "A", "BBB", "BB", "B", "CCC", "D"],
         gold={"BB", "B", "CCC", "D"}),
    dict(id="C1", col="产品风险评级", q="风险等级为中等的产品有多少",
         cands=["1", "2", "3", "4", "5"], gold={"3"}),
    dict(id="C2", col="产品风险评级", q="风险最高的产品",
         cands=["1", "2", "3", "4", "5"], gold={"5"}),
    dict(id="C3", col="产品风险评级", q="风险最低的产品",
         cands=["1", "2", "3", "4", "5"], gold={"1"}),
    dict(id="D1", col="客户类型", q="公司客户有多少",
         cands=["个人", "机构", "养老金", "家族信托"], gold={"机构"}),
    dict(id="D2", col="客户类型", q="个人客户数量",
         cands=["个人", "机构", "养老金", "家族信托"], gold={"个人"}),
    dict(id="E1", col="产品类型", q="货币基金规模",
         cands=["股票型", "QDII", "混合型", "货币型", "另类投资", "债券型"],
         gold={"货币型"}),
    dict(id="E2", col="产品类型", q="债券型基金的数量",
         cands=["股票型", "QDII", "混合型", "货币型", "另类投资", "债券型"],
         gold={"债券型"}),
]

DOC_MODES = {
    "context": lambda c, v: f"{c['col']} 取值为 {v}",
    "bare": lambda c, v: f"{v}",
    "nli": lambda c, v: f"{c['q']}　其中「{c['col']}」的值取 {v}",
}


def softmax(x):
    x = np.asarray(x, dtype=np.float64)
    e = np.exp(x - x.max())
    return e / e.sum()


def top1(scores, cands):
    order = np.argsort(scores)[::-1]
    gap = float(scores[order[0]] - scores[order[1]]) if len(scores) > 1 else 1.0
    return cands[order[0]], gap, order


def main():
    from sentence_transformers import CrossEncoder, SentenceTransformer

    print("加载模型…", flush=True)
    ce = CrossEncoder("BAAI/bge-reranker-base", local_files_only=True)
    st = SentenceTransformer("BAAI/bge-m3", local_files_only=True)
    print("就绪\n", flush=True)

    n = len(CASES)
    hit_ce = {m: 0 for m in DOC_MODES}
    hit_cos = 0
    lines = []

    for c in CASES:
        q, cands, gold = c["q"], c["cands"], c["gold"]

        # 余弦（双塔）—— 候选用 context 表示，与线上检索一致
        docs_ctx = [DOC_MODES["context"](c, v) for v in cands]
        emb = st.encode([q] + docs_ctx, normalize_embeddings=True, show_progress_bar=False)
        cos_scores = (emb[1:] @ emb[0]).tolist()
        cos_top, cos_gap, _ = top1(cos_scores, cands)
        if cos_top in gold:
            hit_cos += 1

        # cross-encoder × 三种候选构造
        ce_res = {}
        for mode, fn in DOC_MODES.items():
            docs = [fn(c, v) for v in cands]
            logits = ce.predict([(q, d) for d in docs], show_progress_bar=False)
            prob = softmax(logits)
            t, g, _ = top1(prob, cands)
            ce_res[mode] = (t, g, float(prob.max()))
            if t in gold:
                hit_ce[mode] += 1

        lines.append((c["id"], q, gold, cos_top, cos_gap, ce_res))

    print(f"{'用例':<4} {'问句':<26} {'期望':<11} {'余弦top1':<8} {'cosGap':>6}  "
          f"{'CE-context':<10} {'CE-bare':<8} {'CE-nli':<8}")
    print("-" * 108)
    for cid, q, gold, ct, cg, ce_res in lines:
        print(f"{cid:<4} {q[:24]:<26} {'/'.join(sorted(gold))[:9]:<11} {ct:<8} {cg:>6.3f}  "
              f"{ce_res['context'][0]:<10} {ce_res['bare'][0]:<8} {ce_res['nli'][0]:<8}")

    print("-" * 108)
    print(f"{'余弦 bge-m3':<16} top-1 {hit_cos}/{n}  ({hit_cos/n:.0%})")
    for mode in DOC_MODES:
        print(f"{'CE / ' + mode:<16} top-1 {hit_ce[mode]}/{n}  ({hit_ce[mode]/n:.0%})")

    print("\nCE 三种构造下的最高概率分布（看是否分得开）")
    for mode in DOC_MODES:
        ps = [r[5][mode][2] for r in lines]
        gs = [r[5][mode][1] for r in lines]
        print(f"  {mode:<9} p1 中位 {np.median(ps):.3f}  最小 {min(ps):.3f}  "
              f"gap 中位 {np.median(gs):.3f}")

    # ── 余弦 top-k 覆盖率：判断「预筛候选再交给 LLM」是否安全 ──
    print("\n余弦 top-k 覆盖率（正确答案是否落在前 k 个候选里）")
    for k in (1, 2, 3, 5):
        ok_all = ok_txt = 0
        n_txt = 0
        for c in CASES:
            q, cands, gold = c["q"], c["cands"], c["gold"]
            docs = [DOC_MODES["context"](c, v) for v in cands]
            emb = st.encode([q] + docs, normalize_embeddings=True, show_progress_bar=False)
            sc = emb[1:] @ emb[0]
            order = np.argsort(sc)[::-1][:k]
            picked = {cands[i] for i in order}
            hit = bool(picked & gold)
            ok_all += hit
            if not all(str(v).isdigit() for v in cands):
                n_txt += 1
                ok_txt += hit
        print(f"  top{k}: 全部 {ok_all}/15   文本枚举列 {ok_txt}/{n_txt}")


if __name__ == "__main__":
    sys.exit(main())
