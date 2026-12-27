from audiobook.errors import AudiobookError, Note
from audiobook.web.jobs import JobQueue


def queue(tmp_path, **handlers):
    return JobQueue(tmp_path / ".jobs", handlers)


def test_job_runs_reports_progress_and_persists(tmp_path):
    seen = []

    def work(job, progress):
        for i in progress.track("render", range(3), "chunks"):
            seen.append((job.stage, job.total, job.done))
        progress.note(Note("needs_attention", "look", {"items": [2]}))
        return {"n": job.params["n"]}

    q = queue(tmp_path, work=work)
    job = q.submit("work", {"n": 7}, project="p")
    q.drain()
    assert job.status == "done" and job.result == {"n": 7} and job.done == 3
    assert seen == [("render", 3, 0), ("render", 3, 1), ("render", 3, 2)]
    again = queue(tmp_path, work=work).get(job.id)  # a restarted server sees it
    assert again.status == "done" and again.notes[0]["code"] == "needs_attention"


def test_user_error_and_crash_become_failed_jobs(tmp_path):
    def bad(job, progress):
        raise AudiobookError("no voice 'x'", "voice_not_found", voice="x")

    def crash(job, progress):
        raise ZeroDivisionError

    q = queue(tmp_path, bad=bad, crash=crash)
    a, b = q.submit("bad"), q.submit("crash")
    q.drain()
    assert a.status == "failed" and a.error["code"] == "voice_not_found"
    assert b.status == "failed" and b.error["code"] == "internal"


def test_cancel_queued_and_running(tmp_path):
    q = queue(tmp_path)
    jobs = {}

    def slow(job, progress):
        for _ in progress.track("render", range(5)):
            q.cancel(job.id)  # the user presses cancel mid-run
        return {}

    q.handlers["slow"] = slow
    jobs["queued"] = q.submit("slow")
    q.cancel(jobs["queued"].id)
    jobs["running"] = q.submit("slow")
    q.drain()
    assert jobs["queued"].status == "cancelled" and jobs["queued"].started is None
    assert jobs["running"].status == "cancelled" and jobs["running"].done == 1


def test_restart_requeues_interrupted_jobs(tmp_path):
    q = queue(tmp_path, work=lambda job, progress: {})
    job = q.submit("work")
    job.status = "running"
    q.save(job)  # the server died here
    q2 = queue(tmp_path, work=lambda job, progress: {"ok": True})
    resumed = q2.get(job.id)
    assert resumed.status == "queued" and resumed.resumed
    q2.drain()
    assert resumed.status == "done"


def test_light_job_waits_for_a_model_job_on_the_same_project(tmp_path):
    order = []
    q = queue(tmp_path, take=lambda job, p: order.append("take"),
              pick=lambda job, p: order.append(job.project))
    q.submit("take", project="a")
    q.submit("pick", project="a", needs_model=False)
    q.submit("pick", project="b", needs_model=False)
    assert q.run_one(needs_model=False).project == "b"  # a's pick must wait for a's take
    assert q.run_one(needs_model=False) is None
    q.run_one(needs_model=True)
    q.run_one(needs_model=False)
    assert order == ["b", "take", "a"]
