import threading
from concurrent.futures import ThreadPoolExecutor


def at_the_same_moment(jobs):
    """Run every job on its own thread, all released together. Returns what each returned or raised."""
    gate = threading.Barrier(len(jobs))

    def run(job):
        gate.wait()
        try:
            return job()
        except Exception as error:
            return error

    with ThreadPoolExecutor(len(jobs)) as pool:
        return list(pool.map(run, jobs))
