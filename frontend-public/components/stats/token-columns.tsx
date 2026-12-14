/** 账本、分组与 PRD 统计中的四种 Token 按同一顺序排列。 */
export function TokenColumns() {
  return ["输入", "输出", "缓存读", "缓存写"].map((label) => (
    <th key={label} scope="col" className="px-3 py-2 text-right font-medium">
      {label}
    </th>
  ))
}
