import { useEffect, useState } from "react";

interface Props {
  columns: string[];
  rows: (string | number)[][];
}

const PAGE_SIZE = 50;

export default function ResultTable({ columns, rows }: Props) {
  const [page, setPage] = useState(0);

  // 新查询结果到达时回到第一页（避免停留在旧结果的页码）
  useEffect(() => {
    setPage(0);
  }, [rows]);

  if (!columns.length) return null;

  const totalPages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const currentPage = Math.min(page, totalPages - 1);
  const start = currentPage * PAGE_SIZE;
  const visibleRows = rows.slice(start, start + PAGE_SIZE);

  return (
    <div className="result-table-wrapper">
      <table className="result-table">
        <thead>
          <tr>
            {columns.map((col, i) => (
              <th key={i}>{col}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {visibleRows.map((row, i) => (
            <tr key={start + i}>
              {row.map((cell, j) => (
                <td key={j}>
                  {typeof cell === "number" ? cell.toLocaleString() : String(cell)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>

      {/* 分页控件：超过一页才显示 */}
      {rows.length > PAGE_SIZE ? (
        <div className="result-pagination">
          <span className="result-count">
            共 {rows.length} 条 · 第 {currentPage + 1}/{totalPages} 页
          </span>
          <div className="result-page-btns">
            <button
              className="result-page-btn"
              disabled={currentPage === 0}
              onClick={() => setPage(currentPage - 1)}
            >
              ◀ 上一页
            </button>
            <button
              className="result-page-btn"
              disabled={currentPage >= totalPages - 1}
              onClick={() => setPage(currentPage + 1)}
            >
              下一页 ▶
            </button>
          </div>
        </div>
      ) : (
        <div className="result-count">共 {rows.length} 条结果</div>
      )}
    </div>
  );
}
