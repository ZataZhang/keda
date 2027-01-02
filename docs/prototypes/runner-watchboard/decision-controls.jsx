import React from "react";
import { Button } from "@/components/ui/button";
import { MessageSquareText } from "lucide-react";
/** 与状态筛选共用同一个选择值。 */
export function DecisionFilter({ active, count, onClick }) {
  return (
    <Button
      size="sm"
      variant={active ? "default" : "outline"}
      aria-pressed={active}
      onClick={onClick}
      className={active ? "" : "text-primary"}
    >
      <MessageSquareText />
      待我决定 <span className="tabular-nums">{count}</span>
    </Button>
  );
}
