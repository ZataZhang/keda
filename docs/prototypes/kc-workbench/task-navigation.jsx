import { createPortal } from "react-dom";
import React, { useEffect, useRef } from "react";
import { ChevronUp, ChevronDown, Keyboard, X } from "lucide-react";
import { useConsole } from "./shared";

/** 详情和列表按同一组可见任务移动，不在列表首尾回绕。 */
export function useTaskNavigation({ ordered, selected, active, layout, pick, setTab, expand, wide, input }) {
  const { remember } = useConsole();
  const index = ordered.findIndex((t) => t.id === selected?.id);
  const last = useRef(null);
  const initial = useRef(true);
  const shortcuts = useRef(null);
  const focusRow = useRef(false);
  function move(delta) {
    const focused = document.activeElement.closest("[data-task]");
    const position =
      focused && !selected ? ordered.findIndex((t) => String(t.id) === focused.dataset.task) : index;
    const next = ordered[position < 0 ? (delta > 0 ? 0 : ordered.length - 1) : position + delta];
    if (!next) return;
    pick(next.id);
    if (!selected) setTab(0);
  }
  function close() {
    focusRow.current = true;
    pick(null);
    expand(false);
    setTab(0);
  }
  useEffect(() => {
    const first = initial.current;
    initial.current = false;
    if (!active) return;
    if (selected) {
      if (!first && last.current !== selected.id)
        remember((ids) => [selected.id, ...ids.filter((id) => id !== selected.id)].slice(0, 5));
      last.current = selected.id;
    }
    const row = Array.from(layout.current.querySelectorAll('[data-task="' + last.current + '"]')).find(
      (node) => node.getClientRects().length,
    );
    if (selected && row) row.scrollIntoView({ block: "nearest", inline: "nearest" });
    if (!selected && focusRow.current) {
      const button = row?.querySelector("button") ?? input.current;
      button.focus({ preventScroll: true });
      row?.scrollIntoView({ block: "nearest", inline: "nearest" });
      focusRow.current = false;
    }
    if (!selected) last.current = null;
  }, [active, selected, remember]);
  useEffect(() => {
    if (!active) return;
    function keys(e) {
      if (
        e.defaultPrevented ||
        e.isComposing ||
        e.altKey ||
        e.ctrlKey ||
        e.metaKey ||
        document.querySelector('dialog[open],[role="dialog"]')
      )
        return;
      const target = e.target;
      const key = e.key.toLowerCase();
      if (target === input.current && key === "enter" && ordered.length) {
        e.preventDefault();
        target.blur();
        pick(ordered[0].id);
        setTab(0);
        return;
      }
      if (
        target.closest("input,textarea,select,[contenteditable], [role=separator], [data-prototype-chrome]")
      )
        return;
      if (key === "?") {
        e.preventDefault();
        shortcuts.current.showModal();
        return;
      }
      const arrow = key === "arrowup" || key === "arrowdown";
      if (arrow && target.closest(".log-lines")) return;
      if (arrow || key === "j" || key === "k") {
        e.preventDefault();
        move(key === "j" || key === "arrowdown" ? 1 : -1);
        if (target.closest("[data-task]")) target.blur();
      } else if (key === "enter" && !target.closest("button,a")) {
        e.preventDefault();
        if (selected) expand(!wide);
        else move(1);
      }
    }
    window.addEventListener("keydown", keys);
    return () => window.removeEventListener("keydown", keys);
  }, [active, ordered, selected, wide]);
  return { index, total: ordered.length, move, close, shortcuts };
}

export function TaskPosition({ navigation }) {
  const { index, total, move } = navigation;
  if (index < 0)
    return (
      <span className="position" title="保留当前筛选，关闭详情后返回原列表">
        筛选外
      </span>
    );
  return (
    <div className="position">
      <button aria-label="上一条任务" title="上一条任务 (K)" disabled={index === 0} onClick={() => move(-1)}>
        <ChevronUp />
      </button>
      <span aria-live="polite">
        {index + 1} / {total}
      </span>
      <button
        aria-label="下一条任务"
        title="下一条任务 (J)"
        disabled={index === total - 1}
        onClick={() => move(1)}
      >
        <ChevronDown />
      </button>
    </div>
  );
}

export function ShortcutGuide({ modal }) {
  return (
    <>
      <button aria-label="任务快捷键" title="任务快捷键 (?)" onClick={() => modal.current.showModal()}>
        <Keyboard /> 快捷键
      </button>
      {createPortal(
        <dialog
          ref={modal}
          aria-label="任务快捷键"
          className="view-dialog shortcuts"
          onClick={(e) => {
            if (e.target === modal.current) modal.current.close();
          }}
        >
          <div>
            <div className="summary">
              <b>任务快捷键</b>
              <button aria-label="关闭快捷键" onClick={() => modal.current.close()}>
                <X />
              </button>
            </div>
            {[
              ["下一条 / 上一条", "J / K　↓ / ↑"],
              ["展开或还原详情", "Enter"],
              ["搜索后打开首条结果", "Enter"],
              ["聚焦搜索框", "/"],
              ["全局命令", "⌘ K / Ctrl K"],
              ["关闭详情或返回列表", "Esc"],
              ["显示快捷键", "?"],
            ].map(([label, key]) => (
              <div key={label} className="binding">
                <span>{label}</span>
                <kbd>{key}</kbd>
              </div>
            ))}
          </div>
        </dialog>,
        document.body,
      )}
    </>
  );
}
