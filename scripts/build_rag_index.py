"""
RAG 索引构建脚本

用法:
  python scripts/build_rag_index.py              # 构建所有索引
  python scripts/build_rag_index.py --table-qa   # 仅构建题目匹配索引
  python scripts/build_rag_index.py --sql        # 仅构建 SQL few-shot 索引

功能:
  1. 读取 787 道非结构化题目 → embedding → 存入 ChromaDB
  2. 读取 benchmark.json 的 SQL 示例 → embedding → 存入 ChromaDB
  3. 支持增量更新（索引已存在时跳过）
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


def main():
    parser = argparse.ArgumentParser(description="RAG 索引构建")
    parser.add_argument("--table-qa", action="store_true", help="仅构建题目匹配索引")
    parser.add_argument("--sql", action="store_true", help="仅构建 SQL few-shot 索引")
    parser.add_argument("--force", action="store_true", help="强制重建（删除旧索引）")
    args = parser.parse_args()

    # 检查依赖
    try:
        import chromadb  # noqa: F401
        from sentence_transformers import SentenceTransformer  # noqa: F401
    except ImportError as e:
        print(f"❌ 缺少依赖: {e}")
        print("请先安装: pip install chromadb sentence-transformers")
        sys.exit(1)

    build_all = not args.table_qa and not args.sql

    print("=" * 50)
    print("RAG 索引构建工具")
    print("=" * 50)

    # 强制重建时清除旧 collection
    if args.force:
        print("🗑️  强制重建模式：清除旧索引...")
        client = rag._get_client()
        if client:
            for coll_name in [rag.COLL_TABLE_QA, rag.COLL_SQL_FEWSHOT]:
                try:
                    client.delete_collection(coll_name)
                    print(f"  已删除: {coll_name}")
                except Exception:
                    pass

    results = {}

    if build_all or args.table_qa:
        results["table_qa"] = build_table_qa()

    if build_all or args.sql:
        results["sql_fewshot"] = build_sql_fewshot()

    print("\n" + "=" * 50)
    print("构建结果汇总:")
    for name, count in results.items():
        status = "✅" if count > 0 else "⚠️"
        print(f"  {status} {name}: {count} 条")
    print("=" * 50)


if __name__ == "__main__":
    main()

