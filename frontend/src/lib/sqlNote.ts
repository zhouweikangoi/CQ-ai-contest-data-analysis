/**
 * 从 SQL 提取"说明注释"（LLM 降级维度时的说明，如
 * `-- 说明: 数据无「城市」字段，已改用「客户类型」统计`）
 */
export function extractSqlNote(sql?: string): string {
  if (!sql) return "";
  const line = sql.match(/--\s*说明[:：]?\s*([^\n]+)/);
  if (line) return line[1].trim();
  const block = sql.match(/\/\*\s*说明[:：]?\s*([^*]+)\*\//);
  return block ? block[1].trim() : "";
}
