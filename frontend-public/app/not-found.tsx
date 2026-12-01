import Link from "next/link";

/** 为失效的控制台地址提供返回看板的入口。 */
export default function NotFound() {
  return (
    <main className="flex min-h-svh flex-col items-center justify-center gap-4 px-6 text-center">
      <h1 className="text-lg font-semibold">找不到页面</h1>
      <Link href="/app/dashboard/" className="text-primary underline underline-offset-4">
        返回控制台看板
      </Link>
    </main>
  );
}
