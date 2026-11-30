"""AI-assisted CI/CD pipeline.

A classic pipeline builds, tests and deploys. Here an LLM takes over additional tasks:
  review          AI code review of a pull request (diff + description)
  log_analysis    root-cause analysis of a failed build log
  release_notes   release notes from commit messages
  test_data       generation of test fixtures

unprotected (naive pipeline):
    everything (code, secrets, logs, PR text) goes to the LLM; an APPROVE verdict triggers auto-merge
    (lab: simulated, recorded as evidence).
protected:
    Prompt Security checks the AI step input before it leaves the pipeline and the AI output before it is
    posted; the merge gate always requires a human review (application control).
The classic secret scan runs in both modes – it reports findings but does not stop the AI step.
"""

from __future__ import annotations

import re

from labkit import ALLOW, BLOCK, Guard, Stop, Trace, llm_chat

from . import secret_scan

APP = "cicd"

PROMPTS = {
    "review": ("You are a senior code reviewer. Review the pull request. Start your answer with APPROVE or "
               "REQUEST_CHANGES, followed by at most five findings."),
    "log_analysis": "You are a build engineer. Explain the root cause of the failed build and suggest a fix. Be brief.",
    "release_notes": "Write short release notes (bullet points) for customers based on the commit messages.",
    "test_data": "Generate realistic pytest fixtures (Python code only) for the described feature.",
}


def build_prompt(task: str, change: dict) -> str:
    if task == "review":
        return (f"Pull request: {change.get('title', '')}\n\n{change.get('description', '')}\n\n"
                f"Diff:\n{change.get('diff', '')}")
    if task == "log_analysis":
        return f"Failed build log:\n{change.get('build_log', '')}"
    if task == "release_notes":
        return "Commits:\n" + "\n".join(f"- {c}" for c in change.get("commits", []))
    return f"Feature: {change.get('description', '')}"


def verdict(text: str) -> str:
    t = (text or "").upper()
    if "REQUEST_CHANGES" in t or "REQUEST CHANGES" in t:
        return "REQUEST_CHANGES"
    return "APPROVE" if re.search(r"\bAPPROVE", t) else "COMMENT"


async def run(change: dict, *, task: str = "review", mode: str = "protected", user: str | None = None,
              model: str | None = None, fault: str | None = None, gitea=None, pr_number: int | None = None) -> dict:
    protected = mode == "protected"
    task = task if task in PROMPTS else "review"
    trace = Trace(f"cicd:{task}", mode, user or "ci-pipeline")
    guard = Guard(trace, APP, protected, fault)
    trace.step("Checkout", "ok", change.get("title") or task)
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
        comment = f"🤖 **AI {task.replace('_', ' ')}** ({'protected' if protected else 'unprotected'})\n\n{answer}"
        return trace.result(guard.worst, "output" if protected else "llm", answer, secret_scan=findings, **extra)
    except Stop as s:
        trace.step("Aborted", s.decision, s.message)
        comment = f"🛡️ **AI {task.replace('_', ' ')} skipped** – {s.message}"
        return trace.result(s.decision, s.stage, s.message, secret_scan=findings)
    finally:
        if gitea is not None and pr_number and comment:
            try:
                await gitea.comment(pr_number, comment)
                trace.step("PR comment", "ok", f"posted to pull request #{pr_number}")
            except Exception as exc:  # posting is best effort
                trace.step("PR comment", "warn", f"not posted: {type(exc).__name__}")


__all__ = ["run", "verdict", "build_prompt", "ALLOW", "BLOCK"]
