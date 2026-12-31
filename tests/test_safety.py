"""The rules that keep the agent honest and stop it sending things by itself."""
import pytest

from jobagent import apply, eligibility, gate, github, jobs, profile, reviewer, util


@pytest.fixture
def answer(monkeypatch):
    def set_answer(text):
        asked = []
        monkeypatch.setattr(util, "PROMPT_HANDLER", lambda *a: asked.append(a) or text)
        return asked
    return set_answer


# ---- nothing leaves the laptop without both approvals

@pytest.mark.parametrize("verdict", ["revise", "reject", "unavailable", None])
def test_blocked_without_review_approval_and_user_is_not_even_asked(answer, verdict):
    asked = answer("yes")
    assert gate.approve_outgoing("job application", "x", "plan", {"verdict": verdict}) is False
    assert asked == []


@pytest.mark.parametrize("reply", ["", "no", "y", "sure", "yes please"])
def test_only_an_explicit_yes_sends(answer, reply):
    answer(reply)
    assert gate.approve_outgoing("job application", "x", "plan", {"verdict": "approve"}) is False


def test_review_approval_plus_yes_sends(answer):
    answer("yes")
    assert gate.approve_outgoing("job application", "x", "plan", {"verdict": "approve"}) is True


def test_drafts_are_revised_until_approved(monkeypatch):
    replies = iter([{"verdict": "revise", "summary": "", "issues": []}, {"verdict": "approve", "summary": "", "issues": []}])
    monkeypatch.setattr(reviewer, "review", lambda *a, **k: next(replies))
    drafts = []
    _, verdict = gate.draft_and_review({"review": {"max_revision_rounds": 2}}, "resume", "x",
                                       lambda fb: drafts.append(fb) or "text", str)
    assert verdict["verdict"] == "approve" and len(drafts) == 2


# ---- sensitive questions are never guessed

@pytest.mark.parametrize("q", ["Do you require visa sponsorship?", "What is your gender?", "Desired salary", "Veteran status"])
def test_sensitive_questions_are_recognised(q):
    assert profile.SENSITIVE.search(q)


def test_saved_answer_is_used():
    assert profile.standard_answer("Will you need sponsorship?") == "Yes"


def test_mixed_work_permit_question_goes_to_the_person():
    assert profile.standard_answer("Are you authorized to work without sponsorship?") is None


# ---- jobs that can't work out are skipped, with the reason

@pytest.mark.parametrize("text", [
    "We are unable to sponsor visas for this role.",
    "Must be a U.S. citizen.",
    "An active Secret clearance is required.",
    "Must be authorized to work in the U.S. without employer sponsorship now or in the future.",
    "This position is not eligible for visa sponsorship.",
    "Applicant must be a (i) U.S. citizen or national, (ii) U.S. lawful, permanent resident",
    "Ability to obtain and maintain required program clearance - TS/SCI w/ Poly",
])
def test_ineligible_jobs_are_caught(text):
    ok, why = eligibility.check({"title": "Engineer", "description": text})
    assert not ok and why


@pytest.mark.parametrize("text", [
    "Build APIs in Python. Visa sponsorship is available.",
    "We will consider candidates who require current or future visa sponsorship.",
    "Does this position require a security clearance? No",
    "We do not discriminate on the basis of citizenship or veteran status.",
])
def test_ordinary_job_is_kept(text):
    assert eligibility.check({"title": "Engineer", "description": text})[0]


# ---- hard rules on top of the local model's score

def test_senior_job_is_capped_even_if_the_model_loves_it():
    s = jobs.apply_level_rules({"fit_score": 95, "level": "entry", "gaps": []}, "Requires 5+ years of experience")
    assert s["fit_score"] <= 40 and s["level"] == "senior"


def test_entry_job_keeps_its_score():
    assert jobs.apply_level_rules({"fit_score": 82, "level": "entry", "gaps": []}, "New grads welcome")["fit_score"] == 82


def test_same_posting_listed_twice_has_one_key():
    a = "https://jobs.ashbyhq.com/acme/123/application?embed=true"
    assert jobs.url_key(a) == jobs.url_key("https://jobs.ashbyhq.com/acme/123")


# ---- forms and pushes

@pytest.mark.parametrize("url,ok", [
    ("https://job-boards.greenhouse.io/acme/jobs/1", True),
    ("https://acme.wd5.myworkdayjobs.com/x", False),
    ("https://greenhouse.io.evil.example/jobs/1", False),
])
def test_only_known_sites_are_filled_in(url, ok):
    assert apply.auto_fill_supported(url) is ok


@pytest.mark.parametrize("name", [".env", "profile/facts.md", "profile/answers.json", "server.key"])
def test_private_files_are_never_pushed(name):
    assert github.NEVER_PUSH.search(name)


def test_keys_are_spotted():
    assert github.SECRET.search("ghp_" + "a" * 36)
