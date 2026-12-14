/** 空格分隔的搜索词可命中多个字段。 */
export function includesTerms(query: string, fields: string[]) {
  const text = fields.join(" ").toLowerCase()
  return query
    .trim()
    .toLowerCase()
    .split(/\s+/)
    .every((term) => text.includes(term))
}
