"""守护原型静态资源的守卫测试（guard test），见 docs/ai-standards/testing.md。

检查本地静态引用，不执行原型脚本或访问外部地址。交互行为需单独验证。
"""

from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

_PROTOTYPES = Path(__file__).resolve().parents[3] / "docs/prototypes"


class _PageResources(HTMLParser):
    """收集页面显式加载的脚本和外部样式表。"""

    def __init__(self) -> None:
        super().__init__()
        self.references: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """读取 script 和 link 的资源地址，忽略普通链接与内联内容。"""
        attributes = dict(attrs)
        if tag == "script" and "src" in attributes:
            self.references.append(attributes["src"] or "")
        if tag == "link" and "stylesheet" in (attributes.get("rel") or "").lower().split():
            self.references.append(attributes.get("href") or "")


def _check_page(page: Path, root: Path) -> None:
    """核对相对路径，查询参数与片段不参与文件定位。"""
    markup = page.read_text(encoding="utf-8")
    if page.parent != root:
        assert markup.strip(), f"原型页面为空：{page}"
    parser = _PageResources()
    parser.feed(markup)
    parser.close()
    for reference in parser.references:
        url = urlsplit(reference)
        if url.scheme or url.netloc or url.path.startswith("/"):
            continue
        resource = (page.parent / unquote(url.path)).resolve()
        assert resource.is_relative_to(root) and resource.is_file(), (page, reference)
        assert resource.stat().st_size, (page, reference)


def test_prototype_resources() -> None:
    """检查原型入口和配套资源，避免缺文件或空文件随增量选测漏过。"""
    for page in [*_PROTOTYPES.glob("*.html"), *_PROTOTYPES.glob("*/index.html")]:
        _check_page(page, _PROTOTYPES)
    for resource in _PROTOTYPES.rglob("*"):
        if resource.suffix in {".js", ".css"} and resource.is_file():
            assert resource.resolve().is_relative_to(_PROTOTYPES), resource
            assert resource.read_text(encoding="utf-8").strip(), resource


def test_broken_local_reference(tmp_path: Path) -> None:
    """本地资源丢失必须被识别，外部引用不发起网络请求。"""
    page = tmp_path / "index.html"
    page.write_text(
        '<script src="https://example.org/lib.js"></script>'
        '<link rel="stylesheet" href="style.css?v=1#theme">',
        encoding="utf-8",
    )
    with pytest.raises(AssertionError, match="style.css"):
        _check_page(page, tmp_path)
    (tmp_path / "style.css").write_text("body {}", encoding="utf-8")
    _check_page(page, tmp_path)
