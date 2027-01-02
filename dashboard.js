async function loadJson(path) {
  const response = await fetch(path);
  if (!response.ok) {
    throw new Error(`failed to fetch ${path}: ${response.status}`);
  }
  return response.json();
}

async function loadHistory(path) {
  const response = await fetch(path);
  if (!response.ok) {
    throw new Error(`failed to fetch ${path}: ${response.status}`);
  }
  const text = await response.text();
  return text
    .split("\n")
    .filter((line) => line.trim().length > 0)
    .map((line) => JSON.parse(line));
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

// ---------- clipboard ----------

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // Clipboard API needs a secure context; fall back to a hidden textarea.
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    return ok;
  }
}

// Swaps a button's label to confirm the copy, then restores it.
function flashButton(button, ok) {
  const label = button.dataset.label ?? button.textContent;
  button.dataset.label = label;
  button.textContent = ok ? "Copied" : "Copy failed";
  button.classList.toggle("is-copied", ok);
  clearTimeout(button._flashTimer);
  button._flashTimer = setTimeout(() => {
    button.textContent = label;
    button.classList.remove("is-copied");
  }, 1800);
}

// Severity is a status role (good/warning/serious/critical), not a categorical
// identity -- these are the dataviz skill's validated status-palette steps, kept
// distinct from the site's --sev-* badge colors (which pass as text but collapse
// low vs. unknown when used as unlabeled line colors: CVD delta 2.0, below floor).
// dash is a secondary encoding alongside color: the warning/serious hues sit
// below the CVD normal-vision floor (13.6, just under the 15 target) per the
// dataviz skill's validator, so hue alone can't carry the distinction here.
const SEVERITY_STYLES = {
  CRITICAL: { color: "#d03b3b", dash: [] },
  HIGH: { color: "#ec835a", dash: [6, 3] },
  MEDIUM: { color: "#fab219", dash: [2, 2] },
  LOW: { color: "#0ca30c", dash: [10, 3, 2, 3] },
  UNKNOWN: { color: "#898781", dash: [1, 3] },
};

// ---------- shared ----------

const SEVERITIES = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"];
const SEVERITY_NAMES = { CRITICAL: "Critical", HIGH: "High", MEDIUM: "Medium", LOW: "Low", UNKNOWN: "Unknown" };

// Dynamo tags are plain X.Y.Z; compare the numbers.
function compareVersions(a, b) {
  const partsA = String(a).replace(/^v/, "").split(".").map(Number);
  const partsB = String(b).replace(/^v/, "").split(".").map(Number);
  for (let i = 0; i < Math.max(partsA.length, partsB.length); i++) {
    const diff = (partsA[i] ?? 0) - (partsB[i] ?? 0);
    if (diff !== 0) return diff;
  }
  return 0;
}

// ---------- source builds: Dynamo main on a vLLM no release supports yet ----------

const SOURCE_NOTICE = "Unofficial combination: import-tested only, not verified on GPU.";

// Summaries and history rows written before source builds existed have no kind.
function isSource(entry) {
  return entry?.kind === "source";
}

function vllmLabel(entry) {
  if (entry.vllm_version) return entry.vllm_version;
  if (entry.vllm_tag?.startsWith("nightly")) return "nightly";
  return entry.vllm_tag ?? "?";
}

// "1.7.0" for releases, "main@d48216c + vLLM 0.34.0" for source builds.
function displayName(entry) {
  if (!isSource(entry)) return entry.version;
  return `main@${(entry.dynamo_commit ?? "").slice(0, 7) || "?"} + vLLM ${vllmLabel(entry)}`;
}

// Releases newest first, then source builds (stable vLLM newest first, nightly last).
function sortEntries(entries) {
  const official = entries.filter((e) => !isSource(e)).sort((a, b) => compareVersions(b.version, a.version));
  const nightly = (e) => e.version.endsWith("nightly");
  const source = entries.filter(isSource).sort((a, b) => (nightly(a) - nightly(b))
    || compareVersions(b.version.replace(/^main-vllm/, ""), a.version.replace(/^main-vllm/, "")));
  return [...official, ...source];
}

function builtFrom(entry) {
  const sha = entry.dynamo_commit ?? "";
  return `Dynamo main@${sha.slice(0, 7)} on vllm/vllm-openai:${entry.vllm_tag ?? "?"}`;
}

// "2026-11-28T02:41:00Z" -> "2026-11-28 02:41 UTC"
function formatTime(iso) {
  const m = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/.exec(iso ?? "");
  return m ? `${m[1]} ${m[2]} UTC` : iso;
}

function dash(value) {
  return value == null || value === "" ? "—" : escapeHtml(value);
}

// How far the patch got for one image.
function patchState(entry) {
  if (entry.status === "smoke_failed") return { label: "Import failed", tone: "bad" };
  if (entry.status === "build_failed") return { label: "Build failed", tone: "bad" };
  if (entry.status !== "ok") return { label: "Scan failed", tone: "bad" };
  if (!entry.patched_image) return { label: "Not published", tone: "bad" };
  if (!entry.python_patch) return { label: "OS only", tone: "warn" };
  if (entry.python_upgrade_ok === false) return { label: "Partial", tone: "warn" };
  return { label: "Patched", tone: "good" };
}

function patchNote(entry) {
  const patch = entry.python_patch;
  if (!patch) {
    return entry.patched_image ? "OS packages upgraded. Python fixes were not applied." : "";
  }
  const parts = [`${patch.upgraded} Python package${patch.upgraded === 1 ? "" : "s"} upgraded`];
  if (patch.blocked) parts.push(`${patch.blocked} held back by dependency conflicts`);
  if (patch.failed) parts.push(`${patch.failed} failed`);
  if (patch.pip_removed) parts.push("pip removed (uv stays)");
  if (patch.skipped?.length) parts.push(`left alone on purpose: ${patch.skipped.join(", ")}`);
  return parts.join(", ") + ".";
}

function registryPrefixOf(entries) {
  const image = entries.find((entry) => entry.patched_image)?.patched_image;
  return image ? image.slice(0, image.lastIndexOf("/") + 1) : "";
}

function wireCopyButtons(root) {
  root.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-copy]");
    if (!button) return;
    event.stopPropagation();
    flashButton(button, await copyText(button.dataset.copy));
  });
}

// Trivy-sourced fields are escaped here, once, since they flow unescaped
// into DataTables' HTML cell rendering (jQuery .html()) after this point.
function extractVulnerabilities(trivyReport) {
  const rows = [];
  for (const result of trivyReport?.Results ?? []) {
    for (const vuln of result.Vulnerabilities ?? []) {
      rows.push({
        severity: escapeHtml(vuln.Severity ?? "UNKNOWN"),
        id: escapeHtml(vuln.VulnerabilityID ?? "-"),
        pkg: escapeHtml(vuln.PkgName ?? "-"),
        installed: escapeHtml(vuln.InstalledVersion ?? "-"),
        fixed: escapeHtml(vuln.FixedVersion ?? "-"),
        title: escapeHtml(vuln.Title ?? "-"),
      });
    }
  }
  return rows;
}

// Merges before/after findings into one row set keyed on (CVE, package),
// tagging each with how it moved across the patch: Resolved (before only),
// New (after only), or Remaining (both). Prefers the after-side snapshot
// of a finding's mutable fields (severity/installed/fixed/title) when both
// sides have it, since that reflects the current image state.
function mergeVulnerabilities(beforeRows, afterRows) {
  const merged = new Map();

  const upsert = (row, phase) => {
    const key = `${row.id}|${row.pkg}`;
    const entry = merged.get(key) ?? { ...row, inBefore: false, inAfter: false };
    entry.inBefore = entry.inBefore || phase === "before";
    entry.inAfter = entry.inAfter || phase === "after";
    if (phase === "after") {
      entry.severity = row.severity;
      entry.installed = row.installed;
      entry.fixed = row.fixed;
      entry.title = row.title;
    }
    merged.set(key, entry);
  };

  for (const row of beforeRows ?? []) upsert(row, "before");
  for (const row of afterRows ?? []) upsert(row, "after");

  return [...merged.values()].map((entry) => ({
    severity: entry.severity,
    id: entry.id,
    pkg: entry.pkg,
    installed: entry.installed,
    fixed: entry.fixed,
    title: entry.title,
    status: entry.inBefore && entry.inAfter ? "Remaining" : entry.inBefore ? "Resolved" : "New",
  }));
}

let reportTable = null;

function renderMergedReportTable(rows) {
  if (reportTable) {
    reportTable.destroy();
    document.querySelector("#report-table tbody").innerHTML = "";
  }

  reportTable = $("#report-table").DataTable({
    data: rows,
    columns: [
      {
        data: "severity",
        title: "Severity",
        render: (value) => `<span class="sev sev-${value.toLowerCase()}">${value}</span>`,
      },
      { data: "id", title: "CVE" },
      { data: "pkg", title: "Package" },
      { data: "installed", title: "Installed" },
      { data: "fixed", title: "Fixed" },
      { data: "title", title: "Title" },
      {
        data: "status",
        title: "Status",
        render: (value) => `<span class="stamp stamp-${value.toLowerCase()}">${value}</span>`,
      },
    ],
    order: [[0, "asc"]],
    pageLength: 25,
    deferRender: true,
    autoWidth: false,
    // Only the table scrolls sideways on narrow screens; search, length and
    // paging stay in the panel.
    dom: '<"report-toolbar"lf><"table-scroll"t><"report-footer"ip>',
  });
}

// ---------- report prompt ----------

const SEVERITY_ORDER = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"];

function rawFindings(trivyReport) {
  const rows = [];
  for (const result of trivyReport?.Results ?? []) {
    for (const vuln of result.Vulnerabilities ?? []) {
      rows.push({
        severity: vuln.Severity ?? "UNKNOWN",
        id: vuln.VulnerabilityID ?? "-",
        pkg: vuln.PkgName ?? "-",
        installed: vuln.InstalledVersion ?? "-",
        fixed: vuln.FixedVersion || "",
        title: (vuln.Title ?? "").replace(/\s+/g, " ").trim(),
      });
    }
  }
  return rows;
}

function countBy(rows, key) {
  const counts = new Map();
  for (const row of rows) counts.set(row[key], (counts.get(row[key]) ?? 0) + 1);
  return [...counts.entries()].sort((a, b) => b[1] - a[1]);
}

function formatCounts(counts) {
  if (!counts) return "not available";
  return SEVERITY_ORDER.map((sev) => `${sev} ${counts[sev] ?? 0}`).join(", ");
}

const isMajor = (row) => row.severity === "CRITICAL" || row.severity === "HIGH";

function uniqueFindings(rows) {
  const seen = new Set();
  return rows.filter((r) => {
    const key = `${r.id}|${r.pkg}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function severityCounts(rows) {
  const counts = Object.fromEntries(SEVERITY_ORDER.map((sev) => [sev, 0]));
  for (const row of rows) counts[SEVERITY_ORDER.includes(row.severity) ? row.severity : "UNKNOWN"] += 1;
  return counts;
}

function severitySplit(rows) {
  const c = rows.filter((r) => r.severity === "CRITICAL").length;
  return `${rows.length} (CRITICAL ${c}, HIGH ${rows.length - c})`;
}

// Asks the assistant for a .pptx deck assessing the image's CRITICAL/HIGH
// findings, in a fixed assessment-deck layout: one conclusion
// per slide, a verdict per finding (affected / conditional / not affected)
// and W/X/Y columns (impact, reasoning, remediation). Every remaining
// Critical/High finding is listed; Medium and below only as a total.
function buildReportPrompt({ date, version, title, image, historyRow, summaryEntry, before, after, language, organization }) {
  const beforeAll = uniqueFindings(rawFindings(before));
  const beforeMajor = beforeAll.filter(isMajor);
  const afterAll = uniqueFindings(rawFindings(after));
  const afterMajor = afterAll
    .filter(isMajor)
    .sort((a, b) => SEVERITY_ORDER.indexOf(a.severity) - SEVERITY_ORDER.indexOf(b.severity)
      || a.pkg.localeCompare(b.pkg) || a.id.localeCompare(b.id));
  const afterKeys = new Set(afterMajor.map((r) => `${r.id}|${r.pkg}`));
  const resolvedMajor = beforeMajor.filter((r) => !afterKeys.has(`${r.id}|${r.pkg}`));
  const minorCount = afterAll.length - afterMajor.length;

  const patch = summaryEntry?.python_patch;
  const patchLines = patch
    ? [
        `- Python packages upgraded: ${patch.upgraded}; held back because the fix conflicts with other installed packages: ${patch.blocked ?? 0}; failed: ${patch.failed}.`,
        patch.skipped?.length ? `- Deliberately not upgraded: ${patch.skipped.join(", ")}.` : null,
        `- pip removed from the image: ${patch.pip_removed === true ? "yes" : "no (kept)"}.`,
        patch.pip_removed === true
          ? "- pip ships its own vendored copies of urllib3, msgpack, setuptools, certifi and others. Findings in those copies disappear because pip was removed, so a package can show up as resolved below even when its own installed version was not upgraded (or was deliberately left alone)."
          : null,
      ].filter(Boolean)
    : [];
  const eyebrow = `${organization ? `${organization} ・ ` : ""}Dynamo vLLM Security Assessment — Critical/High only`;
  const month = date.slice(0, 7).replace("-", ".");

  return [
    "You are a container security analyst who also builds presentation decks. Using only the Trivy scan data below, produce a PowerPoint deck (.pptx) that assesses the CRITICAL and HIGH findings of this NVIDIA Dynamo vLLM runtime container image for our security team.",
    "",
    "Deliverable: one .pptx file. If you can run code, generate the file (python-pptx or pptxgenjs) and give it to me. If you cannot create files, reply with one complete python-pptx script that writes the deck.",
    "",
    "## Image",
    `- Image: ${image}`,
    `- Bundled vLLM: ${summaryEntry?.vllm_version ?? historyRow?.vllm_version ?? "unknown"}`,
    `- Patched image: ${historyRow?.patched_image ?? "not published for this scan"}`,
    `- Scan date: ${date} (scanner: Trivy)`,
    "- Workload: NVIDIA Dynamo with the vLLM backend, run as containers (Dynamo frontend with an OpenAI-compatible HTTP API, vLLM workers, NIXL for KV transfer, usually deployed on Kubernetes). The host provides the kernel and the GPU driver.",
    "",
    "## How the patched image was produced",
    "- OS packages: apt-get upgrade.",
    "- Python packages with a fixed version were upgraded to the smallest fixed version. Dynamo (ai-dynamo, ai-dynamo-runtime), NIXL, vLLM, torch, flashinfer, numpy, transformers and packages not installed from an index were kept at their shipped versions; any upgrade that would downgrade, remove or break another package's requirements was rolled back.",
    ...patchLines,
    "",
    "## Finding counts, all severities, one per (CVE, package) (original image -> patched image)",
    `- Original: ${formatCounts(severityCounts(beforeAll))}`,
    `- Patched: ${formatCounts(severityCounts(afterAll))}`,
    `- CRITICAL/HIGH: ${severitySplit(beforeMajor)} -> ${severitySplit(afterMajor)}. MEDIUM and below remaining: ${minorCount} (out of scope; mention the total only).`,
    "",
    `## CRITICAL/HIGH findings resolved by the patch (${resolvedMajor.length}), by package`,
    ...(resolvedMajor.length
      ? countBy(resolvedMajor, "pkg").map(([pkg, n]) => {
          const ids = resolvedMajor.filter((r) => r.pkg === pkg).map((r) => r.id);
          return `- ${pkg}: ${n} (${ids.slice(0, 8).join(", ")}${ids.length > 8 ? ", ..." : ""})`;
        })
      : ["- none"]),
    "",
    `## Remaining CRITICAL and HIGH findings in the patched image (${afterMajor.length})`,
    "severity | id | package | installed | fixed in | title",
    ...afterMajor.map((r) => [r.severity, r.id, r.pkg, r.installed, r.fixed || "no fix", r.title].join(" | ")),
    "",
    "## Verdicts",
    "Give every remaining CRITICAL/HIGH finding exactly one verdict:",
    "- Affected (構成影響): reachable in a typical Dynamo + vLLM serving deployment.",
    "- Conditional (視設定・條件性): depends on a startup flag, an enabled feature or an exposed endpoint. Name the condition and how to check it.",
    "- Not affected (未見可利用路徑): the vulnerable code is absent or unreachable. Say why.",
    "Reason from what the package contains (linux-libc-dev only ships kernel headers; the kernel comes from the host), whether the Dynamo frontend or the vLLM worker path uses the component, and what input an attacker would need. Give one verdict per package when the reasoning is the same; break out single CVEs when it differs. Totals per verdict must add up to the remaining count on every slide.",
    "",
    "## Deck structure",
    "One message per slide; each slide title states the conclusion, not the topic. Group slides into three parts and show the part in each slide's eyebrow as \"Part N ・ topic\", keeping \"Part N\" in English.",
    `1. Cover. Eyebrow, verbatim and not translated: "${eyebrow}". Title: "Dynamo vLLM runtime ${title ?? version} 弱點掃描" with the second line "Critical + High 影響評估" (translate both if the deck language is not Traditional Chinese). One line on the goal (how many CRITICAL/HIGH remain in the patched image and what to do about them). One line on the data source (Trivy, scan date, severity ∈ {CRITICAL, HIGH}). Date "${month}" at bottom right.`,
    "2. Part 1, status overview. Title with the headline (how many remain and how many actually matter). A 100% horizontal bar of the three verdicts with a legend under it (count and %). Below, a category × verdict table: rows = categories that have findings (for example Linux kernel headers, other OS packages, Python packages, Dynamo and vLLM themselves) plus a total row; columns = category, count, Affected, Conditional, Not affected, page of its detail slide. Zeros in light grey, Not affected in green, Affected in red. One line under the table naming the Affected and Conditional findings.",
    "3. Part 1, what the patch fixed. Big before -> after CRITICAL/HIGH numbers and the resolved findings by package; one line on what was held back or skipped and why.",
    "4. Part 2, one slide per category, biggest first. Left column: the count as a big number with its share of all remaining CRITICAL/HIGH under it (\"條 ・ 佔 C/H x%\" in Traditional Chinese), the severity split, and the verdict. Right side, three columns: Impact (W), Why it is or is not exploitable here (X), Remediation (Y), each as numbered points (01, 02, 03). For a category with several packages, use a table instead: package (count) | verdict | explanation | fixed version | CVE IDs.",
    "5. Part 3, disposition. Three columns side by side, separated by thin vertical rules (no card fill, border or shadow; each rule ends at least 0.15 in above any text below it), each with a big number and a heading: Ignore (record in VEX / .trivyignore with the reason; the real fix is on the host), Fix / upgrade (what to upgrade and to which version), Prioritise (Affected and Conditional findings: what to confirm first, then the fix). A closing line: what is expected to remain after disposition, and that a rescan will change with new base images and advisories.",
    "",
    "## Visual style (match it exactly)",
    "- 16:9, 13.333 × 7.5 in, white background. No gradients, pictures, icons, shadows or decorative bars/stripes.",
    "- Fonts: on every text run set the Latin font to IBM Plex Sans and the East Asian font to Microsoft JhengHei (in OOXML: <a:latin typeface=\"IBM Plex Sans\"/> and <a:ea typeface=\"Microsoft JhengHei\"/> in each a:rPr; python-pptx has no API for ea, so add the element). Also set the theme's major and minor fonts the same way, including the Hant script entry. PowerPoint draws CJK characters with the East Asian font only; a CJK font set as the Latin font is ignored for them.",
    "- Colours: titles 161616; body 393939; eyebrow, captions and footer 6F6F6F; rules E0E0E0; zeros and disabled C6C6C6; light panel F4F4F4; key numbers and the primary accent 0F62FE; Affected / priority DA1E28; Not affected 229338; Conditional 8D8D8D.",
    "- Content slides: eyebrow at (0.6 in, 0.42 in), 11 pt, \"Part N ・ topic\". Title at (0.6 in, 0.74 in), 28 pt bold, one line. Optional lead sentence under it, 11.5 pt. Content from 1.7 in down, left margin 0.6 in. Footer at 7.08 in: \"Source: …\" 8.5 pt at the left, the two-digit page number (\"03\") at the right.",
    "- Cover: eyebrow 12 pt at the top left, title block 42 pt bold from 2.2 in, source line 12 pt under it.",
    "- Big numbers 42-50 pt in 0F62FE (DA1E28 when they count Affected findings or the Ignore card on the disposition slide) with a 10 pt label. Make each big-number text box at least 1.3 × its font size tall (48 pt -> 0.87 in) and start its label at least 0.1 in below the box, so the digits never touch the label. No line or rule may cross or touch text: keep 0.1 in clear around every text box. Tables as plain grids: 10.5 pt muted header row, 11 pt body, thin E0E0E0 rules, colour only on verdict numbers. Body text 10-11 pt, dense but aligned on consistent column edges; left-align text, right-align numbers.",
    "",
    "## Rules",
    `- Write all slide text in ${language}. Keep CVE IDs, package names, versions, file names and commands as they are.`,
    "- Use only the data given. Do not invent CVE details, CVSS scores, fixed versions, dates or exploits. If you look anything up, cite it in that slide's footer; otherwise write what has to be verified.",
    "- Every number on a slide must match the counts above.",
  ].join("\n");
}

let promptContext = null;

function renderPrompt() {
  if (!promptContext) return;
  const language = document.getElementById("prompt-lang").value;
  const organization = document.getElementById("prompt-org").value.trim();
  const text = buildReportPrompt({ ...promptContext, language, organization });
  document.getElementById("prompt-text").value = text;
  const kb = (new Blob([text]).size / 1024).toFixed(0);
  document.getElementById("prompt-size").textContent = `${text.split("\n").length} lines, ${kb} KB`;
}

function showPrompt(context) {
  promptContext = context;
  document.getElementById("prompt-target").textContent = `${context.image} (scanned ${context.date})`;
  renderPrompt();
  document.getElementById("prompt-block").hidden = false;
}

function wirePrompt() {
  const lang = document.getElementById("prompt-lang");
  const browserLang = (navigator.language || "").toLowerCase();
  if (browserLang.startsWith("zh-cn") || browserLang.startsWith("zh-sg")) lang.value = "Simplified Chinese (zh-CN)";
  else if (browserLang.startsWith("zh")) lang.value = "Traditional Chinese (zh-TW)";
  else if (browserLang.startsWith("ja")) lang.value = "Japanese";
  else lang.value = "English";
  lang.addEventListener("change", renderPrompt);

  // The organization name only goes into the deck's cover; remember it per browser.
  const org = document.getElementById("prompt-org");
  try {
    org.value = localStorage.getItem("prompt-org") ?? "";
  } catch {
    // storage unavailable (private mode); the field just starts empty
  }
  org.addEventListener("input", () => {
    try {
      localStorage.setItem("prompt-org", org.value.trim());
    } catch {
      // ignore
    }
    renderPrompt();
  });

  document.getElementById("prompt-copy").addEventListener("click", async (event) => {
    flashButton(event.currentTarget, await copyText(document.getElementById("prompt-text").value));
  });
}

// ---------- overview: one version ----------

// The before/after strip: both bars share one scale (the original image's
// total), so the patched bar's missing length is what the patch removed.
function severityStrip(entry) {
  const before = entry.before;
  const after = entry.after;
  if (!before) return `<p class="empty">No scan results for this version.</p>`;
  const scale = Math.max(before.total, after?.total ?? 0, 1);
  const bar = (counts, label) => {
    if (!counts) {
      return `<div class="strip-row"><span class="strip-label">${label}</span><span class="strip-missing">Not scanned</span></div>`;
    }
    const segments = SEVERITIES.map((sev) => {
      const n = counts[sev] ?? 0;
      if (!n) return "";
      return `<span class="seg seg-${sev.toLowerCase()}" style="flex-basis:${(n / scale) * 100}%"
                    title="${SEVERITY_NAMES[sev]}: ${n}"></span>`;
    }).join("");
    return `<div class="strip-row">
        <span class="strip-label">${label}</span>
        <span class="strip-bar" role="img" aria-label="${label}: ${counts.total} findings">${segments}</span>
        <span class="strip-total">${counts.total}</span>
      </div>`;
  };
  const removed = after ? before.total - after.total : null;
  return `
    <div class="strip">
      ${bar(before, "Original")}
      ${bar(after, "Patched")}
    </div>
    ${removed != null ? `<p class="strip-caption">${removed >= 0
      ? `The patch removed ${removed} of ${before.total} findings.`
      : `The patched image has ${-removed} more findings than the original.`}</p>` : ""}`;
}

function countsTable(entry) {
  const cell = (counts, sev) => (counts ? counts[sev] ?? 0 : "—");
  return `
    <table class="counts">
      <thead><tr><th scope="col">Severity</th><th scope="col">Original</th><th scope="col">Patched</th></tr></thead>
      <tbody>
        ${SEVERITIES.map((sev) => `
          <tr>
            <th scope="row"><span class="dot dot-${sev.toLowerCase()}" aria-hidden="true"></span>${SEVERITY_NAMES[sev]}</th>
            <td>${cell(entry.before, sev)}</td>
            <td><strong>${cell(entry.after, sev)}</strong></td>
          </tr>`).join("")}
      </tbody>
    </table>`;
}

function renderOverview(entry) {
  const main = document.getElementById("overview-main");
  const side = document.getElementById("overview-side");
  const state = patchState(entry);
  const note = patchNote(entry);
  const pull = entry.patched_image
    ? `<div class="pull">
         <code>docker pull ${escapeHtml(entry.patched_image)}</code>
         <button type="button" class="btn btn-outline btn-small" data-copy="docker pull ${escapeHtml(entry.patched_image)}">Copy</button>
       </div>`
    : `<p class="empty">No patched image was published for this version in the latest run.</p>`;

  main.innerHTML = `
    <h2>${isSource(entry) ? "" : "Dynamo "}${escapeHtml(displayName(entry))} <span class="pill pill-${state.tone}">${state.label}</span></h2>
    ${isSource(entry) ? `<p class="notice">${SOURCE_NOTICE}</p>` : ""}
    ${severityStrip(entry)}
    ${countsTable(entry)}
    ${note ? `<p class="patch-note">${escapeHtml(note)}</p>` : ""}
    <h3>Pull the patched image</h3>
    ${pull}`;

  const ok = (value) => (value == null ? "—" : value ? "Yes" : "No");
  side.innerHTML = `
    <dl>
      ${isSource(entry)
        ? `<div><dt>Built from</dt><dd>${escapeHtml(builtFrom(entry))}</dd></div>
           <div><dt>Dynamo commit</dt><dd><a href="https://github.com/ai-dynamo/dynamo/commit/${encodeURIComponent(entry.dynamo_commit ?? "")}"><code>${dash((entry.dynamo_commit ?? "").slice(0, 12))}</code></a></dd></div>`
        : `<div><dt>Source image</dt><dd><code>${dash(entry.image)}</code></dd></div>`}
      <div><dt>Bundled vLLM</dt><dd>${dash(entry.vllm_version)}</dd></div>
      <div><dt>Scanned</dt><dd>${dash(formatTime(entry.scanned_at))}</dd></div>
      <div><dt>OS packages upgraded</dt><dd>${ok(entry.system_upgrade_ok)}</dd></div>
      <div><dt>Python fixes applied cleanly</dt><dd>${ok(entry.python_upgrade_ok)}</dd></div>
      <div><dt>Scan status</dt><dd>${dash(entry.status)}</dd></div>
    </dl>`;

  const hero = document.getElementById("hero-copy");
  hero.disabled = !entry.patched_image;
  hero.dataset.copy = entry.patched_image ? `docker pull ${entry.patched_image}` : "";
  hero.textContent = entry.patched_image ? `Copy pull command for ${displayName(entry)}` : "No image to pull";
  hero.dataset.label = hero.textContent;
}

// ---------- all versions ----------

function pair(entry, key) {
  const before = entry.before?.[key];
  const after = entry.after?.[key];
  if (before == null && after == null) return "—";
  return `<span class="was">${before ?? "—"}</span> <span class="now">${after ?? "—"}</span>`;
}

function renderTagsTable(entries, tableId, firstColumn) {
  const prefix = registryPrefixOf(entries);
  document.getElementById(tableId).innerHTML = `
    <thead>
      <tr>
        <th scope="col">${firstColumn}</th><th scope="col">vLLM</th><th scope="col">Critical</th>
        <th scope="col">High</th><th scope="col">All findings</th><th scope="col">Status</th>
        <th scope="col">Patched image</th>
      </tr>
    </thead>
    <tbody>
      ${entries.map((entry) => {
        const state = patchState(entry);
        const image = entry.patched_image;
        const short = image && prefix && image.startsWith(prefix) ? image.slice(prefix.length) : image;
        return `
          <tr data-version="${escapeHtml(entry.version)}" tabindex="0">
            <th scope="row">${isSource(entry) ? `main@${escapeHtml((entry.dynamo_commit ?? "").slice(0, 7))}` : escapeHtml(entry.version)}</th>
            <td>${isSource(entry) ? escapeHtml(vllmLabel(entry)) : dash(entry.vllm_version)}</td>
            <td>${pair(entry, "CRITICAL")}</td>
            <td>${pair(entry, "HIGH")}</td>
            <td>${pair(entry, "total")}</td>
            <td><span class="pill pill-${state.tone}">${state.label}</span></td>
            <td>${image
              ? `<code title="${escapeHtml(image)}">${escapeHtml(short)}</code>
                 <button type="button" class="btn btn-outline btn-small" data-copy="docker pull ${escapeHtml(image)}"
                         aria-label="Copy docker pull command for ${escapeHtml(image)}">Copy</button>`
              : "—"}</td>
          </tr>`;
      }).join("")}
    </tbody>`;
}

// ---------- theme ----------

// "system" follows prefers-color-scheme; "light"/"dark" are saved choices.
const THEMES = ["system", "light", "dark"];
let chartRedraw = null;

function currentTheme() {
  return document.documentElement.dataset.theme ?? "system";
}

function applyTheme(theme) {
  if (theme === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  try {
    if (theme === "system") localStorage.removeItem("theme");
    else localStorage.setItem("theme", theme);
  } catch {
    // storage unavailable (private mode); the choice lasts for this page only
  }
  const button = document.getElementById("theme-toggle");
  button.textContent = `Theme: ${theme}`;
  button.title = "Switch between system, light and dark";
  chartRedraw?.();
}

function wireTheme() {
  const button = document.getElementById("theme-toggle");
  button.addEventListener("click", () => {
    const next = THEMES[(THEMES.indexOf(currentTheme()) + 1) % THEMES.length];
    applyTheme(next);
  });
  // A system switch matters only while following the system.
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    if (currentTheme() === "system") chartRedraw?.();
  });
  applyTheme(currentTheme());
}

// Chart.js draws on canvas, so it reads the theme's colors explicitly.
function chartColors() {
  const css = getComputedStyle(document.documentElement);
  return { text: css.getPropertyValue("--muted").trim(), grid: css.getPropertyValue("--chart-grid").trim() };
}

// ---------- trend ----------

let trendChart = null;

function renderTrendChart(history, version, phase, rebuild = false) {
  const rows = history
    .filter((row) => row.version === version)
    .sort((a, b) => a.date.localeCompare(b.date));
  const datasets = Object.entries(SEVERITY_STYLES).map(([severity, style]) => ({
    label: SEVERITY_NAMES[severity],
    data: rows.map((row) => row[phase]?.[severity] ?? null),
    borderColor: style.color,
    backgroundColor: style.color,
    borderDash: style.dash,
    borderWidth: 2,
    pointRadius: rows.length === 1 ? 3 : 0,
    spanGaps: false,
  }));
  const colors = chartColors();
  Chart.defaults.font.family = "Barlow, system-ui, sans-serif";
  Chart.defaults.color = colors.text;
  Chart.defaults.borderColor = colors.grid;
  // Update the existing chart in place: destroy() shrinks the canvas back to
  // its height="120" attribute, and the shorter page clamps the scroll
  // position, so a reader scrolled down jumps up on every selector change.
  // A theme switch still rebuilds: update() keeps the colors the chart
  // resolved from Chart.defaults when it was created.
  if (trendChart && rebuild) {
    trendChart.destroy();
    trendChart = null;
  }
  if (trendChart) {
    trendChart.data.labels = rows.map((row) => row.date);
    trendChart.data.datasets = datasets;
    trendChart.update();
    return;
  }
  trendChart = new Chart(document.getElementById("trend-chart"), {
    type: "line",
    data: { labels: rows.map((row) => row.date), datasets },
    options: {
      responsive: true,
      interaction: { mode: "index", intersect: false },
      scales: { y: { beginAtZero: true } },
      plugins: { legend: { position: "bottom", labels: { boxWidth: 14 } } },
    },
  });
}

function wireTrend(history, entries) {
  const versionSelect = document.getElementById("trend-version");
  const typeSelect = document.getElementById("trend-type");
  const known = new Set(history.map((row) => row.version));
  versionSelect.innerHTML = entries.filter((e) => known.has(e.version))
    .map((e) => `<option value="${escapeHtml(e.version)}">${escapeHtml(isSource(e) ? `main + vLLM ${e.version.endsWith("nightly") ? "nightly" : e.version.replace(/^main-vllm/, "")}` : e.version)}</option>`).join("");
  const redraw = (rebuild = false) => {
    if (versionSelect.value) renderTrendChart(history, versionSelect.value, typeSelect.value, rebuild);
  };
  versionSelect.addEventListener("change", () => redraw());
  typeSelect.addEventListener("change", () => redraw());
  chartRedraw = () => { if (trendChart) redraw(true); };
  return redraw;
}

// ---------- full report ----------

async function fetchReportFile(date, version, variant, suffix) {
  const response = await fetch(`results/reports/${date}/${version}-${variant}-${suffix}.json`);
  return response.ok ? response.json() : null;
}

async function populateReportDateSelect() {
  let dates = [];
  try {
    dates = await loadJson("results/reports/index.json");
  } catch {
    document.getElementById("report-status").textContent = "No reports have been published yet.";
    return [];
  }
  document.getElementById("report-date").innerHTML =
    dates.map((d) => `<option value="${escapeHtml(d)}">${escapeHtml(d)}</option>`).join("");
  return dates;
}

function populateReportComboSelect(history, date) {
  const rows = sortEntries(history.filter((row) => row.date === date && row.status === "ok"));
  document.getElementById("report-combo").innerHTML = rows
    .map((row) => `<option value="${escapeHtml(row.version)}|${escapeHtml(row.variant)}">${escapeHtml(displayName(row))}</option>`)
    .join("");
}

let reportHistory = [];
let latestSummary = [];

async function viewSelectedReport() {
  const date = document.getElementById("report-date").value;
  const comboValue = document.getElementById("report-combo").value;
  const statusEl = document.getElementById("report-status");
  if (!date || !comboValue) {
    statusEl.textContent = "Choose a scan date and a version first.";
    return;
  }
  const [version, variant] = comboValue.split("|");
  statusEl.textContent = "Loading findings…";
  let before;
  let after;
  try {
    [before, after] = await Promise.all([
      fetchReportFile(date, version, variant, "before"),
      fetchReportFile(date, version, variant, "after"),
    ]);
  } catch (error) {
    statusEl.textContent = `Could not load the report: ${error.message}`;
    return;
  }
  const notes = [];
  if (!before) notes.push("the original image's report is missing for this scan");
  if (!after) notes.push("the patched image's report is missing for this scan");

  renderMergedReportTable(mergeVulnerabilities(
    before ? extractVulnerabilities(before) : [],
    after ? extractVulnerabilities(after) : []));

  if (after) {
    const historyRow = reportHistory.find((row) => row.date === date && row.version === version);
    const summaryEntry = latestSummary.find((entry) => entry.version === version
      && entry.patched_image && entry.patched_image === historyRow?.patched_image);
    const source = isSource(historyRow) ? historyRow : null;
    const image = source
      ? `${builtFrom(source)} (built from source; ${SOURCE_NOTICE})`
      : summaryEntry?.image ?? `nvcr.io/nvidia/ai-dynamo/vllm-runtime:${version}`;
    const title = source ? displayName(source) : version;
    showPrompt({ date, version, title, image, historyRow, summaryEntry, before, after });
  } else {
    document.getElementById("prompt-block").hidden = true;
  }
  statusEl.textContent = notes.length ? `Note: ${notes.join("; ")}.` : "";
  document.getElementById("report-output").hidden = false;
}

// ---------- tabs and version picker ----------

const TAB_NAMES = ["overview", "tags", "trend", "full-report"];

function selectTab(name) {
  for (const tab of document.querySelectorAll(".tab")) {
    const on = tab.dataset.tab === name;
    tab.setAttribute("aria-selected", String(on));
    tab.tabIndex = on ? 0 : -1;
    document.getElementById(tab.getAttribute("aria-controls")).hidden = !on;
  }
  if (name === "full-report" && reportTable) reportTable.columns.adjust().draw(false);
  history.replaceState(null, "", name === "overview" ? location.pathname : `#${name}`);
}

function wireTabs(onTrendShown) {
  const tabs = [...document.querySelectorAll(".tab")];
  for (const tab of tabs) {
    tab.addEventListener("click", () => {
      selectTab(tab.dataset.tab);
      if (tab.dataset.tab === "trend") onTrendShown();
    });
    tab.addEventListener("keydown", (event) => {
      const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
      if (!step) return;
      const next = tabs[(tabs.indexOf(tab) + step + tabs.length) % tabs.length];
      next.focus();
      next.click();
    });
  }
}

// The version picker drives Overview and preselects the same version in Trend.
function showVersion(entries, version) {
  const entry = entries.find((e) => e.version === version) ?? entries[0];
  document.getElementById("version-select").value = entry.version;
  renderOverview(entry);
  const trendSelect = document.getElementById("trend-version");
  if ([...trendSelect.options].some((o) => o.value === entry.version) && trendSelect.value !== entry.version) {
    trendSelect.value = entry.version;
    trendSelect.dispatchEvent(new Event("change"));
  }
}

async function main() {
  wireTheme();
  const summary = sortEntries(await loadJson("results/latest/summary.json"));
  latestSummary = summary;
  if (!summary.length) throw new Error("the latest run has no images");

  const prefix = registryPrefixOf(summary);
  document.getElementById("registry-prefix").textContent = prefix || "ghcr.io";
  const owner = prefix.split("/")[1];
  if (owner) document.getElementById("repo-link").href = `https://github.com/${owner}/dynamo-vllm-security`;
  const lastRun = summary.map((e) => e.scanned_at).filter(Boolean).sort().at(-1);
  document.getElementById("updated-at").textContent = lastRun ? `Last run ${formatTime(lastRun)}` : "Last run time unknown";

  const picker = document.getElementById("version-select");
  const releases = summary.filter((e) => !isSource(e));
  const sources = summary.filter(isSource);
  const releaseOptions = releases.map((entry, i) => {
    const vllm = entry.vllm_version ? `, vLLM ${entry.vllm_version}` : "";
    const latest = i === 0 ? " (latest)" : "";
    return `<option value="${escapeHtml(entry.version)}">${escapeHtml(entry.version)}${latest}${escapeHtml(vllm)}</option>`;
  }).join("");
  const sourceOptions = sources
    .map((entry) => `<option value="${escapeHtml(entry.version)}">${escapeHtml(displayName(entry))}</option>`).join("");
  picker.innerHTML = sources.length
    ? `<optgroup label="Releases">${releaseOptions}</optgroup><optgroup label="Source builds (Dynamo main)">${sourceOptions}</optgroup>`
    : releaseOptions;
  picker.addEventListener("change", () => showVersion(summary, picker.value));
  showVersion(summary, summary[0].version);

  renderTagsTable(releases, "tags-table", "Dynamo");
  if (sources.length) {
    renderTagsTable(sources, "source-tags-table", "Dynamo commit");
    document.getElementById("source-tags").hidden = false;
  }
  const tagsTable = document.getElementById("panel-tags");
  const openRow = (row) => {
    showVersion(summary, row.dataset.version);
    selectTab("overview");
    document.getElementById("tab-overview").focus();
  };
  tagsTable.addEventListener("click", (event) => {
    const row = event.target.closest("tr[data-version]");
    if (row && !event.target.closest("[data-copy]")) openRow(row);
  });
  tagsTable.addEventListener("keydown", (event) => {
    const row = event.target.closest("tr[data-version]");
    if (row && event.key === "Enter" && event.target === row) openRow(row);
  });
  for (const root of [document.getElementById("overview-main"), tagsTable, document.querySelector(".hero")]) {
    wireCopyButtons(root);
  }

  let scanHistory = [];
  try {
    scanHistory = await loadHistory("results/history.jsonl");
  } catch {
    scanHistory = [];
  }
  reportHistory = scanHistory;
  const redrawTrend = wireTrend(scanHistory, summary);
  wireTabs(redrawTrend);
  const fromHash = location.hash.slice(1);
  if (TAB_NAMES.includes(fromHash) && fromHash !== "overview") {
    selectTab(fromHash);
    if (fromHash === "trend") redrawTrend();
  }

  const dates = await populateReportDateSelect();
  if (dates.length) populateReportComboSelect(scanHistory, dates[0]);
  document.getElementById("report-date").addEventListener("change", (event) => {
    populateReportComboSelect(scanHistory, event.target.value);
  });
  document.getElementById("report-view-btn").addEventListener("click", viewSelectedReport);
  wirePrompt();
}

main().catch((error) => {
  document.getElementById("updated-at").textContent = `Could not load results: ${error.message}`;
  document.getElementById("overview-main").innerHTML =
    `<p class="empty">Results are not available yet. They appear after the first scheduled scan finishes.</p>`;
});
