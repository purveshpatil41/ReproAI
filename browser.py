from pathlib import Path
from typing import Callable, Optional
from playwright.sync_api import Browser, Page, Playwright, Route, sync_playwright

from schemas import AgentAction, BoundingBox, UIElement
from visual_grounding import annotate_screenshot


_DETECT_ELEMENTS_JS = """
() => {
  const selectors = 'button, a[href], input, select, textarea, [role="button"], [onclick]';
  const nodes = Array.from(document.querySelectorAll(selectors));
  const results = [];

  function buildSelector(el) {
    if (el.id) return '#' + CSS.escape(el.id);
    const parts = [];
    let cur = el;
    while (cur && cur.nodeType === Node.ELEMENT_NODE && cur.tagName.toLowerCase() !== 'html') {
      let part = cur.tagName.toLowerCase();
      if (cur.id) {
        parts.unshift('#' + CSS.escape(cur.id));
        break;
      }
      const parent = cur.parentElement;
      if (parent) {
        const siblings = Array.from(parent.children).filter(c => c.tagName === cur.tagName);
        if (siblings.length > 1) {
          const idx = siblings.indexOf(cur) + 1;
          part += `:nth-of-type(${idx})`;
        }
      }
      parts.unshift(part);
      cur = parent;
    }
    return parts.join(' > ');
  }

  for (const el of nodes) {
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
      continue;
    }
    if (el.disabled) continue;

    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    if (rect.bottom < 0 || rect.right < 0 || rect.top > window.innerHeight || rect.left > window.innerWidth) {
      continue;
    }

    const rawText = el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('placeholder') || '';
    results.push({
      tag: el.tagName.toLowerCase(),
      text: rawText.trim().slice(0, 80),
      selector: buildSelector(el),
      bbox: {
        x: rect.x,
        y: rect.y,
        width: rect.width,
        height: rect.height
      }
    });
  }
  return results;
}
"""


class BrowserController:
    """Website-independent Playwright controller with Set-of-Mark grounding."""

    def __init__(
        self,
        headless: bool = True,
        viewport_width: int = 1280,
        viewport_height: int = 720,
        url_validator: Optional[Callable[[str], str]] = None,
    ):
        self.headless = headless
        self.viewport_width = viewport_width
        self.viewport_height = viewport_height
        self.url_validator = url_validator
        self._playwright: Optional[Playwright] = None
        self._browser: Optional[Browser] = None
        self.page: Optional[Page] = None
        self._elements: dict[int, UIElement] = {}
        self.blocked_requests: list[str] = []

    def _handle_route(self, route: Route) -> None:
        url = route.request.url
        if url.startswith(("data:", "blob:", "about:")):
            route.continue_()
            return
        if self.url_validator is not None:
            try:
                self.url_validator(url)
            except ValueError:
                self.blocked_requests.append(url)
                route.abort("blockedbyclient")
                return
        route.continue_()

    def start(self) -> "BrowserController":
        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(headless=self.headless)
        self.page = self._browser.new_page(
            viewport={"width": self.viewport_width, "height": self.viewport_height}
        )
        if self.url_validator is not None:
            self.page.route("**/*", self._handle_route)
        return self

    #resource cleanup.
    def close(self) -> None:
        if self._browser:
            self._browser.close()
        if self._playwright:
            self._playwright.stop()
        self.page = None
        self._browser = None
        self._playwright = None

    def __enter__(self) -> "BrowserController":
        return self.start()

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def _require_page(self) -> Page:
        if self.page is None:
            raise RuntimeError("BrowserController is not started.")
        return self.page

    def navigate(self, url: str) -> list[UIElement]:
        if self.url_validator is not None:
            self.url_validator(url)
        page = self._require_page()
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_timeout(200)
        return self.refresh_elements()

    def refresh_elements(self) -> list[UIElement]:
        page = self._require_page()
        raw_items = page.evaluate(_DETECT_ELEMENTS_JS)
        elements: list[UIElement] = []
        self._elements = {}

        for idx, item in enumerate(raw_items, start=1):
            elem = UIElement(
                element_id=idx,
                tag=item["tag"],
                text=item["text"],
                selector=item["selector"],
                bbox=BoundingBox(**item["bbox"]),
            )
            elements.append(elem)
            self._elements[idx] = elem

        return elements

    def capture_and_annotate(
        self,
        raw_path: str | Path,
        annotated_path: str | Path,
    ) -> list[UIElement]:
        page = self._require_page()
        elements = self.refresh_elements()
        raw_path = Path(raw_path)
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(raw_path))
        annotate_screenshot(raw_path, elements, annotated_path)
        return elements

    def execute_action(self, action: AgentAction) -> str:
        page = self._require_page()

        if action.action == "click":
            elem = self._get_validated_element(action.element_id)
            page.locator(elem.selector).first.click()
            page.wait_for_timeout(250)
            self.refresh_elements()
            return f"Clicked element [{elem.element_id}] ({elem.tag}: '{elem.text}')"

        if action.action == "type":
            elem = self._get_validated_element(action.element_id)
            locator = page.locator(elem.selector).first
            locator.click()
            locator.fill(action.text or "")
            page.wait_for_timeout(200)
            self.refresh_elements()
            return f"Typed '{action.text}' into element [{elem.element_id}] ({elem.tag})"

        if action.action == "scroll":
            delta_y = 500 if action.direction == "down" else -500
            page.mouse.wheel(0, delta_y)
            page.wait_for_timeout(250)
            self.refresh_elements()
            return f"Scrolled {action.direction}"

        if action.action == "navigate":
            self.navigate(action.url or "")
            return f"Navigated to {action.url}"

        if action.action == "finish":
            return "Finished exploration."

        raise ValueError(f"Unsupported action: {action.action}")

    def _get_validated_element(self, element_id: Optional[int]) -> UIElement:
        if element_id is None or element_id not in self._elements:
            valid_ids = sorted(self._elements.keys())
            raise ValueError(
                f"Invalid element_id={element_id}. Valid IDs: {valid_ids}"
            )
        return self._elements[element_id]
