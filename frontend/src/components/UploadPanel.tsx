import { useState, useRef } from "react";
import { FileSpreadsheet, Database, Loader2, Upload as UploadIcon, CheckCircle2, X, FileText, Trash2 } from "lucide-react";
import type { DomainInfo, UploadResponse, UploadProgress } from "../types";
import { uploadFile, importFromDatabase, deleteDomain } from "../api/chat";

interface Props {
  domains: DomainInfo[];
  currentDomain: string;
  onClose: () => void;
  onSuccess: (domain: string) => void;
  /** 域列表变化（删除自定义域后）→ 父组件刷新列表；与 onSuccess 区分（不关面板不切域） */
  onDomainsChanged?: () => void;
}

type Tab = "file" | "db";

export default function UploadPanel({ domains, currentDomain, onClose, onSuccess, onDomainsChanged }: Props) {
  const [tab, setTab] = useState<Tab>("file");

  // 文件上传状态
  const [file, setFile] = useState<File | null>(null);
  const [selectedDomain, setSelectedDomain] = useState(currentDomain);
  const [customName, setCustomName] = useState("");
  const [useCustom, setUseCustom] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [result, setResult] = useState<UploadResponse | null>(null);
  const [error, setError] = useState("");

  // 进度条状态
  const [uploadPercent, setUploadPercent] = useState(0);
  const [importProgress, setImportProgress] = useState<UploadProgress | null>(null);

  const inputRef = useRef<HTMLInputElement>(null);

  // 数据库连接状态
  const [dbType, setDbType] = useState<"mysql" | "postgresql">("mysql");
  const [dbHost, setDbHost] = useState("127.0.0.1");
  const [dbPort, setDbPort] = useState("3306");
  const [dbUser, setDbUser] = useState("root");
  const [dbPassword, setDbPassword] = useState("");
  const [dbName, setDbName] = useState("");

  const handleFile = (f: File | null) => {
    if (!f) return;
    const ext = f.name.split(".").pop()?.toLowerCase();
    if (!["xlsx", "csv"].includes(ext || "")) {
      setError("仅支持 .xlsx 和 .csv 文件");
      return;
    }
    setFile(f);
    setError("");
    setResult(null);
    setUploadPercent(0);
    setImportProgress(null);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    const f = e.dataTransfer.files[0];
    handleFile(f || null);
  };

  /** 选择内置演示域时二次确认；返回 false 表示用户放弃 */
  const confirmBuiltin = (): boolean => {
    if (useCustom) return true;
    const target = domains.find((d) => d.key === selectedDomain);
    if (!target || target.is_custom) return true;
    return window.confirm(
      `「${target.label}」是内置演示域，已有 ${target.table_count} 张表 / ` +
      `${target.total_rows.toLocaleString()} 行基准数据。\n\n` +
      `继续导入会改变表结构与行数，且无法回滚（金标准评测与交付结果都基于这份数据）。\n\n` +
      `建议改用「新建自定义域」导入——两者互不干扰。\n\n` +
      `确实要写入内置域吗？`
    );
  };

  const handleFileUpload = async () => {
    if (!file) return;
    if (!confirmBuiltin()) return;
    setUploading(true);
    setError("");
    setResult(null);
    setUploadPercent(0);
    setImportProgress(null);

    try {
      const custom = useCustom ? customName : "";
      const resp = await uploadFile(file, selectedDomain, custom, {
        onUploadProgress: (pct) => setUploadPercent(pct),
        onImportProgress: (p) => setImportProgress(p),
        onDone: (r) => {
          setResult(r);
          onSuccess(r.domain);
        },
        onError: (msg) => setError(msg),
      }, { allowBuiltin: !useCustom });
      if (resp.error) {
        setError(resp.error);
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "上传失败");
    } finally {
      setUploading(false);
    }
  };

  const handleDbImport = async () => {
    if (!dbName.trim()) {
      setError("请输入数据库名称");
      return;
    }
    if (!confirmBuiltin()) return;
    setUploading(true);
    setError("");
    setResult(null);

    try {
      const resp = await importFromDatabase({
        db_type: dbType,
        host: dbHost,
        port: parseInt(dbPort) || (dbType === "mysql" ? 3306 : 5432),
        user: dbUser,
        password: dbPassword,
        database: dbName,
        domain: selectedDomain,
        custom_domain_name: useCustom ? customName : "",
        allow_builtin: !useCustom,
      });
      if (resp.error) {
        setError(resp.error);
      } else {
        setResult(resp);
        onSuccess(resp.domain);
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "导入失败");
    } finally {
      setUploading(false);
    }
  };

  const handleDbTypeChange = (t: "mysql" | "postgresql") => {
    setDbType(t);
    setDbPort(t === "mysql" ? "3306" : "5432");
    setDbUser(t === "mysql" ? "root" : "postgres");
  };

  // 删除自定义域（含确认；删除后通知父组件刷新域列表）
  const [deleting, setDeleting] = useState("");
  const handleDeleteDomain = async (d: DomainInfo) => {
    if (!window.confirm(`确定删除自定义域「${d.label}」？将删除其全部 ${d.table_count} 张表，不可恢复。`)) return;
    setDeleting(d.key);
    setError("");
    try {
      const resp = await deleteDomain(d.key);
      if (resp.error) {
        setError(resp.error);
      } else {
        onDomainsChanged?.(); // 刷新域列表（不关面板）
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setDeleting("");
    }
  };

  // 已导入的自定义域管理（可删除清理）
  const customDomains = domains.filter((d) => d.is_custom);
  const customManager = customDomains.length > 0 ? (
    <div className="upload-custom-domains">
      <div className="upload-custom-title">已导入的自定义域</div>
      {customDomains.map((d) => (
        <div key={d.key} className="upload-custom-row">
          <span className="upload-custom-label">{d.label}</span>
          <span className="upload-custom-meta">{d.table_count} 张表 / {d.total_rows.toLocaleString()} 行</span>
          <button
            className="upload-custom-del"
            title={`删除域「${d.label}」`}
            disabled={deleting === d.key}
            onClick={() => handleDeleteDomain(d)}
          >
            {deleting === d.key ? <Loader2 size={13} className="spin" /> : <Trash2 size={13} />}
          </button>
        </div>
      ))}
    </div>
  ) : null;

  const domainSelector = (
    <div className="upload-domain">
      <label>导入到：</label>
      <select
        value={useCustom ? "__custom__" : selectedDomain}
        onChange={(e) => {
          if (e.target.value === "__custom__") {
            setUseCustom(true);
          } else {
            setUseCustom(false);
            setSelectedDomain(e.target.value);
          }
        }}
      >
        {domains.map((d) => (
          <option key={d.key} value={d.key}>
            {d.label}{d.is_custom ? " (自定义)" : ""} — {d.table_count} 张表
          </option>
        ))}
        <option value="__custom__">＋ 创建新域...</option>
      </select>

      {useCustom && (
        <input
          className="custom-domain-input"
          placeholder="输入新域名称，如：电商"
          value={customName}
          onChange={(e) => setCustomName(e.target.value)}
        />
      )}
    </div>
  );

  const statusDisplay = (
    <>
      {error && <div className="upload-error">❌ {error}</div>}
      {result && (
        <div className="upload-success">
          <p><CheckCircle2 size={14} style={{verticalAlign: "-2px"}} /> 导入成功！共 {result.tables.length} 张表：</p>
          <ul>
            {result.tables.map((t, i) => (
              <li key={i}>{t.name} — {t.rows.toLocaleString()} 行</li>
            ))}
          </ul>
        </div>
      )}
    </>
  );

  // 进度条 UI（上传 + 导入阶段）
  const progressBar = uploading ? (
    <div className="upload-progress-area">
      {/* 上传阶段 */}
      <div className="upload-progress-row">
        <span className="upload-progress-label">
          {importProgress && importProgress.phase !== "waiting" ? "✅ 上传完成" : "📤 上传中..."}
        </span>
        <span className="upload-progress-pct">
          {importProgress && importProgress.phase !== "waiting" ? "100%" : `${uploadPercent}%`}
        </span>
      </div>
      <div className="upload-progress-bar">
        <div
          className="upload-progress-fill upload-phase"
          style={{ width: importProgress && importProgress.phase !== "waiting" ? "100%" : `${uploadPercent}%` }}
        />
      </div>

      {/* 导入阶段 */}
      {importProgress && importProgress.phase !== "waiting" && (
        <>
          <div className="upload-progress-row">
            <span className="upload-progress-label">
              {importProgress.phase === "done" ? "✅ 导入完成" : importProgress.phase === "error" ? "❌ 导入出错" : "📥 导入中..."}
            </span>
            <span className="upload-progress-pct">{importProgress.progress.toFixed(0)}%</span>
          </div>
          <div className="upload-progress-bar">
            <div
              className={`upload-progress-fill import-phase ${importProgress.phase === "error" ? "error" : ""}`}
              style={{ width: `${importProgress.progress}%` }}
            />
          </div>
          {importProgress.phase === "importing" && (
            <div className="upload-progress-detail">
              {importProgress.message}
              {importProgress.total_tables > 0 && (
                <span> ({importProgress.tables_done}/{importProgress.total_tables} 表)</span>
              )}
            </div>
          )}
        </>
      )}
    </div>
  ) : null;

  return (
    <div className="upload-overlay" onClick={onClose}>
      <div className="upload-panel" onClick={(e) => e.stopPropagation()}>
        <div className="upload-header">
          <h3><FileSpreadsheet size={18} /> 导入数据</h3>
          <button className="upload-close" onClick={onClose}><X size={16} /></button>
        </div>

        {/* 标签切换 */}
        <div className="upload-tabs">
          <button className={`upload-tab ${tab === "file" ? "active" : ""}`} onClick={() => { setTab("file"); setError(""); setResult(null); }}>
            <FileText size={14} /> 文件上传
          </button>
          <button className={`upload-tab ${tab === "db" ? "active" : ""}`} onClick={() => { setTab("db"); setError(""); setResult(null); }}>
            <Database size={14} /> 数据库连接
          </button>
        </div>

        {/* 已导入的自定义域管理（跨 tab 展示，可删除清理） */}
        {customManager}

        {/* ── 文件上传 Tab ── */}
        {tab === "file" && (
          <>
            <div
              className={`upload-dropzone ${file ? "has-file" : ""}`}
              onDrop={handleDrop}
              onDragOver={(e) => e.preventDefault()}
              onClick={() => inputRef.current?.click()}
            >
              <input
                ref={inputRef}
                type="file"
                accept=".xlsx,.csv"
                hidden
                onChange={(e) => handleFile(e.target.files?.[0] || null)}
              />
              {file ? (
                <div className="file-info">
                  <span className="file-icon">{file.name.endsWith(".csv") ? "📄" : "📊"}</span>
                  <span className="file-name">{file.name}</span>
                  <span className="file-size">{(file.size / 1024 / 1024).toFixed(1)} MB</span>
                </div>
              ) : (
                <div className="dropzone-hint">
                  <p>📎 点击选择或拖拽文件到这里</p>
                  <p className="dropzone-sub">支持 .xlsx、.csv，最大 100MB</p>
                </div>
              )}
            </div>

            {domainSelector}
            {progressBar}
            {statusDisplay}

            <div className="upload-actions">
              <button
                className="upload-btn"
                disabled={!file || uploading || (useCustom && !customName.trim())}
                onClick={handleFileUpload}
              >
                {uploading ? (<span key="loading" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}><Loader2 size={15} className="spin" /> 导入中...</span>) : (<span key="ready" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}><UploadIcon size={15} /> 开始导入</span>)}
              </button>
              {result && <button className="upload-done-btn" onClick={onClose}>完成</button>}
            </div>
          </>
        )}

        {/* ── 数据库连接 Tab ── */}
        {tab === "db" && (
          <>
            <div className="db-form">
              <div className="db-row">
                <label>数据库类型：</label>
                <div className="db-type-btns">
                  <button
                    className={`db-type-btn ${dbType === "mysql" ? "active" : ""}`}
                    onClick={() => handleDbTypeChange("mysql")}
                  >
                    MySQL
                  </button>
                  <button
                    className={`db-type-btn ${dbType === "postgresql" ? "active" : ""}`}
                    onClick={() => handleDbTypeChange("postgresql")}
                  >
                    PostgreSQL
                  </button>
                </div>
              </div>

              <div className="db-row">
                <label>主机：</label>
                <input value={dbHost} onChange={(e) => setDbHost(e.target.value)} placeholder="127.0.0.1" />
                <label>端口：</label>
                <input className="db-port" value={dbPort} onChange={(e) => setDbPort(e.target.value)} placeholder={dbType === "mysql" ? "3306" : "5432"} />
              </div>

              <div className="db-row">
                <label>用户名：</label>
                <input value={dbUser} onChange={(e) => setDbUser(e.target.value)} placeholder={dbType === "mysql" ? "root" : "postgres"} />
                <label>密码：</label>
                <input type="password" value={dbPassword} onChange={(e) => setDbPassword(e.target.value)} />
              </div>

              <div className="db-row">
                <label>数据库名：</label>
                <input className="db-name-input" value={dbName} onChange={(e) => setDbName(e.target.value)} placeholder="输入数据库名称" />
              </div>
            </div>

            {domainSelector}
            {statusDisplay}

            <div className="upload-actions">
              <button
                className="upload-btn"
                disabled={!dbName.trim() || uploading || (useCustom && !customName.trim())}
                onClick={handleDbImport}
              >
                {uploading ? (<span key="loading" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}><Loader2 size={15} className="spin" /> 导入中...</span>) : (<span key="ready" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}><Database size={15} /> 连接并导入</span>)}
              </button>
              {result && <button className="upload-done-btn" onClick={onClose}>完成</button>}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
