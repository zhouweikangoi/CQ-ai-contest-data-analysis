/**
 * 域内表信息共享获取（悬浮球域下拉 + 网页版概览卡共用）
 * 数据源：GET /api/domains/{domain}/schema（表名 + 中文名 + 行数）
 * 模块级缓存避免重复请求；上传/删除域后调用 clearDomainTablesCache 失效
 */

export interface DomainTableInfo {
  /** 表名（自定义域 = 上传文件名去扩展名） */
  name: string;
  /** 表中文名/注释（可能为空） */
  cn: string;
  row_count: number;
}

const cache = new Map<string, Promise<DomainTableInfo[]>>();

export function fetchDomainTables(domain: string): Promise<DomainTableInfo[]> {
  const cached = cache.get(domain);
  if (cached) return cached;
  const p = fetch(`/api/domains/${encodeURIComponent(domain)}/schema`)
    .then((r) => r.json())
    .then((data) => {
      const tables: DomainTableInfo[] = [];
      for (const t of data.tables || []) {
        tables.push({
          name: t.name,
          cn: t.cn || "",
          row_count: typeof t.row_count === "number" ? t.row_count : 0,
        });
      }
      return tables;
    })
    .catch(() => [] as DomainTableInfo[]);
  cache.set(domain, p);
  return p;
}

/** 清除缓存（上传新域 / 删除域后调用，保证列表即时反映） */
export function clearDomainTablesCache(domain?: string): void {
  if (domain) cache.delete(domain);
  else cache.clear();
}
