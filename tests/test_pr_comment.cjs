const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");
const post = require("../.github/donotedit/comment.cjs");

test("one bot comment tracks blocked and allowed changes across reruns", async () => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "donotedit-test-"));
  try {
    const reportPath = path.join(directory, "report.json");
    const write = (value) => fs.writeFileSync(reportPath, JSON.stringify(value));
    const comments = [
      { user: { login: "another-user" }, body: "<!-- donotedit:report -->" },
    ];
    let created = 0;
    let updated = 0;
    const context = { repo: { owner: "someone", repo: "demo" }, payload: { pull_request: { number: 7 } } };
    const github = {
      paginate: async (_list, fields) => {
        assert.equal(fields.issue_number, 7);
        return comments;
      },
      rest: { issues: {
        listComments: () => {},
        createComment: async ({ issue_number: number, body }) => {
          assert.equal(number, 7);
          created++;
          comments.push({ id: 25, user: { login: "github-actions[bot]" }, body });
        },
        updateComment: async ({ comment_id: id, body }) => {
          assert.equal(id, 25);
          updated++;
          comments[1].body = body;
        },
      } },
    };
    write({ status: "pass", findings: [], override: null });
    await post(github, context, reportPath);
    assert.equal(created, 0);

    const findings = [
      { path: "<x>@dev.py", guidance: "Edit api/user.proto and regenerate.", change: "M" },
    ];
    write({ status: "blocked", findings, override: null });
    await post(github, context, reportPath);
    await post(github, context, reportPath);
    assert.equal(created, 1);
    assert.equal(updated, 0);
    assert.match(comments[1].body, /\*\*DoNotEdit blocked\*\*/);
    assert.match(comments[1].body, /&lt;x&gt;&#64;dev\.py/);
    assert.match(comments[1].body, /api\/user\.proto/);

    write({ status: "allowed", findings, override: { kind: "pr-label", value: "donotedit:allow" } });
    await post(github, context, reportPath);
    assert.equal(created, 1);
    assert.equal(updated, 1);
    assert.match(comments[1].body, /Override used \(pr-label\): <code>donotedit:allow<\/code>/);
  } finally {
    fs.rmSync(path.join(directory, "report.json"), { force: true });
    fs.rmdirSync(directory);
  }
});
