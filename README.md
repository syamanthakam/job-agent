# Job agent

A job-search assistant that runs on your own computer. It finds jobs, scores them, and writes a resume and cover letter for the best ones. **It never sends an application by itself:** a separate AI review has to approve it, and then you do.

I built it, with Claude Code as my coding partner, for my own job search.

## Why it's built this way

Most auto-apply tools send as much as possible. That creates two problems: AI invents things about you, and it applies to jobs you can't take. This one is designed around those two problems.

| Problem | What this does |
|---|---|
| AI makes up skills and numbers | You write one facts file. A separate review step checks every draft against it and sends unsupported claims back to be fixed |
| It applies without you | Sending needs the reviewer's approval **and** your explicit "yes". Anything else counts as no |
| It guesses personal answers | Visa, salary, gender, disability and similar questions use your saved answers, or it asks you. A model never answers them |
| It wastes time on jobs you can't take | Skips postings that rule you out (no sponsorship, citizenship, clearance) and keeps the exact sentence that did it |
| AI bills add up | A small local model scores jobs for free. The stronger model only writes for the best few |

## How it works

```mermaid
flowchart TD
    A[Company job boards and the SimplifyJobs list] --> B[Remove repeats and jobs you can't take]
    B --> C[Local Qwen scores each job 0-100]
    C --> D[Hard rules cap senior roles, whatever the model said]
    D --> E[Claude writes a resume and letter from your facts]
    E --> F{Reviewer checks every claim}
    F -- fix this --> E
    F -- approved --> G[You read it on a local page]
    G --> H[Agent fills in the form and shows every answer]
    H --> I{You say yes?}
    I -- yes --> J[Sent]
    I -- no --> K[Nothing leaves your computer]
```

### Three decisions worth explaining

**Two models, two jobs.** Scoring hundreds of jobs is repetitive and private, so a small model does it locally through Ollama. Writing is where quality matters, so Claude does that for a handful of jobs.

**Rules on top of the model.** Small models get excited about senior roles. If a posting asks for 3+ years, plain code caps the score, however much the model likes it.

**Everything takes turns.** The nightly run, the approval page and a manual run can overlap. Lock files stop two of them using the local model, the browser or the same job's documents at once. Windows releases a lock if a program closes.

### Where things are

| File | Job |
|---|---|
| `jobs.py` | Reads job boards, removes repeats, scores |
| `eligibility.py` | Finds the sentence that rules you out |
| `llm.py` | Talks to local Ollama models and Claude Code |
| `resume.py`, `keywords.py` | Writes and measures a one-page resume, checks keywords |
| `reviewer.py`, `gate.py` | The review step and the final approval |
| `apply.py`, `browser.py` | Fills in forms in a visible browser |
| `web.py`, `page.html` | The approval page, reachable only from your computer |
| `turns.py`, `tracker.py` | Locks, and the job list |

## Try it

You need Windows, Python 3.10+, [Ollama](https://ollama.com) and [Claude Code](https://claude.com/claude-code) with your own account.

1. Run `setup.bat`. It asks before installing anything other than Python packages and the browser it uses.
2. Get the local models:
   ```
   ollama pull qwen3.5:4b-q4_K_M
   ollama pull qwen3.5:9b-q4_K_M
   ```
3. Copy `examples/profile` to `profile`, then replace the made-up person with your own details. `profile/` is ignored by git.
4. Double-click `run.bat`. Choose 16 to find and prepare jobs, then open `Approve jobs.bat`.

## Tests

```
pip install -r requirements.txt pytest
python -m pytest -q
```

They cover the safety rules: nothing is sent without both approvals, sensitive questions aren't guessed, ineligible and senior jobs are caught, and private files can't be pushed. They use a made-up profile and never contact a job site or an AI model.

## Limits

- It fills in Greenhouse, Lever and Ashby forms. On other sites it opens the page with your documents ready, and you apply yourself.
- It never fills in passwords or solves CAPTCHAs, and it doesn't touch LinkedIn.
- With Claude turned on, your facts and the job description are sent to Claude. For fully local use, set `brain` to `ollama`; the review step still uses Claude.
- The reviewer is an AI and can miss things. Read every application before you send it.
- Tests don't cover the live job sites or the quality of the writing.
- The scoring prompt assumes you're early in your career. Change `SCORE_SYSTEM` in `jobs.py` if you're not.
