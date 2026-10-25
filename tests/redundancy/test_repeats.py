from app.redundancy.repeats import JobRec, assign_inputs, find_repeats


def test_repeat_needs_same_command_and_same_input_content() -> None:
    jobs = [
        JobRec(1, 0, "cmd", (1,)),
        JobRec(2, 10, "cmd", (2,)),  # вход 2 — копия входа 1 по содержимому
        JobRec(3, 20, "cmd", (3,)),  # другое содержимое
        JobRec(4, 30, "other", (1,)),  # другая команда
        JobRec(5, 40, "cmd", (1,)),
    ]
    hashes = {1: "h", 2: "h", 3: "g"}
    assert find_repeats(jobs, hashes) == {2, 5}


def test_original_is_the_earliest_regardless_of_input_order() -> None:
    jobs = [JobRec(2, 50, "c", (1,)), JobRec(1, 10, "c", (1,))]
    assert find_repeats(jobs, {1: "h"}) == {2}


def test_jobs_without_command_or_inputs_are_not_repeats() -> None:
    jobs = [
        JobRec(1, 0, None, (1,)),
        JobRec(2, 1, None, (1,)),
        JobRec(3, 2, "c", ()),
        JobRec(4, 3, "c", ()),
    ]
    assert find_repeats(jobs, {1: "h"}) == set()


def test_set_of_inputs_matters() -> None:
    jobs = [JobRec(1, 0, "c", (1, 2)), JobRec(2, 1, "c", (2, 1)), JobRec(3, 2, "c", (1,))]
    assert find_repeats(jobs, {1: "a", 2: "b"}) == {2}


def test_assign_inputs_is_deterministic_and_respects_pool() -> None:
    jobs = [(i, f"c{i % 4}") for i in range(1, 60)]
    a = assign_inputs(jobs, [5, 6, 7, 8, 9], seed=1, repeat_share=0.5)
    b = assign_inputs(jobs, [5, 6, 7, 8, 9], seed=1, repeat_share=0.5)
    assert a == b and a != assign_inputs(jobs, [5, 6, 7, 8, 9], seed=2, repeat_share=0.5)
    assert all(set(v) <= {5, 6, 7, 8, 9} and 1 <= len(v) <= 2 for v in a.values())
    assert assign_inputs(jobs, [], seed=1, repeat_share=0.5) == {}


def test_full_repeat_share_gives_each_command_one_input_set() -> None:
    jobs = [(i, f"c{i % 3}") for i in range(1, 40)]
    assigned = assign_inputs(jobs, list(range(1, 30)), seed=3, repeat_share=1.0)
    by_command: dict[str, set[tuple[int, ...]]] = {}
    for job_id, command in jobs:
        by_command.setdefault(command or "", set()).add(tuple(assigned[job_id]))
    assert all(len(v) == 1 for v in by_command.values())


def test_zero_repeat_share_never_forces_same_inputs() -> None:
    jobs = [(i, "same") for i in range(1, 80)]
    assigned = assign_inputs(jobs, list(range(1, 200)), seed=3, repeat_share=0.0)
    assert len({tuple(v) for v in assigned.values()}) > 40
