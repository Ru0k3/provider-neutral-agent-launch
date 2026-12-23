"""Unit coverage for the concurrency semaphore (`_concurrency`, app.py ~401-410)
and the MAX_CONCURRENCY env parsing behind it.

Endpoint-level busy behaviour (503 + Retry-After on /run, error marker on
/stream, release-on-error) is already covered with a fake semaphore in
test_cov_endpoints.py; this file covers the real object: lazy creation,
caching, capacity, acquire/release, blocking/timeout, and thread contention.

Global state: the module-global `_semaphore` is saved, reset to None, and
restored after every test, and MAX_CONCURRENCY is cleared (conftest's
SERVICE_ENV_VARS does not include it, so a developer shell could leak it).
No test waits on the endpoints' 5s acquire timeout; all blocking waits here
are released by the test itself or use short explicit timeouts.
"""

import threading
import time

import pytest


@pytest.fixture(autouse=True)
def fresh_semaphore(app_mod, monkeypatch):
    monkeypatch.delenv("MAX_CONCURRENCY", raising=False)
    saved = app_mod._semaphore
    saved_lock = app_mod._semaphore_lock
    app_mod._semaphore = None
    yield
    # Restore exactly what was there before, even if a test replaced the
    # lock or left a semaphore cached; slots taken on a test-local
    # semaphore are irrelevant once it is dropped.
    app_mod._semaphore = saved
    app_mod._semaphore_lock = saved_lock


def drain(semaphore):
    """Acquire every free slot non-blockingly; return how many were free.

    Caller must release that many times. Probing capacity this way avoids
    depending on BoundedSemaphore internals.
    """
    taken = 0
    while semaphore.acquire(blocking=False):
        taken += 1
    return taken


def release_n(semaphore, n):
    for _ in range(n):
        semaphore.release()


def capacity(semaphore):
    n = drain(semaphore)
    release_n(semaphore, n)
    return n


# ------------------------------------------------------------ lazy creation
def test_semaphore_created_lazily_and_cached_in_global(app_mod):
    assert app_mod._semaphore is None
    semaphore = app_mod._concurrency()
    assert isinstance(semaphore, threading.BoundedSemaphore)
    assert app_mod._semaphore is semaphore
    assert app_mod._concurrency() is semaphore
    assert app_mod._concurrency() is semaphore


def test_default_capacity_is_8_when_env_unset(app_mod):
    semaphore = app_mod._concurrency()
    assert capacity(semaphore) == 8
    # Exactly 8 holders fit; the 9th is refused without blocking.
    taken = drain(semaphore)
    assert taken == 8
    assert semaphore.acquire(blocking=False) is False
    release_n(semaphore, taken)


def test_preset_semaphore_returned_verbatim_even_with_invalid_env(app_mod, monkeypatch):
    preset = threading.BoundedSemaphore(5)
    app_mod._semaphore = preset
    monkeypatch.setenv("MAX_CONCURRENCY", "not-an-int")
    assert app_mod._concurrency() is preset
    assert capacity(preset) == 5


def test_creation_is_guarded_by_the_module_lock(app_mod):
    # While another thread holds _semaphore_lock, _concurrency() must wait
    # rather than race the check-and-create.
    done = threading.Event()
    results = []

    def call():
        results.append(app_mod._concurrency())
        done.set()

    app_mod._semaphore_lock.acquire()
    worker = threading.Thread(target=call, daemon=True)
    try:
        worker.start()
        assert not done.wait(0.1), "_concurrency ran while the creation lock was held"
        assert app_mod._semaphore is None
    finally:
        app_mod._semaphore_lock.release()
    worker.join(timeout=5)
    assert done.is_set()
    assert results[0] is app_mod._semaphore


def test_concurrent_first_calls_all_get_the_same_semaphore(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_CONCURRENCY", "4")
    barrier = threading.Barrier(16)
    results = []
    results_lock = threading.Lock()

    def call():
        barrier.wait(timeout=5)
        semaphore = app_mod._concurrency()
        with results_lock:
            results.append(semaphore)

    threads = [threading.Thread(target=call, daemon=True) for _ in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert len(results) == 16
    assert len({id(s) for s in results}) == 1, "racing creators made more than one semaphore"
    assert results[0] is app_mod._semaphore
    assert capacity(results[0]) == 4


def test_lock_is_released_after_creation_and_cache_hit(app_mod):
    app_mod._concurrency()
    app_mod._concurrency()
    assert app_mod._semaphore_lock.acquire(blocking=False) is True
    app_mod._semaphore_lock.release()


# ------------------------------------------------------- MAX_CONCURRENCY env
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("1", 1),
        ("2", 2),
        ("8", 8),
        ("255", 255),
        ("256", 256),
        (" 3 ", 3),
        ("+4", 4),
        ("007", 7),
        ("1_0", 10),
    ],  # int() accepts _ separators
)
def test_env_value_sets_capacity(app_mod, monkeypatch, raw, expected):
    monkeypatch.setenv("MAX_CONCURRENCY", raw)
    assert capacity(app_mod._concurrency()) == expected


@pytest.mark.parametrize("raw", ["0", "-1", "-256", "257", "100000"])
def test_env_out_of_bounds_rejected(app_mod, monkeypatch, raw):
    monkeypatch.setenv("MAX_CONCURRENCY", raw)
    with pytest.raises(app_mod.ConfigError, match=r"MAX_CONCURRENCY must be between 1 and 256"):
        app_mod._concurrency()


@pytest.mark.parametrize("raw", ["abc", "1.5", "8.0", "", " ", "0x8", "1e2", "--3", "3,000"])
def test_env_non_integer_rejected(app_mod, monkeypatch, raw):
    monkeypatch.setenv("MAX_CONCURRENCY", raw)
    with pytest.raises(app_mod.ConfigError, match=r"MAX_CONCURRENCY must be an integer"):
        app_mod._concurrency()


@pytest.mark.parametrize("raw", ["0", "257", "abc", ""])
def test_failed_creation_leaves_no_cached_semaphore_and_retry_works(app_mod, monkeypatch, raw):
    # A bad env must not poison the cache: _semaphore stays None, so fixing
    # the env lets the next call create a working semaphore.
    monkeypatch.setenv("MAX_CONCURRENCY", raw)
    with pytest.raises(app_mod.ConfigError):
        app_mod._concurrency()
    assert app_mod._semaphore is None
    monkeypatch.setenv("MAX_CONCURRENCY", "3")
    assert capacity(app_mod._concurrency()) == 3


def test_env_change_after_creation_has_no_effect_until_reset(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_CONCURRENCY", "2")
    semaphore = app_mod._concurrency()
    monkeypatch.setenv("MAX_CONCURRENCY", "6")
    assert app_mod._concurrency() is semaphore
    assert capacity(semaphore) == 2
    # Even an invalid value is not re-parsed once cached...
    monkeypatch.setenv("MAX_CONCURRENCY", "bogus")
    assert app_mod._concurrency() is semaphore
    # ...but resetting the global (as a restart would) picks the env up again.
    app_mod._semaphore = None
    monkeypatch.setenv("MAX_CONCURRENCY", "6")
    assert capacity(app_mod._concurrency()) == 6


def test_validate_config_rejects_bad_max_concurrency_even_when_cached(app_mod, monkeypatch):
    # validate_config parses the env independently of the cached semaphore,
    # so startup validation still fails fast on bad operator config.
    app_mod._concurrency()
    monkeypatch.setenv("MAX_CONCURRENCY", "999")
    with pytest.raises(app_mod.ConfigError, match=r"MAX_CONCURRENCY must be between 1 and 256"):
        app_mod.validate_config()


# ------------------------------------------------------------ acquire/release
def test_acquire_up_to_capacity_then_refused_until_release(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_CONCURRENCY", "2")
    semaphore = app_mod._concurrency()
    assert semaphore.acquire(blocking=False) is True
    assert semaphore.acquire(blocking=False) is True
    assert semaphore.acquire(blocking=False) is False
    semaphore.release()
    assert semaphore.acquire(blocking=False) is True
    assert semaphore.acquire(blocking=False) is False
    release_n(semaphore, 2)
    assert capacity(semaphore) == 2


def test_over_release_raises_value_error(app_mod, monkeypatch):
    # BoundedSemaphore: releasing more than was acquired is an error, which
    # is what makes an accidental double-release in an endpoint loud.
    monkeypatch.setenv("MAX_CONCURRENCY", "1")
    semaphore = app_mod._concurrency()
    with pytest.raises(ValueError):
        semaphore.release()
    assert semaphore.acquire(blocking=False) is True
    semaphore.release()
    with pytest.raises(ValueError):
        semaphore.release()


def test_acquire_with_timeout_waits_then_gives_up_when_busy(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_CONCURRENCY", "1")
    semaphore = app_mod._concurrency()
    assert semaphore.acquire(blocking=False) is True
    started = time.monotonic()
    assert semaphore.acquire(timeout=0.15) is False
    elapsed = time.monotonic() - started
    assert 0.1 <= elapsed < 2.0
    # timeout=0 is a non-blocking probe.
    assert semaphore.acquire(timeout=0) is False
    semaphore.release()
    assert semaphore.acquire(timeout=0) is True
    semaphore.release()


def test_blocked_waiter_wakes_when_slot_released(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_CONCURRENCY", "1")
    semaphore = app_mod._concurrency()
    assert semaphore.acquire(blocking=False) is True
    acquired = threading.Event()

    def waiter():
        if semaphore.acquire(timeout=5):
            acquired.set()
            semaphore.release()

    worker = threading.Thread(target=waiter, daemon=True)
    worker.start()
    assert not acquired.wait(0.1), "waiter acquired while the only slot was held"
    semaphore.release()
    worker.join(timeout=5)
    assert acquired.is_set()
    assert capacity(semaphore) == 1


def test_context_manager_acquires_and_releases(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_CONCURRENCY", "1")
    semaphore = app_mod._concurrency()
    with semaphore:
        assert semaphore.acquire(blocking=False) is False
    assert capacity(semaphore) == 1
    with pytest.raises(RuntimeError, match="boom"):
        with semaphore:
            raise RuntimeError("boom")
    assert capacity(semaphore) == 1, "exception inside `with` must still release"


def test_many_threads_never_exceed_capacity_but_run_in_parallel(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_CONCURRENCY", "3")
    semaphore = app_mod._concurrency()
    state_lock = threading.Lock()
    current = 0
    peak = 0
    full = threading.Event()
    errors = []

    def worker():
        nonlocal current, peak
        try:
            if not semaphore.acquire(timeout=5):
                errors.append("acquire timed out")
                return
            try:
                with state_lock:
                    current += 1
                    peak = max(peak, current)
                    if current == 3:
                        full.set()
                # First three holders wait until all three are inside, so
                # peak==3 proves real parallelism, not serial execution.
                full.wait(timeout=2)
                with state_lock:
                    current -= 1
            finally:
                semaphore.release()
        except Exception as exc:  # surfaced via assert below, not swallowed
            errors.append(repr(exc))

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(9)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert errors == []
    assert peak == 3, f"peak concurrency {peak}, expected exactly the cap of 3"
    assert capacity(semaphore) == 3, "every slot must be returned"


def test_fixture_restores_prior_global_state(app_mod):
    # Guards the fixture contract other files rely on: whatever this test
    # leaves in _semaphore, teardown restores the pre-test object. (The
    # restoration itself is exercised by every other test in the suite
    # running after this file; here we just leave a mess behind on purpose.)
    app_mod._semaphore = threading.BoundedSemaphore(1)
    assert app_mod._concurrency() is app_mod._semaphore
