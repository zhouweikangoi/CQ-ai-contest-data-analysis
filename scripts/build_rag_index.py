"""
RAG 索引构建脚本

用法:
  python scripts/build_rag_index.py              # 构建所有索引
  python scripts/build_rag_index.py --table-qa   # 仅构建题目匹配索引
  python scripts/build_rag_index.py --sql        # 仅构建 SQL few-shot 索引
  python scripts/build_rag_index.py --force      # 强制重建（删除旧索引）
  python scripts/build_rag_index.py --download-models   # 预下载 bge-m3 + reranker

Phase 2 升级：
  - Embedding 模型切换为 BAAI/bge-m3（1024 维，更好的中文召回）
  - 末尾构建 BM25 索引 pickle（用于 RRF 混合检索）
  - 写入 _model_marker.json 用于索引版本检测

⚠️ 升级到 bge-m3 后必须运行 `--force` 重建（维度不兼容）；bge-m3 模型 ~2.3GB，
   首次加载较慢。模型现已缓存在 ~/.cache/huggingface（1024 维），日常无需重下。

⚠️ 下载模型时**不要设 HF_ENDPOINT=https://hf-mirror.com**：实测该镜像对 HEAD 请求
   返回 307 跳转到不可达的 huggingface.co，huggingface_hub 会失败。走系统代理直连
   huggingface.co 即可（`pip install`/`SentenceTransformer(...)` 会读系统代理）。
"""
import argparse
import json
import sys
import os
from pathlib import Path

# Windows 控制台编码修复
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
if sys.stdout.encoding != "utf-8":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

# 将 backend 加入 Python 路径
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from core.table_qa import load_task_questions, TASK_FILES
from core import rag


def build_table_qa():
    """构建题目匹配索引"""
    print("📚 构建题目匹配索引...")
    questions_by_task = {}
    for task in TASK_FILES:
        try:
            questions = load_task_questions(task)
            questions_by_task[task] = [
                {"id": q["id"], "question": q["question"]}
                for q in questions
            ]
            print(f"  ✅ {task}: {len(questions)} 题")
        except Exception as e:
            print(f"  ❌ {task}: {e}")

    if not questions_by_task:
        print("⚠️  没有题目可索引")
        return 0

    count = rag.build_table_qa_index(questions_by_task)
    print(f"🎉 题目匹配索引构建完成: {count} 条")
    return count


def build_sql_fewshot():
    """构建 SQL few-shot 索引"""
    print("📚 构建 SQL few-shot 索引...")
    benchmark_path = ROOT / "scripts" / "benchmark.json"
    if not benchmark_path.exists():
        print(f"⚠️  benchmark.json 不存在: {benchmark_path}")
        return 0

    with open(benchmark_path, "r", encoding="utf-8") as f:
        benchmark = json.load(f)

    examples = []
    for item in benchmark:
        examples.append({
            "question": item["question"],
            "sql": item["expected_sql"],
            "domain": item.get("domain", ""),
        })

    if not examples:
        print("⚠️  没有 SQL 示例可索引")
        return 0

    count = rag.build_sql_fewshot_index(examples)
    print(f"🎉 SQL few-shot 索引构建完成: {count} 条")
    return count


def build_bm25_for_collection(collection: str, text_field: str = "question",
                              id_field: str = "id") -> int:
    """
    从 ChromaDB 拉出所有文档，构建 BM25 pickle。
    text_field: 取哪个字段做 BM25 文本（table_qa / sql_fewshot 都用 question）
    """
    print(f"📐 构建 BM25 索引 ({collection})...")
    try:
        client = rag._get_client()
        if client is None:
            print("  ❌ ChromaDB 不可用")
            return 0
        coll = client.get_collection(collection)
        data = coll.get(include=["metadatas", "documents"])
        ids = data.get("ids") or []
        metas = data.get("metadatas") or []
        if not ids:
            print("  ⚠️ collection 为空，跳过 BM25")
            return 0
        # 构造 (id, text) 列表
        from core.rag_hybrid import save_bm25_corpus, bm25_path
        records = []
        for cid, meta in zip(ids, metas):
            meta = meta or {}
            txt = meta.get(text_field) or cid
            records.append((cid, txt))
        save_bm25_corpus(
            corpus_ids=[r[0] for r in records],
            texts=[r[1] for r in records],
            path=bm25_path(collection),
        )
        print(f"  ✅ BM25 pickle 已写入: {bm25_path(collection)} ({len(records)} 条)")
        return len(records)
    except Exception as e:
        print(f"  ❌ BM25 构建失败: {e}")
        return 0


def write_marker():
    """写入 _model_marker.json 记录当前使用的 embedding / rerank 模型"""
    rag.write_marker(rerank_model="BAAI/bge-reranker-base", bm25_version=1)
    print("✅ 模型 marker 已写入")


def main():
    parser = argparse.ArgumentParser(description="RAG 索引构建")
    parser.add_argument("--table-qa", action="store_true", help="仅构建题目匹配索引")
    parser.add_argument("--sql", action="store_true", help="仅构建 SQL few-shot 索引")
    parser.add_argument("--force", action="store_true", help="强制重建（删除旧索引）")
    parser.add_argument("--download-models", action="store_true",
                        help="预下载 bge-m3 + bge-reranker-base 到本地缓存")
    parser.add_argument("--skip-bm25", action="store_true", help="跳过 BM25 索引构建")
    args = parser.parse_args()

    # 检查依赖
    try:
        import chromadb  # noqa: F401
        from sentence_transformers import SentenceTransformer, CrossEncoder  # noqa: F401
    except ImportError as e:
        print(f"❌ 缺少依赖: {e}")
        print("请先安装: pip install chromadb sentence-transformers")
        sys.exit(1)

    build_all = not args.table_qa and not args.sql

    print("=" * 50)
    print("RAG 索引构建工具")
    print("=" * 50)

    # 预下载模型（避免后续 embedding/rerank 阻塞）
    if args.download_models:
        print("📥 预下载模型（首次可能较慢）...")
        try:
            SentenceTransformer(rag._EMBED_MODEL)
            print(f"  ✅ {rag._EMBED_MODEL}")
        except Exception as e:
            print(f"  ❌ {rag._EMBED_MODEL}: {e}")
        try:
            from core import rag_rerank
            CrossEncoder(rag_rerank.DEFAULT_MODEL)
            print(f"  ✅ {rag_rerank.DEFAULT_MODEL}")
        except Exception as e:
            print(f"  ❌ bge-reranker-base: {e}")

    # 强制重建时清除旧 collection + 旧 BM25 + 旧 marker
    if args.force:
        print("🗑️  强制重建模式：清除旧索引...")
        client = rag._get_client()
        if client:
            for coll_name in [rag.COLL_TABLE_QA, rag.COLL_SQL_FEWSHOT]:
                try:
                    client.delete_collection(coll_name)
                    print(f"  已删除 collection: {coll_name}")
                except Exception:
                    pass
        # 删旧 BM25 pickle
        from core.rag_hybrid import bm25_path
        for coll_name in [rag.COLL_TABLE_QA, rag.COLL_SQL_FEWSHOT]:
            p = bm25_path(coll_name)
            if p.exists():
                p.unlink()
                print(f"  已删除 BM25: {p.name}")

    results = {}

    if build_all or args.table_qa:
        results["table_qa"] = build_table_qa()

    if build_all or args.sql:
        results["sql_fewshot"] = build_sql_fewshot()

    # Phase 2：构建 BM25 索引
    if not args.skip_bm25:
        for coll_name in [rag.COLL_TABLE_QA, rag.COLL_SQL_FEWSHOT]:
            if results.get(coll_name.replace("table_qa_questions", "table_qa").replace(
                    "sql_few_shot", "sql_fewshot"), 0) > 0 or build_all:
                count = build_bm25_for_collection(coll_name)
                results[f"bm25_{coll_name}"] = count

    # 写入 marker（仅当 ChromaDB 构建过）
    if any(results.get(k, 0) > 0 for k in ["table_qa", "sql_fewshot"]):
        write_marker()

    print("\n" + "=" * 50)
    print("构建结果汇总:")
    for name, count in results.items():
        status = "✅" if count > 0 else "⚠️"
        print(f"  {status} {name}: {count} 条")
    print("=" * 50)


if __name__ == "__main__":
    main()

