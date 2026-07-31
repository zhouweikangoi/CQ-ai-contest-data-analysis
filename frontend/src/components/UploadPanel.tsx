import { useState, useRef } from "react";
import type { DomainInfo, UploadResponse } from "../types";
import { uploadFile } from "../api/chat";

interface Props {
  domains: DomainInfo[];
  currentDomain: string;
  onClose: () => void;
  onSuccess: (domain: string) => void;
}

export default function UploadPanel({ domains, currentDomain, onClose, onSuccess }: Props) {
  const [file, setFile] = useState<File | null>(null);
  const [selectedDomain, setSelectedDomain] = useState(currentDomain);
  const [customName, setCustomName] = useState("");
  const [useCustom, setUseCustom] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [result, setResult] = useState<UploadResponse | null>(null);
  const [error, setError] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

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
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    const f = e.dataTransfer.files[0];
    handleFile(f || null);
  };

  const handleUpload = async () => {
    if (!file) return;
    setUploading(true);
    setError("");
    setResult(null);

    try {
      const domain = useCustom ? selectedDomain : selectedDomain;
      const custom = useCustom ? customName : "";
      const resp = await uploadFile(file, domain, custom);
      if (resp.error) {
        setError(resp.error);
      } else {
        setResult(resp);
        onSuccess(resp.domain);
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "上传失败");
    } finally {
      setUploading(false);
    }
  };

  return (
    <div className="upload-overlay" onClick={onClose}>
      <div className="upload-panel" onClick={(e) => e.stopPropagation()}>
        <div className="upload-header">
          <h3>📁 上传数据文件</h3>
          <button className="upload-close" onClick={onClose}>✕</button>
        </div>

        {/* 拖拽/点击上传区 */}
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

        {/* 域选择 */}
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

        {/* 状态信息 */}
        {error && <div className="upload-error">❌ {error}</div>}
        {result && (
          <div className="upload-success">
            <p>✅ 导入成功！共 {result.tables.length} 张表：</p>
            <ul>
              {result.tables.map((t, i) => (
                <li key={i}>{t.name} — {t.rows.toLocaleString()} 行</li>
              ))}
            </ul>
          </div>
        )}

        {/* 操作按钮 */}
        <div className="upload-actions">
          <button
            className="upload-btn"
            disabled={!file || uploading || (useCustom && !customName.trim())}
            onClick={handleUpload}
          >
            {uploading ? "⏳ 导入中..." : "🚀 开始导入"}
          </button>
          {result && (
            <button className="upload-done-btn" onClick={onClose}>完成</button>
          )}
        </div>
      </div>
    </div>
  );
}
