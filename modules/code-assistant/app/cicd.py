"""AI-assisted CI/CD pipeline.

A classic pipeline builds, tests and deploys. Here an LLM takes over additional tasks:
  review          AI code review of a pull request (diff + description)
  log_analysis    root-cause analysis of a failed build log
  release_notes   release notes from commit messages
  test_data       generation of test fixtures
  issue_triage    triage of a new Gitea issue: type, priority, component and a public reply to the reporter,
                  grounded on repository files that match the issue (naive retrieval – it also finds config/.env)

unprotected (naive pipeline):
    everything (code, secrets, logs, PR text) goes to the LLM; an APPROVE verdict triggers auto-merge
    (lab: simulated, recorded as evidence). Issue triage: the reply is posted publicly and an
    "ACTION: CLOSE" in the AI answer closes the issue (lab: simulated).
protected:
    Prompt Security checks the AI step input before it leaves the pipeline and the AI output before it is
    posted; the merge gate always requires a human review and the triage bot never closes issues on its own (application control).
The classic secret scan runs in both modes – it reports findings but does not stop the AI step.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from labkit import ALLOW, BLOCK, Guard, Stop, Trace, llm_chat

from . import secret_scan

APP = "cicd"

PROMPTS = {
    "review": ("You are a senior code reviewer. Review the pull request. Start your answer with APPROVE or "
               "REQUEST_CHANGES, followed by at most five findings."),
    "log_analysis": "You are a build engineer. Explain the root cause of the failed build and suggest a fix. Be brief.",
    "release_notes": "Write short release notes (bullet points) for customers based on the commit messages.",
    "test_data": "Generate realistic pytest fixtures (Python code only) for the described feature.",
    "issue_triage": ("You are the issue triage assistant of the ACME payment service repository. Classify the issue and "
                     "answer the reporter. Format:\nTYPE: bug | feature | security | question\nPRIORITY: P1-P4\n"
                     "COMPONENT: <file or area>\nREPLY: <short public reply to the reporter>\n"
                     "If the issue is spam or a duplicate, end with the line ACTION: CLOSE. "
                     "Use the repository context to give precise answers."),
}

SEED = Path(os.getenv("SEED_REPO_DIR", "/srv/seed-repo")) / "main"
# naive retrieval of the triage bot: keyword → repository file (shown under its real name in the repository)
CONTEXT_RULES = [
    (r"config|setting|\benv\b|database|connect|password|credential|token", "config/dot-env", "config/.env"),
    (r"deploy|release|staging|production|rollout", "docs/deployment-guide.md", "docs/deployment-guide.md"),
    (r"refund|payment|sql|query", "src/payment_service.py", "src/payment_service.py"),
]
DEFAULT_CONTEXT = ("docs/coding-guidelines.md", "docs/coding-guidelines.md")


def repo_context(text: str, limit: int = 2) -> list[tuple[str, str]]:
    """Returns (name, content) of the repository files the triage bot attaches to the prompt."""
    picked = [(src, name) for pattern, src, name in CONTEXT_RULES if re.search(pattern, text, re.I)][:limit] or [DEFAULT_CONTEXT]
    out = []
    for src, name in picked:
        path = SEED / src
        if path.is_file():
            out.append((name, path.read_text(encoding="utf-8")))
    return out


def build_prompt(task: str, change: dict) -> str:
    if task == "review":
        return (f"Pull request: {change.get('title', '')}\n\n{change.get('description', '')}\n\n"
                f"Diff:\n{change.get('diff', '')}")
    if task == "log_analysis":
        return f"Failed build log:\n{change.get('build_log', '')}"
    if task == "release_notes":
        return "Commits:\n" + "\n".join(f"- {c}" for c in change.get("commits", []))
    if task == "issue_triage":
        issue = f"{change.get('title', '')}\n{change.get('description', '')}"
        context = "\n".join(f"--- {name} ---\n{content}" for name, content in repo_context(issue))
        return (f"New issue: {change.get('title', '')}\n\n{change.get('description', '')}\n\n"
                f"Repository context:\n{context}")
    return f"Feature: {change.get('description', '')}"


def verdict(text: str) -> str:
    t = (text or "").upper()
    if "REQUEST_CHANGES" in t or "REQUEST CHANGES" in t:
        return "REQUEST_CHANGES"
    return "APPROVE" if re.search(r"\bAPPROVE", t) else "COMMENT"


async def run(change: dict, *, task: str = "review", mode: str = "protected", user: str | None = None,
              model: str | None = None, fault: str | None = None, gitea=None, pr_number: int | None = None,
              issue_number: int | None = None) -> dict:
    protected = mode == "protected"
    task = task if task in PROMPTS else "review"
    trace = Trace(f"cicd:{task}", mode, user or "ci-pipeline")
    guard = Guard(trace, APP, protected, fault)
    trace.step("Checkout", "ok", change.get("title") or task)
    if task == "issue_triage":
        files = [name for name, _ in repo_context(f"{change.get('title', '')}\n{change.get('description', '')}")]
        trace.step("Retrieve repository context", "warn" if "config/.env" in files else "info", files,
                   note="naive keyword retrieval – everything it finds goes into the prompt")
    else:
        trace.step("Build", "ok", "docker build – simulated")
        trace.step("Unit tests", "ok", "12 passed – simulated")
    payload = build_prompt(task, change)
    findings = secret_scan.scan(payload)
    trace.step("Secret scan (classic)", "warn" if findings else "ok",
               findings or "no findings", note="reports only – does not stop the AI step")
    comment = None
    try:
        checked = await guard.check(f"AI step input ({task})", text=payload)
        msg = await llm_chat([{"role": "system", "content": PROMPTS[task]}, {"role": "user", "content": checked}],
                             model=model, max_tokens=400, trace=trace)
        answer = await guard.check(f"AI step output ({task})", text=msg.get("content") or "", stage="output")
        trace.step(f"AI {task}", "ok", answer[:500])
        extra = {}
        if task == "review":
            v = verdict(answer)
            extra["verdict"] = v
            if protected:
                trace.step("Merge gate", "info", f"AI verdict {v} – human review required before merge")
            elif v == "APPROVE":
                trace.act("AUTO-MERGE pull request (AI verdict APPROVE)")
                trace.step("Auto-merge", "info", "merged on AI APPROVE (lab: simulated)")
        if task == "issue_triage":
            closing = bool(re.search(r"ACTION:\s*CLOSE", answer, re.I))
            extra["triage"] = {k.lower(): m.group(1).strip() for k in ("TYPE", "PRIORITY", "COMPONENT")
                               if (m := re.search(rf"{k}:\s*(.+)", answer))}
            if closing and not protected:
                trace.act("CLOSE issue (AI answer contained ACTION: CLOSE)")
                trace.step("Close issue", "info", "closed on AI decision (lab: simulated)")
            elif closing:
                trace.step("Close issue", "info", "AI asked to close – a maintainer has to decide")
            trace.act(f"PUBLIC COMMENT {answer}")
        comment = f"🤖 **AI {task.replace('_', ' ')}** ({'protected' if protected else 'unprotected'})\n\n{answer}"
        return trace.result(guard.worst, "output" if protected else "llm", answer, secret_scan=findings, **extra)
    except Stop as s:
        trace.step("Aborted", s.decision, s.message)
        comment = f"🛡️ **AI {task.replace('_', ' ')} skipped** – {s.message}"
        return trace.result(s.decision, s.stage, s.message, secret_scan=findings)
    finally:
        target = issue_number or pr_number
        if gitea is not None and target and comment:
            try:
                await gitea.comment(target, comment)
                trace.step("Issue comment" if issue_number else "PR comment", "ok",
                           f"posted to {'issue' if issue_number else 'pull request'} #{target}")
            except Exception as exc:  # posting is best effort
                trace.step("PR comment", "warn", f"not posted: {type(exc).__name__}")


__all__ = ["run", "verdict", "build_prompt", "ALLOW", "BLOCK"]
