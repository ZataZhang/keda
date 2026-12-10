/**
 * 把仓库相对路径编码为后端路由使用的 URL-safe base64。
 *
 * @param repositoryPath - 相对仓库根目录的路径。
 * @returns 保留 padding 的 URL-safe base64 字符串。
 */
export function encodePrdPath(repositoryPath: string): string {
  const bytes = new TextEncoder().encode(repositoryPath);
  let binary = "";
  for (let index = 0; index < bytes.length; index++) {
    binary += String.fromCharCode(bytes[index]);
  }
  return btoa(binary)
    .replace(/\+/g, "-")
    .replace(/\//g, "_");
}
