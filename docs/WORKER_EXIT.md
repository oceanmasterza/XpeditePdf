# Worker and helper lifetime

Source after 78c3c3a. A document worker can start Tesseract or a local translation subprocess. Closing Reader, a helper crash and loss of the document process are separate events. A forced exit can skip Python finalizers.

## Control boundary

The desktop creates a private, unnamed Windows job object for each activated document. Job assignment uses the spawned process handle, prior to the first request. It never reopens a process by PID. Closing the job after a disconnect or losing the owning desktop releases any surviving members. Normal shutdown requests a stop first, so the document can clean up and explicitly acknowledge a discard. No action on one job applies to another tab or another instance. Only a confirmed discard can suppress a recovery warning.

Windows 10 and 11 can nest jobs. A host may still prevent assignment. A specific nesting failure on a live process already in a job preserves the external job, exposes the error as WorkerJob.restriction and retains cancellation, pipe closure and normal process cleanup. Abrupt helper cleanup cannot be guaranteed in this case. Other setup failures release both endpoints and stop the new process without opening a document. A crash before attachment cannot use the new job. The child waits for the first command before opening a document or starting any helper.

The GUI is the sole writer of a 32-bit aligned cancellation flag on Windows. Consumers poll at operation boundaries. No shared mutex can be left locked if the process dies while reading the flag. The flag carries no other data and conveys no deadline. Checks do not preempt native calls. On other platforms the existing event is retained.

The receiver checks the shape of each response, bounds progress integers and rejects excessive JSON nesting. A bad envelope drops the channel and any queued requests. This is partial protocol validation. The payload for every individual action is not yet independently validated. Job membership does not restrict user privileges, filesystem or network access.

## Verification on 29 December 2026

Windows 11 Pro x64 22631. A targeted baseline produced two surviving helper failures with Tesseract blocked on a pipe, plus two missed cooperative cancellations in the simulated restricted host. See build/job-before2.log. With the fixes all 39 worker and startup tests passed in build/job-after.log. The tests hold a second writer handle to eliminate automatic exit at end of input. They require process termination within 2.5 s of error delivery, before manual tab cleanup. Synthetic tests verify setup failures, abrupt owner exit under a live outer job, helper loss, a surviving sibling, double close and nesting refusal. Translation process loss and incompatible real hosts still need field tests.

The integrated command below passed 80 tests in 31.92 s. It includes the desktop kill, recovery, save and independent session paths. See build/jobs-integrated.log.

~~~powershell
.venv/Scripts/python -m pytest -q -W error --tb=short tests/test_windows_job.py tests/test_desktop.py tests/test_workspace.py tests/test_startup.py tests/test_independent_sessions.py
~~~

Design checked against Microsoft documentation on [job ownership](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects), [assignment restrictions](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-assignprocesstojobobject), [last-handle termination](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_limit_information) and [aligned 32-bit memory access](https://learn.microsoft.com/en-us/windows/win32/sync/interlocked-variable-access). The cancellation flag depends on Windows and CPython 3.13.6. Review alignment and spawn handle semantics on any runtime or platform change.
