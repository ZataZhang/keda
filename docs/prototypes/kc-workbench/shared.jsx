import React, { createContext, useContext, useRef, useEffect } from "react";
import { X, Search } from "lucide-react";
export const Session = createContext(null);
export const useConsole = () => useContext(Session);
export function Tabs({ names, current, select, changed }) {
  return (
    <div className="tabs">
      {names.map((name, index) => (
        <button key={name} aria-pressed={name === current} onClick={() => select(name)}>
          {name}
          {changed?.[index] && <i className="unsaved-dot" title="有未应用的更改" aria-hidden="true" />}
        </button>
      ))}
    </div>
  );
}
export function Finder({ value, change, placeholder = "搜索仓库" }) {
  return (
    <label className="finder">
      <Search />
      <input
        type="search"
        value={value}
        onChange={(e) => change(e.target.value)}
        placeholder={placeholder}
        aria-label={placeholder}
      />
    </label>
  );
}
export function Repo({ value, change, all = true }) {
  const { repos } = useConsole();
  return (
    <select aria-label="仓库" value={value} onChange={(e) => change(e.target.value)}>
      {all && <option value="">全部仓库</option>}
      {repos.map((repo) => (
        <option key={repo}>{repo}</option>
      ))}
    </select>
  );
}
export function Grid({ heads, rows }) {
  return (
    <div className="matrix">
      <table>
        <thead>
          <tr>
            {heads.map((head) => (
              <th key={head}>{head}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((cells, index) => (
            <tr key={index}>
              {cells.map((cell, i) => (
                <td data-field={heads[i]} key={heads[i]}>
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {!rows.length && <p>没有符合条件的记录</p>}
    </div>
  );
}
export function Panel({ title, close, children }) {
  const ref = useRef(null);
  useEffect(() => {
    const node = ref.current;
    node.showModal();
    return () => node.close();
  }, []);
  return (
    <dialog
      aria-label={title}
      ref={ref}
      onCancel={close}
      onClick={(e) => {
        if (e.target === ref.current) close();
      }}
    >
      <div>
        <header>
          <b>{title}</b>
          <button className="theme" aria-label="关闭" onClick={close}>
            <X />
          </button>
        </header>
        <div className="inside">{children}</div>
      </div>
    </dialog>
  );
}

/** 仅在当前原型会话中保留页面状态。 */
export function usePageState(key, initial) {
  const { memory } = useConsole();
  const [value, set] = React.useState(() => memory.get(key) ?? initial);
  useEffect(() => {
    memory.set(key, value);
  }, [key, value, memory]);
  return [value, set];
}

/** 所有搜索词均应出现在可检索字段中。 */
export const matchesText = (query, ...fields) =>
  query
    .toLowerCase()
    .trim()
    .split(/\s+/)
    .every((term) => fields.join(" ").toLowerCase().includes(term));
