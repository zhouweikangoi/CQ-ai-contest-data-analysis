import { useState, useEffect, useCallback } from "react";
import {
  Dices, Loader2, ChevronLeft, Search, BookOpen,
  Table2, Calculator, Layers, ArrowRight,
} from "lucide-react";
import type {
  TableQaTaskInfo,
  TableQaResponse,
  TaskGroupsResponse,
  QuestionPreviewResponse,
  SearchResultItem,
} from "../types";
import {
  askTableQa,
  fetchTableQaTasks,
  fetchTaskGroups,
  fetchQuestionPreview,
  searchQuestions,
} from "../api/chat";
import SqlCode from "./SqlCode";

interface Props {
  onError: (msg: string) => void;
}

/** 任务类型图标映射 */
const TASK_ICONS: Record<string, typeof Table2> = {
  table_query: Table2,
  multi_step: Layers,
  domain_ops: Calculator,
};

/** 难度标签颜色 */
const DIFFICULTY_COLORS: Record<string, string> = {
  基础: "#16a34a",
  中等: "#d97706",
  进阶: "#dc2626",
};

type Layer = "tasks" | "groups" | "detail";

export default function TableQaPanel({ onError }: Props) {
  // ─── 全局状态 ───
  const [tasks, setTasks] = useState<TableQaTaskInfo[]>([]);
  const [layer, setLayer] = useState<Layer>("tasks");

  // ─── 第一层 → 第二层 ───
  const [selectedTask, setSelectedTask] = useState<string>("");
  const [groups, setGroups] = useState<TaskGroupsResponse | null>(null);
  const [groupsLoading, setGroupsLoading] = useState(false);

  // ─── 第二层 → 第三层 ───
  const [preview, setPreview] = useState<QuestionPreviewResponse | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  // ─── 答题结果 ───
  const [answerLoading, setAnswerLoading] = useState(false);
  const [result, setResult] = useState<TableQaResponse | null>(null);

  // ─── 搜索 ───
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<SearchResultItem[]>([]);
  const [searching, setSearching] = useState(false);

  // 加载任务列表
  useEffect(() => {
    fetchTableQaTasks().then(setTasks).catch(() => {});
  }, []);

  // ─── 第一层：点击任务卡片 → 加载分组 ───
  const handleTaskClick = useCallback(async (task: string) => {
    setSelectedTask(task);
    setLayer("groups");
    setGroupsLoading(true);
    setSearchQuery("");
    setSearchResults([]);
    try {
      const data = await fetchTaskGroups(task);
      setGroups(data);
    } catch {
      onError("加载题目分组失败");
    } finally {
      setGroupsLoading(false);
    }
  }, [onError]);

  // ─── 第二层：点击题目 → 加载预览 ───
  const handleQuestionClick = useCallback(async (taskId: string, qid: string) => {
    setLayer("detail");
    setPreviewLoading(true);
    setResult(null);
    try {
      const data = await fetchQuestionPreview(taskId, qid);
      setPreview(data);
    } catch {
      onError("加载题目预览失败");
    } finally {
      setPreviewLoading(false);
    }
  }, [onError]);

  // ─── 答题 ───
  const handleAsk = useCallback(async (taskId: string, qid: string) => {
    setAnswerLoading(true);
    setResult(null);
    try {
      const resp = await askTableQa({ task: taskId, question_id: qid });
      if (resp.error) {
        onError(resp.error);
      } else {
        setResult(resp);
      }
    } catch (err: unknown) {
      onError(err instanceof Error ? err.message : "请求失败");
    } finally {
      setAnswerLoading(false);
    }
  }, [onError]);

  // ─── 搜索 ───
  const handleSearch = useCallback(async () => {
    const q = searchQuery.trim();
    if (!q) {
      setSearchResults([]);
      return;
    }
    setSearching(true);
    try {
      const results = await searchQuestions(q, 8);
      setSearchResults(results);
    } catch {
      // 静默失败
    } finally {
      setSearching(false);
    }
  }, [searchQuery]);

  // ─── 导航 ───
  const goBack = useCallback(() => {
    if (layer === "detail") {
      setLayer("groups");
      setPreview(null);
      setResult(null);
    } else if (layer === "groups") {
      setLayer("tasks");
      setGroups(null);
      setSearchQuery("");
      setSearchResults([]);
    }
  }, [layer]);

  // ─── 随机出题 ───
  const handleRandom = useCallback(async () => {
    if (!groups) return;
    const allIds: string[] = [];
    groups.groups.forEach((g) => g.question_ids.forEach((id) => allIds.push(id)));
    if (allIds.length === 0) return;
    const randomId = allIds[Math.floor(Math.random() * allIds.length)];
    await handleQuestionClick(selectedTask, randomId);
  }, [groups, selectedTask, handleQuestionClick]);

  return (
    <div className="tqa3">
      {/* ── 面包屑导航 ── */}
      <div className="tqa3-breadcrumb">
        <button
          className={`tqa3-crumb ${layer === "tasks" ? "active" : ""}`}
          onClick={() => { setLayer("tasks"); setGroups(null); setResult(null); }}
        >
          任务类型
        </button>
        {layer !== "tasks" && (
          <>
            <ChevronLeft size={14} className="tqa3-crumb-sep" />
            <button
              className={`tqa3-crumb ${layer === "groups" ? "active" : ""}`}
              onClick={() => { setLayer("groups"); setPreview(null); setResult(null); }}
            >
              {tasks.find((t) => t.task === selectedTask)?.label || selectedTask}
            </button>
          </>
        )}
        {layer === "detail" && (
          <>
            <ChevronLeft size={14} className="tqa3-crumb-sep" />
            <span className="tqa3-crumb active">题目详情</span>
          </>
        )}
      </div>

      {/* ═══ 第一层：任务类型卡片摘要 ═══ */}
      {layer === "tasks" && (
        <div className="tqa3-task-grid">
          {tasks.map((t) => {
            const Icon = TASK_ICONS[t.task] || Table2;
            return (
              <button
                key={t.task}
                className="tqa3-task-card"
                onClick={() => handleTaskClick(t.task)}
              >
                <div className="tqa3-task-icon" style={{ background: `linear-gradient(135deg, ${DIFFICULTY_COLORS[t.difficulty] || "#4f46e5"}22, ${DIFFICULTY_COLORS[t.difficulty] || "#4f46e5"}11)` }}>
                  <Icon size={24} style={{ color: DIFFICULTY_COLORS[t.difficulty] || "#4f46e5" }} />
                </div>
                <div className="tqa3-task-body">
                  <div className="tqa3-task-header">
                    <span className="tqa3-task-label">{t.label}</span>
                    <span
                      className="tqa3-task-diff"
                      style={{ color: DIFFICULTY_COLORS[t.difficulty] || "#4f46e5", background: `${DIFFICULTY_COLORS[t.difficulty] || "#4f46e5"}15` }}
                    >
                      {t.difficulty}
                    </span>
                  </div>
                  <p className="tqa3-task-desc">{t.description}</p>
                  <div className="tqa3-task-footer">
                    <span className="tqa3-task-count">{t.count} 题</span>
                    <span className="tqa3-task-arrow"><ArrowRight size={14} /></span>
                  </div>
                </div>
              </button>
            );
          })}
        </div>
      )}

      {/* ═══ 第二层：题目分组列表 ═══ */}
      {layer === "groups" && (
        <div className="tqa3-groups">
          {/* 搜索 + 随机出题 */}
          <div className="tqa3-groups-toolbar">
            <div className="tqa3-search-box">
              <Search size={15} className="tqa3-search-icon" />
              <input
                className="tqa3-search-input"
                placeholder="搜索题目..."
                value={searchQuery}
                onChange={(e) => {
                  setSearchQuery(e.target.value);
                  if (!e.target.value.trim()) setSearchResults([]);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") handleSearch();
                }}
              />
              {searching && <Loader2 size={14} className="spin" />}
            </div>
            <button className="tqa3-random-btn" onClick={handleRandom} disabled={!groups}>
              <Dices size={15} /> 随机出题
            </button>
          </div>

          {/* 搜索结果 */}
          {searchResults.length > 0 && (
            <div className="tqa3-search-results">
              <p className="tqa3-section-label">搜索结果（{searchResults.length}）</p>
              {searchResults.map((r, i) => (
                <button
                  key={`${r.qid}-${i}`}
                  className="tqa3-search-item"
                  onClick={() => handleQuestionClick(r.task, r.qid)}
                >
                  <span className="tqa3-search-score">{(r.score * 100).toFixed(0)}%</span>
                  <span className="tqa3-search-text">{r.question}</span>
                </button>
              ))}
            </div>
          )}

          {/* 分组列表 */}
          {groupsLoading && (
            <div className="tqa3-loading"><Loader2 size={16} className="spin" /> 加载题目分组...</div>
          )}
          {groups && searchResults.length === 0 && (
            <>
              <p className="tqa3-section-label">共 {groups.total} 题，按序号分组浏览</p>
              <div className="tqa3-group-list">
                {groups.groups.map((g) => (
                  <div key={g.group_id} className="tqa3-group-card">
                    <div className="tqa3-group-header">
                      <span className="tqa3-group-label">{g.label}</span>
                      <span className="tqa3-group-count">{g.count} 题</span>
                    </div>
                    <div className="tqa3-group-previews">
                      {g.previews.map((p) => (
                        <button
                          key={p.id}
                          className="tqa3-preview-btn"
                          onClick={() => handleQuestionClick(selectedTask, p.id)}
                        >
                          {p.question}
                        </button>
                      ))}
                    </div>
                    <button
                      className="tqa3-group-more"
                      onClick={() => {
                        if (g.question_ids.length > 0) {
                          handleQuestionClick(selectedTask, g.question_ids[0]);
                        }
                      }}
                    >
                      查看本组全部题目 <ArrowRight size={12} />
                    </button>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      )}

      {/* ═══ 第三层：答题详情面板 ═══ */}
      {layer === "detail" && (
        <div className="tqa3-detail">
          {previewLoading && (
            <div className="tqa3-loading"><Loader2 size={16} className="spin" /> 加载题目...</div>
          )}
          {preview && !previewLoading && (
            <>
              {/* 题目 */}
              <div className="tqa3-detail-question">
                <span className="tqa3-detail-label"><BookOpen size={14} /> 题目</span>
                <p className="tqa3-detail-q-text">{preview.question}</p>
              </div>

              {/* 表格预览 */}
              {preview.table_preview && (
                <div className="tqa3-detail-table">
                  <span className="tqa3-detail-label">
                    <Table2 size={14} /> 表格预览
                    {preview.table_preview.total_rows > 0 && (
                      <span className="tqa3-table-rows-hint">
                        （前 {Math.min(5, preview.table_preview.total_rows)} 行 / 共 {preview.table_preview.total_rows} 行）
                      </span>
                    )}
                  </span>
                  {preview.table_preview.columns.length > 0 ? (
                    <div className="tqa3-table-wrap">
                      <table className="tqa3-table">
                        <thead>
                          <tr>
                            {preview.table_preview.columns.map((c) => (
                              <th key={c}>{c}</th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {preview.table_preview.rows.map((row, ri) => (
                            <tr key={ri}>
                              {row.map((cell, ci) => (
                                <td key={ci}>{String(cell)}</td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : preview.table_preview.raw_preview ? (
                    <pre className="tqa3-table-raw">{preview.table_preview.raw_preview}</pre>
                  ) : null}
                </div>
              )}

              {/* 作答按钮 */}
              {!result && !answerLoading && (
                <button
                  className="tqa3-ask-btn"
                  onClick={() => handleAsk(preview.task, preview.id)}
                >
                  <BookOpen size={15} /> AI 作答
                </button>
              )}

              {/* 加载 / 结果 */}
              {answerLoading && (
                <div className="tqa3-loading"><Loader2 size={16} className="spin" /> AI 分析中...</div>
              )}
              {result && (
                <div className="tqa3-detail-result">
                  <div className="tqa3-result-answer">
                    <span className="tqa3-detail-label">💡 答案</span>
                    <p className="tqa3-answer-text">{result.answer}</p>
                  </div>
                  <div className="tqa3-result-meta">
                    <span className={`route-badge ${result.route === "sql" ? "sql" : "direct"}`}>
                      {result.route === "sql" ? "SQL 分析路线" : "直接推理路线"}
                    </span>
                    {result.sql && (
                      <details className="tqa3-sql-details">
                        <summary>查看 SQL</summary>
                        <SqlCode sql={result.sql} className="tqa3-sql-code" />
                      </details>
                    )}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      )}

      {/* 返回按钮（非第一层时显示） */}
      {layer !== "tasks" && (
        <button className="tqa3-back-btn" onClick={goBack}>
          <ChevronLeft size={14} /> 返回上一层
        </button>
      )}
    </div>
  );
}
