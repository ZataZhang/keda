import React, { useEffect, useRef, useState } from "react";
import { Bookmark, Trash2, X } from "lucide-react";
const prefix = "kc.prototype.v3.";
const columns = ["keda.runtime.column-layout.v1", "keda.runtime.column-widths.v1"];
export function usePreference(key, initial) {
  const [value, set] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem(prefix + key)) ?? initial;
    } catch {
      return initial;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(prefix + key, JSON.stringify(value));
    } catch {
      /* 无本地存储时仍可操作当前页面。 */
    }
  }, [key, value]);
  return [value, set];
}
export function Views({ snapshot, apply }) {
  const [saved, setSaved] = usePreference("views", []);
  const [name, edit] = useState(""),
    [error, warn] = useState("");
  const modal = useRef(null);
  const title = name.trim();
  function save(e) {
    e.preventDefault();
    if (!title) return;
    try {
      const entry = { ...snapshot, title, columns: columns.map((key) => localStorage.getItem(key)) };
      const next = [entry, ...saved.filter((v) => v.title !== title)];
      localStorage.setItem(prefix + "views", JSON.stringify(next));
      setSaved(next);
      modal.current.close();
    } catch {
      warn("无法保存，请检查浏览器本地存储。");
    }
  }
  function load(view) {
    try {
      columns.forEach((key, i) => {
        const stored = view.columns[i];
        if (stored === null) localStorage.removeItem(key);
        else localStorage.setItem(key, stored);
      });
      apply(view);
      modal.current.close();
    } catch {
      warn("无法恢复列设置。");
    }
  }
  return (
    <>
      <button
        className="views"
        title="保存或切换视图"
        onClick={() => {
          edit("");
          warn("");
          modal.current.showModal();
          modal.current.querySelector("input").focus();
        }}
      >
        <Bookmark />
        视图{saved.length > 0 && " · " + saved.length}
      </button>
      <dialog
        className="view-dialog"
        ref={modal}
        aria-label="我的视图"
        onClick={(e) => {
          if (e.target === modal.current) modal.current.close();
        }}
      >
        <div>
          <div className="summary">
            <b>我的视图</b>
            <button aria-label="关闭视图" onClick={() => modal.current.close()}>
              <X />
            </button>
          </div>
          <p>在此浏览器保存搜索、筛选、排序和当前布局。</p>
          <form onSubmit={save}>
            <input
              aria-label="视图名称"
              placeholder="输入视图名称"
              value={name}
              maxLength={32}
              onChange={(e) => edit(e.target.value)}
            />
            <button disabled={!title}>
              {saved.some((v) => v.title === title) ? "覆盖同名视图" : "保存视图"}
            </button>
          </form>
          {error && <p role="alert">{error}</p>}
          {saved.map((v) => (
            <div className="preset" key={v.title}>
              <button onClick={() => load(v)}>
                <Bookmark />
                {v.title}
                <small>{v.table ? "表格" : "分栏"}</small>
              </button>
              <button aria-label={"删除 " + v.title} onClick={() => setSaved(saved.filter((x) => x !== v))}>
                <Trash2 />
              </button>
            </div>
          ))}
        </div>
      </dialog>
    </>
  );
}
