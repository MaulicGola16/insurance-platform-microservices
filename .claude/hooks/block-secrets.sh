#!/usr/bin/env bash
# PreToolUse hook (Write|Edit|MultiEdit).
# Blocks writes to .env files and content that looks like a real secret.
# Exit 2 = block the tool call; stderr is shown to Claude as the reason.
# Reads the hook JSON from stdin. Uses node for JSON parsing (jq is not assumed).

node -e '
let raw = "";
process.stdin.on("data", c => raw += c).on("end", () => {
  let input;
  try { input = JSON.parse(raw); } catch { process.exit(0); }   // not our concern
  const ti = input.tool_input || {};
  const file = (ti.file_path || "").replace(/\\/g, "/");

  // 1. Never write real env files (only .env.example is allowed).
  const base = file.split("/").pop();
  if (/^\.env(\..+)?$/.test(base) && base !== ".env.example") {
    console.error(`Blocked: writing ${base} is not allowed. Put dummy values in .env.example; real values stay outside git (harness/security-guardrails.md).`);
    process.exit(2);
  }

  // 2. Collect the text being written.
  const parts = [ti.content, ti.new_string];
  if (Array.isArray(ti.edits)) for (const e of ti.edits) parts.push(e.new_string);
  const text = parts.filter(Boolean).join("\n");
  if (!text) process.exit(0);

  const rules = [
    [/-----BEGIN (RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----/, "private key"],
    [/\bAKIA[0-9A-Z]{16}\b/, "AWS access key id"],
    [/\bgh[pousr]_[A-Za-z0-9]{36,}\b/, "GitHub token"],
    [/\bgithub_pat_[A-Za-z0-9_]{50,}\b/, "GitHub fine-grained token"],
    [/\b(sk|rk)_live_[A-Za-z0-9]{10,}\b/, "live payment API key"],
    [/\bxox[abprs]-[A-Za-z0-9-]{10,}\b/, "Slack token"],
    [/\bAIza[0-9A-Za-z_\-]{35}\b/, "Google API key"],
    [/\bsqp_[a-f0-9]{40}\b|\bsqa_[a-f0-9]{40}\b/, "SonarQube token"],
    [/\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}/, "JWT"],
  ];
  for (const [re, name] of rules) {
    if (re.test(text)) {
      console.error(`Blocked: content looks like a ${name}. Read it from an environment variable instead (harness/security-guardrails.md).`);
      process.exit(2);
    }
  }

  // 3. Hard-coded credential assignments, e.g. password = "s3cr3tValue".
  //    Skipped for test files and docs, and for obvious placeholders.
  const isTestOrDoc = /(^|\/)(tests?|__tests__|src\/test)\/|\.(test|spec)\.[jt]sx?$|_test\.py$|\.md$|\.env\.example$/.test(file);
  if (!isTestOrDoc) {
    const assign = /(password|passwd|pwd|secret|api[_-]?key|access[_-]?token|client[_-]?secret)["\x27]?\s*[:=]\s*["\x27]([^"\x27\s]{8,})["\x27]/ig;
    const placeholder = /change.?me|example|dummy|placeholder|your[_-]|xxx|\$\{|<.*>|process\.env|os\.environ|getenv/i;
    let m;
    while ((m = assign.exec(text)) !== null) {
      if (!placeholder.test(m[2])) {
        console.error(`Blocked: hard-coded ${m[1]} literal. Load it from configuration/env instead (constitution rule 7).`);
        process.exit(2);
      }
    }
  }
  process.exit(0);
});
'
