#!/usr/bin/env node
/**
 * check_content_quality.js
 * - Lints markdown under content/ for common issues
 * - Checks heading hierarchies, missing alt text, broken internal links
 * - Validates front matter and content structure
 *
 * Hugo templates under layouts/ are not linted here; inline event handlers
 * in templates are covered by tests/test_forbidden_templates.py.
 *
 * Usage:
 *   node scripts/check_content_quality.js                # lint all content
 *   node scripts/check_content_quality.js --report       # detailed report
 *   node scripts/check_content_quality.js --fix          # auto-fix issues where possible
 */
const fs = require("node:fs");
const path = require("node:path");
const matter = require("gray-matter");

// Configuration
const CONTENT_DIRS = ["content"];

const REQUIRED_FRONTMATTER = ["title", "date"];
// Review date key, read in any letter case (Hugo folds the spellings into one key)
const REVIEW_DATE_KEY = /^lastreviewed$/i;

const HEADING_PATTERN = /^(#{1,6})\s+(.+)$/gm;
const IMAGE_PATTERN = /<img[^>]*>/gi;
const LINK_PATTERN = /\[([^\]]*)\]\(([^)]+)\)/g;
const HTML_LINK_PATTERN = /<a[^>]*href=["']([^"']+)["'][^>]*>/gi;

/**
 * Check if file should be linted
 * @param {string} filePath
 * @returns {boolean}
 */
function shouldLintFile(filePath) {
  const ext = path.extname(filePath).toLowerCase();
  return [".md", ".html"].includes(ext);
}

/**
 * Get all files to lint
 * @param {string} dirPath
 * @returns {string[]}
 */
function getFilesToLint(dirPath) {
  const files = [];

  if (!fs.existsSync(dirPath)) {
    return files;
  }

  const items = fs.readdirSync(dirPath, { recursive: true });

  for (const item of items) {
    const fullPath = path.join(dirPath, item);
    const stat = fs.statSync(fullPath);

    if (stat.isFile() && shouldLintFile(fullPath)) {
      files.push(fullPath);
    }
  }

  return files;
}

/**
 * Parse markdown file with front matter
 * @param {string} filePath
 * @returns {Object}
 */
function parseMarkdownFile(filePath) {
  const content = fs.readFileSync(filePath, "utf8");
  const isMarkdown = path.extname(filePath) === ".md";

  if (isMarkdown) {
    try {
      const parsed = matter(content);
      return {
        frontMatter: parsed.data,
        content: parsed.content,
        raw: content,
      };
    } catch (error) {
      return {
        frontMatter: {},
        content: content,
        raw: content,
        parseError: error.message,
      };
    }
  }

  return {
    frontMatter: {},
    content: content,
    raw: content,
  };
}

/**
 * Check heading hierarchy
 * @param {string} content
 * @returns {Object[]}
 */
function checkHeadingHierarchy(content) {
  const issues = [];
  const headings = [];

  for (const match of content.matchAll(HEADING_PATTERN)) {
    const level = match[1].length;
    const text = match[2].trim();
    const line = content.substring(0, match.index).split("\n").length;

    headings.push({ level, text, line });
  }

  if (headings.length === 0) {
    issues.push({
      type: "heading",
      severity: "warning",
      message: "No headings found in content",
    });
    return issues;
  }

  // Check for multiple H1s
  const h1Count = headings.filter((h) => h.level === 1).length;
  if (h1Count > 1) {
    issues.push({
      type: "heading",
      severity: "error",
      message: `Multiple H1 headings found (${h1Count}). Should have only one H1 per page.`,
    });
  }

  if (h1Count === 0) {
    issues.push({
      type: "heading",
      severity: "warning",
      message: "No H1 heading found. Each page should have exactly one H1.",
    });
  }

  // Check heading level progression
  for (let i = 1; i < headings.length; i++) {
    const current = headings[i];
    const previous = headings[i - 1];

    if (current.level > previous.level + 1) {
      issues.push({
        type: "heading",
        severity: "warning",
        message: `Heading level jump from H${previous.level} to H${current.level} at line ${current.line}. Consider using H${previous.level + 1} instead.`,
        line: current.line,
      });
    }
  }

  return issues;
}

/**
 * Check for missing alt text in images
 * @param {string} content
 * @returns {Object[]}
 */
function checkImageAltText(content) {
  const issues = [];

  for (const match of content.matchAll(IMAGE_PATTERN)) {
    const imgTag = match[0];
    const line = content.substring(0, match.index).split("\n").length;

    // Check if alt attribute exists and is not empty
    const altMatch = imgTag.match(/alt=["']([^"']*)["']/i);

    if (!altMatch) {
      issues.push({
        type: "accessibility",
        severity: "error",
        message: "Image missing alt attribute",
        line: line,
        context: `${imgTag.substring(0, 50)}...`,
      });
    } else if (altMatch[1].trim() === "") {
      issues.push({
        type: "accessibility",
        severity: "warning",
        message:
          'Image has empty alt attribute. Use descriptive text or alt="" for decorative images.',
        line: line,
        context: `${imgTag.substring(0, 50)}...`,
      });
    }
  }

  return issues;
}

/**
 * Check for broken internal links
 * @param {string} content
 * @param {string} filePath
 * @returns {Object[]}
 */
function checkInternalLinks(content, filePath) {
  const issues = [];
  const baseDir = path.dirname(filePath);

  // Check markdown links
  for (const match of content.matchAll(LINK_PATTERN)) {
    const linkText = match[1];
    const linkUrl = match[2];
    const line = content.substring(0, match.index).split("\n").length;

    if (isInternalLink(linkUrl)) {
      const resolvedPath = resolveInternalLink(linkUrl, baseDir);
      if (resolvedPath && !fs.existsSync(resolvedPath)) {
        issues.push({
          type: "link",
          severity: "error",
          message: `Broken internal link: ${linkUrl}`,
          line: line,
          context: `[${linkText}](${linkUrl})`,
        });
      }
    }
  }

  // Check HTML links
  for (const match of content.matchAll(HTML_LINK_PATTERN)) {
    const linkUrl = match[1];
    const line = content.substring(0, match.index).split("\n").length;

    if (isInternalLink(linkUrl)) {
      const resolvedPath = resolveInternalLink(linkUrl, baseDir);
      if (resolvedPath && !fs.existsSync(resolvedPath)) {
        issues.push({
          type: "link",
          severity: "error",
          message: `Broken internal HTML link: ${linkUrl}`,
          line: line,
          context: `${match[0].substring(0, 50)}...`,
        });
      }
    }
  }

  return issues;
}

/**
 * Check if URL is internal
 * @param {string} url
 * @returns {boolean}
 */
function isInternalLink(url) {
  // Skip Hugo template variables
  if (url.includes("{{") || url.includes("}}")) {
    return false;
  }
  return (
    !url.startsWith("http") &&
    !url.startsWith("mailto:") &&
    !url.startsWith("#")
  );
}

/**
 * Resolve internal link to file path
 * @param {string} url
 * @param {string} baseDir
 * @returns {string|null}
 */
function resolveInternalLink(url, baseDir) {
  try {
    // Remove query params and fragments
    const cleanUrl = url.split("?")[0].split("#")[0];

    if (cleanUrl.startsWith("/")) {
      // Absolute path from project root
      return path.join(process.cwd(), "content", cleanUrl.substring(1));
    } else {
      // Relative path
      return path.resolve(baseDir, cleanUrl);
    }
  } catch (_error) {
    return null;
  }
}

/**
 * Check that text is a real calendar date in YYYY-MM-DD form
 * @param {string} text
 * @returns {boolean}
 */
function isCalendarDate(text) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) {
    return false;
  }
  const [year, month, day] = text.split("-").map(Number);
  const d = new Date(Date.UTC(year, month - 1, day));
  return (
    d.getUTCFullYear() === year &&
    d.getUTCMonth() === month - 1 &&
    d.getUTCDate() === day
  );
}

/**
 * Read the raw text of the front matter line for one review date key
 * @param {string} key exact key as written in the front matter
 * @param {string} rawContent
 * @returns {string|null}
 */
function rawReviewDateText(key, rawContent) {
  if (!rawContent) {
    return null;
  }
  const safeKey = key.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = rawContent.match(
    new RegExp(`(?:^|\\n)\\s*${safeKey}:\\s*([^\\r\\n#]+)`),
  );
  return match ? match[1].trim().replace(/^['"]|['"]$/g, "") : null;
}

/**
 * Check front matter
 * @param {Object} frontMatter
 * @returns {Object[]}
 */
function checkFrontMatter(frontMatter, rawContent = "") {
  const issues = [];

  for (const required of REQUIRED_FRONTMATTER) {
    if (!frontMatter[required]) {
      issues.push({
        type: "frontmatter",
        severity: "error",
        message: `Missing required front matter field: ${required}`,
      });
    }
  }

  // Check date format
  if (frontMatter.date) {
    const date = new Date(frontMatter.date);
    if (Number.isNaN(date.getTime())) {
      issues.push({
        type: "frontmatter",
        severity: "error",
        message: "Invalid date format in front matter",
      });
    }
  }

  // Two spellings of the review date key (for example lastReviewed and lastreviewed) are an error,
  // so no rule has to choose a winner
  const reviewDateKeys = Object.keys(frontMatter).filter((k) =>
    REVIEW_DATE_KEY.test(k),
  );
  if (reviewDateKeys.length > 1) {
    const quoted = reviewDateKeys.map((k) => `'${k}'`);
    const named = `${quoted.slice(0, -1).join(", ")} and ${quoted.at(-1)}`;
    issues.push({
      type: "frontmatter",
      severity: "error",
      message: `Duplicate review date keys in front matter: ${named} (use one key, spelled lastReviewed)`,
    });
  }

  // Check every optional review date key (any letter case), so an invalid value under either key is flagged
  for (const key of reviewDateKeys) {
    const rawReviewDate = frontMatter[key];
    if (rawReviewDate === undefined || rawReviewDate === null) {
      continue;
    }
    let isValid = false;

    // Check the raw front matter line for this key to detect YAML Date coercion rollover
    const rawDateText = rawReviewDateText(key, rawContent);

    if (rawDateText) {
      isValid = isCalendarDate(rawDateText);
    } else if (rawReviewDate instanceof Date) {
      isValid = !Number.isNaN(rawReviewDate.getTime());
    } else if (typeof rawReviewDate === "string") {
      isValid = isCalendarDate(rawReviewDate);
    }
    if (!isValid) {
      issues.push({
        type: "frontmatter",
        severity: "error",
        message:
          "Invalid lastReviewed date format in front matter (expected valid calendar date YYYY-MM-DD)",
      });
    }
  }

  return issues;
}

/**
 * Lint a single file
 * @param {string} filePath
 * @returns {Object}
 */
function lintFile(filePath) {
  const parsed = parseMarkdownFile(filePath);
  const issues = [];

  if (parsed.parseError) {
    issues.push({
      type: "syntax",
      severity: "error",
      message: `Parse error: ${parsed.parseError}`,
    });
  }

  // Check front matter (only for markdown files)
  if (path.extname(filePath) === ".md") {
    issues.push(...checkFrontMatter(parsed.frontMatter, parsed.raw));
  }

  // Check content
  issues.push(...checkHeadingHierarchy(parsed.content));
  issues.push(...checkImageAltText(parsed.content));
  issues.push(...checkInternalLinks(parsed.content, filePath));

  return {
    filePath,
    issues,
    stats: {
      totalIssues: issues.length,
      errors: issues.filter((i) => i.severity === "error").length,
      warnings: issues.filter((i) => i.severity === "warning").length,
    },
  };
}

/**
 * Generate report
 * @param {Object[]} results
 */
function generateReport(results) {
  const totalFiles = results.length;
  const filesWithIssues = results.filter((r) => r.issues.length > 0).length;
  const totalIssues = results.reduce((sum, r) => sum + r.stats.totalIssues, 0);
  const totalErrors = results.reduce((sum, r) => sum + r.stats.errors, 0);
  const totalWarnings = results.reduce((sum, r) => sum + r.stats.warnings, 0);

  console.log(`\n📝 Content Quality Report\n`);
  console.log(`Files analyzed: ${totalFiles}`);
  console.log(`Files with issues: ${filesWithIssues}`);
  console.log(
    `Total issues: ${totalIssues} (${totalErrors} errors, ${totalWarnings} warnings)\n`,
  );

  if (totalIssues === 0) {
    console.log("✅ No issues found!");
    return;
  }

  // Group issues by type
  const issuesByType = {};

  for (const result of results) {
    if (result.issues.length === 0) continue;

    console.log(`📄 ${result.filePath}`);

    for (const issue of result.issues) {
      const prefix = issue.severity === "error" ? "❌" : "⚠️ ";
      const location = issue.line ? ` (line ${issue.line})` : "";
      console.log(`  ${prefix} ${issue.message}${location}`);

      if (issue.context) {
        console.log(`     Context: ${issue.context}`);
      }

      // Track by type
      if (!issuesByType[issue.type]) {
        issuesByType[issue.type] = 0;
      }
      issuesByType[issue.type]++;
    }
    console.log("");
  }

  console.log("📊 Issue Summary:");
  for (const [type, count] of Object.entries(issuesByType)) {
    console.log(`  ${type}: ${count}`);
  }
}

/**
 * Main execution
 */
function main() {
  const args = process.argv.slice(2);
  const isReport = args.includes("--report") || args.length === 0;

  console.log("🔍 Scanning content files...");

  const allFiles = [];
  for (const dir of CONTENT_DIRS) {
    const files = getFilesToLint(dir);
    allFiles.push(...files);
  }

  if (allFiles.length === 0) {
    console.log("No content files found to lint.");
    process.exit(0);
  }

  console.log(`Found ${allFiles.length} files to analyze.`);

  const results = allFiles.map(lintFile);

  if (isReport) {
    generateReport(results);
  }

  const hasErrors = results.some((r) => r.stats.errors > 0);

  if (hasErrors && !isReport) {
    console.error("❌ Content linting found errors.");
    process.exit(1);
  }

  process.exit(hasErrors ? 1 : 0);
}

if (require.main === module) {
  main();
}

module.exports = {
  checkFrontMatter,
  lintFile,
};
