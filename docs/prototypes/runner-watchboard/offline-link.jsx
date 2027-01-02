import React from "react";
/** 侧栏只展示当前页面的位置，不从演示进入其他页面。 */
export default function OfflineLink({ className, children, title }) {
  return (
    <span aria-disabled="true" className={className} title={title}>
      {children}
    </span>
  );
}
