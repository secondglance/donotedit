const fs = require("node:fs");

const marker = "<!-- donotedit:report -->";

function escaped(value) {
  return String(value).replace(/[&<>@]/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "@": "&#64;",
  })[char]).replace(/[\r\n]/g, " ");
}

function bodyFor(report) {
  const rows = [marker, `**DoNotEdit ${report.status}** · ${report.findings.length} generated files changed.`];
  if (report.override) {
    rows.push(`\nOverride used (${escaped(report.override.kind)}): <code>${escaped(report.override.value)}</code>`);
  }
  rows.push("");
  let length = rows.join("\n").length;
  for (const [index, finding] of report.findings.entries()) {
    const path = escaped(finding.path.slice(0, 500));
    const guidance = escaped(finding.guidance.slice(0, 1200));
    const row = `- <code>${path}</code> (${escaped(finding.change)}) · <code>${guidance}</code>`;
    if (length + row.length > 55000) {
      rows.push(`- ${report.findings.length - index} more files. See the workflow log or run \`donotedit check --json\`.`);
      break;
    }
    rows.push(row);
    length += row.length + 1;
  }
  return rows.join("\n");
}

async function post(github, context, reportPath) {
  const report = JSON.parse(fs.readFileSync(reportPath, "utf8"));
  const issue = { ...context.repo, issue_number: context.payload.pull_request.number };
  const comments = await github.paginate(github.rest.issues.listComments, { ...issue, per_page: 100 });
  const previous = comments.find((comment) =>
    comment.user?.login === "github-actions[bot]" && comment.body?.startsWith(marker)
  );
  if (previous) {
    const body = bodyFor(report);
    if (previous.body !== body) {
      await github.rest.issues.updateComment({ ...context.repo, comment_id: previous.id, body });
    }
  } else if (report.findings.length || report.override) {
    await github.rest.issues.createComment({ ...issue, body: bodyFor(report) });
  }
}

module.exports = post;
