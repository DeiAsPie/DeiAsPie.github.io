# Testing Guide

## Running Playwright E2E Tests

### Quick Start

```bash
# Run all E2E tests (chromium + firefox)
npm run test:e2e

# Run smoke tests only (fast validation)
npm run test:smoke
```

### Browser-Specific Tests

```bash
# Run tests in specific browsers
npx playwright test --project=chromium   # Chromium/Chrome only
npx playwright test --project=firefox    # Firefox only
npx playwright test --project=webkit     # WebKit/Safari (requires setup - see below)
```

### Interactive & Debug Modes

```bash
# Run with browser visible (headed mode)
npx playwright test --headed

# Debug mode with Playwright Inspector
npx playwright test --debug

# UI mode for interactive test exploration
npx playwright test --ui

# View last test report
npx playwright show-report
```

### Advanced Options

You can pass additional Playwright CLI options to any test command:

```bash
# Run specific test file
npm run test:e2e -- tests/e2e/smoke.spec.ts

# Run tests matching pattern
npm run test:e2e -- --grep "homepage"

# Run with verbose output
npm run test:e2e -- --reporter=list

# Run in headed mode for specific browser
npx playwright test --project=firefox --headed

# Update snapshots
npm run test:e2e -- --update-snapshots
```

## Test Structure

```text
tests/
├── e2e/
│   └── smoke.spec.ts      # Smoke tests for critical user journeys
├── __pycache__/           # Python test cache
└── test_forbidden_templates.py  # Python template tests
```

## Test Coverage

### E2E Tests (Playwright)

- ✅ Critical user journeys
  - Homepage loads and displays key content
  - Navigation works correctly
  - Theme toggle (light/dark/auto)
- ✅ Recommendations functionality
  - Recommendations page displays content
  - Individual recommendation pages load
- ✅ Mobile responsiveness
  - Mobile navigation works
  - Responsive images load correctly
- ✅ Accessibility
  - Keyboard navigation
- ✅ Performance & Quality
  - No console errors on critical pages
  - Proper meta tags and SEO

### Python Tests (pytest)

- Template validation
- Hugo template forbidden patterns
- Hugo build tests (see below)

### Hugo build tests

A test that needs a Hugo build uses `IsolatedSite` from `tests/hugo_site.py`. It copies the site into a temporary folder, writes the fixture pages there, runs the real `hugo` program, and removes the folder at the end. No test writes to the real `content/` folder or the real `public/` folder, and a test reads real content only when it names that content.

```python
from hugo_site import IsolatedSite, Page

class TestSample(unittest.TestCase):
    def test_sample_page_is_rendered(self):
        page = "---\ntitle: Sample\ndate: 2025-01-01\n---\nSample body\n"
        site = self.enterContext(IsolatedSite(pages={"recommendations/sample": page}))
        result = site.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Sample body", result.page("recommendations/sample"))
```

- `pages` maps a site path to the text of its `index.md`, or to a `Page` with extra bundle files: `Page(text, files={"logo.png": TINY_PNG})`. A file value is bytes, or the path of a file to copy.
- `content` names real content to include, for example `content=("tags",)` or `content=("recommendations/bitwarden",)`.
- `tooling=True` adds `package.json`, `scripts/` and a `node_modules` link, for a run of the fast checks runner with `site.path` as its root.
- `site.build()` takes `config_text` (extra Hugo config, TOML), `env_extra` (extra environment values), `extra_args` (extra `hugo` arguments, for example `("--minify",)`) and `shared_cache=True` (one Hugo cache for the builds of this site; the default is a new cache for each build).
- The result has `returncode`, `stdout`, `stderr`, `destination` (the output folder) and `page(site_path)` (the text of a rendered page; `page("")` is the homepage).
- `site.stage(pages)` then `site.build()` gives a second build with changed pages. A staged page replaces the page at the same site path, with its bundle files.
- A failed build returns its exit code and error text in the result; it does not raise an error.
- The feed tests use `FeedSiteTestCase`, which adds a local feed server to an `IsolatedSite`.

## WebKit Testing Setup

WebKit browser requires additional system dependencies on Linux. See the detailed setup guide:

📄 **[docs/PLAYWRIGHT_WEBKIT_SETUP.md](../docs/PLAYWRIGHT_WEBKIT_SETUP.md)**

To enable WebKit testing:

1. Install dependencies (see guide)
2. Uncomment the webkit project in `playwright.config.ts`
3. Run: `npx playwright test --project=webkit`

## CI/CD Integration

Tests run automatically in GitHub Actions on:

- Every push
- Pull requests
- Manual runs (`workflow_dispatch`)

CI runs only the smoke project (`npm run test:smoke`, Chromium) in the `browser-audit` job. That job does not gate publishing. Firefox and WebKit are not run in CI.

## Troubleshooting

### Hugo server won't start

```bash
# Check if port 8080 is in use
lsof -i :8080

# Kill existing process
kill -9 <PID>
```

### Tests are flaky

```bash
# Run with retries
npm run test:e2e -- --retries=3

# Run serially (no parallel)
npm run test:e2e -- --workers=1
```

### WebKit dependency errors

See [PLAYWRIGHT_WEBKIT_SETUP.md](../docs/PLAYWRIGHT_WEBKIT_SETUP.md) for:

- Missing library installation
- Docker-based testing alternative
- Skip WebKit option

### View test artifacts

```bash
# Screenshots and traces are saved in test-results/
ls -la test-results/

# View trace files
npx playwright show-trace test-results/<test-name>/trace.zip
```

## Writing New Tests

### Best Practices

1. **Use semantic selectors**

   ```typescript
   // ✅ Good - semantic, robust
   page.getByRole("navigation", { name: "Main navigation" });
   page.getByRole("button", { name: "Theme toggle" });

   // ❌ Avoid - fragile
   page.locator("nav");
   page.locator("#some-id");
   ```

2. **Scope selectors properly**

   ```typescript
   // ✅ Good - scoped to component
   const mainNav = page.getByRole("navigation", { name: "Main navigation" });
   await expect(mainNav.getByRole("link", { name: "About" })).toBeVisible();

   // ❌ Avoid - ambiguous global selector
   await expect(page.getByRole("link", { name: "About" })).toBeVisible();
   ```

3. **Test user journeys, not implementation**

   ```typescript
   // ✅ Good - tests behavior
   test("user can toggle theme", async ({ page }) => {
     await page.goto("/");
     await page.getByRole("button", { name: /theme/i }).click();
     // Verify theme changed (visually or via class)
   });

   // ❌ Avoid - tests implementation details
   test("theme toggle changes data attribute", async ({ page }) => {
     // Too coupled to implementation
   });
   ```

4. **Handle browser differences**

   ```typescript
   // Filter out known browser-specific console warnings
   const criticalErrors = consoleErrors.filter(
     (error) =>
       !error.includes("Content Security Policy") &&
       !error.includes("blocked an inline style"),
   );
   ```

### Test Template

```typescript
import { test, expect } from "@playwright/test";

test.describe("Feature Name", () => {
  test("should do something", async ({ page }) => {
    // Arrange
    await page.goto("/");

    // Act
    await page.getByRole("button", { name: "Click me" }).click();

    // Assert
    await expect(page.getByText("Success")).toBeVisible();
  });
});
```

## Resources

- [Playwright Documentation](https://playwright.dev)
- [Playwright Best Practices](https://playwright.dev/docs/best-practices)
- [Writing Accessible Selectors](https://playwright.dev/docs/locators#locate-by-role)
