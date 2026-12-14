/** 分批处理请求，同一时刻最多执行 limit 个任务。 */
export async function runWithLimit<T>(
  entries: T[],
  limit: number,
  worker: (entry: T) => Promise<void>
): Promise<void> {
  let index = 0
  const launch = async () => {
    while (index < entries.length) {
      const current = index++
      await worker(entries[current])
    }
  }
  const launchers = Array.from({ length: Math.min(limit, entries.length) }, () => launch())
  await Promise.all(launchers)
}
