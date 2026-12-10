"use client";

import { EmployeesWorkspace } from "@/components/employees/employees-workspace";
import { ConsolePage, ConsolePageHeader } from "@/components/layout/console-page";

/** 渲染数字员工列表与私聊图文消息流页。 */
export default function EmployeesPage() {
  return (
    <ConsolePage>
      <ConsolePageHeader
        title="Employees"
        description="创建数字员工，在私聊中派发任务、查看图文产物汇报，并通过回复放行或要求返工。页面只使用公开的 /api/v1/employees、/api/v1/channels 与 /api/v1/webhooks 接口。"
      />
      <EmployeesWorkspace />
    </ConsolePage>
  );
}
